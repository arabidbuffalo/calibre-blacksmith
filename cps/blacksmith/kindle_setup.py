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

"""A guided "Set up Send to Kindle" page for people who haven't saved a Kindle address yet.

calibre-web hides the Send button until a user has an eReader address, so new users
never find the feature. This adds:

* a guide at /blacksmith/kindle-setup: find your Kindle address, approve this
  server's sending address at Amazon (shown with a Copy button), save your address;
* a banner on the home page (until an address is saved or the banner is dismissed);
* a "Set up Send to Kindle" button on book pages where the Send button would be.
"""

import re
from email.utils import parseaddr
from functools import wraps

from flask import flash, redirect, request, url_for
from markupsafe import escape

from .. import config, logger
from ..cw_login import current_user

log = logger.create()

VIEW_PAGE = "blacksmith"
DISMISS_PROP = "kindle_setup_dismissed"
KINDLE_DOMAINS = ("@kindle.com", "@kindle.cn", "@free.kindle.com", "@free.kindle.cn")


def user_login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        from ..usermanagement import user_login_required as required
        return required(f)(*args, **kwargs)
    return wrapper


def sender_address():
    """The address books are sent from, which people must approve at Amazon."""
    try:
        if config.mail_server_type == 1:
            return (config.mail_gmail_token or {}).get("email") or ""
        return parseaddr(config.mail_from or "")[1]
    except Exception:
        return ""


def needs_setup():
    try:
        return (current_user.is_authenticated and not current_user.is_anonymous
                and current_user.role_download() and not (current_user.kindle_mail or "").strip())
    except Exception:
        return False


def dismissed():
    try:
        return bool(current_user.get_view_property(VIEW_PAGE, DISMISS_PROP))
    except Exception:
        return False


def register(bp):
    bp.add_url_rule("/blacksmith/kindle-setup", "kindle_setup", setup_page, methods=["GET", "POST"])
    bp.add_url_rule("/blacksmith/kindle-setup/dismiss", "kindle_setup_dismiss", dismiss)


@user_login_required
def setup_page():
    from .libraries_views import _render
    error = None
    entered = ""
    if request.method == "POST":
        entered = (request.form.get("kindle_mail") or "").strip()
        try:
            from .. import ub
            from ..helper import valid_email
            if not entered:
                raise ValueError("Enter your Kindle's email address.")
            current_user.kindle_mail = valid_email(entered)
            ub.session_commit()
            flash("Saved. You can now send books to your Kindle from any book's page.", category="success")
            return redirect(url_for("blacksmith.kindle_setup", done=1))
        except Exception as ex:
            error = str(ex) or "That doesn't look like an email address."
    current = (current_user.kindle_mail or "").strip()
    return _render("blacksmith_kindle_setup.html", title="Set up Send to Kindle", page="blacksmith_kindle_setup",
                   sender=sender_address(), mail_ready=config.get_mail_server_configured(),
                   current=current, entered=entered or current, error=error,
                   done=bool(request.args.get("done")) or bool(current),
                   looks_like_kindle=not current or any(d in current.lower() for d in KINDLE_DOMAINS))


@user_login_required
def dismiss():
    try:
        current_user.set_view_property(VIEW_PAGE, DISMISS_PROP, True)
    except Exception as ex:
        log.debug("Couldn't save banner dismissal: %s", ex)
    return redirect(request.referrer or url_for("web.index"))


# --------------------------------------------------------------------------- page decorations

_BANNER = """<div class="alert alert-info d-flex flex-wrap align-items-center gap-2 blacksmith-kindle-banner" role="status">
  <i class="bi bi-send" aria-hidden="true"></i>
  <span class="flex-grow-1">Want books sent straight to your Kindle? It takes about two minutes to set up.</span>
  <a class="btn btn-primary btn-sm" href="%s">Set up Send to Kindle</a>
  <a class="btn btn-default btn-sm" href="%s">Not now</a>
</div>
"""
_DETAIL_BUTTON = ('<a id="blacksmith_kindle_setup" class="btn btn-primary" href="%s">'
                  '<span class="bi bi-send"></span> Set up Send to Kindle</a>\n')
_CONTENT_START = '<div class="col-12 col-md-10 page-content">'
_DETAIL_GROUP = re.compile(r'(<div class="d-flex flex-wrap gap-1" role="group" aria-label="Download, send to eReader, '
                           r'reading">)')


def after_request(response):
    if response.direct_passthrough or response.mimetype != "text/html" or not response.is_sequence:
        return response
    if request.endpoint not in ("web.index", "web.books_list", "web.show_book"):
        return response
    if not needs_setup():
        return response
    try:
        html = response.get_data(as_text=True)
        new = html
        setup_url = url_for("blacksmith.kindle_setup")
        if request.endpoint == "web.show_book":
            if 'id="sendbtn' not in new and 'id="blacksmith_kindle_setup"' not in new:
                new = _DETAIL_GROUP.sub(lambda m: m.group(1) + "\n" + _DETAIL_BUTTON % escape(setup_url), new, count=1)
        elif not dismissed() and _CONTENT_START in new and "blacksmith-kindle-banner" not in new \
                and (request.endpoint == "web.index" or (request.view_args or {}).get("data") == "newest"):
            banner = _BANNER % (escape(setup_url), escape(url_for("blacksmith.kindle_setup_dismiss")))
            new = new.replace(_CONTENT_START, _CONTENT_START + "\n" + banner, 1)
        if new is not html:
            response.set_data(new)
    except Exception as ex:
        log.debug("Kindle setup decorations skipped: %s", ex)
    return response
