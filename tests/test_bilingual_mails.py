"""Mails in English, then French (review 2026-12-14, UX-4).

Nobody's language is stored, and newcomers have no account, so every mail
carries both. English comes first.
"""

from jinja2 import meta
from jinja2.sandbox import SandboxedEnvironment

from not_dot_net.backend.email_templates import (
    DEFAULT_TEMPLATES, EMAIL_EVENTS, EmailTemplate, MailTemplatesConfig, mail_templates_config, render_email,
)

CTX = {"app_name": "LPP", "app_url": "http://x/", "recipient_name": "Ada",
       "workflow_label": "Onboarding", "token_url": "http://x/t"}


def _variables(source: str) -> set[str]:
    return meta.find_undeclared_variables(SandboxedEnvironment().parse(source))


def test_every_default_has_french_with_the_same_variables():
    for key, tpl in DEFAULT_TEMPLATES.items():
        assert tpl.subject_fr and tpl.body_fr, key
        assert _variables(tpl.body_fr) <= _variables(tpl.body) | {"app_name", "app_url", "recipient_name"}, key
        assert _variables(tpl.subject_fr) <= _variables(tpl.subject) | {"app_name"}, key


async def test_english_comes_first_then_french():
    subject, body = await render_email("token_link", CTX)
    assert subject.index("Please complete") < subject.index(" / ") < subject.index("Merci de compléter")
    assert body.index("Please complete") < body.index("Merci de compléter")
    assert 'lang="en"' in body and 'lang="fr"' in body


async def test_workflow_names_are_french_in_the_french_half():
    _, body = await render_email("token_link", CTX)
    english, french = body.split('lang="fr"')
    assert "Onboarding" in english and "Arrivée" in french and "Onboarding" not in french


async def test_values_written_by_the_code_can_be_given_in_french():
    ctx = {**CTX, "delay_label": "in 3 days", "resource_name": "PC-1", "start_date": "a",
           "end_date": "b", "os": "Linux", "software": "-", "bookings_url": "http://x/b"}
    subject, _ = await render_email("booking_reminder", ctx, fr={"delay_label": "dans 3 jours"})
    assert "in 3 days" in subject and "dans 3 jours" in subject


async def test_an_admin_override_without_french_stays_english_only():
    await mail_templates_config.set(MailTemplatesConfig(overrides={
        "token_link": EmailTemplate(subject="Hi {{ recipient_name }}", body="<p>Custom</p>"),
    }))
    subject, body = await render_email("token_link", CTX)
    assert subject == "Hi Ada"
    assert 'lang="fr"' not in body


def test_every_event_sample_renders_in_both_languages():
    from not_dot_net.backend.email_templates import DEFAULT_LAYOUT, _render
    for ev in EMAIL_EVENTS:
        ctx = {"app_name": "LPP", "app_url": "#", "recipient_name": "Ada", **ev.sample}
        _render(DEFAULT_TEMPLATES[ev.key], DEFAULT_LAYOUT, ctx, ctx)


async def test_a_newcomer_reading_french_still_gets_english_first(user, monkeypatch):
    """The page shows translated names; the mail must start from the names as written."""
    from nicegui import app
    import not_dot_net.frontend.workflow_token as wt
    from not_dot_net.frontend.i18n import TRANSLATIONS
    from tests.test_token_page_ux import _token_request
    sent = []

    async def capture(to, subject, body):
        sent.append(body)

    monkeypatch.setattr(wt, "send_mail", capture)
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")
    with user.client:
        app.storage.user["locale"] = "fr"
    await user.open(f"/workflow/token/{tok}")
    user.find(TRANSLATIONS["fr"]["send_code"]).click()
    await user.should_see(TRANSLATIONS["fr"]["verification_code"])

    english, french = sent[0].split('lang="fr"')
    assert "Onboarding" in english and "Arrivée" in french


async def test_the_editor_shows_and_saves_the_french_half(user):
    import uuid
    from nicegui import ui
    from not_dot_net.backend.db import User, session_scope
    from not_dot_net.frontend.admin_email_templates import render
    async with session_scope() as session:
        root = User(id=uuid.uuid4(), email="mail-root@test.com", hashed_password="x",
                    is_active=True, is_superuser=True)
        session.add(root)
        await session.commit()
        await session.refresh(root)

    @ui.page("/_mail_editor")
    async def page():
        await render(root)

    await user.open("/_mail_editor")
    subject_fr = next(iter(user.find(marker="token_link-subject_fr").elements))
    assert subject_fr.value == DEFAULT_TEMPLATES["token_link"].subject_fr
    subject_fr.set_value("Complétez votre dossier {{ workflow_label }}")
    user.find(marker="token_link-save").click()
    for _ in range(100):
        saved = (await mail_templates_config.get()).overrides.get("token_link")
        if saved:
            break
        import asyncio
        await asyncio.sleep(0.01)
    assert saved.subject_fr == "Complétez votre dossier {{ workflow_label }}"
    assert saved.body_fr == DEFAULT_TEMPLATES["token_link"].body_fr
