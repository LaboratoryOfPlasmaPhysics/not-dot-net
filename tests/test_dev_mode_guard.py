"""Dev mode (no DATABASE_URL: admin/admin, open CORS) only on loopback
(review 2026-12-14, SR-9): a container started without DATABASE_URL served it
to the whole network."""

import pytest

from not_dot_net.app import refuse_dev_mode_on_network


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "129.104.27.5", "intranet.lab"])
def test_dev_mode_refuses_network_addresses(host, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        refuse_dev_mode_on_network(host)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_dev_mode_runs_on_loopback(host, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    refuse_dev_mode_on_network(host)


def test_production_listens_anywhere(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://db/x")
    refuse_dev_mode_on_network("0.0.0.0")
