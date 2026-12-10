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

"""Blacksmith branding and the Dracula theme, added without editing upstream templates.

* Registers a "Dracula (Blacksmith)" theme in Admin -> Configuration -> UI Configuration.
  It renders calibre-web's standard templates (so upstream template fixes keep
  working) and adds Bootstrap's dark mode plus dracula.css to every page.
* Serves the Blacksmith logo in place of calibre-web's favicon / touch icons.
* Multiple calibre libraries combined per user, see multilib.py / libraries_views.py.
* Guided "Set up Send to Kindle" for new users, see kindle_setup.py.
* Keeps every kind of link inside EPUBs in the web reader, see reader_links.py.
* "Group series" toggle: one stacked tile per series, see series_group.py.
* Adds "sort by series" (like calibre) to book lists, see series_sort.py.
* On first start, switches the instance to the Dracula theme and renames the
  default "Calibre-Web" title to "Calibre-Blacksmith". Done once only, so later
  changes made in the admin UI stick.
"""

import os

from flask import Blueprint, request, send_from_directory, url_for

from .. import config, constants, logger, themes

log = logger.create()

DRACULA_THEME_ID = 1000  # far away from upstream's ids (0, 1, 2) to avoid collisions
DRACULA_THEME = {
    "id": DRACULA_THEME_ID,
    "identifier": "standard",  # use the standard templates
    "label": "Dracula (Blacksmith)",
    "configurable": True,
    "css_files": (),
    "js_files": (),
    "body_class": "",
    "show_home_shortcuts": False,
    "profile_dropdown": False,
    "show_upload_loader": False,
}

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
IMG_DIR = os.path.join(STATIC_DIR, "img")
ICON_FILES = ("favicon.ico", "favicon.svg", "favicon-16.png", "favicon-32.png", "favicon-96.png",
              "touch-icon.png", "icon.png")
FIRST_RUN_MARKER = os.path.join(constants.CONFIG_DIR, ".blacksmith-initialized")

blacksmith = Blueprint("blacksmith", __name__, static_folder="static", static_url_path="/blacksmith/static",
                       template_folder="templates")


def _register_routes():
    from . import force_password, invites, kindle_setup, libraries_views, series_group
    force_password.register(blacksmith)
    invites.register(blacksmith)
    libraries_views.register(blacksmith)
    series_group.register(blacksmith)
    kindle_setup.register(blacksmith)


_register_routes()


@blacksmith.record_once
def _on_register(state):
    from . import series_sort
    series_sort.install()
    state.app.after_request(series_sort.after_request)
    from . import libraries_views
    libraries_views.start(state.app)
    from . import kindle_setup
    state.app.after_request(kindle_setup.after_request)
    from . import invites
    state.app.after_request(invites.after_request)
    from . import force_password
    state.app.before_request(force_password.before_request)
    state.app.after_request(force_password.after_request)
    from . import reader_links
    state.app.after_request(reader_links.after_request)
    state.app.before_request(reader_links.recover_reader_frame)
    from . import series_group
    series_group.install()  # after the library filter, so grouping sees each user's libraries
    state.app.after_request(series_group.after_request)

_first_run_checked = False


def register_theme():
    if DRACULA_THEME_ID not in themes.THEMES_BY_ID:
        themes.THEMES = tuple(themes.THEMES) + (DRACULA_THEME,)
        themes.THEMES_BY_ID[DRACULA_THEME_ID] = DRACULA_THEME


register_theme()


def dracula_active():
    return getattr(config, "config_theme", None) == DRACULA_THEME_ID


def _first_run():
    """Make Dracula and the Blacksmith title the defaults, once."""
    global _first_run_checked
    if _first_run_checked:
        return
    _first_run_checked = True
    if os.path.exists(FIRST_RUN_MARKER):
        return
    try:
        if config.config_theme == 0:
            config.config_theme = DRACULA_THEME_ID
        if config.config_calibre_web_title in ("Calibre-Web", "", None):
            config.config_calibre_web_title = "Calibre-Blacksmith"
        config.save()
        with open(FIRST_RUN_MARKER, "w") as f:
            f.write("Calibre-Blacksmith first-run defaults applied. Delete to apply them again.\n")
        log.info("Calibre-Blacksmith: enabled Dracula theme and Blacksmith title")
    except Exception as ex:  # never block a request because of branding
        log.warning("Calibre-Blacksmith first-run setup failed: %s", ex)


@blacksmith.before_app_request
def _serve_blacksmith_icons():
    _first_run()
    path = request.path
    if path.startswith("/static/"):
        name = path[len("/static/"):]
        if name in ICON_FILES:
            return send_from_directory(IMG_DIR, name, max_age=86400)
    return None


@blacksmith.after_app_request
def _inject_dracula(response):
    if not dracula_active() or response.direct_passthrough or response.status_code == 304:
        return response
    if not (response.mimetype == "text/html" and response.is_sequence):
        return response
    # Reader / player pages have their own colour schemes: leave them alone.
    if request.endpoint and request.endpoint.startswith(("web.read_book", "web.serve_book", "basic.")):
        return response
    try:
        html = response.get_data(as_text=True)
        if "</head>" not in html or "navbar" not in html:
            return response
        css = url_for("blacksmith.static", filename="dracula.css", v=_css_version())
        html = html.replace("<html ", '<html data-bs-theme="dark" ', 1)
        html = html.replace("</head>", '<link href="%s" rel="stylesheet" media="screen">\n</head>' % css, 1)
        response.set_data(html)
    except Exception as ex:
        log.debug("Dracula injection skipped: %s", ex)
    return response


def _css_version():
    try:
        return str(int(os.path.getmtime(os.path.join(STATIC_DIR, "dracula.css"))))
    except OSError:
        return "1"
