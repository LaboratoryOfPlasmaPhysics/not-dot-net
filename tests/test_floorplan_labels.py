"""The floor plan names itself and its edit mode (review 2026-12-14, UX-18)."""

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.frontend.i18n import t
from tests.test_floorplan_image_route import _image_bytes, _make_admin


async def test_a_single_plan_shows_its_name_and_a_labelled_edit_mode(user: UiUser, monkeypatch, tmp_path):
    from not_dot_net.backend import floorplan_service as fs
    from not_dot_net.backend.floorplan_service import create_floor_plan
    from not_dot_net.frontend.floorplan import render
    monkeypatch.setattr(fs, "FLOORPLAN_ROOT", tmp_path)
    admin = await _make_admin()
    await create_floor_plan("Building 1, ground floor", _image_bytes(), actor=admin)

    @ui.page("/_fp_labels")
    def page():
        render(admin)

    await user.open("/_fp_labels")
    await user.should_see("Building 1, ground floor")
    await user.should_see(t("floorplan_edit_mode"))
