"""Blocking directory calls can't hold threads forever (review 2026-12-14, OPS-9)."""

import pytest

from not_dot_net.backend.auth import ldap


def test_ldap_connections_time_out_on_reads(monkeypatch):
    """A DC that accepts the connection and never answers held a worker thread for good."""
    seen = {}

    class Stop(Exception):
        pass

    def fake_connection(server, **kwargs):
        seen.update(kwargs)
        raise Stop

    monkeypatch.setattr(ldap, "Connection", fake_connection)
    with pytest.raises(Stop):
        ldap.default_ldap_connect(ldap.LdapConfig(url="ldap://dc.test", domain="test"), "alice", "pw")
    assert seen.get("receive_timeout") == ldap.RECEIVE_TIMEOUT_S


async def test_password_changes_run_in_their_own_threads(user, monkeypatch):
    """impacket's kpasswd sets no socket timeout: hung changes must not starve logins."""
    import sys
    import threading
    page = sys.modules["not_dot_net.frontend.change_password"]
    names = []
    monkeypatch.setattr(page, "change_own_password", lambda *a, **k: names.append(threading.current_thread().name))

    await page._change("alice", "Old!Pass1", "New!Pass2", None, "129.104.1.7")

    assert names and names[0].startswith("password-change")
