# -*- coding: utf-8 -*-
"""The reader link fix relies on calibre-web's EPUB reader keeping these names."""

import os

from cps import db
from cps.blacksmith import reader_links

HERE = os.path.dirname(db.__file__)


def test_reader_global_and_hooks_still_exist():
    js = open(os.path.join(HERE, 'static', 'js', 'reading', 'epub.js'), encoding='utf-8').read()
    assert 'var reader;' in js and 'reader = ePubReader(' in js
    web_py = open(os.path.join(HERE, 'web.py'), encoding='utf-8').read()
    assert '@web.route("/read/<int:book_id>/<book_format>")' in web_py and 'def read_book(book_id, book_format):' in web_py


def test_script_handles_svg_and_area_links():
    s = reader_links.SCRIPT
    assert "getAttributeNS(XLINK, 'href')" in s and "tag === 'area'" in s
    assert "addEventListener('click'" in s and ', true);' in s   # capture phase, before epub.js
    assert 'stopImmediatePropagation' in s


def test_frames_that_leave_the_book_are_brought_back():
    s = reader_links.SCRIPT
    assert "rendition.on('rendered'" in s and "iframe.addEventListener('load'" in s
    assert 'r.manager.clear()' in s            # the escaped frame can't be reused
    assert 'window.blacksmithReaderGo' in s


def test_reader_referrer_pattern():
    assert reader_links._READER_REFERRER.search('https://books.example/read/123/epub')
    assert reader_links._READER_REFERRER.search('https://books.example/read/7/kepub#epubcfi(/6/2)')
    assert not reader_links._READER_REFERRER.search('https://books.example/book/123')


def test_sidebar_toc_links_resolved_from_toc_file():
    s = reader_links.SCRIPT
    assert "getElementById('tocView')" in s and "closest('a.toc_link')" in s
    assert 'pkg.navPath || pkg.ncxPath' in s


def test_reader_toc_markup_still_matches():
    read = open(os.path.join(HERE, 'themes', 'standard', 'templates', 'read.html'), encoding='utf-8').read()
    assert 'id="tocView"' in read
    reader_js = open(os.path.join(HERE, 'static', 'js', 'libs', 'reader.min.js'), encoding='utf-8').read()
    assert 'classList.add("toc_link")' in reader_js and 'c.find(".toc_link").on("click"' in reader_js
