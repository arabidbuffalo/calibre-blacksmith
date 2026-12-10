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

"""One-time invite links.

An admin creates an invite (who it's for, which libraries, what they may do, how
long it lasts) and sends the link. The person opens it, picks a username and
password, and lands in the Send to Kindle guide already signed in. Each link
works once and expires; unused links can be revoked.

Invites are kept in <config>/blacksmith/invites.json.
"""

import hmac
import json
import os
import re
import secrets
import threading
import time
from functools import wraps

from flask import flash, redirect, request, url_for
from markupsafe import escape

from .. import config, constants, logger
from ..cw_login import current_user
from . import multilib

log = logger.create()

INVITES_PATH = os.path.join(multilib.STATE_DIR, "invites.json")
EXPIRY_CHOICES = (1, 3, 7, 30)
DEFAULT_DAYS = 7
KEEP_FINISHED_DAYS = 30

# what an invited person may do; admin rights are never handed out by link
PERMISSIONS = (
    ("download", constants.ROLE_DOWNLOAD, "Download and send books to their Kindle"),
    ("viewer", constants.ROLE_VIEWER, "Read books in the browser"),
    ("shelves", constants.ROLE_EDIT_SHELFS, "Make their own shelves"),
    ("password", constants.ROLE_PASSWD, "Change their own password"),
)
DEFAULT_ROLES = sum(flag for _, flag, _ in PERMISSIONS)
ALLOWED_ROLES = DEFAULT_ROLES

_lock = threading.RLock()


# --------------------------------------------------------------------------- store

def load():
    with _lock:
        try:
            with open(INVITES_PATH, encoding="utf-8") as f:
                data = json.load(f)
            invites = data.get("invites", []) if isinstance(data, dict) else []
        except (OSError, ValueError):
            invites = []
        cutoff = time.time() - KEEP_FINISHED_DAYS * 86400
        return [i for i in invites if not (_finished(i) and _finished_at(i) < cutoff)]


def save(invites):
    with _lock:
        os.makedirs(multilib.STATE_DIR, exist_ok=True)
        tmp = INVITES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"invites": invites}, f, indent=2, ensure_ascii=False)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, INVITES_PATH)


def _finished(inv):
    return bool(inv.get("used_at") or inv.get("revoked_at")) or inv["expires"] <= time.time()


def _finished_at(inv):
    return inv.get("used_at") or inv.get("revoked_at") or inv["expires"]


def status(inv, now=None):
    now = now or time.time()
    if inv.get("used_at"):
        return "used"
    if inv.get("revoked_at"):
        return "revoked"
    if inv["expires"] <= now:
        return "expired"
    return "active"


def create(label="", days=DEFAULT_DAYS, roles=DEFAULT_ROLES, hidden=(), created_by=""):
    days = days if days in EXPIRY_CHOICES else DEFAULT_DAYS
    now = time.time()
    inv = {
        "id": secrets.token_hex(4),
        "token": secrets.token_urlsafe(24),
        "label": (label or "").strip()[:60],
        "created": now,
        "expires": now + days * 86400,
        "roles": int(roles) & ALLOWED_ROLES,
        "hidden": sorted(int(k) for k in hidden),
        "created_by": created_by,
        "used_at": None,
        "used_by": None,
        "revoked_at": None,
    }
    with _lock:
        invites = load()
        invites.append(inv)
        save(invites)
    return inv


def find(token):
    """(invite, None) for a usable token, else (None, reason) with reason 'unknown', 'used', 'revoked' or 'expired'."""
    if not token or not isinstance(token, str):
        return None, "unknown"
    for inv in load():
        if hmac.compare_digest(inv["token"].encode(), token.encode()):
            state = status(inv)
            return (inv, None) if state == "active" else (None, state)
    return None, "unknown"


def revoke(invite_id):
    with _lock:
        invites = load()
        for inv in invites:
            if inv["id"] == invite_id and status(inv) == "active":
                inv["revoked_at"] = time.time()
                save(invites)
                return True
    return False


