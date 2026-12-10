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
* a "Set up Send to Kindle" button on book pages where the Send button would be;
* a "Send me a test" button that mails a tiny welcome book, to check Amazon accepts it;
* a banner when the library's sending address changes, asking people who already set up
  their Kindle to approve the new address at Amazon (until they say they have).
"""

import io
import json
import os
import re
import threading
import time
import zipfile
from email.utils import parseaddr
from xml.sax.saxutils import escape as xml_escape
from functools import wraps

from flask import flash, redirect, request, url_for
from markupsafe import escape

from .. import config, logger
from ..cw_login import current_user

log = logger.create()

VIEW_PAGE = "blacksmith"
DISMISS_PROP = "kindle_setup_dismissed"
ACK_PROP = "kindle_sender_ack"  # the sending address this person has approved at Amazon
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


# --------------------------------------------------------------------------- sending address changes

def _state_path():
    from .multilib import STATE_DIR
    return os.path.join(STATE_DIR, "kindle.json")


_state_lock = threading.Lock()


def baseline_sender(current):
    """The address everyone is assumed to have approved before this was tracked per person.

    Recorded the first time a sending address is seen, so people who set up their Kindle
    before this feature existed only get the banner once the address actually changes.
    """
    with _state_lock:
        path = _state_path()
        try:
            with open(path, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not state.get("baseline_sender") and current:
            state["baseline_sender"] = current
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(state, f)
                os.replace(path + ".tmp", path)
            except OSError as ex:
                log.debug("Couldn't record sending address: %s", ex)
        return state.get("baseline_sender") or ""


def approved_sender():
    try:
        prop = current_user.get_view_property(VIEW_PAGE, ACK_PROP)
    except Exception:
        prop = None
    return prop or baseline_sender(sender_address())


def mark_sender_approved():
    try:
        current_user.set_view_property(VIEW_PAGE, ACK_PROP, sender_address())
    except Exception as ex:
        log.debug("Couldn't save approved address: %s", ex)


def sender_changed():
    """True if this person has a Kindle address saved but hasn't approved the current sending address."""
    try:
        if not (current_user.is_authenticated and not current_user.is_anonymous and current_user.role_download()
                and (current_user.kindle_mail or "").strip()):
            return False
        current = sender_address()
        if not current or not config.get_mail_server_configured():
            return False
        return approved_sender().lower() != current.lower()
    except Exception:
        return False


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
    bp.add_url_rule("/blacksmith/kindle-setup/approved", "kindle_setup_approved", approved, methods=["POST"])
    bp.add_url_rule("/blacksmith/kindle-setup/test", "kindle_setup_test", send_test, methods=["POST"])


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
            mark_sender_approved()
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
                   welcome=bool(request.args.get("welcome")), changed=sender_changed(),
                   looks_like_kindle=not current or any(d in current.lower() for d in KINDLE_DOMAINS))


@user_login_required
def dismiss():
    try:
        current_user.set_view_property(VIEW_PAGE, DISMISS_PROP, True)
    except Exception as ex:
        log.debug("Couldn't save banner dismissal: %s", ex)
    return redirect(request.referrer or url_for("web.index"))


@user_login_required
def approved():
    from .. import ub
    mark_sender_approved()
    ub.session_commit()
    flash("Thanks! Books will keep arriving on your Kindle.", category="success")
    return redirect(_safe_next() or url_for("web.index"))


def _safe_next():
    target = request.form.get("next") or ""
    return target if target.startswith("/") and not target.startswith("//") else ""


@user_login_required
def send_test():
    kindle = (current_user.kindle_mail or "").strip()
    if not kindle:
        flash("Save your Kindle's address first.", category="error")
    elif not config.get_mail_server_configured():
        flash("Sending isn't set up on this server yet.", category="error")
    else:
        try:
            queue_test_email(kindle, current_user.name)
            flash('Test sent. In a few minutes "%s" should appear on your Kindle. If it doesn\'t, check step 2.'
                  % welcome_title(), category="success")
        except Exception as ex:
            log.error("Test email failed: %s", ex)
            flash("Couldn't send the test: %s" % ex, category="error")
    return redirect(url_for("blacksmith.kindle_setup"))


def welcome_title():
    return "Welcome to %s" % (config.config_calibre_web_title or "Calibre-Blacksmith")


