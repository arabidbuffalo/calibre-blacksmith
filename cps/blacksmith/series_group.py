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

""""Group series": one tile per series on book lists, with its first covers fanned out.

With the toggle on (per user, off by default), book lists show only the first
book of each series that the user can see, plus every book without a series.
That first book's card then shows the series' first three covers fanned out, a
folder badge with the book count, and the series name, and links to the series page.

The grouping is a filter added to CalibreDB.common_filters for book-list
requests, so paging and counts stay right. "First book" is decided among the
books that pass the user's own filters (chosen libraries, tag restrictions,
archived), so a series never disappears because its book 1 is hidden.
"""

import json
import re

from flask import g, has_request_context, redirect, request, url_for
from markupsafe import escape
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
                                          order_by=(cast(db.Books.series_index, Float), db.Books.id)).label("rn"),
                   func.count().over(partition_by=link.c.series).label("n"))
            .join(link, link.c.book == db.Books.id)
            .where(base)
            .correlate(None)
            .subquery())


def group_filter(base):
    first = _eligible(base)
    first_ids = select(first.c.id).where(first.c.rn == 1).correlate(None)
    return or_(~db.Books.series.any(), db.Books.id.in_(first_ids))


def title_sort_key(base):
    """Sort key for title sorting with grouping on: a series tile files under its series name.

    A book that is shown as a series tile (its series has two or more books the user can see)
    sorts by the series' sort name; every other book keeps its own title sort."""
    first = _eligible(base)
    series_sort = (select(db.Series.sort)
                   .where(db.Series.id == first.c.series, first.c.id == db.Books.id, first.c.n > 1)
                   .correlate(db.Books)
                   .limit(1)
                   .scalar_subquery())
    return func.coalesce(series_sort, db.Books.sort)


def title_order(descending=False):
    from .. import calibre_db
    g.blacksmith_no_group = True
    try:
        base = calibre_db.common_filters()
    finally:
        g.blacksmith_no_group = False
    key = title_sort_key(base)
    return [key.desc(), db.Books.sort.desc()] if descending else [key, db.Books.sort]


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
    """{book id: (series id, series name, visible book count, [ids of books 2 and 3])} for series
    books among book_ids. Books 2 and 3 are the next visible books in series order (for the fan)."""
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
    info = {r[0]: [r[1], r[2], r[3], []] for r in rows}
    series_ids = {v[0] for v in info.values() if v[2] > 1}
    if series_ids:
        nxt = calibre_db.session.execute(
            select(first.c.series, first.c.id)
            .where(first.c.series.in_(list(series_ids)), first.c.rn.between(2, FAN_SIZE))
            .order_by(first.c.series, first.c.rn)).all()
        by_series = {}
        for sid, bid in nxt:
            by_series.setdefault(sid, []).append(bid)
        for v in info.values():
            v[3] = by_series.get(v[0], [])
    return {bid: tuple(v) for bid, v in info.items()}


# --------------------------------------------------------------------------- page

_CARD_LINK = re.compile(r'<div class="cover[^"]*">\s*<a href="[^"]*?/book/(\d+)"')
# opening tag of a book card, followed by its cover link
_CARD = re.compile(r'(<div class="[^"]*\bbook\b[^"]*"[^>]*?)(>\s*<div class="cover[^"]*">\s*<a href="[^"]*?/book/(\d+)")')
FAN_SIZE = 3  # covers shown fanned out on a series tile

_STYLE = """<style>
.container-fluid .book.blacksmith-fan .cover span.img{position:relative;display:block}
.container-fluid .book.blacksmith-fan .cover span img.bs5-cover-image:not(.blacksmith-fan-layer){visibility:hidden}
.container-fluid .book.blacksmith-fan .cover span img.blacksmith-fan-layer{position:absolute;margin:0;left:0;bottom:0;width:84%;height:88%;object-fit:cover;
  border-radius:.375rem;box-shadow:0 3px 10px rgba(0,0,0,.45);transform-origin:left bottom;background:var(--dr-bg-dark,#ddd)}
.container-fluid .book.blacksmith-fan .cover span img.blacksmith-fan-layer.l0{z-index:3}
.container-fluid .book.blacksmith-fan .cover span img.blacksmith-fan-layer.l1{z-index:2;transform:translate(9%,-5%) rotate(4deg)}
.container-fluid .book.blacksmith-fan .cover span img.blacksmith-fan-layer.l2{z-index:1;transform:translate(17%,-11%) rotate(8deg)}
.blacksmith-fan .blacksmith-badge{position:absolute;z-index:4;right:calc(16% + 6px);bottom:6px;display:flex;align-items:center;gap:.3em;
  padding:.15rem .55rem;border-radius:999px;font-size:.8rem;font-weight:600;line-height:1.4;
  background:var(--dr-bg-darker,#212529);color:var(--dr-fg,#fff);border:1px solid var(--dr-purple,#6f42c1)}
.blacksmith-fan .blacksmith-badge::before{content:"\\f3d7";font-family:bootstrap-icons;color:var(--dr-purple,#c9b6ff)}
.blacksmith-fan .meta .series{display:none}
.blacksmith-fan .meta .blacksmith-count{font-size:.85rem;color:var(--dr-comment,#6c757d)}
</style>"""