def mark_used(token, username):
    with _lock:
        invites = load()
        for inv in invites:
            if inv["token"] == token and status(inv) == "active":
                inv["used_at"] = time.time()
                inv["used_by"] = username
                save(invites)
                return True
    return False


# --------------------------------------------------------------------------- account creation

def create_account(token, name, email, password, password2):
    """Create the invited user. Returns the new ub.User; raises ValueError with a message for the person."""
    from werkzeug.security import generate_password_hash
    from sqlalchemy.exc import IntegrityError
    from .. import ub
    from ..helper import check_email, check_username, valid_password

    name = (name or "").strip()
    email = (email or "").strip()
    if not name or not email or not password:
        raise ValueError("Please fill in every box.")
    if len(name) > 64 or re.search(r"[<>/\\]", name):
        raise ValueError("Usernames can't contain < > / or \\.")
    if password != password2:
        raise ValueError("The two passwords don't match.")
    with _lock:
        inv, reason = find(token)
        if not inv:
            raise ValueError(_REASONS.get(reason, _REASONS["unknown"]))
        try:
            user = ub.User()
            user.name = check_username(name)
            user.email = check_email(email)
            user.password = generate_password_hash(valid_password(password))
        except Exception as ex:
            raise ValueError(str(ex) or "Please check the details and try again.")
        user.role = inv["roles"]
        user.locale = config.config_default_locale
        user.default_language = config.config_default_language
        user.sidebar_view = config.config_default_show
        user.allowed_tags = config.config_allowed_tags
        user.denied_tags = config.config_denied_tags
        user.allowed_column_value = config.config_allowed_column_value
        user.denied_column_value = config.config_denied_column_value
        try:
            ub.session.add(user)
            ub.session.commit()
        except IntegrityError:
            ub.session.rollback()
            raise ValueError("That username or email address is already in use.")
        except Exception as ex:
            ub.session.rollback()
            log.error("Creating invited user failed: %s", ex)
            raise ValueError("Something went wrong creating your account. Please try again.")
        mark_used(token, user.name)
    if inv["hidden"]:
        try:
            multilib.set_user_hidden(user.id, inv["hidden"])
        except Exception as ex:
            log.error("Couldn't save library choice for %s: %s", user.name, ex)
    log.info("Invite %s used: account %s created", inv["id"], user.name)
    return user


_REASONS = {
    "unknown": "This invite link isn't valid. Check that the whole link was copied, or ask for a new one.",
    "used": "This invite link has already been used. If that wasn't you, ask for a new one.",
    "revoked": "This invite link was cancelled. Ask for a new one.",
    "expired": "This invite link has expired. Ask for a new one.",
}


# --------------------------------------------------------------------------- views

