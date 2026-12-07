# -*- coding: utf-8 -*-
"""Group series into one tile."""

import os
import re

from sqlalchemy import select, true

from cps import db
from cps.blacksmith import series_group


def visible(session, base):
    q = select(db.Books.title).where(series_group.group_filter(base)).order_by(db.Books.id)
    return [r[0] for r in session.execute(q)]


def test_one_book_per_series(session):
    assert visible(session, true()) == [
        'The Fellowship of the Ring',     # Lord of the Rings #1 (The Two Towers, #2, folded in)
        "Philosopher's Stone",            # Harry Potter #1 (Half-Blood Prince, #6, folded in)
        'Dune', 'A Tale of Two Cities',   # no series: always shown
        'Zeta Part 2',                    # Zeta #2 comes before #10 (numeric order)
    ]


def test_first_visible_book_represents_the_series(session):
    # the user can't see Fellowship (other library / restricted tag): The Two Towers stands in
    titles = visible(session, db.Books.title != 'The Fellowship of the Ring')
    assert 'The Two Towers' in titles and 'The Fellowship of the Ring' not in titles


def test_grouped_lists():
    assert series_group.GROUPED_LISTS >= {'newest', 'author', 'publisher', 'category'}
    assert 'series' not in series_group.GROUPED_LISTS and 'discover' not in series_group.GROUPED_LISTS


def test_upstream_markup_still_matches():
    here = os.path.dirname(db.__file__)
    index = open(os.path.join(here, 'themes', 'standard', 'templates', 'index.html'), encoding='utf-8').read()
    sample = re.sub(r'\{\{[^}]*\}\}', '/book/7', index)
    assert series_group._CARD_LINK.search(sample), 'cover link markup changed in index.html'
    for cls in ('class="title', 'class="author', 'class="series'):
        assert cls in index, cls
    web_py = open(os.path.join(here, 'web.py'), encoding='utf-8').read()
    for data in ('author', 'publisher', 'category', 'language', 'rated', 'hot', 'read', 'unread'):
        assert 'data == "%s"' % data in web_py, data