def build_welcome_epub(title):
    """A one-page EPUB used to check that Amazon accepts books from this library."""
    t = xml_escape(title)
    body = ("<p>If you can read this on your Kindle, Send to Kindle is working.</p>"
            "<p>Open any book in the library and tap <b>Send to eReader</b>. "
            "It usually arrives within a few minutes.</p>")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="uid">urn:calibre-blacksmith:welcome:%s</dc:identifier>'
           '<dc:title>%s</dc:title><dc:creator>Calibre-Blacksmith</dc:creator><dc:language>en</dc:language>'
           '<meta property="dcterms:modified">%s</meta></metadata>'
           '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
           '<item id="p1" href="welcome.xhtml" media-type="application/xhtml+xml"/></manifest>'
           '<spine toc="ncx"><itemref idref="p1"/></spine></package>') % (int(time.time()), t, stamp)
    page = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">'
            '<head><title>%s</title></head><body>%s</body></html>')
    ncx = ('<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
           '<head><meta name="dtb:uid" content="welcome"/></head><docTitle><text>%s</text></docTitle>'
           '<navMap><navPoint id="n1" playOrder="1"><navLabel><text>%s</text></navLabel>'
           '<content src="welcome.xhtml"/></navPoint></navMap></ncx>') % (t, t)
    container = ('<?xml version="1.0"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 '</rootfiles></container>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", page % (t, '<nav epub:type="toc"><ol><li><a href="welcome.xhtml">%s</a></li>'
                                                '</ol></nav>' % t), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/welcome.xhtml", page % (t, "<h1>%s</h1>%s" % (t, body)), compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def queue_test_email(recipients, user_name):
    from ..services.worker import WorkerThread
    from ..tasks.mail import TaskEmail

    title = welcome_title()
    data = build_welcome_epub(title)

    class TaskWelcomeEmail(TaskEmail):
        def _get_attachment(self, book_path, filename):
            return data

        @property
        def name(self):
            return "Test email"

    name = re.sub(r'[\\/:*?"<>|]+', "", title).strip() + ".epub"
    for address in recipients.split(","):
        address = address.strip()
        if address:
            WorkerThread.add(user_name, TaskWelcomeEmail("Send to eReader", "", name, config.get_mail_settings(),
                                                         address, "Test book to " + address,
                                                         "This is a test from your book library.", 0))


# --------------------------------------------------------------------------- page decorations

_BANNER = """<div class="alert alert-info d-flex flex-wrap align-items-center gap-2 blacksmith-kindle-banner" role="status">
  <i class="bi bi-send" aria-hidden="true"></i>
  <span class="flex-grow-1">Want books sent straight to your Kindle? It takes about two minutes to set up.</span>
  <a class="btn btn-primary btn-sm" href="%s">Set up Send to Kindle</a>
  <a class="btn btn-default btn-sm" href="%s">Not now</a>
</div>
"""
_CHANGED_BANNER = """<div class="alert alert-warning blacksmith-sender-banner" role="status">
  <div class="d-flex flex-wrap align-items-center gap-2">
    <i class="bi bi-envelope-exclamation" aria-hidden="true"></i>
    <span class="flex-grow-1">This library now sends books from <strong>%(sender)s</strong>. Add it to your Amazon
      approved list, or books sent to your Kindle won't arrive.</span>
  </div>
  <div class="d-flex flex-wrap gap-2 mt-2">
    <button type="button" class="btn btn-default btn-sm" onclick="var a=this.dataset.addr;(navigator.clipboard?navigator.clipboard.writeText(a):Promise.reject()).catch(function(){});this.textContent='Copied';" data-addr="%(sender)s">Copy address</button>
    <a class="btn btn-default btn-sm" href="%(guide)s">Show me how</a>
    <form method="post" action="%(approved)s" class="d-inline m-0">
      <input type="hidden" name="csrf_token" value="%(csrf)s">
      <input type="hidden" name="next" value="%(next)s">
      <button type="submit" class="btn btn-primary btn-sm">I've added it</button>
    </form>
  </div>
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
    setup = needs_setup()
    changed = not setup and sender_changed()
    if not setup and not changed:
        return response
    try:
        html = response.get_data(as_text=True)
        new = html
        setup_url = url_for("blacksmith.kindle_setup")
        if changed:
            if _CONTENT_START in new and "blacksmith-sender-banner" not in new:
                from flask_wtf.csrf import generate_csrf
                banner = _CHANGED_BANNER % dict(sender=escape(sender_address()), guide=escape(setup_url + "#approve"),
                                                approved=escape(url_for("blacksmith.kindle_setup_approved")),
                                                csrf=escape(generate_csrf()), next=escape(request.full_path.rstrip("?")))
                new = new.replace(_CONTENT_START, _CONTENT_START + "\n" + banner, 1)
        elif request.endpoint == "web.show_book":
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
