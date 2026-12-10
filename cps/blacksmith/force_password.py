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

"""Make a user choose a new password the next time they use the site.

Admins tick "Ask for a new password next time they sign in" on the Add New User
or Edit User page (handy after giving someone a temporary password). Until that
person picks a new password, every page sends them to /blacksmith/change-password.
Device clients (OPDS, Kobo sync) are left alone, since they can't show the page.
"""

import re

from flask import abort, flash, g, redirect, request, url_for

from .. import config, constants, logger
from ..cw_login import current_user

log = logger.create()

VIEW_PAGE = "blacksmith"
PROP = "must_change_password"
FIELD = "blacksmith_force_password"

# endpoints a flagged user may still reach
_ALLOWED = {"blacksmith.change_password", "web.logout", "static", "blacksmith.static",
            "admin.load_dialogtexts", "web.login", "web.login_post"}
_DEVICE_PREFIXES = ("opds.", "kobo.", "kobo_auth.")


def is_flagged(user):
    try:
        settings = user.view_settings or {}
        return bool((settings.get(VIEW_PAGE) or {}).get(PROP))
    except Exception:
        return False


def set_flag(user, on):
    """Set or clear the flag on any user (not just the signed-in one) and save it."""
    from .. import ub
    try:
        if not user.view_settings:
            user.view_settings = {}
        user.set_view_property(VIEW_PAGE, PROP, bool(on))
        ub.session_commit()
    except Exception as ex:
        log.error("Couldn't save password-change flag for %s: %s", getattr(user, "name", "?"), ex)


def _standard_login():
    try:
        return config.config_login_type == constants.LOGIN_STANDARD
    except Exception:
        return True


def must_redirect(endpoint, user):
    """True if this request should be sent to the change-password page."""
    if not endpoint or endpoint in _ALLOWED or endpoint.startswith(_DEVICE_PREFIXES):
        return False
    try:
        if not user.is_authenticated or user.is_anonymous:
            return False
    except Exception:
        return False
    return _standard_login() and is_flagged(user)


def before_request():
    if request.path.startswith("/static/"):
        return None
    if request.endpoint == "admin.new_user" and request.method == "POST" and request.form.get(FIELD):
        # upstream re-renders the form whether or not the user was created, so remember
        # whether this name was free; only a user created by this request gets the flag
        try:
            g.blacksmith_new_user_existed = _target_user() is not None
        except Exception:
            g.blacksmith_new_user_existed = True
    if not must_redirect(request.endpoint, current_user):
        return None
    if request.method != "GET" or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        abort(403)
    return redirect(url_for("blacksmith.change_password", next=request.full_path.rstrip("?")))


def register(bp):
    bp.add_url_rule("/blacksmith/change-password", "change_password", change_password, methods=["GET", "POST"])


def _user_login_required(f):
    def wrapper(*args, **kwargs):
        from ..usermanagement import user_login_required
        return user_login_required(f)(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper


def _safe_next(value):
    value = value or ""
    if not value.startswith("/") or value.startswith("//") or value.startswith("/blacksmith/change-password"):
        return url_for("web.index")
    return value


@_user_login_required
def change_password():
    from werkzeug.security import check_password_hash, generate_password_hash
    from .. import ub
    from ..helper import valid_password
    from .libraries_views import _render

    if not is_flagged(current_user):
        return redirect(_safe_next(request.args.get("next")))
    error = None
    if request.method == "POST":
        new = request.form.get("password", "")
        again = request.form.get("password2", "")
        try:
            if not new:
                raise ValueError("Enter a new password.")
            if new != again:
                raise ValueError("The two passwords don't match.")
            if current_user.password and check_password_hash(current_user.password, new):
                raise ValueError("Choose a password different from your current one.")
            try:
                hashed = generate_password_hash(valid_password(new))
            except Exception as ex:
                raise ValueError(str(ex) or "That password isn't allowed.")
            current_user.password = hashed
            current_user.set_view_property(VIEW_PAGE, PROP, False)
            ub.session_commit()
            log.info("User %s chose a new password", current_user.name)
            flash("Your new password is saved.", category="success")
            return redirect(_safe_next(request.form.get("next")))
        except ValueError as ex:
            error = str(ex)
    return _render("blacksmith_change_password.html", title="Choose a new password", page="blacksmith_change_password",
                   error=error, next=request.values.get("next", ""))


# --------------------------------------------------------------------------- admin user pages

_PASSWORD_GROUP = re.compile(r'(<input type="password" class="form-control" name="password" id="password"[^>]*>\s*</div>)')
_CHECKBOX = """
          <div class="form-check mt-2" id="blacksmith_force_password_group">
            <input type="checkbox" class="form-check-input" name="%s" id="%s" value="1"%s>
            <label class="form-check-label" for="%s">Ask for a new password next time they sign in</label>
          </div>"""


def _target_user():
    from .. import ub
    if request.endpoint == "admin.edit_user":
        uid = (request.view_args or {}).get("user_id")
        return ub.session.query(ub.User).filter(ub.User.id == int(uid)).first() if uid is not None else None
    name = (request.form.get("name") or "").strip()
    if not name:
        return None
    from sqlalchemy import func
    return ub.session.query(ub.User).filter(func.lower(ub.User.name) == name.lower()).first()


def _admin_user_page():
    try:
        return request.endpoint in ("admin.edit_user", "admin.new_user") and current_user.is_authenticated \
            and current_user.role_admin()
    except Exception:
        return False


def after_request(response):
    if not _admin_user_page() or not _standard_login():
        return response
    try:
        if request.method == "POST" and "delete" not in request.form:
            # the upstream handler has saved (or refused) the user by now
            saved = request.endpoint == "admin.edit_user" or not g.get("blacksmith_new_user_existed", True)
            user = _target_user() if saved else None
            if user is not None and user.name != "Guest":
                wanted = bool(request.form.get(FIELD))
                if wanted != is_flagged(user):
                    set_flag(user, wanted)
        if response.direct_passthrough or response.mimetype != "text/html" or not response.is_sequence:
            return response
        html = response.get_data(as_text=True)
        if FIELD in html:
            return response
        user = _target_user() if request.endpoint == "admin.edit_user" else None
        if user is not None and user.name == "Guest":
            return response
        checked = is_flagged(user) if user is not None else bool(request.form.get(FIELD))
        box = _CHECKBOX % (FIELD, FIELD, " checked" if checked else "", FIELD)
        new = _PASSWORD_GROUP.sub(lambda m: m.group(1)[:-len("</div>")] + box + "\n          </div>", html, count=1)
        if new is not html:
            response.set_data(new)
    except Exception as ex:
        log.debug("Password-change option skipped: %s", ex)
    return response

