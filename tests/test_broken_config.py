"""A stored setting that no longer fits its schema (review 2026-12-14, OPS-13):
the app started fine and every page reading that section then raised."""

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.ad_account_config import ad_account_config
from not_dot_net.backend.app_config import AppSetting, broken_sections, invalidate_config_cache
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.operations import operations_status


async def _store_invalid_ad_accounts():
    async with session_scope() as session:
        session.add(AppSetting(key=ad_account_config.prefix, value={"uid_min": "not a number"}))
        await session.commit()
    invalidate_config_cache()


async def test_a_section_that_no_longer_validates_is_named():
    await _store_invalid_ad_accounts()
    assert [s.prefix for s in await broken_sections()] == [ad_account_config.prefix]


async def test_the_operations_status_survives_it_and_reports_it():
    await _store_invalid_ad_accounts()
    status = await operations_status(app_dev_mode=False)
    assert status.broken_settings == [ad_account_config.label]
    assert status.problems >= 1


async def test_the_operations_panel_shows_it(user: UiUser):
    from not_dot_net.frontend.operations import render
    await _store_invalid_ad_accounts()

    @ui.page("/_ops_broken")
    def _page():
        render()

    await user.open("/_ops_broken")
    await user.should_see(ad_account_config.label)
