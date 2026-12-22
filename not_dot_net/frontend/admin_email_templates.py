"""Settings editor for configurable email templates."""

from nicegui import ui

from not_dot_net.backend.permissions import check_permission
from not_dot_net.backend.email_templates import (
    EMAIL_EVENTS, DEFAULT_TEMPLATES, DEFAULT_LAYOUT, EmailTemplate,
    MailTemplatesConfig, mail_templates_config, _render, COMMON_VARIABLES, save_mail_templates,
)
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.i18n import labelled, t
from not_dot_net.frontend.leaving import guard_unsaved, nothing_unsaved
from not_dot_net.frontend.widgets import confirm_dialog


async def render(user) -> None:
    await check_permission(user, "manage_settings")
    cfg = await mail_templates_config.get()

    groups: dict[str, list] = {}
    for ev in EMAIL_EVENTS:
        groups.setdefault(ev.group, []).append(ev)

    ui.label(t("email_templates_help")).classes("text-sm text-grey-8 mb-2")

    with ui.expansion(t("email_layout"), icon="dashboard_customize").classes("w-full") as section:
        _layout_editor(cfg, user, lambda: _mark_customised(section, cfg.layout not in ("", DEFAULT_LAYOUT)))

    for group, events in groups.items():
        ui.label(t(f"mail_group_{group.lower()}")).classes("text-weight-bold mt-2")
        for ev in events:
            with ui.expansion(t(f"mail_event_{ev.key}"), icon="mail").classes("w-full").mark(
                    f"{ev.key}-section") as section:
                _event_editor(cfg, ev, user, lambda ev=ev, section=section: _mark_customised(
                    section, _current(cfg, ev.key) != DEFAULT_TEMPLATES[ev.key]))


def _current(cfg: MailTemplatesConfig, key: str) -> EmailTemplate:
    return cfg.overrides.get(key) or DEFAULT_TEMPLATES[key]


def _mark_customised(section: ui.expansion, customised: bool) -> None:
    section.props["caption"] = t("customised") if customised else ""
    section.update()


def _event_editor(cfg: MailTemplatesConfig, ev, user, mark_customised) -> None:
    mark_customised()
    tmpl = _current(cfg, ev.key)
    # English first, then French: every mail carries both (UX-4).
    subject = ui.input(t("subject"), value=tmpl.subject).props("stack-label").classes("w-full")
    body = ui.codemirror(value=tmpl.body, language="html").classes("w-full grow") \
        .style("min-height:0")
    subject_fr = ui.input(t("subject_fr"), value=tmpl.subject_fr).props("stack-label") \
        .classes("w-full").mark(f"{ev.key}-subject_fr")
    ui.label(t("body_fr_help")).classes("text-xs text-grey-8")
    body_fr = ui.codemirror(value=tmpl.body_fr, language="html").classes("w-full grow") \
        .style("min-height:0").mark(f"{ev.key}-body_fr")

    guard_unsaved([subject, body, subject_fr, body_fr], form=f"mail-{ev.key}")

    def edited() -> EmailTemplate:
        return EmailTemplate(subject=subject.value, body=body.value,
                             subject_fr=subject_fr.value, body_fr=body_fr.value)
    variables = COMMON_VARIABLES + [v for v in ev.variables if v not in COMMON_VARIABLES]
    ui.label(labelled(t("available_variables"), ", ".join(f"{{{{ {v} }}}}" for v in variables))) \
        .classes("text-xs text-grey-8")
    preview = ui.html().classes("w-full border q-pa-sm")

    def do_preview():
        ctx = {"app_name": "LPP Intranet", "app_url": "#", "recipient_name": "Sample",
               **ev.sample}
        try:
            subj, html = _render(edited(), cfg.layout or DEFAULT_LAYOUT, ctx)
            preview.set_content(f"<div class='text-weight-bold q-mb-sm'>{subj}</div>{html}")
        except Exception as exc:  # surface template errors inline
            preview.set_content(f"<pre class='text-negative'>{exc}</pre>")

    async def save():
        cfg.overrides[ev.key] = edited()
        try:
            await save_mail_templates(cfg, actor=user)
        except PermissionError as exc:
            notify_error(exc)
            return
        nothing_unsaved(f"mail-{ev.key}")
        mark_customised()
        ui.notify(t("saved"), type="positive")

    async def reset():
        cfg.overrides.pop(ev.key, None)
        try:
            await save_mail_templates(cfg, actor=user)
        except PermissionError as exc:
            notify_error(exc)
            return
        d = DEFAULT_TEMPLATES[ev.key]
        subject.value, body.value = d.subject, d.body
        subject_fr.value, body_fr.value = d.subject_fr, d.body_fr
        nothing_unsaved(f"mail-{ev.key}")
        mark_customised()
        ui.notify(t("reset_done"), type="info")

    ask_reset = confirm_dialog(t("confirm_reset_email"), reset, confirm_label=t("reset_to_default"),
                               confirm_icon="restart_alt")
    with ui.row():
        ui.button(t("preview"), on_click=do_preview).props("flat")
        ui.button(t("save"), on_click=save).mark(f"{ev.key}-save")
        ui.button(t("reset_to_default"), on_click=ask_reset.open).props("flat color=negative").mark(f"{ev.key}-reset")


def _layout_editor(cfg: MailTemplatesConfig, user, mark_customised) -> None:
    mark_customised()
    ui.label(t("email_layout_help")).classes("text-xs text-grey-8")
    layout = ui.codemirror(value=cfg.layout or DEFAULT_LAYOUT, language="html") \
        .classes("w-full grow").style("min-height:0")
    guard_unsaved([layout], form="mail-layout")
    preview = ui.html().classes("w-full border q-pa-sm")

    def do_preview():
        ctx = {"app_name": "LPP Intranet", "app_url": "#", "recipient_name": "Sample"}
        sample = EmailTemplate(
            subject="(layout preview)",
            body="<p>Hello {{ recipient_name }}, this is a sample message body.</p>",
        )
        try:
            _, html = _render(sample, layout.value, ctx)
            preview.set_content(html)
        except Exception as exc:  # surface template errors inline
            preview.set_content(f"<pre class='text-negative'>{exc}</pre>")

    async def save():
        cfg.layout = layout.value
        try:
            await save_mail_templates(cfg, actor=user)
        except PermissionError as exc:
            notify_error(exc)
            return
        nothing_unsaved("mail-layout")
        mark_customised()
        ui.notify(t("saved"), type="positive")

    async def reset():
        cfg.layout = DEFAULT_LAYOUT
        try:
            await save_mail_templates(cfg, actor=user)
        except PermissionError as exc:
            notify_error(exc)
            return
        layout.value = DEFAULT_LAYOUT
        nothing_unsaved("mail-layout")
        mark_customised()
        ui.notify(t("reset_done"), type="info")

    ask_reset = confirm_dialog(t("confirm_reset_email"), reset, confirm_label=t("reset_to_default"),
                               confirm_icon="restart_alt")
    with ui.row():
        ui.button(t("preview"), on_click=do_preview).props("flat")
        ui.button(t("save"), on_click=save)
        ui.button(t("reset_to_default"), on_click=ask_reset.open).props("flat color=negative").mark("layout-reset")
