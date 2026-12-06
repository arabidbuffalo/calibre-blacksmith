# -*- coding: utf-8 -*-

#  This file is part of Calibre-Blacksmith, a fork of Calibre-Web
#  (https://github.com/janeczku/calibre-web)
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Apply calibre "email" metadata plugboards to books sent to an eReader.

Works WITHOUT calibre installed:

* the plugboards are read straight from the library's metadata.db
  (they're stored there by calibre desktop, Preferences -> Metadata plugboards),
* plugboard templates in calibre's basic syntax, e.g.
  ``{series}{series_index:| #|: }{title}``, are evaluated by a Python port of
  calibre's template formatter,
* the result is written into a temporary copy of the EPUB that gets emailed.
  The book file in your library is never modified.

If calibre's ``calibre-debug`` is available in the configured binaries dir it
is used for things the built-in evaluator can't do (template functions,
``program:`` templates, custom columns) and for MOBI/AZW3.

Everything here is best-effort: on any error the original attachment is sent
unchanged and the reason is logged.
"""

import io
import json
import os
import re
import sqlite3
import string
import subprocess  # nosec
import tempfile
import zipfile
from contextlib import closing

from .. import logger, config

log = logger.create()

# calibre.library.save_to_disk / calibre.gui2.email
PLUGBOARD_EMAIL_VALUE = 'email'
PLUGBOARD_ANY_DEVICE_VALUE = 'any device'
PLUGBOARD_ANY_FORMAT_VALUE = 'any format'
PLUGBOARD_EMAIL_FORMATS = ('epub', 'mobi', 'azw3')

CALIBRE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibre_scripts", "email_export.py")


class Unsupported(Exception):
    """Template or field the built-in evaluator can't handle."""


# ---------------------------------------------------------------------------
# Library access (read-only, plain sqlite so it works in any thread)
# ---------------------------------------------------------------------------

def _metadata_db_path(db_dir=None):
    return os.path.join(db_dir or config.config_calibre_dir, "metadata.db")


def _connect(db_dir=None):
    path = _metadata_db_path(db_dir)
    uri = "file:{}?mode=ro".format(path.replace("?", "%3f").replace("#", "%23"))
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def load_plugboards(conn):
    row = conn.execute("SELECT val FROM preferences WHERE key = 'plugboards'").fetchone()
    if not row or not row["val"]:
        return {}
    try:
        return json.loads(row["val"]) or {}
    except ValueError:
        log.warning("Could not parse plugboards stored in metadata.db")
        return {}


def find_plugboard(device_name, fmt, plugboards):
    """Port of calibre.library.save_to_disk.find_plugboard."""
    cpb = None
    if fmt in plugboards:
        pb = plugboards[fmt]
        if device_name in pb:
            cpb = pb[device_name]
        elif PLUGBOARD_ANY_DEVICE_VALUE in pb:
            cpb = pb[PLUGBOARD_ANY_DEVICE_VALUE]
    if not cpb and PLUGBOARD_ANY_FORMAT_VALUE in plugboards:
        pb = plugboards[PLUGBOARD_ANY_FORMAT_VALUE]
        if device_name in pb:
            cpb = pb[device_name]
        elif PLUGBOARD_ANY_DEVICE_VALUE in pb:
            cpb = pb[PLUGBOARD_ANY_DEVICE_VALUE]
    return cpb


def fmt_sidx(i):
    """Port of calibre.ebooks.metadata.fmt_sidx."""
    if i is None or i == '':
        i = 1
    try:
        i = float(i)
    except (TypeError, ValueError):
        return str(i)
    if int(i) == i:
        return str(int(i))
    ans = '%.2f' % i
    if '.' in ans:
        ans = ans.rstrip('0')
    return ans


def load_book_fields(conn, book_id):
    """Field values as calibre's template formatter sees them (strings)."""
    book = conn.execute("SELECT title, sort, author_sort, series_index FROM books WHERE id = ?",
                        (book_id,)).fetchone()
    if book is None:
        raise LookupError("book %s not found in metadata.db" % book_id)

    def names(sql):
        return [r[0] for r in conn.execute(sql, (book_id,)).fetchall()]

    authors = names("SELECT a.name FROM books_authors_link l JOIN authors a ON a.id = l.author "
                    "WHERE l.book = ? ORDER BY l.id")
    series = names("SELECT s.name FROM books_series_link l JOIN series s ON s.id = l.series "
                   "WHERE l.book = ? ORDER BY l.id")
    publishers = names("SELECT p.name FROM books_publishers_link l JOIN publishers p ON p.id = l.publisher "
                       "WHERE l.book = ? ORDER BY l.id")
    tags = names("SELECT t.name FROM books_tags_link l JOIN tags t ON t.id = l.tag "
                 "WHERE l.book = ? ORDER BY t.name COLLATE NOCASE")
    comments = names("SELECT text FROM comments WHERE book = ?")
    series_name = series[0] if series else ''
    return {
        'title': book['title'] or '',
        'title_sort': book['sort'] or '',
        'sort': book['sort'] or '',
        'authors': ' & '.join(a.replace('|', ',') for a in authors),
        'author_sort': book['author_sort'] or '',
        'series': series_name,
        # calibre shows no series_index when the book has no series
        'series_index': fmt_sidx(book['series_index']) if series_name else '',
        'publisher': publishers[0] if publishers else '',
        'tags': ', '.join(tags),
        'comments': comments[0] if comments else '',
        # for raw_field()/$$field in program: templates
        '_raw_title': book['title'] or '',
        '_raw_series': series_name or 'None',
        '_raw_series_index': str(float(book['series_index'] or 0)) if series_name else 'None',
    }


# ---------------------------------------------------------------------------
# Template evaluation: port of calibre.utils.formatter "single function mode"
# without functions -- {field}, {field:fmt}, {field:fmt|prefix|suffix}
# ---------------------------------------------------------------------------

_format_string_re = re.compile(r'^(.*)\|([^\|]*)\|(.*)$', re.DOTALL)
_compress_spaces = re.compile(r'\s+')


def _do_format(val, fmt):
    if not fmt or not val:
        return val
    typ = fmt[-1]
    fval = val
    if typ == 's':
        pass
    elif 'bcdoxXn'.find(typ) >= 0:
        fval = int(val)
    elif 'eEfFgGn%'.find(typ) >= 0:
        fval = float(val)
    return str(('{0:' + fmt + '}').format(fval))


def _format_field(value, format_spec):
    m = _format_string_re.match(format_spec)
    if m:
        format_spec, prefix, suffix = m.groups()
    else:
        prefix = suffix = ''
    if "'" in format_spec or ('(' in format_spec and format_spec.endswith(')')):
        raise Unsupported("template functions")
    if value:
        value = _do_format(value, format_spec)
    if not value:
        return ''
    return prefix + value + suffix


def evaluate_template(template, fields):
    if template.startswith('program:'):
        from .template_program import run_program, Unsupported as ProgramUnsupported, TemplateError
        try:
            return run_program(template[len('program:'):], fields)
        except ProgramUnsupported as ex:
            raise Unsupported("program template using %s" % ex)
        except (TemplateError, re.error, ValueError, ZeroDivisionError, IndexError) as ex:
            raise Unsupported("program template that failed to evaluate (%s)" % ex)
    if template.startswith('python:'):
        raise Unsupported("python: template")
    out = []
    for literal, field_name, format_spec, conversion in string.Formatter().parse(template):
        out.append(literal)
        if field_name is None:
            continue
        if conversion:
            raise Unsupported("conversion")
        key = field_name.strip().lower()
        if key not in fields or key.startswith('_raw_'):
            raise Unsupported("field %r" % field_name)
        out.append(_format_field(fields[key], format_spec or ''))
    ans = _compress_spaces.sub(' ', ''.join(out))
    return ans.strip(' ')


def evaluate_plugboard(cpb, fields):
    """Return [(dest, value), ...] like Metadata.template_to_attribute would set."""
    return [(dest, evaluate_template(src, fields)) for src, dest in cpb]


# ---------------------------------------------------------------------------
# Optional calibre-debug helpers
# ---------------------------------------------------------------------------

def _calibre_debug_path():
    binaries = getattr(config, "config_binariesdir", None)
    if not binaries:
        return None
    path = os.path.join(binaries, "calibre-debug" + (".exe" if os.name == "nt" else ""))
    return path if os.path.isfile(path) else None


def _run_calibre(args, db_dir=None, books_dir=None):
    exe = _calibre_debug_path()
    if not exe:
        return None
    env = os.environ.copy()
    env['CALIBRE_OVERRIDE_DATABASE_PATH'] = _metadata_db_path(db_dir)
    library_path = books_dir or config.get_book_path()
    cmd = [exe, '-e', CALIBRE_SCRIPT, '--', args[0], library_path] + args[1:]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)  # nosec
    if p.returncode != 0:
        log.warning("calibre-debug plugboard helper failed: %s", (p.stderr or '').strip()[-2000:])
        return None
    return p.stdout


