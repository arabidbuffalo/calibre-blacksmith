# -*- coding: utf-8 -*-
"""One-time invite links."""

import os
import re
import time

import pytest

from cps import constants, db
from cps.blacksmith import invites

HERE = os.path.dirname(db.__file__)


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(invites, 'INVITES_PATH', str(tmp_path / 'invites.json'))
    monkeypatch.setattr(invites.multilib, 'STATE_DIR', str(tmp_path))
    return tmp_path


def test_create_find_use():
    inv = invites.create('Reader', 7, invites.DEFAULT_ROLES, [1])
    assert len(inv['token']) >= 32
    found, reason = invites.find(inv['token'])
    assert found['id'] == inv['id'] and reason is None
    assert invites.find('nope') == (None, 'unknown')
    assert invites.find(None) == (None, 'unknown')
    assert invites.mark_used(inv['token'], 'reader')
    assert invites.find(inv['token']) == (None, 'used')
    assert not invites.mark_used(inv['token'], 'someone-else')   # one use only
    assert invites.load()[0]['used_by'] == 'reader'


def test_revoke_and_expiry(monkeypatch):
    a = invites.create('A')
    b = invites.create('B', days=1)
    assert invites.revoke(a['id'])
    assert invites.find(a['token']) == (None, 'revoked')
    real = time.time
    monkeypatch.setattr(invites.time, 'time', lambda: real() + 2 * 86400)
    assert invites.find(b['token']) == (None, 'expired')
    # finished invites are dropped from the list after a while
    monkeypatch.setattr(invites.time, 'time', lambda: real() + 40 * 86400)
    assert invites.load() == []


def test_admin_rights_never_granted():
    inv = invites.create('X', roles=constants.ROLE_ADMIN | constants.ROLE_DOWNLOAD | constants.ROLE_DELETE_BOOKS)
    assert inv['roles'] == constants.ROLE_DOWNLOAD
    assert invites.create('Y', days=999)['expires'] - time.time() < invites.DEFAULT_DAYS * 86400 + 5


def test_store_is_private(store):
    invites.create('Reader')
    assert oct(os.stat(store / 'invites.json').st_mode & 0o777) == '0o600'


def test_admin_page_markup_still_matches():
    admin = open(os.path.join(HERE, 'themes', 'standard', 'templates', 'admin.html'), encoding='utf-8').read()
    sample = re.sub(r"\{\{[^}]*\}\}", "x", admin)
    assert invites._ADMIN_ANCHOR.search(sample)
