# -*- coding: utf-8 -*-
"""Asking a user to choose a new password."""

import os
import re

from cps import db
from cps.blacksmith import force_password as fp

HERE = os.path.dirname(db.__file__)


class _User:
    is_authenticated = True
    is_anonymous = False

    def __init__(self, flagged):
        self.view_settings = {'blacksmith': {'must_change_password': flagged}}


def test_redirect_rules(monkeypatch):
    monkeypatch.setattr(fp, '_standard_login', lambda: True)
    flagged, normal = _User(True), _User(False)
    assert fp.must_redirect('web.index', flagged)
    assert fp.must_redirect('admin.admin', flagged)
    assert not fp.must_redirect('web.index', normal)
    for allowed in ('blacksmith.change_password', 'web.logout', 'static', 'opds.feed_index', 'kobo.HandleSyncRequest', None):
        assert not fp.must_redirect(allowed, flagged)
    anon = _User(True)
    anon.is_anonymous = True
    assert not fp.must_redirect('web.index', anon)
    monkeypatch.setattr(fp, '_standard_login', lambda: False)   # LDAP / reverse-proxy logins: not ours to manage
    assert not fp.must_redirect('web.index', flagged)


def test_is_flagged_handles_missing_settings():
    u = _User(False)
    u.view_settings = None
    assert not fp.is_flagged(u)
    u.view_settings = {}
    assert not fp.is_flagged(u)


def test_user_edit_markup_still_matches():
    page = open(os.path.join(HERE, 'themes', 'standard', 'templates', 'user_edit.html'), encoding='utf-8').read()
    sample = re.sub(r"\{\{[^}]*\}\}", "x", page)
    sample = re.sub(r"\{%[^%]*%\}", "", sample)
    assert fp._PASSWORD_GROUP.search(sample)
