"""The rest of docs/ux-review-2026-12-22-settings.md: S8, S9, S11 to S14, U5 to U8."""

import asyncio

import pytest
from nicegui import ui
from nicegui.testing import User as UiUser

import not_dot_net.backend.auth.ldap as ldap_module
import not_dot_net.backend.mail_outbox as mail_outbox
from not_dot_net.backend.booking_service import create_resource
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.email_templates import DEFAULT_TEMPLATES, MailTemplatesConfig, mail_templates_config
from not_dot_net.backend.mail import MailConfig, mail_config
from not_dot_net.backend.page_service import create_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR, get_permissions
from not_dot_net.backend.roles import RoleDefinition, RolesConfig, roles_config
from not_dot_net.backend.workflow_service import create_request, submit_step
from not_dot_net.config import ServiceEntry, ServicesConfig, services_config
from not_dot_net.frontend.i18n import TRANSLATIONS, t
from tests.test_people_ux import _header_of
from tests.ui_order import drawn_before


async def _until(condition, seconds: float = 2):
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    assert condition()


async def _person(name: str, **kw) -> User:
    async with session_scope() as session:
        person = User(email=f"{name.lower().replace(' ', '.')}@test.com", full_name=name,
                      hashed_password="x", is_active=True, **kw)
        session.add(person)
        await session.commit()
        await session.refresh(person)
        return person


def _one(user: UiUser, **find):
    return next(iter(user.find(**find).elements))


async def _show(user: UiUser, path: str, draw) -> None:
    @ui.page(path)
    async def page():
        result = draw()
        if asyncio.iscoroutine(result):
            await result

    await user.open(path)


async def _settings(user: UiUser, path: str, section: str) -> User:
    from not_dot_net.frontend.admin_settings import render
    root = await _person("Root", is_superuser=True)
    await _show(user, path, lambda: render(root, section))
    return root


# S8


def test_every_permission_is_explained_in_both_languages():
    for key in get_permissions():
        for locale in ("en", "fr"):
            assert TRANSLATIONS[locale].get(f"perm_{key}"), (locale, key)
            assert TRANSLATIONS[locale].get(f"perm_{key}_help"), (locale, key)


async def test_a_role_is_made_from_its_name(user: UiUser):
    await roles_config.set(RolesConfig(roles={"staff": RoleDefinition(label="Lab staff")}, default_role="staff"))
    await _settings(user, "/_s8", "roles")
    await user.should_see(marker="role-name")
    assert _one(user, marker="default-role").options["staff"] == "Lab staff"
    _one(user, marker="role-name").value = "Équipe Accueil"
    user.find(marker="role-add").click()
    await user.should_see(t("role_created", key="Équipe Accueil"))
    assert (await roles_config.get()).roles["equipe_accueil"].label == "Équipe Accueil"


async def test_permission_help_is_visible_not_hover_only(user: UiUser):
    await roles_config.set(RolesConfig(roles={"staff": RoleDefinition(label="Lab staff")}))
    await _settings(user, "/_s8b", "roles")
    await user.should_see(kind=ui.label, content=t("perm_manage_users_help"))


# S9


async def test_the_directory_is_tested_with_the_values_on_screen(user: UiUser, monkeypatch):
    seen = []

    def search(cfg, username, password):
        seen.append((cfg.domain, username, password))
        return ["one", "two"]

    monkeypatch.setattr(ldap_module, "_search_all_user_entries", search)
    await _settings(user, "/_s9", "ldap")
    _one(user, marker="domain").value = "new.example.fr"
    _one(user, marker="ldap-test-user").value = "adm"
    _one(user, marker="ldap-test-password").value = "pw"
    user.find(marker="ldap-test").click()
    await user.should_see(t("ldap_test_success", count=2))
    assert seen == [("new.example.fr", "adm", "pw")]
    assert (await ldap_module.ldap_config.get()).domain != "new.example.fr"


async def test_a_directory_that_finds_nobody_is_not_a_success(user: UiUser, monkeypatch):
    monkeypatch.setattr(ldap_module, "_search_all_user_entries", lambda *a: [])
    await _settings(user, "/_s9b", "ldap")
    _one(user, marker="ldap-test-user").value = "adm"
    _one(user, marker="ldap-test-password").value = "pw"
    user.find(marker="ldap-test").click()
    await user.should_see(t("ldap_test_empty"))


