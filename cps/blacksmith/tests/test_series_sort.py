# -*- coding: utf-8 -*-
"""Series sort (like calibre). Also guards the upstream hooks it relies on."""

import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from cps import db
from cps.blacksmith import series_sort

TEMPLATES = os.path.join(os.path.dirname(db.__file__), 'themes', 'standard', 'templates')


@pytest.fixture
def session():
    engine = create_engine('sqlite://')
    tables = [db.Books.__table__, db.Series.__table__, db.books_series_link]
    db.Base.metadata.create_all(engine, tables=tables)
    with Session(engine) as s:
        s.execute(db.Series.__table__.insert(), [
            {'id': 1, 'name': 'The Lord of the Rings', 'sort': 'Lord of the Rings, The'},
            {'id': 2, 'name': 'Harry Potter', 'sort': 'Harry Potter'},
            {'id': 3, 'name': 'Zeta', 'sort': 'Zeta'},
        ])
        books = [  # id, title, sort, series_index, series id
            (1, 'The Two Towers', 'Two Towers, The', 2.0, 1),
            (2, 'The Fellowship of the Ring', 'Fellowship of the Ring, The', 1.0, 1),
            (3, 'Half-Blood Prince', 'Half-Blood Prince', 6.0, 2),
            (4, "Philosopher's Stone", "Philosopher's Stone", 1.0, 2),
            (5, 'Dune', 'Dune', 1.0, None),
            (6, 'A Tale of Two Cities', 'Tale of Two Cities, A', 1.0, None),
            (7, 'Zeta Part 10', 'Zeta Part 10', 10.0, 3),
            (8, 'Zeta Part 2', 'Zeta Part 2', 2.0, 3),
        ]
        s.execute(db.Books.__table__.insert(), [
            {'id': i, 'title': t, 'sort': so, 'series_index': n, 'author_sort': 'A', 'path': 'p%d' % i,
             'has_cover': 0, 'uuid': 'u%d' % i} for i, t, so, n, _ in books])
        s.execute(db.books_series_link.insert(), [{'book': i, 'series': sid} for i, _, _, _, sid in books if sid])
        s.commit()
        yield s


def titles(session, order, join=False):
    q = select(db.Books.title)
    if join:  # like calibre-web's views, which outer-join the series tables themselves
        q = q.outerjoin(db.books_series_link, db.Books.id == db.books_series_link.c.book).outerjoin(db.Series)
    return [r[0] for r in session.execute(q.order_by(*order))]


@pytest.mark.parametrize('join', [False, True])
def test_series_az_like_calibre(session, join):
    assert titles(session, series_sort.series_order(), join) == [
        'Dune', 'A Tale of Two Cities',                            # no series: first, by title sort
        "Philosopher's Stone", 'Half-Blood Prince',                 # Harry Potter 1, 6
        'The Fellowship of the Ring', 'The Two Towers',            # "Lord of the Rings, The" 1, 2
        'Zeta Part 2', 'Zeta Part 10',                             # numeric, not text, order
    ]


def test_series_za(session):
    assert titles(session, series_sort.series_order(descending=True)) == [
        'Zeta Part 10', 'Zeta Part 2', 'The Two Towers', 'The Fellowship of the Ring',
        'Half-Blood Prince', "Philosopher's Stone", 'Dune', 'A Tale of Two Cities',
    ]


INDEX_LIKE = ('<div class="btn-group">\n'
              '<a data-bs-toggle="tooltip" title="t" id="asc" class="btn btn-primary btn-sm active" '
              'href="/newest/abc/"><i></i></a>\n'
              '<a id="auth_za" class="btn btn-primary btn-sm" href="/newest/authza/"><i></i></a>\n'
              '</div><div>rest</div>')
SEARCH_LIKE = ('<div><a id="asc" class="btn btn-primary" href="/search/abc?query=harry%20potter"></a>'
               '<a id="desc" class="btn btn-primary" href="/search/zyx?query=harry%20potter"></a></div>')


def test_inject_buttons_index():
    html = series_sort.inject_buttons(INDEX_LIKE)
    assert 'id="seriesaz"' in html and 'id="seriesza"' in html
    assert 'href="/newest/seriesaz/"' in html and 'href="/newest/seriesza/"' in html
    assert 'class="btn btn-primary btn-sm" href="/newest/seriesaz/"' in html  # 'active' not copied
    assert html.index('seriesza') < html.index('</div><div>rest')            # inside the group
    assert series_sort.inject_buttons(html) == html                         # idempotent


def test_inject_buttons_search_keeps_query():
    html = series_sort.inject_buttons(SEARCH_LIKE)
    assert 'href="/search/seriesaz?query=harry%20potter"' in html


@pytest.mark.parametrize('html', [
    '<p>no buttons</p>',
    INDEX_LIKE.replace('</div>', '<a id="series_asc" href="/series/seriesasc/1"></a></div>', 1),
])
def test_inject_buttons_noop(html):
    assert series_sort.inject_buttons(html) == html


def test_upstream_hooks_still_exist():
    web_py = open(os.path.join(os.path.dirname(db.__file__), 'web.py'), encoding='utf-8').read()
    assert 'def get_sort_function(sort_param, data):' in web_py
    assert 'order = get_sort_function(sort_param, data)' in web_py
    for name in ('index.html', 'search.html', 'author.html'):
        assert 'id="asc"' in open(os.path.join(TEMPLATES, name), encoding='utf-8').read(), name