def _calibre_values(book_id, fmt, db_dir=None, books_dir=None):
    out = _run_calibre(['values', str(book_id), fmt], db_dir, books_dir)
    if out is None:
        return None
    for line in out.splitlines():
        if line.startswith('VALUES:'):
            return [tuple(x) for x in json.loads(line[7:])]
    return None


def _calibre_apply(book_id, fmt, data, db_dir=None, books_dir=None):
    if not _calibre_debug_path():
        return None
    fd, path = tempfile.mkstemp(suffix='.' + fmt)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        if _run_calibre(['apply', str(book_id), fmt, path], db_dir, books_dir) is None:
            return None
        with open(path, 'rb') as f:
            return f.read()
    finally:
        os.remove(path)


# ---------------------------------------------------------------------------
# EPUB metadata rewrite (on an in-memory copy)
# ---------------------------------------------------------------------------

NS = {
    'opf': 'http://www.idpf.org/2007/opf',
    'dc': 'http://purl.org/dc/elements/1.1/',
    'c': 'urn:oasis:names:tc:opendocument:xmlns:container',
}
OPF = '{%s}' % NS['opf']
DC = '{%s}' % NS['dc']


def _opf_path(zf):
    from lxml import etree
    container = etree.fromstring(zf.read('META-INF/container.xml'))
    rootfile = container.find('.//c:rootfile', NS)
    return rootfile.get('full-path')


