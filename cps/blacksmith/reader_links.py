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

import json
import re

from flask import make_response, request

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
    var want = norm(path).replace(/^(\.\.\/)+/, ''), base = want.split('/').pop(), byName = null, found = null;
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
  // If a reading frame ends up on a server address anyway (anything epub.js didn't catch),
  // notice from here (the frame is sandboxed, so nothing can run inside it) and open the
  // chapter that address points at.
  function watchFrame(iframe) {
    if (!iframe || iframe.blacksmithWatched) return;
    iframe.blacksmithWatched = true;
    iframe.addEventListener('load', function () {
      var loc;
      try { loc = iframe.contentWindow.location; } catch (e) { return; }
      if (!loc || loc.protocol === 'about:' || loc.protocol === 'blob:' || loc.protocol === 'data:') return;
      if (loc.origin === window.location.origin && window.blacksmithReaderGo) {
        window.blacksmithReaderGo(loc.pathname + loc.hash);
      }
    });
  }
  // The reader's table of contents (sidebar) passes the book's TOC links straight to epub.js,
  // but those are relative to the TOC file (often in its own folder: "../Text/ch1.xhtml"),
  // so epub.js finds no chapter. Resolve them from the TOC file's location instead.
  function tocBase(book) {
    var pkg = book.packaging || book.package || {};
    var dir = (book.path && book.path.directory) || '/';
    var toc = pkg.navPath || pkg.ncxPath || '';
    try { return new URL(toc, 'http://book' + (dir.charAt(0) === '/' ? dir : '/' + dir)).href; }
    catch (e) { return 'http://book/'; }
  }
  function installToc(rendition) {
    var toc = document.getElementById('tocView');
    if (!toc) return;
    toc.addEventListener('click', function (ev) {
      var a = ev.target.closest && ev.target.closest('a.toc_link');
      if (!a) return;
      ev.preventDefault();
      ev.stopImmediatePropagation();
      var href = a.getAttribute('href') || '';
      var hashAt = href.indexOf('#');
      var path = hashAt >= 0 ? href.slice(0, hashAt) : href;
      var hash = hashAt >= 0 ? href.slice(hashAt) : '';
      var section = null;
      try { section = findSection(rendition.book, new URL(path, tocBase(rendition.book)).pathname); } catch (e) {}
      if (!section) section = findSection(rendition.book, path);
      if (section) rendition.display(section.href + hash).catch(function () { rendition.display(section.href); });
      else rendition.display(href);
      var current = toc.querySelectorAll('.currentChapter');
      for (var i = 0; i < current.length; i++) { current[i].classList.add('openChapter'); current[i].classList.remove('currentChapter'); }
      if (a.parentNode) a.parentNode.classList.add('currentChapter');
    }, true);
  }
  function install(rendition) {
    installToc(rendition);
    rendition.on('rendered', function (section, view) { watchFrame(view && view.iframe); });
    try { rendition.manager.views.all().forEach(function (v) { watchFrame(v.iframe); }); } catch (e) {}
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
  // Called by the server's recovery page if the reading frame was sent to the server anyway
  window.blacksmithReaderGo = function (path) {
    var r = window.reader && window.reader.rendition;
    if (!r) return;
    var hashAt = path.indexOf('#'), hash = hashAt >= 0 ? path.slice(hashAt) : '';
    var section = findSection(r.book, hashAt >= 0 ? path.slice(0, hashAt) : path);
    var here = r.location && r.location.start && r.location.start.cfi;
    // the frame that left the book can't be reused: drop it so epub.js builds a fresh one
    try { if (r.manager && r.manager.clear) r.manager.clear(); } catch (e) {}
    if (section) r.display(section.href + hash).catch(function () { r.display(section.href); });
    else r.display(here || undefined);
  };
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


# --------------------------------------------------------------------------- server-side safety net
#
# Whatever still sends the reading frame to the server (a link type nobody thought of, a
# script in the book, a refresh tag), the request is a frame load whose referrer is the
# reader page. Instead of a 404 page, answer with a tiny page that asks the reader to open
# that path as a chapter (or to go back to where it was).

_READER_REFERRER = re.compile(r"/read/\d+/(?:epub|kepub)\b", re.IGNORECASE)
_RECOVERY = """<!DOCTYPE html><html><head><meta charset="utf-8"><title></title></head><body>
<script>
(function () {
  var path = location.pathname + location.hash;
  try {
    if (window.parent && window.parent !== window && window.parent.blacksmithReaderGo) {
      window.parent.blacksmithReaderGo(path);
      return;
    }
  } catch (e) {}
  document.body.textContent = %s;
})();
</script></body></html>"""


def _is_reader_frame_request():
    if request.method != "GET" or not _READER_REFERRER.search(request.referrer or ""):
        return False
    dest = request.headers.get("Sec-Fetch-Dest")
    if dest:
        return dest == "iframe"
    # older browsers: an HTML page load that isn't one of calibre-web's own reader requests
    if "text/html" not in (request.headers.get("Accept") or ""):
        return False
    return request.endpoint in (None, "web.books_list")


def recover_reader_frame():
    try:
        if not _is_reader_frame_request():
            return None
    except Exception:
        return None
    log.info("Reader frame asked the server for %s; sending it back into the book", request.path)
    response = make_response(_RECOVERY % json.dumps("This part of the book isn't available."))
    response.headers["Cache-Control"] = "no-store"
    return response
