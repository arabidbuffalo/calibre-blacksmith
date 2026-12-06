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

"""Libraries page: every user picks which libraries they see; admins add/rename/remove them."""

import json
import os
import re
import threading
import time

from flask import flash, redirect, render_template, request, url_for
from markupsafe import escape

from .. import config, logger
from functools import wraps

from ..cw_login import current_user
from . import multilib

log = logger.create()


def user_login_required(f):
    # imported lazily: cps.admin / cps.usermanagement need the app to be initialised
    @wraps(f)
    def wrapper(*args, **kwargs):
        from ..usermanagement import user_login_required as required
        return required(f)(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        from ..admin import admin_required as required
        return required(f)(*args, **kwargs)
    return wrapper


def register(bp):
    bp.add_url_rule("/blacksmith/libraries", "libraries", libraries_page)
    bp.add_url_rule("/blacksmith/libraries/mine", "libraries_mine", save_mine, methods=["POST"])
    bp.add_url_rule("/blacksmith/libraries/add", "libraries_add", add, methods=["POST"])
    bp.add_url_rule("/blacksmith/libraries/<int:key>/rename", "libraries_rename", rename, methods=["POST"])
    bp.add_url_rule("/blacksmith/libraries/<int:key>/remove", "libraries_remove", remove, methods=["POST"])
    bp.add_url_rule("/blacksmith/libraries/rescan", "libraries_rescan", rescan, methods=["POST"])


def _render(template, **kwargs):
    from ..render_template import get_active_theme_identifier, get_sidebar_config
    sidebar, simple = get_sidebar_config(kwargs)
    return render_template(template, _theme=get_active_theme_identifier(), instance=config.config_calibre_web_title,
                           sidebar=sidebar, simple=simple, accept=config.config_upload_formats.split(','),
                           **kwargs)


def _apply_and_rebuild():
    from .. import calibre_db, ub
    multilib.rebuild(force=True)
    multilib.apply_config(calibre_db, ub.app_DB_path)


@user_login_required
def libraries_page():
    store = multilib.load_store()
    libs = multilib.libraries(store)
    visible = set(multilib.visible_keys(current_user.id, store))
    candidates = []
    if current_user.role_admin():
        candidates = _find_candidate_libraries(store)
    return _render("blacksmith_libraries.html", title="Libraries", page="blacksmith_libraries",
                   libs=libs, visible=visible, store=store, candidates=candidates,
                   combined_dir=multilib.COMBINED_DIR, current_dir=config.config_calibre_dir,
                   last_build=time.strftime("%Y-%m-%d %H:%M", time.localtime(store["last_build"]))
                   if store.get("last_build") else None)


@user_login_required
def save_mine():
    store = multilib.load_store()
    chosen = {int(k) for k in request.form.getlist("library") if k.isdigit()}
    hidden = [lib["key"] for lib in store["libraries"] if lib["key"] not in chosen]
    multilib.set_user_hidden(current_user.id, hidden)
    flash("Your libraries were saved.", category="success")
    return redirect(url_for("blacksmith.libraries"))


@user_login_required
@admin_required
def add():
    error = multilib.add_library(request.form.get("name"), request.form.get("path"))
    if error:
        flash(error, category="error")
    else:
        _apply_and_rebuild()
        store = multilib.load_store()
        if store.get("last_error"):
            flash("Library added, but building the combined library failed: %s" % store["last_error"],
                  category="error")
        else:
            flash("Library added.", category="success")
    return redirect(url_for("blacksmith.libraries"))


@user_login_required
@admin_required
def rename(key):
    error = multilib.rename_library(key, request.form.get("name"))
    flash(error or "Library renamed.", category="error" if error else "success")
    return redirect(url_for("blacksmith.libraries"))


@user_login_required
@admin_required
def remove(key):
    store = multilib.remove_library(key)
    if store["libraries"]:
        _apply_and_rebuild()
    else:
        from .. import calibre_db, ub
        multilib.apply_config(calibre_db, ub.app_DB_path)
    flash("Library removed. Its books are untouched.", category="success")
    return redirect(url_for("blacksmith.libraries"))


@user_login_required
@admin_required
def rescan():
    _apply_and_rebuild()
    flash("Libraries rescanned.", category="success")
    return redirect(url_for("blacksmith.libraries"))


def _find_candidate_libraries(store, roots=("/books", "/libraries", "/data", "/media")):
    """Calibre libraries (folders with metadata.db) under common mount points, not yet added."""
    added = {os.path.realpath(lib["path"]) for lib in store["libraries"]}
    if not store["libraries"] and config.config_calibre_dir:
        added.add(os.path.realpath(config.config_calibre_dir))
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for current, dirs, files in os.walk(root):
            depth = current[len(root):].count(os.sep)
            if "metadata.db" in files:
                if os.path.realpath(current) not in added:
                    found.append(current)
                dirs[:] = []  # don't look inside a library
            elif depth >= 2:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if not d.startswith(".")]
            if len(found) >= 20:
                return found
    return found


