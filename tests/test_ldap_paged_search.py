"""A failed page of an AD search must raise, never return a short list (OPS-1).

The full sync deactivates every AD user it didn't see, and the UID seed
locks only the UIDs it saw: a silently truncated search deactivates people
or hands out a UID that is already taken.
"""

import pytest

from not_dot_net.backend.auth import ldap as ldap_module
from not_dot_net.backend.auth.ldap import LdapModifyError

PAGING_OID = "1.2.840.113556.1.4.319"


class _Conn:
    """One page per search() call; a page given as None fails like a busy DC."""

    def __init__(self, pages):
        self._pages = pages
        self._call = 0
        self.entries: list = []
        self.result: dict = {}

    def search(self, *args, **kwargs):
        page = self._pages[self._call]
        self._call += 1
        if page is None:
            self.entries = []
            self.result = {"result": 51, "description": "busy", "message": "", "controls": {}}
            return False
        more = self._call < len(self._pages)
        self.entries = page
        self.result = {"result": 0, "description": "success",
                       "controls": {PAGING_OID: {"value": {"cookie": b"next" if more else b""}}}}
        return bool(page)

    def unbind(self):
        pass


class _Cfg:
    base_dn = "dc=example,dc=com"
    user_filter = ""


def _bind_to(monkeypatch, fn, conn):
    monkeypatch.setitem(ldap_module._search_all_user_entries.__globals__, "_ldap_bind", lambda *a, **k: conn)
    monkeypatch.setitem(fn.__globals__, "get_ldap_connect", lambda: (lambda *a, **k: conn))


def test_full_sync_search_raises_when_a_later_page_fails(monkeypatch):
    _bind_to(monkeypatch, ldap_module._search_all_user_entries, _Conn([["a"] * 500, None]))
    with pytest.raises(LdapModifyError):
        ldap_module._search_all_user_entries(_Cfg(), "admin", "pw")


def test_full_sync_search_returns_every_page(monkeypatch):
    _bind_to(monkeypatch, ldap_module._search_all_user_entries, _Conn([["a"] * 500, ["b"] * 3]))
    assert len(ldap_module._search_all_user_entries(_Cfg(), "admin", "pw")) == 503


def test_an_empty_successful_search_is_not_an_error(monkeypatch):
    _bind_to(monkeypatch, ldap_module._search_all_user_entries, _Conn([[]]))
    assert ldap_module._search_all_user_entries(_Cfg(), "admin", "pw") == []


def test_uid_seed_search_raises_when_a_later_page_fails(monkeypatch):
    from not_dot_net.backend import uid_allocator

    _bind_to(monkeypatch, uid_allocator._search_ad_uids, _Conn([["a"] * 500, None]))
    with pytest.raises(LdapModifyError):
        uid_allocator._search_ad_uids(_Cfg(), "admin", "pw")
