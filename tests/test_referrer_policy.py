"""No page leaks its URL to other sites (review 2026-12-14, SR-7): the
newcomer link lives in the path, and a click on any outgoing link would send
it along in the Referer header."""

from nicegui.testing import User


async def test_responses_keep_urls_to_this_site(user: User):
    response = await user.http_client.get("/workflow/token/00000000-0000-0000-0000-000000000000")
    assert response.headers.get("referrer-policy") == "same-origin"


async def test_an_oversized_upload_is_refused_before_it_is_read(user: User):
    """SR-4: NiceGUI spools the whole body before any size check runs."""
    from not_dot_net.app import upload_ceiling_bytes
    too_big = await upload_ceiling_bytes() + 1
    response = await user.http_client.post(
        "/_nicegui/client/x/upload/1", content=b"", headers={"content-length": str(too_big)},
    )
    assert response.status_code == 413


async def test_the_upload_ceiling_follows_the_configured_limits():
    from not_dot_net.app import upload_ceiling_bytes
    from not_dot_net.backend.workflow_config import workflows_config
    cfg = await workflows_config.get()
    cfg.max_upload_size_mb = 200
    await workflows_config.set(cfg)
    assert await upload_ceiling_bytes() >= 200 * 1024 * 1024


async def test_an_uploader_that_declares_a_larger_maximum_gets_it(user: User, monkeypatch):
    """The admin import takes a 70 MB bundle of old-intranet documents.
    Only that uploader's own declared max_file_size lifts the ceiling."""
    from types import SimpleNamespace
    from nicegui import Client
    from not_dot_net.app import upload_ceiling_bytes
    base = await upload_ceiling_bytes()
    big = SimpleNamespace(props={"max-file-size": base * 4})
    monkeypatch.setitem(Client.instances, "admin-client", SimpleNamespace(elements={7: big}))

    assert await upload_ceiling_bytes("/_nicegui/client/admin-client/upload/7") > base * 4
    assert await upload_ceiling_bytes("/_nicegui/client/other/upload/7") == base
    response = await user.http_client.post(
        "/_nicegui/client/other/upload/7", content=b"", headers={"content-length": str(base * 2)},
    )
    assert response.status_code == 413