# --------------------------------------------------------------------------- page decorations

_READONLY_STYLE = ('<style>#form-upload, #edit_book, #delete, .book-remove, '
                  'a[href*="/admin/book/"] {display: none !important}</style>\n')

_LIBRARY_SCRIPT = """<style>.blacksmith-library{font-size:.8rem;opacity:.85;color:var(--dr-comment,#6c757d)}
.blacksmith-library::before{content:"\\f2cc";font-family:bootstrap-icons;margin-right:.3em}</style>
<script>
(function () {
  var libs = %s, span = %d;
  function label(id) { var k = Math.floor(id / span); return libs[k]; }
  function decorate(root) {
    root.querySelectorAll('div.book').forEach(function (card) {
      if (card.querySelector('.blacksmith-library')) return;
      var a = card.querySelector('a[href*="/book/"]');
      if (!a) return;
      var m = a.getAttribute('href').match(/\\/book\\/(\\d+)/);
      var name = m && label(parseInt(m[1], 10));
      if (!name) return;
      var p = document.createElement('p');
      p.className = 'blacksmith-library mb-1';
      p.textContent = name;
      (card.querySelector('.meta') || card).appendChild(p);
    });
    root.querySelectorAll('[data-blacksmith-book]').forEach(function (el) {
      if (el.querySelector('.blacksmith-library')) return;
      var name = label(parseInt(el.getAttribute('data-blacksmith-book'), 10));
      if (!name) return;
      var p = document.createElement('p');
      p.className = 'blacksmith-library';
      p.textContent = name;
      el.appendChild(p);
    });
  }
  document.addEventListener('DOMContentLoaded', function () {
    decorate(document);
    new MutationObserver(function (muts) {
      muts.forEach(function (m) { m.addedNodes.forEach(function (n) { if (n.querySelectorAll) decorate(n); }); });
    }).observe(document.body, {childList: true, subtree: true});
  });
})();
</script>
"""

_DETAIL_TITLE = re.compile(r'(<h2\b[^>]*id="title"[^>]*>.*?</h2>)', re.DOTALL)
_LIBRARIES_LINK = ('<li class="nav-item"><a class="nav-link" id="top_libraries" href="%s">'
                   '<i class="bi bi-collection layout-icon" aria-hidden="true"></i> '
                   '<span class="d-none d-lg-inline">Libraries</span></a></li>\n                ')


