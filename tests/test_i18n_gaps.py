"""Small translation gaps (review 2026-12-14, UX-20)."""

import re
from datetime import date, timedelta
from pathlib import Path

from not_dot_net.frontend.i18n import TRANSLATIONS, t

FRONTEND = Path(__file__).resolve().parent.parent / "not_dot_net" / "frontend"


def test_every_toast_is_translated():
    literal = re.compile(r'ui\.notify\(f?"[A-Za-z]')
    offenders = [
        f"{path.name}:{n}"
        for path in FRONTEND.glob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if literal.search(line)
    ]
    assert offenders == []


def test_years_on_a_person_card_are_translated():
    from types import SimpleNamespace
    from not_dot_net.frontend.directory import _format_duration
    person = SimpleNamespace(start_date=date.today() - timedelta(days=3 * 365 + 5), end_date=None)
    assert t("years_short", n=3) in _format_duration(person)
    assert {"years_short"} <= TRANSLATIONS["fr"].keys()


def test_the_users_table_shows_role_labels_not_keys():
    from types import SimpleNamespace
    from not_dot_net.backend.db import AuthMethod
    from not_dot_net.frontend.user_management import _user_to_row
    u = SimpleNamespace(id="1", full_name="A", email="a@x", auth_method=AuthMethod.LOCAL, role="director",
                        is_superuser=False, is_active=True, employment_status=None, last_ad_logon=None)
    assert _user_to_row(u, {}, {"director": "Lab director"})["role"] == "Lab director"


def test_french_menus_are_named_as_the_french_menu_says():
    fr = TRANSLATIONS["fr"]
    assert f"{fr['admin']} → {fr['settings']}" in fr["services_none_admin"]


def test_french_puts_a_space_before_the_colon():
    assert TRANSLATIONS["fr"]["requested_by_name"] == "Demandé par : {name}"
