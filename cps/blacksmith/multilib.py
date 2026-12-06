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

"""Several calibre libraries in one Calibre-Blacksmith, like Plex/Jellyfin libraries.

calibre-web itself only knows one library. Instead of rewriting it, Blacksmith
builds a *combined* calibre library (read-only, regenerated when a source
changes) and points calibre-web at it using calibre-web's own "split library"
setting:

    <config>/blacksmith/combined/metadata.db       merged catalogue
    <config>/blacksmith/combined/books/L0 -> /books   symlinks to each library's files
    <config>/blacksmith/combined/books/L1 -> /books2

Book ids are ``key * ID_SPAN + original id``, so they are stable across rebuilds,
and library 0 (the one that was configured before multi-library was switched
on) keeps its original ids and library uuid: read status, shelves, downloads
and Kobo sync data carry over. Authors, series, tags, publishers, languages and
ratings are merged by name, so an author page lists books from every library.
Each user chooses which libraries they see; that is applied by wrapping
CalibreDB.common_filters, which every calibre-web book query goes through.

Custom columns are kept from library 0 only.
"""

import json
import os
import shutil
import sqlite3
import threading
import time
from contextlib import closing

from sqlalchemy import and_, or_, false

from .. import config, constants, logger

log = logger.create()

ID_SPAN = 10_000_000
STATE_DIR = os.path.join(constants.CONFIG_DIR, "blacksmith")
STORE_PATH = os.path.join(STATE_DIR, "libraries.json")
COMBINED_DIR = os.path.join(STATE_DIR, "combined")
COMBINED_BOOKS = os.path.join(COMBINED_DIR, "books")
COMBINED_DB = os.path.join(COMBINED_DIR, "metadata.db")
POLL_SECONDS = 60

_lock = threading.RLock()
_build_lock = threading.Lock()


# --------------------------------------------------------------------------- store

def _empty_store():
    return {"libraries": [], "next_key": 0, "user_hidden": {}, "previous_config": None,
            "signature": None, "last_build": None, "last_error": None, "book_counts": {}}


def load_store():
    with _lock:
        try:
            with open(STORE_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return _empty_store()
        store = _empty_store()
        store.update(data)
        return store


def save_store(store):
    with _lock:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = STORE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2, ensure_ascii=False)
        os.replace(tmp, STORE_PATH)


def libraries(store=None):
    return sorted((store or load_store())["libraries"], key=lambda lib: lib["key"])


def is_active(store=None):
    return bool((store or load_store())["libraries"])


def library_for_book(book_id, store=None):
    """(library dict, original book id) for a combined book id, or (None, book_id)."""
    store = store or load_store()
    if not store["libraries"]:
        return None, book_id
    key, original = divmod(int(book_id), ID_SPAN)
    for lib in store["libraries"]:
        if lib["key"] == key:
            return lib, original
    return None, book_id


def visible_keys(user_id, store=None):
    store = store or load_store()
    hidden = set(store["user_hidden"].get(str(user_id), []))
    return [lib["key"] for lib in libraries(store) if lib["key"] not in hidden]


def set_user_hidden(user_id, hidden_keys):
    with _lock:
        store = load_store()
        valid = {lib["key"] for lib in store["libraries"]}
        store["user_hidden"][str(user_id)] = sorted(k for k in hidden_keys if k in valid)
        save_store(store)


def validate_library_path(path):
    path = (path or "").strip().rstrip("/\\")
    path = os.path.normpath(path) if path else ""
    if path.lower().endswith("metadata.db"):
        path = os.path.dirname(path)
    if not path or not os.path.isabs(path):
        return None, "Enter the full path of the library folder inside the container, for example /books2."
    if not os.path.isfile(os.path.join(path, "metadata.db")):
        return None, "No calibre library (metadata.db) found in %s." % path
    if os.path.realpath(path).startswith(os.path.realpath(STATE_DIR)):
        return None, "That folder is Blacksmith's own combined library."
    return path, None


