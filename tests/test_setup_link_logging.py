"""The first-run setup link is logged once at startup, not on every bad visit
(review 2026-12-14, SR-5): logs are shipped to the lab's log store, and anyone
hitting /setup could fill them with fresh copies of the link."""

import inspect
import logging

from not_dot_net.frontend import setup_wizard


async def test_the_link_is_announced_while_no_superuser_exists(caplog):
    with caplog.at_level(logging.WARNING, logger=setup_wizard.logger.name):
        await setup_wizard.announce_setup_link()
    assert setup_wizard.setup_token() in caplog.text


async def test_the_link_is_not_announced_once_a_superuser_exists(caplog):
    from tests.test_auth_endpoints import _create_user_via_manager
    from not_dot_net.backend.db import User, session_scope
    person = await _create_user_via_manager("root@test.com", "Password1!")
    async with session_scope() as session:
        (await session.get(User, person.id)).is_superuser = True
        await session.commit()

    with caplog.at_level(logging.WARNING, logger=setup_wizard.logger.name):
        await setup_wizard.announce_setup_link()
    assert setup_wizard.setup_token() not in caplog.text


def test_a_bad_visit_does_not_log_the_link():
    assert "_SETUP_TOKEN" not in inspect.getsource(setup_wizard.setup)