@pytest.fixture
def smtp(monkeypatch):
    sent = []

    async def send(to, subject, body, cfg):
        sent.append((to, cfg.smtp_host, cfg.smtp_password))

    monkeypatch.setattr(mail_outbox, "_smtp_send", send)
    return sent


async def test_the_test_mail_uses_the_values_on_screen(user: UiUser, smtp):
    await mail_config.set(MailConfig(smtp_host="old", smtp_password="kept"))
    root = await _settings(user, "/_s9c", "mail")
    _one(user, marker="smtp_host").value = "new"
    user.find(marker="mail-test").click()
    await user.should_see(t("mail_test_success"))
    assert smtp == [(root.email, "new", "kept")]
    assert (await mail_config.get()).smtp_host == "old"


async def test_the_test_mail_rechecks_the_right(user: UiUser, smtp):
    """On-screen values could send the stored password to any host."""
    root = await _settings(user, "/_s9d", "mail")
    async with session_scope() as session:
        (await session.get(User, root.id)).is_superuser = False
        await session.commit()
    user.find(marker="mail-test").click()
    await user.should_see(t("permission_denied"))
    assert smtp == []


# S11, S12, S13, S14


async def test_service_buttons_have_a_name(user: UiUser):
    await services_config.set(ServicesConfig(services=[ServiceEntry(name="Cloud", url="https://c.fr")]))
    await _settings(user, "/_s11", "services")
    await user.should_see(marker="service-edit-0")
    assert _one(user, marker="service-edit-0").props["aria-label"] == f"{t('edit')} Cloud"
    assert _one(user, marker="service-delete-0").props["aria-label"] == f"{t('delete')} Cloud"


@pytest.mark.parametrize("password, says", [("secret", "secret_stored"), ("", "secret_missing")])
async def test_the_form_says_whether_a_password_is_stored(user: UiUser, password, says):
    await mail_config.set(MailConfig(smtp_password=password))
    await _settings(user, f"/_s12_{says}", "mail")
    await user.should_see(t(says))


async def test_changed_email_templates_are_marked(user: UiUser):
    changed = DEFAULT_TEMPLATES["approve"].model_copy(update={"subject": "Mine"})
    await mail_templates_config.set(MailTemplatesConfig(overrides={"approve": changed}))
    await _settings(user, "/_s12b", "mail_templates")
    await user.should_see(marker="approve-section")
    assert _one(user, marker="approve-section").props.get("caption") == t("customised")
    assert not _one(user, marker="submit-section").props.get("caption")


async def test_encryption_choices_are_readable(user: UiUser):
    await _settings(user, "/_s13", "mail")
    assert _one(user, marker="smtp_tls_mode").options["none"] == t("choice_none")


def test_import_results_are_translated():
    from not_dot_net.frontend.admin_settings import _summary_line
    from not_dot_net.frontend.i18n import set_locale
    line = _summary_line("pages", {"created": 3, "updated": 2, "skipped": 1})
    assert line == t("import_counts", entity=t("import_pages"), created=3, updated=2, skipped=1)
    for locale in ("en", "fr"):
        for key in ("import_pages", "import_resources", "import_tenures", "import_counts", "import_files_counts",
                    "personnel_import_done"):
            assert key in TRANSLATIONS[locale], (locale, key)


# U5


async def test_one_search_covers_people_pages_services_and_requests():
    from not_dot_net.frontend.search import find, load_groups
    me = await _person("Me Myself")
    await _person("Hélène Moreau", team="Plasma")
    await create_page(title="Réseau wifi", slug="wifi", content="Moreau knows", published=True, author_id=None, actor=SYSTEM_ACTOR)
    await create_page(title="Moreau draft", slug="draft", content="", published=False, author_id=None, actor=SYSTEM_ACTOR)
    await services_config.set(ServicesConfig(services=[ServiceEntry(name="Moreau cloud", url="https://c.fr")]))
    await create_request(workflow_type="vpn_access", created_by=me.id, actor=SYSTEM_ACTOR,
                         data={"target_name": "Paul Moreau", "target_email": "p@test.com"})
    other = await _person("Other")
    await create_request(workflow_type="vpn_access", created_by=other.id, actor=SYSTEM_ACTOR,
                         data={"target_name": "Hidden Moreau", "target_email": "h@test.com"})

    found = dict(find(await load_groups(me), "MOREAU"))
    titles = {group: [hit.title for hit in hits] for group, hits in found.items()}
    assert titles == {"people": ["Hélène Moreau"], "pages": ["Réseau wifi"], "services": ["Moreau cloud"],
                      "search_requests": ["Paul Moreau"]}
    assert find(await load_groups(me), "helene plasma")[0][1][0].title == "Hélène Moreau"
    assert find(await load_groups(me), "  ") == []


