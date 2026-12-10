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