# Runs once per page and handles every card that has series data, including cards that
# calibre-web's infinite scroll appends later (they carry their own data attribute).
_SCRIPT = """<script>
(function () {
  var word = %s;
  function layer(src, n, alt) {
    var img = document.createElement('img');
    img.className = 'blacksmith-fan-layer l' + n;
    img.loading = 'lazy';
    img.alt = alt;
    img.src = src;
    return img;
  }
  function fan(card) {
    if (card.classList.contains('blacksmith-fan')) return;
    var info;
    try { info = JSON.parse(card.getAttribute('data-blacksmith-series')); } catch (e) { return; }
    if (!info || info.count < 2) return;
    card.classList.add('blacksmith-fan');
    card.querySelectorAll('a[href*="/book/' + info.book + '"]').forEach(function (link) {
      link.setAttribute('href', info.url);
      ['data-bs-toggle', 'data-bs-target', 'data-remote'].forEach(function (k) { link.removeAttribute(k); });
    });
    var box = card.querySelector('.cover .img');
    var front = box && box.querySelector('img');
    if (box && front) {
      box.appendChild(layer(front.currentSrc || front.src, 0, info.name));
      (info.covers || []).forEach(function (src, i) { box.appendChild(layer(src, i + 1, '')); });
      var badge = document.createElement('span');
      badge.className = 'blacksmith-badge';
      badge.textContent = info.count;
      badge.title = info.count + ' ' + word;
      box.appendChild(badge);
    }
    var title = card.querySelector('.meta .title');
    if (title) { title.textContent = info.name; title.setAttribute('title', info.name); }
    var count = document.createElement('p');
    count.className = 'blacksmith-count mb-1';
    count.textContent = info.count + ' ' + word;
    var author = card.querySelector('.meta .author');
    if (author) author.insertAdjacentElement('afterend', count);
    else if (card.querySelector('.meta')) card.querySelector('.meta').appendChild(count);
  }
  function scan(root) {
    if (root.matches && root.matches('[data-blacksmith-series]')) fan(root);
    if (root.querySelectorAll) root.querySelectorAll('[data-blacksmith-series]').forEach(fan);
  }
  function start() {
    scan(document);
    new MutationObserver(function (muts) {
      muts.forEach(function (m) { m.addedNodes.forEach(scan); });
    }).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
</script>"""


def annotate_cards(html, info, series_url, cover_url=lambda bid: "/cover/%d/md" % bid):
    """Put each series card's details on the card itself, so infinite scroll carries them along."""
    def repl(m):
        bid = int(m.group(3))
        if bid not in info or 'data-blacksmith-series=' in m.group(1):
            return m.group(0)
        sid, name, n = info[bid][:3]
        more = info[bid][3] if len(info[bid]) > 3 else []
        data = json.dumps({"book": bid, "name": name, "count": n, "url": series_url(sid),
                           "covers": [cover_url(b) for b in more]})
        return '%s data-blacksmith-series="%s"%s' % (m.group(1), escape(data), m.group(2))
    return _CARD.sub(repl, html)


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
            info = series_info({int(i) for i in _CARD_LINK.findall(new)})
            if info:
                new = annotate_cards(new, info,
                                     lambda sid: url_for("web.books_list", data="series", sort_param="stored",
                                                         book_id=sid),
                                     lambda bid: url_for("web.get_cover", book_id=bid, resolution="md"))
            if "</body>" in new and "data-blacksmith-series-script" not in new:
                new = new.replace("</head>", _STYLE + "</head>", 1)
                new = new.replace("</body>", _SCRIPT.replace("<script>", "<script data-blacksmith-series-script>", 1)
                                  % json.dumps("books") + "</body>", 1)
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
