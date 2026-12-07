# -*- coding: utf-8 -*-
"""Shared fixtures for the Calibre-Blacksmith tests."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from cps import db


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
