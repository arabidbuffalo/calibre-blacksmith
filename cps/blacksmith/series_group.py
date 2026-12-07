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

""""Group series": one stacked tile per series on book lists, like a box set.

With the toggle on (per user, off by default), book lists show only the first
book of each series that the user can see, plus every book without a series.
That first book's card is then drawn as a stack of covers with the series name
and book count, and links to the series page.

The grouping is a filter added to CalibreDB.common_filters for book-list
requests, so paging and counts stay right. "First book" is decided among the
books that pass the user's own filters (chosen libraries, tag restrictions,
archived), so a series never disappears because its book 1 is hidden.
"""

import json
import re

from flask import g, has_request_context, redirect, request, url_for
from sqlalchemy import Float, and_, cast, func, or_, select

from .. import db, logger
from ..cw_login import current_user

log = logger.create()

VIEW_PAGE = "blacksmith"
VIEW_PROP = "group_series"
# book-list views where series are grouped (not the series page itself, not random "discover")
GROUPED_LISTS = {"newest", "author", "publisher", "category", "language", "rated", "hot", "download",
                 "read", "unread", "archived", "formats", "ratings"}


def enabled():
    try:
        return bool(current_user.get_view_property(VIEW_PAGE, VIEW_PROP))
    except Exception:
        return False


def applies_to_request():
    if not has_request_context():
        return False
    if request.endpoint == "web.index":
        return True
    return request.endpoint == "web.books_list" and (request.view_args or {}).get("data") in GROUPED_LISTS


def _eligible(base):
    """Books passing the user's filters that belong to a series, numbered within each series."""
    link = db.books_series_link
    return (select(db.Books.id.label("id"), link.c.series.label("series"),
                   func.row_number().over(partition_by=link.c.series,
                                          order_by=(cast(db.Books.series_index, Float), db.Books.id)).label("rn"))
            .join(link, link.c.book == db.Books.id)
            .where(base)
            .correlate(None)
            .subquery())


def group_filter(base):
    first = _eligible(base)
    first_ids = select(first.c.id).where(first.c.rn == 1).correlate(None)
    return or_(~db.Books.series.any(), db.Books.id.in_(first_ids))


def install():
    original = db.CalibreDB.common_filters
    if getattr(original, "_blacksmith_group", False):
        return

    def common_filters(self, *args, **kwargs):
        base = original(self, *args, **kwargs)
        if getattr(g, "blacksmith_no_group", False) or not applies_to_request() or not enabled():
            return base
        g.blacksmith_grouped = True
        return and_(base, group_filter(base))

    common_filters._blacksmith_group = True
    common_filters._blacksmith = getattr(original, "_blacksmith", False)
    common_filters.__wrapped__ = original
    db.CalibreDB.common_filters = common_filters


def series_info(book_ids):
    """{book id: (series id, series name, visible book count)} for series books among book_ids."""
    from .. import calibre_db
    if not book_ids:
        return {}
    g.blacksmith_no_group = True
    try:
        base = calibre_db.common_filters()
    finally:
        g.blacksmith_no_group = False
    first = _eligible(base)
    counts = select(first.c.series, func.count().label("n")).group_by(first.c.series).subquery()
    link = db.books_series_link
    rows = calibre_db.session.execute(
        select(link.c.book, db.Series.id, db.Series.name, counts.c.n)
        .join(db.Series, db.Series.id == link.c.series)
        .join(counts, counts.c.series == link.c.series)
        .where(link.c.book.in_(list(book_ids)))).all()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


# --------------------------------------------------------------------------- page

_CARD_LINK = re.compile(r'<div class="cover[^"]*">\s*<a href="[^"]*?/book/(\d+)"')

_STYLE = """<style>
.blacksmith-stack .cover{position:relative;z-index:0;overflow:visible}
.blacksmith-stack .cover .img{position:relative}
.blacksmith-stack .cover .img::before,.blacksmith-stack .cover .img::after{content:"";position:absolute;inset:0;
  border-radius:.375rem;z-index:-1;border:1px solid var(--dr-bg,#fff)}
.blacksmith-stack .cover .img::after{transform:translate(7px,-7px);background:var(--dr-comment,#9aa0b4)}
.blacksmith-stack .cover .img::before{transform:translate(14px,-14px);background:var(--dr-selection,#c6cad6)}
.blacksmith-stack .meta .series{display:none}
.blacksmith-stack .meta .blacksmith-count{font-size:.85rem;color:var(--dr-purple,#6f42c1)}
.blacksmith-stack .meta .blacksmith-count::before{content:"\\f585";font-family:bootstrap-icons;margin-right:.3em}
</style>"""

