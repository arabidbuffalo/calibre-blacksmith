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

"""Sort book lists by series like calibre: series sort name, then series number.

Adds two sort modes, "seriesaz" and "seriesza", without editing upstream code:

* cps.web.get_sort_function is wrapped to return the series ordering for them
  (it still stores the choice per user/view the normal way);
* two buttons are added to the sort buttons on book list pages.

A-Z lists books without a series first (by title), like calibre; Z-A lists them last.
The ordering uses a correlated subquery, so it works whether or not a view's
query already joins the series table.
"""

import re

from flask import g, has_app_context, request
from markupsafe import escape
from sqlalchemy import Float, cast, select
from sqlalchemy.orm import aliased

from .. import db, logger

log = logger.create()

SORT_AZ = 'seriesaz'
SORT_ZA = 'seriesza'
SORT_PARAMS = (SORT_AZ, SORT_ZA)


def series_order(descending=False):
    link = aliased(db.books_series_link)
    series = aliased(db.Series)
    series_sort = (select(series.sort)
                   .where(link.c.book == db.Books.id, link.c.series == series.id)
                   .correlate(db.Books)
                   .limit(1)
                   .scalar_subquery())
    has_series = series_sort.is_not(None)
    number = cast(db.Books.series_index, Float)  # the model declares it as text; 10 must follow 2
    # Like calibre: A-Z puts books without a series first, Z-A (the reverse) puts them last.
    if descending:
        return [has_series.desc(), series_sort.desc(), number.desc(), db.Books.sort]
    return [has_series, series_sort, number, db.Books.sort]


def install():
    """Wrap cps.web.get_sort_function. Safe to call more than once."""
    from .. import web as cw_web
    original = cw_web.get_sort_function
    if getattr(original, '_blacksmith', False):
        return

    def get_sort_function(sort_param, data):
        order, param = original(sort_param, data)
        if param in SORT_PARAMS:
            order = series_order(descending=(param == SORT_ZA))
        elif param in ('abc', 'zyx'):
            # with "Group series" on, a series tile files under its series name
            from . import series_group
            if series_group.applies_to_request() and series_group.enabled():
                order = series_group.title_order(descending=(param == 'zyx'))
        try:
            g.blacksmith_sort = param
        except RuntimeError:
            pass
        return order, param

    get_sort_function._blacksmith = True
    get_sort_function.__wrapped__ = original
    cw_web.get_sort_function = get_sort_function


_ASC_ANCHOR = re.compile(r'<a\b[^>]*\bid="asc"[^>]*>', re.DOTALL)
_ATTR = r'\b%s="([^"]*)"'
_ABC_IN_HREF = re.compile(r'/abc(?=[/?#]|$)')


def _button(href, param, active, css, title, icon):
    css = ' '.join(c for c in css.split() if c != 'active')
    return ('<a id="%s" data-bs-toggle="tooltip" title="%s" class="%s%s" href="%s">'
            '<i class="bi bi-collection"></i> <i class="bi %s"></i></a>\n'
            % (param, escape(title), css, ' active' if active else '', href, icon))


def inject_buttons(html):
    """Add the two series buttons at the end of a page's sort button group.

    The group is found from its "sort by title A-Z" button (id="asc"), which every
    book list template has; its link is reused with the sort mode swapped."""
    if 'id="%s"' % SORT_AZ in html or 'id="series_asc"' in html:
        return html
    m = _ASC_ANCHOR.search(html)
    if not m:
        return html
    href_m = re.search(_ATTR % 'href', m.group(0))
    css_m = re.search(_ATTR % 'class', m.group(0))
    if not href_m or not _ABC_IN_HREF.search(href_m.group(1)):
        return html
    group_end = html.find('</div>', m.end())
    if group_end < 0:
        return html
    href, css = href_m.group(1), css_m.group(1) if css_m else 'btn btn-primary'
    current = getattr(g, 'blacksmith_sort', None) if has_app_context() else None
    buttons = (_button(_ABC_IN_HREF.sub('/' + SORT_AZ, href, 1), SORT_AZ, current == SORT_AZ, css,
                       'Sort by series, A to Z (like calibre)', 'bi-sort-alpha-down') +
               _button(_ABC_IN_HREF.sub('/' + SORT_ZA, href, 1), SORT_ZA, current == SORT_ZA, css,
                       'Sort by series, Z to A', 'bi-sort-alpha-down-alt'))
    return html[:group_end] + buttons + html[group_end:]


def after_request(response):
    if response.direct_passthrough or response.mimetype != 'text/html' or not response.is_sequence:
        return response
    if request.endpoint not in ('web.books_list', 'web.index'):
        return response
    try:
        html = response.get_data(as_text=True)
        new = inject_buttons(html)
        if new is not html:
            response.set_data(new)
    except Exception as ex:
        log.debug("Series sort buttons skipped: %s", ex)
    return response

