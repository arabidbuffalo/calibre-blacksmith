# -*- coding: utf-8 -*-
"""Guards that fail the nightly upstream sync if calibre-web's theme system changes shape."""

import os

from cps import themes
from cps.blacksmith import web


def test_dracula_theme_registered():
    assert web.DRACULA_THEME_ID in themes.THEMES_BY_ID
    assert any(t["id"] == web.DRACULA_THEME_ID for t in themes.get_available_themes())
    assert themes.is_valid_theme(str(web.DRACULA_THEME_ID))
    # renders with the standard templates
    assert themes.get_theme_identifier(web.DRACULA_THEME_ID) == "standard"


def test_register_is_idempotent():
    before = len(themes.THEMES)
    web.register_theme()
    assert len(themes.THEMES) == before


def test_assets_exist():
    assert os.path.isfile(os.path.join(web.STATIC_DIR, "dracula.css"))
    for name in web.ICON_FILES + ("logo.svg",):
        assert os.path.isfile(os.path.join(web.IMG_DIR, name)), name


def test_upstream_layout_still_has_hooks():
    """The injection relies on these strings in the standard layout."""
    layout = os.path.join(os.path.dirname(themes.__file__), "themes", "standard", "templates", "layout.html")
    html = open(layout, encoding="utf-8").read()
    for marker in ("<html ", "</head>", "navbar-brand", "favicon.ico"):
        assert marker in html, marker
