"""Probe targets for k8s (review 2026-12-14, OPS-4): the only one was `/`,
which renders the whole shell and says nothing about the database."""

import asyncio


async def test_healthz_answers_while_the_mail_worker_runs(user):
    response = await user.http_client.get("/healthz")
    assert response.status_code == 200


async def test_healthz_fails_once_the_mail_worker_has_died(user, monkeypatch):
    """A restart is what brings the worker back, so liveness must fail."""
    from not_dot_net.backend import mail_outbox

    async def crash():
        raise RuntimeError("boom")

    dead = asyncio.ensure_future(crash())
    await asyncio.sleep(0)
    monkeypatch.setattr(mail_outbox, "_worker", dead)

    response = await user.http_client.get("/healthz")
    assert response.status_code == 503


async def test_readyz_checks_the_database(user):
    response = await user.http_client.get("/readyz")
    assert response.status_code == 200


async def test_readyz_fails_when_the_database_does(user, monkeypatch):
    from not_dot_net.frontend import health

    class Broken:
        async def __aenter__(self):
            raise ConnectionRefusedError("db down")

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(health, "session_scope", lambda: Broken())
    response = await user.http_client.get("/readyz")
    assert response.status_code == 503