def _set_calibre_meta(metadata, name, value):
    from lxml import etree
    for m in metadata.findall('opf:meta[@name="%s"]' % name, NS):
        metadata.remove(m)
    if value:
        etree.SubElement(metadata, OPF + 'meta', name=name, content=value)


def _remove_refines(metadata, el):
    el_id = el.get('id')
    if el_id:
        for m in metadata.findall('opf:meta[@refines="#%s"]' % el_id, NS):
            metadata.remove(m)


def _is_author(metadata, el):
    role = el.get(OPF + 'role')
    el_id = el.get('id')
    if el_id:
        for m in metadata.findall('opf:meta[@refines="#%s"][@property="role"]' % el_id, NS):
            role = (m.text or '').strip()
    return role in (None, '', 'aut')


def _replace_dc(metadata, tag, values, attrs=None, selector=None):
    from lxml import etree
    existing = [e for e in metadata.findall('dc:' + tag, NS) if selector is None or selector(metadata, e)]
    index = list(metadata).index(existing[0]) if existing else len(metadata)
    for e in existing:
        _remove_refines(metadata, e)
        metadata.remove(e)
    for offset, v in enumerate(values):
        el = etree.Element(DC + tag, attrs or {})
        el.text = v
        metadata.insert(index + offset, el)


def apply_to_epub(data, values):
    from lxml import etree
    src = zipfile.ZipFile(io.BytesIO(data))
    opf_name = _opf_path(src)
    root = etree.fromstring(src.read(opf_name))
    metadata = root.find('opf:metadata', NS)
    if metadata is None:
        raise ValueError("EPUB has no <metadata>")
    epub2 = root.get('version', '2.0').startswith('2')

    for dest, val in values:
        if dest == 'title':
            titles = metadata.findall('dc:title', NS)
            if titles:
                titles[0].text = val
            else:
                _replace_dc(metadata, 'title', [val])
        elif dest == 'authors':
            authors = [a.strip() for a in val.split('&') if a.strip()]
            attrs = {OPF + 'role': 'aut'} if epub2 else None
            _replace_dc(metadata, 'creator', authors, attrs, _is_author)
        elif dest == 'publisher':
            _replace_dc(metadata, 'publisher', [val] if val else [])
        elif dest == 'comments':
            _replace_dc(metadata, 'description', [val] if val else [])
        elif dest == 'tags':
            _replace_dc(metadata, 'subject', [t.strip() for t in val.split(',') if t.strip()])
        elif dest in ('title_sort', 'sort'):
            _set_calibre_meta(metadata, 'calibre:title_sort', val)
        elif dest == 'series':
            _set_calibre_meta(metadata, 'calibre:series', val)
        elif dest == 'series_index':
            _set_calibre_meta(metadata, 'calibre:series_index', val)
        else:
            log.warning("Plugboard destination %r is not supported for EPUB without calibre, skipped", dest)

    new_opf = etree.tostring(root, xml_declaration=True, encoding='utf-8')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as dst:
        names = src.namelist()
        # mimetype must be first and stored uncompressed
        if 'mimetype' in names:
            dst.writestr(zipfile.ZipInfo('mimetype'), src.read('mimetype'), compress_type=zipfile.ZIP_STORED)
        for info in src.infolist():
            if info.filename == 'mimetype':
                continue
            payload = new_opf if info.filename == opf_name else src.read(info.filename)
            dst.writestr(info, payload, compress_type=info.compress_type)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Entry point used by cps/tasks/mail.py
# ---------------------------------------------------------------------------

def is_for_kindle(recipient):
    """Port of calibre.gui2.email.is_for_kindle (recipient may be a comma separated list)."""
    if not isinstance(recipient, str):
        return False
    r = recipient.lower()
    return any(d in r for d in ('@kindle.com', '@kindle.cn', '@free.kindle.com', '@free.kindle.cn'))


