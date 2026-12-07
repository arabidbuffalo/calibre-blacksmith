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


CARD = ('<div class="col book session" id="books">\n  <div class="cover mb-2">\n'
        '    <a href="/book/%d" data-bs-toggle="modal"><span class="img"></span></a></div></div>')


def test_cards_carry_their_series_data():
    """Infinite scroll copies only the cards, so the series details must live on each card."""
    html = CARD % 3 + CARD % 9
    out = series_group.annotate_cards(html, {3: (2, 'Harry "HP" Potter', 7)}, lambda sid: '/series/stored/%d' % sid)
    first, second = out.split('</div></div>')[:2]
    assert 'data-blacksmith-series="' in first and 'data-blacksmith-series' not in second
    assert '&#34;count&#34;: 7' in first and '/series/stored/2' in first
    assert 'Harry \\&#34;HP\\&#34; Potter' in first           # quotes escaped inside the attribute
    assert series_group.annotate_cards(out, {3: (2, 'x', 7)}, str) == out   # not added twice


def test_stack_depth_is_capped():
    assert series_group.MAX_LAYERS == 4
    assert 'Math.min(info.count - 1, max)' in series_group._SCRIPT


def test_title_sort_files_series_tiles_under_series_name(session):
    key = series_group.title_sort_key(true())
    q = (select(db.Books.title).where(series_group.group_filter(true()))
         .order_by(key, db.Books.sort))
    assert [r[0] for r in session.execute(q)] == [
        'Dune',
        "Philosopher's Stone",            # Harry Potter tile, under H
        'The Fellowship of the Ring',     # Lord of the Rings tile, under L (not F)
        'A Tale of Two Cities',           # "Tale of Two Cities, A"
        'Zeta Part 2',                    # Zeta tile
    ]


def test_single_visible_book_of_a_series_keeps_its_title_sort(session):
    # only one Lord of the Rings book visible: it's shown as a plain book, so it sorts by its title
    base = db.Books.title != 'The Two Towers'
    q = (select(db.Books.title).where(base, series_group.group_filter(base))
         .order_by(series_group.title_sort_key(base), db.Books.sort))
    titles = [r[0] for r in session.execute(q)]
    assert titles.index('Dune') < titles.index('The Fellowship of the Ring') < titles.index("Philosopher's Stone")