def add_library(name, path):
    path, error = validate_library_path(path)
    if error:
        return error
    name = (name or "").strip() or os.path.basename(path) or path
    with _lock:
        store = load_store()
        if any(os.path.realpath(lib["path"]) == os.path.realpath(path) for lib in store["libraries"]):
            return "That library has already been added."
        if not store["libraries"]:
            # first library: remember the single-library settings so they can be restored
            store["previous_config"] = {
                "config_calibre_dir": config.config_calibre_dir,
                "config_calibre_split": bool(config.config_calibre_split),
                "config_calibre_split_dir": config.config_calibre_split_dir,
            }
            current = config.config_calibre_split_dir if config.config_calibre_split else config.config_calibre_dir
            current_db = config.config_calibre_dir
            if current_db and os.path.realpath(current_db) != os.path.realpath(path) \
                    and os.path.isfile(os.path.join(current_db, "metadata.db")) \
                    and not os.path.realpath(current_db).startswith(os.path.realpath(STATE_DIR)):
                # keep the library calibre-web already uses as library 0 (same ids => read status etc. survive)
                store["libraries"].append({"key": 0, "name": _default_name(current_db), "path": current_db,
                                           "books_path": current if current != current_db else None})
                store["next_key"] = 1
        store["libraries"].append({"key": store["next_key"], "name": name, "path": path, "books_path": None})
        store["next_key"] += 1
        store["signature"] = None
        save_store(store)
    return None


def _default_name(path):
    base = os.path.basename(os.path.normpath(path))
    generic = {"books", "book", "lib", "library", "libraries", "calibre", "calibre library", "data", "media"}
    return base if base and base.lower() not in generic else "My Library"


def rename_library(key, name):
    name = (name or "").strip()
    if not name:
        return "A library needs a name."
    with _lock:
        store = load_store()
        for lib in store["libraries"]:
            if lib["key"] == key:
                lib["name"] = name[:80]
                save_store(store)
                return None
    return "Library not found."


def remove_library(key):
    with _lock:
        store = load_store()
        store["libraries"] = [lib for lib in store["libraries"] if lib["key"] != key]
        for user, hidden in store["user_hidden"].items():
            store["user_hidden"][user] = [k for k in hidden if k != key]
        store["signature"] = None
        save_store(store)
        return store


# --------------------------------------------------------------------------- build

LOOKUPS = {
    # table: (natural key column, columns to copy)
    "authors": ("name", ("name", "sort", "link")),
    "series": ("name", ("name", "sort", "link")),
    "tags": ("name", ("name", "link")),
    "publishers": ("name", ("name", "sort", "link")),
    "languages": ("lang_code", ("lang_code", "link")),
    "ratings": ("rating", ("rating", "link")),
}
LINKS = {
    # link table: (lookup table, column pointing at it)
    "books_authors_link": ("authors", "author"),
    "books_series_link": ("series", "series"),
    "books_tags_link": ("tags", "tag"),
    "books_publishers_link": ("publishers", "publisher"),
    "books_languages_link": ("languages", "lang_code"),
    "books_ratings_link": ("ratings", "rating"),
}
PER_BOOK = ("comments", "data", "identifiers")
CLEARED = ("books", "books_plugin_data", "conversion_options", "annotations", "annotations_dirtied",
           "last_read_positions", "metadata_dirtied") + tuple(LOOKUPS) + tuple(LINKS) + PER_BOOK


def _columns(conn, table, schema="main"):
    return [r[1] for r in conn.execute("PRAGMA %s.table_info('%s')" % (schema, table))]


def _tables(conn, schema="main"):
    return {r[0] for r in conn.execute("SELECT name FROM %s.sqlite_master WHERE type='table'" % schema)}


def _ro_uri(path):
    return "file:%s?mode=ro" % path.replace("?", "%3f").replace("#", "%23")


def source_signature(store):
    sig = []
    for lib in libraries(store):
        entry = [lib["key"], lib["path"], lib.get("books_path")]
        for suffix in ("", "-wal"):
            try:
                st = os.stat(os.path.join(lib["path"], "metadata.db" + suffix))
                entry += [st.st_mtime_ns, st.st_size]
            except OSError:
                entry += [None, None]
        sig.append(entry)
    return json.dumps(sig)


