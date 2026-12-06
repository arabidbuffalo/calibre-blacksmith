# -*- coding: utf-8 -*-
"""Several libraries combined into one (multilib)."""

import os
import sqlite3

import pytest

from cps.blacksmith import multilib as ml

SCHEMA = '''
CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, sort TEXT, timestamp TIMESTAMP, pubdate TIMESTAMP,
    series_index REAL DEFAULT 1.0, author_sort TEXT, isbn TEXT, lccn TEXT, path TEXT NOT NULL DEFAULT "",
    flags INTEGER DEFAULT 1, uuid TEXT, has_cover BOOL DEFAULT 0, last_modified TIMESTAMP);
CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort TEXT, link TEXT DEFAULT "", UNIQUE(name));
CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, author INTEGER NOT NULL, UNIQUE(book, author));
CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort TEXT, link TEXT DEFAULT "", UNIQUE(name));
CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, series INTEGER NOT NULL, UNIQUE(book));
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL, link TEXT DEFAULT "", UNIQUE(name));
CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, tag INTEGER NOT NULL, UNIQUE(book, tag));
CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort TEXT, link TEXT DEFAULT "", UNIQUE(name));
CREATE TABLE books_publishers_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, publisher INTEGER NOT NULL, UNIQUE(book));
CREATE TABLE data (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, format TEXT NOT NULL, uncompressed_size INTEGER, name TEXT, UNIQUE(book, format));
CREATE TABLE comments (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, text TEXT, UNIQUE(book));
CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, type TEXT NOT NULL DEFAULT "isbn", val TEXT, UNIQUE(book, type));
CREATE TABLE library_id (id INTEGER PRIMARY KEY, uuid TEXT NOT NULL);
CREATE TABLE preferences (id INTEGER PRIMARY KEY, key TEXT NOT NULL, val TEXT NOT NULL, UNIQUE(key));
CREATE TABLE custom_columns (id INTEGER PRIMARY KEY, label TEXT, name TEXT, datatype TEXT);
CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, book INTEGER, value TEXT);
CREATE TRIGGER books_insert_trg AFTER INSERT ON books BEGIN UPDATE books SET sort=title_sort(NEW.title) WHERE id=NEW.id; END;
'''


def make_lib(path, uuid, books, custom=()):
    os.makedirs(path)
    c = sqlite3.connect(os.path.join(path, 'metadata.db'))
    c.executescript(SCHEMA.replace('title_sort(NEW.title)', 'NEW.title'))
    c.execute("INSERT INTO library_id (uuid) VALUES (?)", (uuid,))
    for bid, title, author, series, idx, tags in books:
        c.execute("INSERT INTO books (id, title, sort, path, series_index) VALUES (?,?,?,?,?)",
                  (bid, title, title, '%s/%s (%d)' % (author, title, bid), idx))
        c.execute("INSERT OR IGNORE INTO authors (name, sort) VALUES (?,?)", (author, author))
        c.execute("INSERT INTO books_authors_link (book, author) SELECT ?, id FROM authors WHERE name=?", (bid, author))
        if series:
            c.execute("INSERT OR IGNORE INTO series (name, sort) VALUES (?,?)", (series, series))
            c.execute("INSERT INTO books_series_link (book, series) SELECT ?, id FROM series WHERE name=?", (bid, series))
        for t in tags:
            c.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (t,))
            c.execute("INSERT INTO books_tags_link (book, tag) SELECT ?, id FROM tags WHERE name=?", (bid, t))
        c.execute("INSERT INTO data (book, format, name) VALUES (?, 'EPUB', ?)", (bid, title))
        c.execute("INSERT INTO comments (book, text) VALUES (?, ?)", (bid, 'about ' + title))
    for bid, value in custom:
        c.execute("INSERT INTO custom_column_1 (book, value) VALUES (?, ?)", (bid, value))
    c.commit()
    c.close()
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / 'config' / 'blacksmith'
    monkeypatch.setattr(ml, 'STATE_DIR', str(state))
    monkeypatch.setattr(ml, 'STORE_PATH', str(state / 'libraries.json'))
    monkeypatch.setattr(ml, 'COMBINED_DIR', str(state / 'combined'))
    monkeypatch.setattr(ml, 'COMBINED_BOOKS', str(state / 'combined' / 'books'))
    monkeypatch.setattr(ml, 'COMBINED_DB', str(state / 'combined' / 'metadata.db'))
    family = make_lib(str(tmp_path / 'family'), 'uuid-family', [
        (1, 'Dune', 'Frank Herbert', 'Dune', 1.0, ['SciFi']),
        (2, 'Emma', 'Jane Austen', None, 1.0, ['Classics']),
    ], custom=[(1, 'family-only')])
    second = make_lib(str(tmp_path / 'second'), 'uuid-second', [
        (1, '1984', 'George Orwell', None, 1.0, ['Classics']),
        (5, 'Dune', 'Frank Herbert', 'Dune', 1.0, ['SciFi', 'Mine']),
    ])

    class Config:
        config_calibre_dir = family
        config_calibre_split = False
        config_calibre_split_dir = None

        def save(self):
            pass
    monkeypatch.setattr(ml, 'config', Config())
    return {'family': family, 'second': second, 'tmp': tmp_path}


