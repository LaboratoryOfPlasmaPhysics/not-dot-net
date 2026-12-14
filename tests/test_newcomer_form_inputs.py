"""Newcomer form inputs must never drop what the person gave (review 2026-12-14).

UX-1: the browser refuses a too-big or wrong-type file before the server sees
it, and nothing told the newcomer. UX-2: an address the map search doesn't
know was never kept as the value, so it saved as null.
"""

import asyncio

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.frontend import workflow_step
from tests.test_workflow_detail_download import _open_as
from tests.test_workflow_detail_form_uploads import (
    _create_plain_user, _make_admin, _request_at_newcomer_info,
)


async def _open_newcomer_step(user: UiUser, suffix: str):
    admin = await _make_admin(f"admin-{suffix}@test.com")
    req = await _request_at_newcomer_info(admin)
    newcomer = await _create_plain_user("newcomer@example.com")
    await _open_as(user, newcomer, f"/workflow/request/{req.id}")
    await user.should_see("Save draft")


async def test_a_refused_file_tells_the_newcomer_why(user: UiUser):
    await _open_newcomer_step(user, "ux1")
    user.find(ui.upload).trigger("rejected", [{"failedPropValidation": "max-file-size"}])
    await user.should_see("MB")


async def _no_match(query):
    return []


def _address_select(user: UiUser) -> ui.select:
    return next(s for s in user.find(ui.select).elements
                if str(s.props.get("label", "")).startswith("Address"))


async def test_an_address_the_search_does_not_know_is_kept(user: UiUser, monkeypatch):
    monkeypatch.setitem(workflow_step._render_field.__globals__, "_nominatim_search", _no_match)
    await _open_newcomer_step(user, "ux2")
    address = _address_select(user)

    typed = "Chemin des Lilas 4, Hameau Inconnu"
    await _fire(user, address, "input-value", typed)
    await _fire(user, address, "blur", typed)

    assert address.value == typed


async def test_a_quick_tab_out_keeps_the_address(user: UiUser, monkeypatch):
    """The typed text reaches the server debounced; leaving the field first must not lose it."""
    monkeypatch.setitem(workflow_step._render_field.__globals__, "_nominatim_search", _no_match)
    await _open_newcomer_step(user, "ux2b")
    address = _address_select(user)

    await _fire(user, address, "blur", "Rue Inconnue 9")

    assert address.value == "Rue Inconnue 9"


async def test_late_search_results_do_not_erase_the_kept_address(user: UiUser, monkeypatch):
    """The debounced search can answer after the person left the field."""
    async def other_place(query):
        return [{"display_name": "Somewhere Else, France", "lat": 48.0, "lon": 2.0}]
    monkeypatch.setitem(workflow_step._render_field.__globals__, "_nominatim_search", other_place)
    await _open_newcomer_step(user, "ux2d")
    address = _address_select(user)

    await _fire(user, address, "blur", "Rue Inconnue 9")
    await _fire(user, address, "input-value", "Rue Inconnue 9")

    assert address.value == "Rue Inconnue 9"


async def test_leaving_an_untouched_address_changes_nothing(user: UiUser):
    await _open_newcomer_step(user, "ux2c")
    address = _address_select(user)

    await _fire(user, address, "blur", "")

    assert address.value is None


async def _fire(user: UiUser, element, event: str, args):
    from nicegui.testing.user_interaction import UserInteraction
    UserInteraction(user, {element}, None).trigger(event, args)
    for _ in range(5):
        await asyncio.sleep(0)