def build_combined(store):
    """Merge every library into COMBINED_DB. Returns {key: book count}."""
    libs = libraries(store)
    if not libs:
        raise ValueError("no libraries")
    os.makedirs(COMBINED_BOOKS, exist_ok=True)
    tmp = COMBINED_DB + ".building"
    if os.path.exists(tmp):
        os.remove(tmp)

    # schema (and library 0's custom columns) from the lowest-key library
    base = libs[0]
    with closing(sqlite3.connect(_ro_uri(os.path.join(base["path"], "metadata.db")), uri=True)) as src, \
            closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
    counts = {}
    with closing(sqlite3.connect("file:%s" % tmp.replace("?", "%3f").replace("#", "%23"),
                                 uri=True, isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN")
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            conn.execute('DROP TRIGGER IF EXISTS "%s"' % name)
        tables = _tables(conn)
        for table in CLEARED:
            if table in tables:
                conn.execute('DELETE FROM "%s"' % table)

        # library 0's custom column data refers to its original book ids
        base_offset = base["key"] * ID_SPAN
        if base_offset:
            for table in tables:
                if table.startswith(("custom_column_", "books_custom_column_")) and "book" in _columns(conn, table):
                    conn.execute('UPDATE "%s" SET book = book + ?' % table, (base_offset,))

        lookup_ids = {t: {} for t in LOOKUPS}
        for lib in libs:
            offset = lib["key"] * ID_SPAN
            conn.execute("ATTACH DATABASE ? AS src", (_ro_uri(os.path.join(lib["path"], "metadata.db")),))
            try:
                src_tables = _tables(conn, "src")
                # books
                cols = [c for c in _columns(conn, "books", "src") if c in set(_columns(conn, "books"))]
                rows = conn.execute("SELECT %s FROM src.books" % ", ".join(cols)).fetchall()
                id_i, path_i = cols.index("id"), cols.index("path")
                out = []
                for row in rows:
                    row = list(row)
                    row[id_i] = row[id_i] + offset
                    row[path_i] = "L%d/%s" % (lib["key"], row[path_i])
                    out.append(row)
                conn.executemany("INSERT INTO books (%s) VALUES (%s)" % (", ".join(cols), ", ".join("?" * len(cols))),
                                 out)
                counts[str(lib["key"])] = len(out)

                # lookups, merged by natural key
                remap = {}
                for table, (natural, copy_cols) in LOOKUPS.items():
                    remap[table] = {}
                    if table not in src_tables:
                        continue
                    have = set(_columns(conn, table, "src"))
                    copy_cols = [c for c in copy_cols if c in have]
                    for row in conn.execute("SELECT id, %s FROM src.%s" % (", ".join(copy_cols), table)):
                        old_id, values = row[0], dict(zip(copy_cols, row[1:]))
                        k = values[natural]
                        new_id = lookup_ids[table].get(k)
                        if new_id is None:
                            cur = conn.execute("INSERT INTO %s (%s) VALUES (%s)" % (
                                table, ", ".join(copy_cols), ", ".join("?" * len(copy_cols))),
                                [values[c] for c in copy_cols])
                            new_id = lookup_ids[table][k] = cur.lastrowid
                        remap[table][old_id] = new_id

                # links
                for link, (table, col) in LINKS.items():
                    if link not in src_tables:
                        continue
                    have = _columns(conn, link, "src")
                    extra = [c for c in have if c not in ("id", "book", col) and c in _columns(conn, link)]
                    rows = conn.execute("SELECT book, %s%s FROM src.%s" % (
                        col, "".join(", " + c for c in extra), link)).fetchall()
                    out = []
                    for row in rows:
                        target = remap[table].get(row[1])
                        if target is not None:
                            out.append((row[0] + offset, target) + tuple(row[2:]))
                    conn.executemany("INSERT OR IGNORE INTO %s (book, %s%s) VALUES (?, ?%s)" % (
                        link, col, "".join(", " + c for c in extra), ", ?" * len(extra)), out)

                # per-book tables
                for table in PER_BOOK:
                    if table not in src_tables:
                        continue
                    cols = [c for c in _columns(conn, table, "src") if c != "id" and c in _columns(conn, table)]
                    book_i = cols.index("book")
                    rows = conn.execute("SELECT %s FROM src.%s" % (", ".join(cols), table)).fetchall()
                    out = []
                    for row in rows:
                        row = list(row)
                        row[book_i] += offset
                        out.append(row)
                    conn.executemany("INSERT OR IGNORE INTO %s (%s) VALUES (%s)" % (
                        table, ", ".join(cols), ", ".join("?" * len(cols))), out)
            finally:
                conn.execute("COMMIT")
                conn.execute("DETACH DATABASE src")
                conn.execute("BEGIN")

        # library 0 keeps its uuid, so calibre-web doesn't treat the switch as a new library
        conn.execute("COMMIT")

    # symlinks to each library's book files
    wanted = {}
    for lib in libs:
        wanted["L%d" % lib["key"]] = lib.get("books_path") or lib["path"]
    for entry in os.listdir(COMBINED_BOOKS):
        p = os.path.join(COMBINED_BOOKS, entry)
        if entry not in wanted and os.path.islink(p):
            os.remove(p)
    for entry, target in wanted.items():
        p = os.path.join(COMBINED_BOOKS, entry)
        if os.path.islink(p) and os.readlink(p) == target:
            continue
        if os.path.islink(p) or os.path.isfile(p):
            os.remove(p)
        elif os.path.isdir(p):
            shutil.rmtree(p)
        os.symlink(target, p)

    os.chmod(tmp, 0o444)  # read-only: changes belong in the source libraries
    os.replace(tmp, COMBINED_DB)
    return counts


def rebuild(force=False):
    """Rebuild the combined library if a source changed. Returns True if rebuilt."""
    with _build_lock:
        store = load_store()
        if not store["libraries"]:
            return False
        sig = source_signature(store)
        if not force and sig == store.get("signature") and os.path.isfile(COMBINED_DB):
            return False
        started = time.time()
        try:
            counts = build_combined(store)
        except Exception as ex:
            log.error("Blacksmith: building the combined library failed: %s", ex)
            with _lock:
                s = load_store()
                s["last_error"] = str(ex)
                save_store(s)
            return False
        with _lock:
            s = load_store()
            s["signature"] = sig
            s["last_build"] = time.time()
            s["last_error"] = None
            s["book_counts"] = counts
            save_store(s)
        log.info("Blacksmith: combined %d libraries (%d books) in %.1fs", len(counts), sum(counts.values()),
                 time.time() - started)
        return True


# --------------------------------------------------------------------------- calibre-web wiring

def apply_config(calibre_db, app_db_path):
    """Point calibre-web at the combined library, or back at the single library."""
    store = load_store()
    if store["libraries"]:
        if not os.path.isfile(COMBINED_DB):
            rebuild(force=True)
        if not os.path.isfile(COMBINED_DB):
            return
        changed = (config.config_calibre_dir != COMBINED_DIR or not config.config_calibre_split
                   or config.config_calibre_split_dir != COMBINED_BOOKS)
        if changed:
            config.config_calibre_dir = COMBINED_DIR
            config.config_calibre_split = True
            config.config_calibre_split_dir = COMBINED_BOOKS
            config.save()
            log.info("Blacksmith: multi-library mode on (%s)", COMBINED_DIR)
    elif store.get("previous_config") and config.config_calibre_dir == COMBINED_DIR:
        prev = store["previous_config"]
        config.config_calibre_dir = prev["config_calibre_dir"]
        config.config_calibre_split = prev["config_calibre_split"]
        config.config_calibre_split_dir = prev["config_calibre_split_dir"]
        config.save()
        store["previous_config"] = None
        save_store(store)
        log.info("Blacksmith: multi-library mode off, back to %s", config.config_calibre_dir)
    calibre_db.update_config(config, config.config_calibre_dir, app_db_path)


def library_filter(user_id):
    """SQL filter limiting Books to the libraries this user has chosen."""
    from .. import db
    store = load_store()
    if not store["libraries"]:
        return None
    keys = visible_keys(user_id, store)
    if not keys:
        return false()
    if len(keys) == len(store["libraries"]):
        return None
    return or_(*[db.Books.id.between(k * ID_SPAN, k * ID_SPAN + ID_SPAN - 1) for k in keys])


def install_filter():
    from .. import db
    original = db.CalibreDB.common_filters
    if getattr(original, "_blacksmith", False):
        return

    def common_filters(self, *args, **kwargs):
        base = original(self, *args, **kwargs)
        try:
            from ..cw_login import current_user
            extra = library_filter(current_user.id)
        except Exception:
            extra = None
        return base if extra is None else and_(base, extra)

    common_filters._blacksmith = True
    common_filters.__wrapped__ = original
    db.CalibreDB.common_filters = common_filters