def combined():
    c = sqlite3.connect(ml.COMBINED_DB)
    c.row_factory = sqlite3.Row
    return c


def test_first_add_keeps_current_library_as_library_zero(env):
    assert ml.add_library("Second Library", env['second']) is None
    libs = ml.libraries()
    assert [(lib['key'], lib['path']) for lib in libs] == [(0, env['family']), (1, env['second'])]
    assert libs[1]['name'] == "Second Library"
    assert ml.load_store()['previous_config']['config_calibre_dir'] == env['family']


@pytest.mark.parametrize('path, message', [
    ('relative/path', 'full path'),
    ('/definitely/not/here', 'No calibre library'),
])
def test_add_rejects_bad_paths(env, path, message):
    assert message in ml.add_library('x', path)


def test_add_rejects_duplicates(env):
    ml.add_library('Second', env['second'])
    assert 'already' in ml.add_library('Again', env['second'] + '/')


def test_build_merges_with_stable_ids(env):
    ml.add_library("Second Library", env['second'])
    assert ml.rebuild(force=True)
    c = combined()
    books = {r['id']: (r['title'], r['path']) for r in c.execute('SELECT id, title, path FROM books')}
    assert books == {
        1: ('Dune', 'L0/Frank Herbert/Dune (1)'),
        2: ('Emma', 'L0/Jane Austen/Emma (2)'),
        10000001: ('1984', 'L1/George Orwell/1984 (1)'),
        10000005: ('Dune', 'L1/Frank Herbert/Dune (5)'),
    }
    # authors/series/tags merged by name
    assert c.execute("SELECT COUNT(*) FROM authors WHERE name='Frank Herbert'").fetchone()[0] == 1
    herbert = c.execute("SELECT book FROM books_authors_link l JOIN authors a ON a.id=l.author "
                        "WHERE a.name='Frank Herbert' ORDER BY book").fetchall()
    assert [r[0] for r in herbert] == [1, 10000005]
    assert c.execute("SELECT COUNT(*) FROM series").fetchone()[0] == 1
    assert sorted(r[0] for r in c.execute("SELECT name FROM tags")) == ['Classics', 'Mine', 'SciFi']
    assert c.execute("SELECT name FROM data WHERE book=10000001").fetchone()[0] == '1984'
    assert c.execute("SELECT text FROM comments WHERE book=10000005").fetchone()[0] == 'about Dune'
    # library 0 keeps its uuid and custom column data; triggers removed
    assert c.execute("SELECT uuid FROM library_id").fetchone()[0] == 'uuid-family'
    assert [tuple(r) for r in c.execute("SELECT book, value FROM custom_column_1")] == [(1, 'family-only')]
    assert not c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
    # files reachable through symlinks, database read-only
    assert os.readlink(os.path.join(ml.COMBINED_BOOKS, 'L1')) == env['second']
    assert not os.access(ml.COMBINED_DB, os.W_OK) or os.geteuid() == 0
    assert oct(os.stat(ml.COMBINED_DB).st_mode & 0o777) == '0o444'
    assert ml.load_store()['book_counts'] == {'0': 2, '1': 2}


def test_rebuild_only_when_a_source_changes(env):
    ml.add_library('Second', env['second'])
    assert ml.rebuild(force=True)
    assert not ml.rebuild()
    c = sqlite3.connect(os.path.join(env['second'], 'metadata.db'))
    c.execute("INSERT INTO books (id, title, sort, path) VALUES (9, 'Animal Farm', 'Animal Farm', 'x/y (9)')")
    c.commit()
    c.close()
    assert ml.rebuild()
    assert combined().execute("SELECT title FROM books WHERE id=10000009").fetchone()[0] == 'Animal Farm'


def test_library_for_book_and_user_choice(env):
    ml.add_library("Second Library", env['second'])
    lib, original = ml.library_for_book(10000005)
    assert (lib['name'], original) == ("Second Library", 5)
    assert ml.library_for_book(2)[0]['key'] == 0
    assert ml.visible_keys(7) == [0, 1]
    ml.set_user_hidden(7, [0, 99])
    assert ml.visible_keys(7) == [1]
    assert ml.visible_keys(8) == [0, 1]  # other users unaffected; new libraries visible by default


