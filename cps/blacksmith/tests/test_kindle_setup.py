# -*- coding: utf-8 -*-
"""Guided Send to Kindle setup."""

import os
import re

from cps import db
from cps.blacksmith import kindle_setup

HERE = os.path.dirname(db.__file__)


def test_sender_address(monkeypatch):
    class Config:
        mail_server_type = 0
        mail_from = 'Calibre-Blacksmith <books@example.com>'
        mail_gmail_token = {}
    monkeypatch.setattr(kindle_setup, 'config', Config())
    assert kindle_setup.sender_address() == 'books@example.com'
    Config.mail_from = 'plain@example.com'
    assert kindle_setup.sender_address() == 'plain@example.com'
    Config.mail_server_type = 1
    Config.mail_gmail_token = {'email': 'me@gmail.com'}
    assert kindle_setup.sender_address() == 'me@gmail.com'


def test_upstream_markup_still_matches():
    layout = open(os.path.join(HERE, 'themes', 'standard', 'templates', 'layout.html'), encoding='utf-8').read()
    assert kindle_setup._CONTENT_START in layout
    detail = open(os.path.join(HERE, 'themes', 'standard', 'templates', 'detail.html'), encoding='utf-8').read()
    sample = re.sub(r"\{\{[^}]*\}\}", "x", detail)
    assert kindle_setup._DETAIL_GROUP.search(sample)
    assert '{% if current_user.kindle_mail and entry.email_share_list %}' in detail
    assert 'id="sendbtn"' in detail


def test_welcome_epub_is_valid():
    import io
    import zipfile
    from lxml import etree
    data = kindle_setup.build_welcome_epub('Welcome to <Books> & more')
    z = zipfile.ZipFile(io.BytesIO(data))
    first = z.infolist()[0]
    assert first.filename == 'mimetype' and first.compress_type == zipfile.ZIP_STORED
    assert z.read('mimetype') == b'application/epub+zip'
    for name in z.namelist():
        if name.endswith(('.xml', '.opf', '.xhtml', '.ncx')):
            etree.fromstring(z.read(name))  # well-formed
    opf = z.read('OEBPS/content.opf').decode()
    assert 'Welcome to &lt;Books&gt; &amp; more' in opf


class _User:
    is_authenticated = True
    is_anonymous = False

    def __init__(self, kindle='me@kindle.com', ack=None):
        self.kindle_mail = kindle
        self.props = {'blacksmith': {'kindle_sender_ack': ack}} if ack else {}

    def role_download(self):
        return True

    def get_view_property(self, page, prop):
        return self.props.get(page, {}).get(prop)

    def set_view_property(self, page, prop, value):
        self.props.setdefault(page, {})[prop] = value


def _setup(monkeypatch, tmp_path, user, sender):
    class Config:
        mail_server_type = 0
        mail_from = sender
        mail_gmail_token = {}

        @staticmethod
        def get_mail_server_configured():
            return True
    monkeypatch.setattr(kindle_setup, 'config', Config())
    monkeypatch.setattr(kindle_setup, 'current_user', user)
    monkeypatch.setattr(kindle_setup, '_state_path', lambda: str(tmp_path / 'kindle.json'))
    return Config


def test_sender_change_banner_logic(monkeypatch, tmp_path):
    old = _User()  # set up before tracking existed: no per-person record
    cfg = _setup(monkeypatch, tmp_path, old, 'old@example.com')
    assert not kindle_setup.sender_changed()          # first address seen becomes the baseline
    cfg.mail_from = 'Books <books@example.cc>'
    assert kindle_setup.sender_changed()              # address changed: ask to approve
    kindle_setup.mark_sender_approved()
    assert not kindle_setup.sender_changed()
    cfg.mail_from = 'BOOKS@example.cc'
    assert not kindle_setup.sender_changed()          # case doesn't matter

    nokindle = _User(kindle='')
    monkeypatch.setattr(kindle_setup, 'current_user', nokindle)
    assert not kindle_setup.sender_changed()          # no Kindle saved: the setup banner handles it

    fresh = _User(ack='books@example.cc')
    monkeypatch.setattr(kindle_setup, 'current_user', fresh)
    assert not kindle_setup.sender_changed()