_bad_name_chars = re.compile(r'[\x00-\x1f\x7f/\\]+')


def kindle_attachment_name(title, extension, fallback):
    """Amazon builds the document title from the attachment's file name and ignores the
    title inside the EPUB, so name the attachment after the (plugboard) title, like
    calibre does for Kindle addresses. Only path separators/control chars are removed."""
    name = _compress_spaces.sub(' ', _bad_name_chars.sub(' ', title or '')).strip(' .')
    if not name:
        return fallback
    return name[:200] + '.' + extension


def choose_plugboard(book_id, fmt, main_plugboards):
    """The email plugboard to use, and where to evaluate it with calibre if needed.

    A book uses its own library's plugboard when that library has one; otherwise the
    main library's (with several libraries, every library falls back to it).
    Returns (plugboard or None, (label, metadata.db folder, books folder, book id)).
    """
    main = ("main library", config.config_calibre_dir, config.get_book_path(), book_id)
    if fmt not in PLUGBOARD_EMAIL_FORMATS:
        return None, main
    try:
        from . import multilib
        lib, original_id = multilib.library_for_book(book_id)
        main_key = multilib.libraries()[0]["key"] if lib else None
    except Exception:
        lib, original_id, main_key = None, book_id, None
    if lib and lib["key"] != main_key:
        try:
            with closing(_connect(lib["path"])) as conn:
                own = find_plugboard(PLUGBOARD_EMAIL_VALUE, fmt, load_plugboards(conn))
            if own:
                return own, (lib["name"], lib["path"], lib.get("books_path") or lib["path"], original_id)
        except Exception as ex:
            log.warning("Email plugboard: couldn't read %s's plugboards (%s); using the main library's",
                        lib["name"], ex)
    return find_plugboard(PLUGBOARD_EMAIL_VALUE, fmt, main_plugboards), main


def apply_email_plugboard(book_id, attachment, data, recipient=None):
    """Apply the library's email plugboard to an eReader attachment.

    Returns (data, attachment_name). Never raises: on any problem the original
    data/name are returned and the reason is logged. See choose_plugboard() for which
    library's plugboard is used.
    """
    if not data or not book_id or not attachment:
        return data, attachment
    fmt = os.path.splitext(attachment)[1][1:].lower()
    kindle = is_for_kindle(recipient)
    try:
        # Book details come from the library calibre-web uses. With several libraries that is the
        # combined one, so the book's own library doesn't have to be readable at send time.
        with closing(_connect()) as conn:
            fields = load_book_fields(conn, book_id)
            main_plugboards = load_plugboards(conn)  # combined library: the main library's plugboards
    except Exception as ex:
        log.warning("Email plugboard: couldn't read metadata.db, sending book unchanged: %s", ex)
        return data, attachment

    cpb, (source_name, db_dir, books_dir, src_id) = choose_plugboard(book_id, fmt, main_plugboards)
    title = fields['title']
    if not cpb:
        if fmt in PLUGBOARD_EMAIL_FORMATS:
            log.info("Email plugboard: none set up for %s (plugboards in the main library: %s); "
                     "sending with normal metadata", fmt.upper(),
                     ', '.join('%s/%s' % (f, d) for f, devs in main_plugboards.items() for d in devs) or 'none')
    else:
        try:
            values = None
            if fmt == 'epub':
                try:
                    values = evaluate_plugboard(cpb, fields)
                except Unsupported as ex:
                    values = _calibre_values(src_id, fmt, db_dir, books_dir)
                    if values is None:
                        log.warning("Email plugboard uses %s, which needs calibre-debug in the calibre binaries "
                                    "dir; sending book unchanged", ex)
                if values is not None:
                    data = apply_to_epub(data, values)
            else:
                new = _calibre_apply(src_id, fmt, data, db_dir, books_dir)
                if new is None:
                    log.warning("Email plugboard for %s files needs calibre-debug in the calibre binaries dir; "
                                "only the attachment name is changed", fmt.upper())
                else:
                    data = new
                try:
                    values = evaluate_plugboard(cpb, fields)
                except Unsupported:
                    values = _calibre_values(src_id, fmt, db_dir, books_dir)
            if values is not None:
                log.info("Email plugboard (%s) applied to book %s: %s", source_name, book_id, values)
                title = next((v for d, v in values if d == 'title'), title)
        except Exception as ex:
            log.error("Email plugboard failed, sending book unchanged: %s", ex)

    if kindle:
        name = kindle_attachment_name(title, fmt, attachment)
        log.info("Sending to Kindle as %r (Amazon takes the title from the file name)", name)
        return data, name
    return data, attachment