async def test_the_header_search_links_to_what_it_finds(user: UiUser):
    from not_dot_net.frontend.search import search_button
    me = await _person("Me Myself")
    target = await _person("Zoé Zed")
    await _show(user, "/_u5", lambda: search_button(me))
    user.find(marker="global-search-open").click()
    await user.should_see(marker="global-search")
    _one(user, marker="global-search").value = "zoe"
    await user.should_see("Zoé Zed")
    hit = _one(user, marker="search-hit")
    assert hit.props["href"] == f"/?tab=people&person={target.id}"
    _one(user, marker="global-search").value = "qqqq"
    await user.should_see(t("search_nothing"))


async def test_page_search_ignores_accents():
    from types import SimpleNamespace
    from not_dot_net.frontend.pages import page_matches
    page = SimpleNamespace(title="Réseau", content="")
    assert page_matches([page], "reseau") == [page]


# U6, U7


async def _people(user: UiUser, path: str) -> User:
    from not_dot_net.frontend.directory import render
    me = await _person("Anna One", team="Plasma")
    await _person("Bob Two", team="Space")
    await _show(user, path, lambda: render(me) and None)
    await user.should_see("Bob Two")
    return me


async def test_people_are_filtered_by_team_and_counted(user: UiUser):
    await _people(user, "/_u6")
    await user.should_see(t("people_count", count=2))
    team = _one(user, marker="team-filter")
    assert list(team.options) == ["", "Plasma", "Space"]
    team.value = "Space"
    await user.should_not_see("Anna One")
    await user.should_see(t("people_count_one"))


def _panel(user: UiUser) -> ui.dialog:
    return _one(user, marker="side-panel")


async def test_a_person_opens_in_a_side_panel(user: UiUser):
    await _people(user, "/_u7")
    assert not _panel(user).value
    _header_of(user, "Bob Two").trigger("click")
    await user.should_see("bob.two@test.com")
    assert _panel(user).value
    mail = _one(user, kind=ui.link, content="bob.two@test.com")
    assert _panel(user) in _ancestors(mail)
    user.find(marker="side-panel-close").click()
    await _until(lambda: not _panel(user).value)


def _ancestors(element) -> list:
    chain = []
    while element.parent_slot is not None:
        element = element.parent_slot.parent
        chain.append(element)
    return chain


async def test_a_computer_opens_in_a_side_panel(user: UiUser):
    from not_dot_net.frontend.bookings import _render_bookings
    await create_resource(name="Laptop-U7", resource_type="laptop", actor=SYSTEM_ACTOR)
    booker = await _person("Booker")
    await _show(user, "/_u7b", lambda: _render_bookings(ui.column(), booker))
    user.find(marker="resource-card").click()
    await user.should_see(marker="book")
    assert _panel(user).value and _panel(user) in _ancestors(_one(user, marker="book"))


# U8


async def test_what_to_judge_comes_before_the_history(user: UiUser):
    from tests.test_workflow_detail_download import _open_as
    root = await _person("Root", is_superuser=True)
    req = await create_request(workflow_type="vpn_access", created_by=root.id, actor=SYSTEM_ACTOR,
                               data={"target_name": "Paul", "target_email": "p@test.com"})
    await submit_step(req.id, root.id, "submit", data={}, actor_user=root)
    await _open_as(user, root, f"/workflow/request/{req.id}")
    await user.should_see(t("take_action"))
    assert drawn_before(_one(user, content=t("take_action")), _one(user, content=t("history")))
