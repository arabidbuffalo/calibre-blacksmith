# -*- coding: utf-8 -*-
"""Tests for Calibre-Blacksmith email plugboards. Run with:  python -m pytest cps/blacksmith/tests"""

import io
import json
import sqlite3
import zipfile

import pytest
from lxml import etree

from cps.blacksmith import plugboard as pb

SERIES_TEMPLATE = '{series}{series_index:| #|: }{title}'


# ---------------------------------------------------------------- fixtures

def make_library(tmp_path, plugboards):
    db = sqlite3.connect(str(tmp_path / 'metadata.db'))
    db.executescript('''
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, sort TEXT, author_sort TEXT, series_index REAL);
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER, author INTEGER);
        CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INTEGER, series INTEGER);
        CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_publishers_link (id INTEGER PRIMARY KEY, book INTEGER, publisher INTEGER);
        CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INTEGER, tag INTEGER);
        CREATE TABLE comments (id INTEGER PRIMARY KEY, book INTEGER, text TEXT);
        CREATE TABLE preferences (id INTEGER PRIMARY KEY, key TEXT, val TEXT);
        INSERT INTO books VALUES (1, 'The Book', 'Book, The', 'Doe, Jane', 3.0);
        INSERT INTO books VALUES (2, 'Lonely Book', 'Lonely Book', 'Other, Ann', 1.0);
        INSERT INTO books VALUES (3, 'Half', 'Half', 'Doe, Jane', 2.5);
        INSERT INTO authors VALUES (1, 'Jane Doe'), (2, 'Ann Other'), (3, 'Bob Roe');
        INSERT INTO books_authors_link (book, author) VALUES (1, 1), (1, 3), (2, 2), (3, 1);
        INSERT INTO series VALUES (1, 'The Saga');
        INSERT INTO books_series_link (book, series) VALUES (1, 1), (3, 1);
        INSERT INTO tags VALUES (1, 'Fantasy'), (2, 'Epic');
        INSERT INTO books_tags_link (book, tag) VALUES (1, 1), (1, 2);
    ''')
    if plugboards is not None:
        db.execute("INSERT INTO preferences (key, val) VALUES ('plugboards', ?)", (json.dumps(plugboards),))
    db.commit()
    db.close()

    class Config:
        config_calibre_dir = str(tmp_path)
        config_binariesdir = ''

        def get_book_path(self):
            return str(tmp_path)
    return Config()


OPF2 = '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Stored Title</dc:title>
    <dc:creator opf:role="aut" opf:file-as="Doe, Jane">Jane Doe</dc:creator>
    <dc:creator opf:role="edt">An Editor</dc:creator>
    <dc:identifier id="uid">urn:uuid:1</dc:identifier>
    <meta name="calibre:series" content="The Saga"/>
  </metadata>
  <manifest><item id="t" href="text.html" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="t"/></spine>
</package>'''

OPF3 = '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title id="t1">Stored Title</dc:title>
    <meta refines="#t1" property="title-type">main</meta>
    <dc:creator id="c1">Jane Doe</dc:creator>
    <meta refines="#c1" property="role" scheme="marc:relators">aut</meta>
    <dc:creator id="c2">An Illustrator</dc:creator>
    <meta refines="#c2" property="role" scheme="marc:relators">ill</meta>
    <dc:identifier id="uid">urn:uuid:1</dc:identifier>
  </metadata>
  <manifest><item id="t" href="text.html" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="t"/></spine>
</package>'''


def make_epub(opf):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo('mimetype'), 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml',
                   '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        z.writestr('OEBPS/content.opf', opf)
        z.writestr('OEBPS/text.html', '<html><body><p>Hi</p></body></html>')
    return out.getvalue()


