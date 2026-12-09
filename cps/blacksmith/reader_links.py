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

"""Keep links inside EPUBs inside the web reader.

epub.js only takes over plain HTML ``<a href>`` links, and it gives each page a
``<base href>`` pointing at the server (``https://host/OEBPS/...``). Any other
link (SVG ``<a xlink:href>``, image-map ``<area>``) makes the reader's frame
load that server address, which is a calibre-web 404 page. Publisher editions
often build their contents page that way.

This adds one click handler per page (capture phase, so it runs before
epub.js's own) that handles every in-book link: it opens the chapter in the
reader, tolerating differences in letter case and URL encoding, opens links to
other websites in a new tab, and never lets the frame navigate to the server.
"""

from flask import request

from .. import logger

log = logger.create()

SCRIPT = r"""<script data-blacksmith-reader-links>
(function () {
  var XLINK = 'http://www.w3.org/1999/xlink';
  function linkOf(el) {
    while (el && el.nodeType === 1) {
      var tag = (el.localName || '').toLowerCase();
      if (tag === 'a' || tag === 'area') {
        var href = el.getAttribute('href') || el.getAttributeNS(XLINK, 'href') || el.getAttribute('xlink:href');
        if (href) return href;
      }
      el = el.parentNode;
    }
    return null;
  }
  function norm(p) {
    try { p = decodeURIComponent(p); } catch (e) {}
    return p.replace(/^\/+/, '').toLowerCase();
  }
  function findSection(book, path) {
    var want = norm(path), base = want.split('/').pop(), byName = null, found = null;
    book.spine.each(function (item) {
      if (found) return;
      var candidates = [item.url || '', item.href || '', item.canonical || ''];
      for (var i = 0; i < candidates.length; i++) {
        var c = norm(candidates[i]);
        if (!c) continue;
        if (c === want || c.slice(-want.length - 1) === '/' + want || want.slice(-c.length - 1) === '/' + c) { found = item; return; }
        if (!byName && c.split('/').pop() === base) byName = item;
      }
    });
    return found || byName;
  }
  function follow(rendition, doc, href) {
    var hashAt = href.indexOf('#');
    var path = hashAt >= 0 ? href.slice(0, hashAt) : href;
    var hash = hashAt >= 0 ? href.slice(hashAt) : '';
    var baseEl = doc.querySelector('base');
    var here = baseEl ? baseEl.href : doc.location.href;
    var target;
    try { target = new URL(path || '', here); } catch (e) { return; }
    if (!path) {  // "#anchor" on the same page
      var id = decodeURIComponent(hash.slice(1));
      var el = id && (doc.getElementById(id) || doc.querySelector('[name="' + id.replace(/"/g, '') + '"]'));
      var section = findSection(rendition.book, target.pathname);
      if (section) rendition.display(section.href + hash);
      else if (el && el.scrollIntoView) el.scrollIntoView();
      return;
    }
    var section = findSection(rendition.book, target.pathname);
    if (section) {
      rendition.display(section.href + hash).catch(function () { rendition.display(section.href); });
    } else if (window.console) {
      console.warn('Blacksmith: link target not in this book:', href);
    }
  }
  function install(rendition) {
    rendition.hooks.content.register(function (contents) {
      var doc = contents.document;
      doc.addEventListener('click', function (ev) {
        if (ev.defaultPrevented && ev.blacksmithHandled) return;
        var href = linkOf(ev.target);
        if (!href || /^mailto:/i.test(href) || /^javascript:/i.test(href)) return;
        ev.preventDefault();
        ev.stopImmediatePropagation();
        ev.blacksmithHandled = true;
        if (/^[a-z][a-z0-9+.-]*:\/\//i.test(href)) {
          window.open(href, '_blank', 'noopener');
          return;
        }
        follow(rendition, doc, href);
      }, true);
    });
  }
  (function wait(tries) {
    if (window.reader && window.reader.rendition && window.reader.rendition.hooks) { install(window.reader.rendition); return; }
    if (tries < 200) setTimeout(function () { wait(tries + 1); }, 50);
  })(0);
})();
</script>
"""


def after_request(response):
    if request.endpoint != "web.read_book" or (request.view_args or {}).get("book_format", "").lower() not in (
            "epub", "kepub"):
        return response
    if response.direct_passthrough or response.mimetype != "text/html" or not response.is_sequence:
        return response
    try:
        html = response.get_data(as_text=True)
        if "data-blacksmith-reader-links" not in html and "</body>" in html:
            response.set_data(html.replace("</body>", SCRIPT + "</body>", 1))
    except Exception as ex:
        log.debug("Reader link fix skipped: %s", ex)
    return response
