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