def _admin_only(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        from ..admin import admin_required
        from ..usermanagement import user_login_required
        return user_login_required(admin_required(f))(*args, **kwargs)
    return wrapper


def register(bp):
    bp.add_url_rule("/blacksmith/invites", "invites", invites_page, methods=["GET", "POST"])
    bp.add_url_rule("/blacksmith/invites/<invite_id>/revoke", "invites_revoke", revoke_view, methods=["POST"])
    bp.add_url_rule("/blacksmith/join/<token>", "join", join, methods=["GET", "POST"])


def local_logins():
    try:
        return config.config_login_type == constants.LOGIN_STANDARD
    except Exception:
        return True


@_admin_only
def invites_page():
    from .libraries_views import _render
    store = multilib.load_store()
    libs = multilib.libraries(store)
    new_id = None
    if request.method == "POST":
        roles = sum(flag for key, flag, _ in PERMISSIONS if request.form.get("perm_" + key))
        chosen = {int(k) for k in request.form.getlist("library") if k.isdigit()}
        hidden = [lib["key"] for lib in libs if lib["key"] not in chosen] if libs else []
        if libs and len(hidden) == len(libs):
            flash("Pick at least one library.", category="error")
        else:
            try:
                days = int(request.form.get("days", DEFAULT_DAYS))
            except ValueError:
                days = DEFAULT_DAYS
            inv = create(request.form.get("label"), days, roles, hidden, current_user.name)
            flash("Invite created. Copy the link below and send it.", category="success")
            return redirect(url_for("blacksmith.invites", new=inv["id"]) + "#invite-" + inv["id"])
    new_id = request.args.get("new")
    invites = sorted(load(), key=lambda i: i["created"], reverse=True)
    names = {lib["key"]: lib["name"] for lib in libs}
    rows = []
    for inv in invites:
        rows.append(dict(inv, state=status(inv),
                         path=url_for("blacksmith.join", token=inv["token"]),
                         link=url_for("blacksmith.join", token=inv["token"], _external=True),
                         libraries=[names[k] for k in names if k not in inv["hidden"]],
                         perms=[text for _, flag, text in PERMISSIONS if inv["roles"] & flag],
                         expires_text=time.strftime("%b %d, %Y %H:%M", time.localtime(inv["expires"])),
                         used_text=time.strftime("%b %d, %Y", time.localtime(inv["used_at"]))
                         if inv.get("used_at") else ""))
    from .kindle_setup import sender_address
    return _render("blacksmith_invites.html", title="Invite someone", page="blacksmith_invites",
                   libs=libs, permissions=PERMISSIONS, expiry_choices=EXPIRY_CHOICES, default_days=DEFAULT_DAYS,
                   active=[r for r in rows if r["state"] == "active"],
                   finished=[r for r in rows if r["state"] != "active"],
                   new_id=new_id, local_logins=local_logins(),
                   mail_ready=config.get_mail_server_configured(), sender=sender_address())


@_admin_only
def revoke_view(invite_id):
    if revoke(invite_id):
        flash("Invite cancelled. That link no longer works.", category="success")
    return redirect(url_for("blacksmith.invites"))


def join(token):
    from .libraries_views import _render
    inv, reason = find(token)
    signed_in = current_user.is_authenticated and not current_user.is_anonymous
    error = None
    form = {"name": "", "email": ""}
    if inv and not signed_in and local_logins() and request.method == "POST":
        form = {"name": request.form.get("name", ""), "email": request.form.get("email", "")}
        try:
            user = create_account(token, form["name"], form["email"],
                                  request.form.get("password", ""), request.form.get("password2", ""))
        except ValueError as ex:
            error = str(ex)
            inv, reason = find(token)
        else:
            from ..cw_login import login_user
            login_user(user, remember=True)
            return redirect(url_for("blacksmith.kindle_setup", welcome=1))
    response = _render("blacksmith_join.html", title="You're invited", page="blacksmith_join",
                       invite=inv, reason=_REASONS.get(reason) if reason else None, signed_in=signed_in,
                       local_logins=local_logins(), error=error, form=form, token=token)
    return response, (200 if inv else 410)


# --------------------------------------------------------------------------- admin page button

_ADMIN_ANCHOR = re.compile(r'(<a class="btn btn-outline-secondary w-100" id="admin_new_user"[^>]*>.*?</a>\s*</div>)', re.S)
_ADMIN_BUTTON = ('\n        <div class="col">\n          <a class="btn btn-outline-secondary w-100" id="blacksmith_invite" '
                 'href="%s"><span class="bi bi-envelope-paper me-2" aria-hidden="true"></span>Invite Someone</a>\n        </div>')


def after_request(response):
    if request.endpoint != "admin.admin" or response.direct_passthrough or response.mimetype != "text/html" \
            or not response.is_sequence:
        return response
    try:
        html = response.get_data(as_text=True)
        if 'id="blacksmith_invite"' not in html:
            new = _ADMIN_ANCHOR.sub(lambda m: m.group(1) + _ADMIN_BUTTON % escape(url_for("blacksmith.invites")),
                                    html, count=1)
            if new is not html:
                response.set_data(new)
    except Exception as ex:
        log.debug("Invite button skipped: %s", ex)
    return response