def test_library_filter_sql(env):
    from cps import db
    ml.add_library('Second', env['second'])
    assert ml.library_filter(1) is None                 # sees everything: no extra filter
    ml.set_user_hidden(1, [0])
    sql = str(ml.library_filter(1).compile(compile_kwargs={'literal_binds': True}))
    assert 'books.id BETWEEN 10000000 AND 19999999' in sql
    ml.set_user_hidden(1, [0, 1])
    assert str(ml.library_filter(1)) == 'false'
    assert db.Books  # model import still works


def test_rename_and_remove(env):
    ml.add_library('Second', env['second'])
    assert ml.rename_library(1, "  Second Books ") is None
    assert ml.libraries()[1]['name'] == "Second Books"
    assert ml.rename_library(1, '   ')
    ml.set_user_hidden(3, [1])
    store = ml.remove_library(1)
    assert [lib['key'] for lib in store['libraries']] == [0]
    assert store['user_hidden']['3'] == []


def test_default_names():
    assert ml._default_name('/books') == 'My Library'
    assert ml._default_name('/data/Calibre Library') == 'My Library'
    assert ml._default_name('/mnt/Kids') == 'Kids'


def test_upstream_hooks_still_exist():
    """multilib relies on these calibre-web internals; fail the nightly sync if they change."""
    import inspect
    from cps import db
    assert inspect.signature(db.CalibreDB.common_filters).parameters.keys() >= {'self', 'allow_show_archived'}
    here = os.path.dirname(db.__file__)
    editbooks = open(os.path.join(here, 'editbooks.py'), encoding='utf-8').read()
    assert "Blueprint('edit-book'" in editbooks
    detail = open(os.path.join(here, 'themes', 'standard', 'templates', 'detail.html'), encoding='utf-8').read()
    assert '<h2 id="title">' in detail and 'id="edit_book"' in detail
    layout = open(os.path.join(here, 'themes', 'standard', 'templates', 'layout.html'), encoding='utf-8').read()
    assert '<li class="nav-item"><a class="nav-link" id="top_user"' in layout
    config_sql = open(os.path.join(here, 'config_sql.py'), encoding='utf-8').read()
    assert 'return self.config_calibre_split_dir if self.config_calibre_split else self.config_calibre_dir' in config_sql


# ---------------------------------------------------------------- plugboards with several libraries

SERIES_PROGRAM = "program: if $series then strcat($series, ' #', $series_index, ': ', $title) else $title fi"


def set_plugboard(lib_path, template):
    c = sqlite3.connect(os.path.join(lib_path, 'metadata.db'))
    c.execute("INSERT OR REPLACE INTO preferences (key, val) VALUES ('plugboards', ?)",
              (__import__('json').dumps({'epub': {'email': [[template, 'title']]}}),))
    c.commit()
    c.close()


@pytest.fixture
def send(env, monkeypatch):
    from cps.blacksmith import plugboard as pb
    from cps.blacksmith.tests.test_plugboard import make_epub, OPF2

    class Config:
        config_calibre_dir = ml.COMBINED_DIR
        config_binariesdir = ''

        def get_book_path(self):
            return ml.COMBINED_BOOKS
    monkeypatch.setattr(pb, 'config', Config())

    def _send(book_id):
        return pb.apply_email_plugboard(book_id, 'Something - Author.epub', make_epub(OPF2), 'me@kindle.com')[1]
    return _send


def test_other_libraries_fall_back_to_main_plugboard(env, send):
    set_plugboard(env['family'], SERIES_PROGRAM)          # main library has the plugboard
    ml.add_library('Second', env['second'])               # second library has none
    ml.rebuild(force=True)
    assert send(1) == 'Dune #1: Dune.epub'                # main library's book
    assert send(10000005) == 'Dune #1: Dune.epub'         # second library's book, main plugboard
    assert send(10000001) == '1984.epub'                  # no series


def test_own_plugboard_wins(env, send):
    set_plugboard(env['family'], SERIES_PROGRAM)
    set_plugboard(env['second'], 'program: "Mine: " & $title')
    ml.add_library('Second', env['second'])
    ml.rebuild(force=True)
    assert send(10000001) == 'Mine: 1984.epub'
    assert send(2) == 'Emma.epub'


def test_unreadable_library_still_named_by_title(env, send):
    set_plugboard(env['family'], SERIES_PROGRAM)
    ml.add_library('Second', env['second'])
    ml.rebuild(force=True)
    os.rename(os.path.join(env['second'], 'metadata.db'), os.path.join(env['second'], 'moved.db'))
    assert send(10000005) == 'Dune #1: Dune.epub'