def decorate_response(response):
    """Libraries link in the top bar; library names under books when more than one library is in use."""
    if response.direct_passthrough or response.mimetype != "text/html" or not response.is_sequence:
        return response
    try:
        if not current_user.is_authenticated or current_user.is_anonymous:
            return response
    except Exception:
        return response
    try:
        html = response.get_data(as_text=True)
        changed = False
        store = multilib.load_store()
        show_link = current_user.role_admin() or len(store["libraries"]) > 1
        if show_link and 'id="top_libraries"' not in html and 'id="top_user"' in html:
            idx = html.find('<li class="nav-item"><a class="nav-link" id="top_user"')
            if idx > 0:
                html = html[:idx] + _LIBRARIES_LINK % url_for("blacksmith.libraries") + html[idx:]
                changed = True
        if store["libraries"] and "</head>" in html and "#form-upload, #edit_book" not in html:
            html = html.replace("</head>", _READONLY_STYLE + "</head>", 1)
            changed = True
        if len(multilib.visible_keys(current_user.id, store)) > 1:
            # book detail page / modal: mark the title so the script can add the library under it
            book_id = (request.view_args or {}).get("book_id") if request.endpoint == "web.show_book" else None
            marked = False
            if book_id is not None:
                m = _DETAIL_TITLE.search(html)
                if m:
                    html = (html[:m.end(1)] + '<div data-blacksmith-book="%d"></div>' % int(book_id)
                            + html[m.end(1):])
                    changed = marked = True
            if "</body>" in html:
                names = {str(lib["key"]): lib["name"] for lib in store["libraries"]}
                script = _LIBRARY_SCRIPT % (json.dumps(names).replace("</", "<\\/"), multilib.ID_SPAN)
                html = html.replace("</body>", script + "</body>", 1)
                changed = True
            elif marked:
                # a fragment without <body> (e.g. loaded into the details modal): add the name server-side
                lib, _ = multilib.library_for_book(book_id, store)
                if lib:
                    html = html.replace('<div data-blacksmith-book="%d"></div>' % int(book_id),
                                        '<div data-blacksmith-book="%d"><p class="blacksmith-library">%s</p></div>'
                                        % (int(book_id), escape(lib["name"])), 1)
        if changed:
            response.set_data(html)
    except Exception as ex:
        log.debug("Library decorations skipped: %s", ex)
    return response


def start(app):
    """Called once at startup: wire the filter, point calibre-web at the combined library, watch sources."""
    from .. import calibre_db, ub
    multilib.install_filter()
    app.after_request(decorate_response)
    app.before_request(block_edits)
    try:
        if multilib.is_active():
            multilib.rebuild()
            multilib.apply_config(calibre_db, ub.app_DB_path)
    except Exception as ex:
        log.error("Blacksmith: multi-library start-up failed: %s", ex)
    threading.Thread(target=_watch, args=(calibre_db, ub.app_DB_path), name="blacksmith-libraries",
                     daemon=True).start()


def _watch(calibre_db, app_db_path):
    while True:
        time.sleep(multilib.POLL_SECONDS)
        try:
            if multilib.is_active():
                multilib.rebuild()
        except Exception as ex:
            log.error("Blacksmith library watcher: %s", ex)


# Editing/uploading endpoints of calibre-web's "edit-book" blueprint. With several libraries the
# combined library is read-only (edits would be lost at the next refresh), so they are refused.
_EDIT_ALLOWED = {"edit-book.table_get_custom_enum", "edit-book.get_sorted_entry",
                 "edit-book.display_selected_books", "edit-book.archive_selected_books",
                 "edit-book.read_selected_books"}
READ_ONLY_MESSAGE = ("Editing and uploading aren't available while several libraries are combined. "
                     "Make changes in calibre; they show up here within a minute.")


def block_edits():
    if request.blueprint != "edit-book" or request.endpoint in _EDIT_ALLOWED:
        return None
    if not multilib.is_active():
        return None
    from flask import jsonify
    if request.method == "GET":
        flash(READ_ONLY_MESSAGE, category="warning")
        book_id = (request.view_args or {}).get("book_id")
        return redirect(url_for("web.show_book", book_id=book_id) if book_id else url_for("web.index"))
    return jsonify({"success": False, "msg": READ_ONLY_MESSAGE, "type": "danger"}), 403