def read_opf(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.infolist()[0].filename == 'mimetype'
    assert z.infolist()[0].compress_type == zipfile.ZIP_STORED
    return etree.fromstring(z.read('OEBPS/content.opf'))


def titles(root):
    return [t.text for t in root.findall('.//dc:title', pb.NS)]


def creators(root):
    return [t.text for t in root.findall('.//dc:creator', pb.NS)]


@pytest.fixture
def library(tmp_path, monkeypatch):
    def _make(plugboards):
        monkeypatch.setattr(pb, 'config', make_library(tmp_path, plugboards))
    return _make


# ---------------------------------------------------------------- template evaluator

@pytest.mark.parametrize('template, fields, expected', [
    (SERIES_TEMPLATE, {'series': 'The Saga', 'series_index': '3', 'title': 'The Book'}, 'The Saga #3: The Book'),
    (SERIES_TEMPLATE, {'series': '', 'series_index': '', 'title': 'Lonely Book'}, 'Lonely Book'),
    (SERIES_TEMPLATE, {'series': 'S', 'series_index': '2.5', 'title': 'T'}, 'S #2.5: T'),
    ('{series:|[|] }{series_index:0>5.1f|#| - }{title}', {'series': 'S', 'series_index': '2.5', 'title': 'T'},
     '[S] #002.5 - T'),
    ('  {title}   {series}  ', {'series': 'S', 'title': 'T'}, 'T S'),
    ('{{literal}} {title}', {'title': 'T'}, '{literal} T'),
])
def test_evaluate_template(template, fields, expected):
    assert pb.evaluate_template(template, fields) == expected


@pytest.mark.parametrize('template', [
    "program: for x in 'a,b': x rof", "{title:uppercase()}", "{title:'uppercase($)'}", '{#mycolumn}', '{title!r}',
])
def test_unsupported_templates(template):
    with pytest.raises(pb.Unsupported):
        pb.evaluate_template(template, {'title': 'x'})


def test_fmt_sidx():
    assert [pb.fmt_sidx(x) for x in (3.0, 2.5, 1.25, None)] == ['3', '2.5', '1.25', '1']


# ---------------------------------------------------------------- plugboard lookup

def test_find_plugboard_precedence():
    boards = {
        'epub': {'email': [['A', 'title']], 'any device': [['B', 'title']]},
        'any format': {'email': [['C', 'title']], 'save_to_disk': [['D', 'title']]},
    }
    assert pb.find_plugboard('email', 'epub', boards) == [['A', 'title']]
    assert pb.find_plugboard('email', 'mobi', boards) == [['C', 'title']]
    assert pb.find_plugboard('email', 'epub', {'epub': {'any device': [['B', 'title']]}}) == [['B', 'title']]
    assert pb.find_plugboard('email', 'epub', {'epub': {'save_to_disk': [['D', 'title']]}}) is None


# ---------------------------------------------------------------- end to end

def test_series_title_epub2(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    original = make_epub(OPF2)
    root = read_opf(pb.apply_email_plugboard(1, 'book.epub', original)[0])
    assert titles(root) == ['The Saga #3: The Book']
    assert creators(root) == ['Jane Doe', 'An Editor']  # untouched


def test_no_series_epub2(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    root = read_opf(pb.apply_email_plugboard(2, 'book.epub', make_epub(OPF2))[0])
    assert titles(root) == ['Lonely Book']


def test_fractional_index_epub3(library):
    library({'any format': {'email': [[SERIES_TEMPLATE, 'title']]}})
    root = read_opf(pb.apply_email_plugboard(3, 'book.epub', make_epub(OPF3))[0])
    assert titles(root) == ['The Saga #2.5: Half']
    # title refinements are kept
    assert root.find('.//opf:meta[@refines="#t1"]', pb.NS) is not None


def test_authors_and_tags_epub3(library):
    library({'epub': {'email': [['{authors}', 'authors'], ['{tags}', 'tags']]}})
    root = read_opf(pb.apply_email_plugboard(1, 'book.epub', make_epub(OPF3))[0])
    # authors replaced, illustrator kept, refines for the removed author dropped
    assert creators(root) == ['Jane Doe', 'Bob Roe', 'An Illustrator']
    assert root.find('.//opf:meta[@refines="#c1"]', pb.NS) is None
    assert [s.text for s in root.findall('.//dc:subject', pb.NS)] == ['Epic', 'Fantasy']


def test_no_plugboard_returns_original(library):
    library({'epub': {'save_to_disk': [['X {title}', 'title']]}})
    original = make_epub(OPF2)
    assert pb.apply_email_plugboard(1, 'book.epub', original)[0] is original


def test_no_preferences_row(library):
    library(None)
    original = make_epub(OPF2)
    assert pb.apply_email_plugboard(1, 'book.epub', original)[0] is original


def test_unsupported_without_calibre_returns_original(library):
    library({'epub': {'email': [['{title:uppercase()}', 'title']]}})
    original = make_epub(OPF2)
    assert pb.apply_email_plugboard(1, 'book.epub', original)[0] is original


def test_mobi_without_calibre_returns_original(library):
    library({'any format': {'email': [[SERIES_TEMPLATE, 'title']]}})
    assert pb.apply_email_plugboard(1, 'book.mobi', b'MOBI')[0] == b'MOBI'


def test_pdf_ignored(library):
    library({'any format': {'email': [[SERIES_TEMPLATE, 'title']]}})
    assert pb.apply_email_plugboard(1, 'book.pdf', b'%PDF')[0] == b'%PDF'


def test_broken_epub_returns_original(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    assert pb.apply_email_plugboard(1, 'book.epub', b'not a zip')[0] == b'not a zip'


def test_missing_library_returns_original(monkeypatch, tmp_path):
    class Config:
        config_calibre_dir = str(tmp_path / 'nope')
        config_binariesdir = ''
    monkeypatch.setattr(pb, 'config', Config())
    assert pb.apply_email_plugboard(1, 'book.epub', b'data', 'me@kindle.com') == (b'data', 'book.epub')


# ---------------------------------------------------------------- Kindle attachment name

KINDLE = 'me_123@kindle.com'


def test_kindle_name_uses_plugboard_title(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    data, name = pb.apply_email_plugboard(1, 'The Book - Jane Doe.epub', make_epub(OPF2), KINDLE)
    assert name == 'The Saga #3: The Book.epub'
    assert titles(read_opf(data)) == ['The Saga #3: The Book']


def test_kindle_name_without_series(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    _, name = pb.apply_email_plugboard(2, 'Lonely Book - Ann Other.epub', make_epub(OPF2), 'a@x.com, me@Kindle.com')
    assert name == 'Lonely Book.epub'


def test_kindle_name_without_plugboard_is_plain_title(library):
    library(None)
    original = make_epub(OPF2)
    data, name = pb.apply_email_plugboard(1, 'The Book - Jane Doe.epub', original, KINDLE)
    assert data is original
    assert name == 'The Book.epub'


def test_kindle_name_pdf(library):
    library({'any format': {'email': [[SERIES_TEMPLATE, 'title']]}})
    assert pb.apply_email_plugboard(1, 'The Book - Jane Doe.pdf', b'%PDF', KINDLE) == (b'%PDF', 'The Book.pdf')


def test_kindle_name_mobi_without_calibre_still_renamed(library):
    library({'any format': {'email': [[SERIES_TEMPLATE, 'title']]}})
    assert pb.apply_email_plugboard(1, 'x.mobi', b'MOBI', KINDLE) == (b'MOBI', 'The Saga #3: The Book.mobi')


def test_non_kindle_keeps_name(library):
    library({'epub': {'email': [[SERIES_TEMPLATE, 'title']]}})
    _, name = pb.apply_email_plugboard(1, 'The Book - Jane Doe.epub', make_epub(OPF2), 'me@kobo.example')
    assert name == 'The Book - Jane Doe.epub'


@pytest.mark.parametrize('title, expected', [
    ('AC/DC: Live', 'AC DC: Live.epub'),
    ('  spaced   out  ', 'spaced out.epub'),
    ('', 'fallback.epub'),
    ('...', 'fallback.epub'),
])
def test_kindle_attachment_name_cleanup(title, expected):
    assert pb.kindle_attachment_name(title, 'epub', 'fallback.epub') == expected