_SCRIPT = """<script>
(function () {
  var series = %s, books = %s;
  function apply() {
    document.querySelectorAll('div.book').forEach(function (card) {
      if (card.classList.contains('blacksmith-stack')) return;
      var a = card.querySelector('.cover a[href*="/book/"]');
      if (!a) return;
      var m = a.getAttribute('href').match(/\\/book\\/(\\d+)/);
      var info = m && series[m[1]];
      if (!info || info.count < 2) return;
      card.classList.add('blacksmith-stack');
      card.querySelectorAll('a[href*="/book/' + m[1] + '"]').forEach(function (link) {
        link.setAttribute('href', info.url);
        ['data-bs-toggle', 'data-bs-target', 'data-remote'].forEach(function (k) { link.removeAttribute(k); });
      });
      var title = card.querySelector('.meta .title');
      if (title) { title.textContent = info.name; title.setAttribute('title', info.name); }
      var author = card.querySelector('.meta .author');
      var count = document.createElement('p');
      count.className = 'blacksmith-count mb-1';
      count.textContent = info.count + ' ' + books;
      if (author) author.insertAdjacentElement('afterend', count); else card.querySelector('.meta').appendChild(count);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', apply); else apply();
})();
</script>"""

_TOGGLE = ('<a id="blacksmith_group_series" data-bs-toggle="tooltip" title="%s" class="%s%s" href="%s">'
           '<i class="bi bi-stack"></i></a>\n')
_ASC_ANCHOR = re.compile(r'<a\b[^>]*\bid="asc"[^>]*>', re.DOTALL)


def _inject_toggle(html, on):
    if 'id="blacksmith_group_series"' in html:
        return html
    m = _ASC_ANCHOR.search(html)
    if not m:
        return html
    css_m = re.search(r'\bclass="([^"]*)"', m.group(0))
    css = ' '.join(c for c in (css_m.group(1) if css_m else 'btn btn-primary').split() if c != 'active')
    end = html.find('</div>', m.end())
    if end < 0:
        return html
    href = url_for("blacksmith.group_series", on=0 if on else 1,
                   next=request.script_root + request.full_path.rstrip("?"))
    title = "Show every book" if on else "Group series into one tile"
    return html[:end] + _TOGGLE % (title, css, " active" if on else "", href) + html[end:]


def after_request(response):
    if response.direct_passthrough or response.mimetype != "text/html" or not response.is_sequence:
        return response
    if not applies_to_request():
        return response
    try:
        html = response.get_data(as_text=True)
        new = _inject_toggle(html, enabled())
        if getattr(g, "blacksmith_grouped", False):
            ids = {int(i) for i in _CARD_LINK.findall(new)}
            info = series_info(ids)
            data = {str(bid): {"name": name, "count": n,
                               "url": url_for("web.books_list", data="series", sort_param="stored", book_id=sid)}
                    for bid, (sid, name, n) in info.items()}
            if data and "</body>" in new:
                payload = json.dumps(data).replace("</", "<\\/")
                new = new.replace("</head>", _STYLE + "</head>", 1)
                new = new.replace("</body>", _SCRIPT % (payload, json.dumps("books")) + "</body>", 1)
        if new is not html:
            response.set_data(new)
    except Exception as ex:
        log.debug("Series grouping skipped: %s", ex)
    return response


def toggle_view():
    on = request.args.get("on") == "1"
    try:
        current_user.set_view_property(VIEW_PAGE, VIEW_PROP, on)
    except Exception as ex:
        log.warning("Couldn't save the series grouping setting: %s", ex)
    target = request.args.get("next") or ""
    if not target.startswith("/") or target.startswith("//"):
        target = url_for("web.index")
    return redirect(target)


def register(bp):
    bp.add_url_rule("/blacksmith/group-series", "group_series", toggle_view)
