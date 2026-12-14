"""Configurable email templates: code-level defaults + DB overrides, rendered
with a sandboxed Jinja environment. `render_email(key, context)` is the single
entry point used by notifications, workflow and booking send sites."""

import logging
from dataclasses import dataclass

from jinja2 import TemplateError
from jinja2.sandbox import SandboxedEnvironment
from markupsafe import Markup
from pydantic import BaseModel, Field

from not_dot_net.backend.app_config import section
from not_dot_net.backend.workflow_config import workflows_config

logger = logging.getLogger("not_dot_net.email_templates")

COMMON_VARIABLES = ["app_name", "app_url", "recipient_name"]


class EmailTemplate(BaseModel):
    subject: str
    body: str
    # The French half, sent after the English one (UX-4). Empty: English only,
    # e.g. an admin override written before French existed.
    subject_fr: str = ""
    body_fr: str = ""


@dataclass(frozen=True)
class EmailEvent:
    key: str
    group: str
    label: str
    variables: list[str]
    sample: dict


DEFAULT_LAYOUT = """\
<div style="font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:auto;
            color:#222;font-size:14px;line-height:1.5">
  <div style="background:#0F52AC;color:#fff;padding:12px 16px;font-size:16px">
    {{ app_name }}
  </div>
  <div style="padding:16px">
    {{ content }}
  </div>
  <div style="padding:12px 16px;color:#888;font-size:12px;border-top:1px solid #eee">
    <a href="{{ app_url }}" style="color:#0F52AC">{{ app_name }}</a> —
    automated message, please do not reply / message automatique, merci de ne pas répondre.
  </div>
</div>"""


def _t(subject: str, body: str) -> EmailTemplate:
    return EmailTemplate(subject=subject, body=body)


_ENGLISH: dict[str, EmailTemplate] = {
    "submit": _t(
        "A new {{ workflow_label }} request needs your attention",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>A new <strong>{{ workflow_label }}</strong> request"
        "{% if requester_name %} from {{ requester_name }}{% endif %}"
        " has been submitted and requires your action.</p>"
        "<p><a href=\"{{ request_url }}\">Review the request</a></p>",
    ),
    "step_assigned": _t(
        "Action required: {{ step_label }} for {{ workflow_label }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>You have a pending action on <strong>{{ workflow_label }}</strong>: "
        "{{ step_label }}.</p>"
        "<p><a href=\"{{ request_url }}\">Open the request</a></p>",
    ),
    "approve": _t(
        "Your {{ workflow_label }} request has been approved",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Your <strong>{{ workflow_label }}</strong> request has been approved.</p>"
        "<p><a href=\"{{ request_url }}\">View your request</a></p>",
    ),
    "reject": _t(
        "Your {{ workflow_label }} request was rejected",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Your <strong>{{ workflow_label }}</strong> request was rejected.</p>"
        "<p><a href=\"{{ request_url }}\">View your request</a></p>",
    ),
    "token_link": _t(
        "Please complete your information for {{ workflow_label }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Please complete your information for <strong>{{ workflow_label }}</strong> "
        "by visiting the link below:</p>"
        "<p><a href=\"{{ token_url }}\">{{ token_url }}</a></p>",
    ),
    "verification_code": _t(
        "[{{ app_name }}] Your code: {{ code }}",
        "<p>Hello,</p>"
        "<p>The Laboratoire de Physique des Plasmas (LPP) asked you to fill in your details "
        "for <strong>{{ workflow_label }}</strong>. To check that the link reached you, "
        "enter this code on the page:</p>"
        "<p style=\"font-size:24px;letter-spacing:4px\"><strong>{{ code }}</strong></p>"
        "<p>It expires in {{ expiry_minutes }} minutes. If you didn't ask for it, ignore this mail.</p>",
    ),
    "corrections_with_link": _t(
        "Corrections needed for your {{ workflow_label }} submission",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>The administration team has requested corrections on your "
        "<strong>{{ workflow_label }}</strong> submission.</p>"
        "<p>Please update your information here:</p>"
        "<p><a href=\"{{ token_url }}\">{{ token_url }}</a></p>",
    ),
    "request_corrections": _t(
        "Corrections needed for your {{ workflow_label }} submission",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>The administration team has requested corrections on your "
        "<strong>{{ workflow_label }}</strong> submission.</p>"
        "<p>Please visit the link you received previously to update your information.</p>",
    ),
    "complete": _t(
        "Your {{ workflow_label }} is complete — welcome!",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Your <strong>{{ workflow_label }}</strong> onboarding is now complete. "
        "Your account has been created.</p>"
        "<p><a href=\"{{ app_url }}\">Sign in to the intranet</a></p>",
    ),
    # The initial password is deliberately NOT in this email.
    "account_created": _t(
        "{{ workflow_label }}: your account is ready",
        "<p>Hello {{ display_name }},</p>"
        "<p>Your account has been created:</p>"
        "<ul>"
        "<li><strong>Login:</strong> {{ sam }}</li>"
        "<li><strong>Email:</strong> {{ mail }}</li>"
        "</ul>"
        "<p>Your administrator will give you your initial password; you will be "
        "asked to change it on first login.</p>"
        "<p><a href=\"{{ app_url }}\">Sign in to the intranet</a></p>",
    ),
    "pending_digest": _t(
        "[{{ app_name }}] {{ count }} request(s) waiting for you",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>{{ count }} request(s) are waiting for your action, the oldest for "
        "{{ oldest_days }} day(s):</p>"
        "<ul>{% for item in items %}"
        "<li><a href=\"{{ item.url }}\">{{ item.label }}</a> — {{ item.step }}, "
        "{{ item.age_days }} day(s)</li>"
        "{% endfor %}</ul>"
        "<p><a href=\"{{ app_url }}\">Open the dashboard</a></p>",
    ),
    "booking_reminder": _t(
        "[{{ app_name }}] Your booking ends {{ delay_label }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Your booking is ending soon.</p>"
        "<table>"
        "<tr><td><strong>Resource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Start date</strong></td><td>{{ start_date }}</td></tr>"
        "<tr><td><strong>End date</strong></td><td>{{ end_date }}</td></tr>"
        "<tr><td><strong>OS</strong></td><td>{{ os }}</td></tr>"
        "<tr><td><strong>Software</strong></td><td>{{ software }}</td></tr>"
        "</table>"
        "<p>Please prepare to return or release the resource at the end of your booking.</p>"
        "<p><a href=\"{{ bookings_url }}\">View your bookings</a></p>",
    ),
    "resource_status": _t(
        "[{{ app_name }}] {{ subject_line }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>{{ headline }}</p>"
        "<table>"
        "<tr><td><strong>Resource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Location</strong></td><td>{{ location }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">View your bookings</a></p>",
    ),
    "booking_migrated": _t(
        "[{{ app_name }}] Your booking was moved to {{ new_resource_name }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>Your booking has been moved to another resource.</p>"
        "<table>"
        "<tr><td><strong>Previous resource</strong></td><td>{{ old_resource_name }}</td></tr>"
        "<tr><td><strong>New resource</strong></td><td>{{ new_resource_name }}</td></tr>"
        "<tr><td><strong>Location</strong></td><td>{{ location }}</td></tr>"
        "<tr><td><strong>Start date</strong></td><td>{{ start_date }}</td></tr>"
        "<tr><td><strong>Last usage day</strong></td><td>{{ last_day }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">View your bookings</a></p>",
    ),
    "resource_out_of_service": _t(
        "[{{ app_name }}] Resource out of service: {{ resource_name }}",
        "<p>Hello {{ recipient_name }},</p>"
        "<p>{{ headline }}</p>"
        "<table>"
        "<tr><td><strong>Resource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Location</strong></td><td>{{ location }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">View bookings</a></p>",
    ),
}

# key -> (subject, body). The subject is the second half of "English / French",
# so it drops the [app name] prefix the English one already carries.
_FRENCH: dict[str, tuple[str, str]] = {
    "submit": (
        "Une nouvelle demande {{ workflow_label }} attend votre action",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Une nouvelle demande <strong>{{ workflow_label }}</strong>"
        "{% if requester_name %} de {{ requester_name }}{% endif %}"
        " a été déposée et attend votre action.</p>"
        "<p><a href=\"{{ request_url }}\">Voir la demande</a></p>",
    ),
    "step_assigned": (
        "Action attendue : {{ step_label }} pour {{ workflow_label }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Une action vous attend sur <strong>{{ workflow_label }}</strong> : "
        "{{ step_label }}.</p>"
        "<p><a href=\"{{ request_url }}\">Ouvrir la demande</a></p>",
    ),
    "approve": (
        "Votre demande {{ workflow_label }} a été acceptée",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Votre demande <strong>{{ workflow_label }}</strong> a été acceptée.</p>"
        "<p><a href=\"{{ request_url }}\">Voir votre demande</a></p>",
    ),
    "reject": (
        "Votre demande {{ workflow_label }} a été refusée",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Votre demande <strong>{{ workflow_label }}</strong> a été refusée.</p>"
        "<p><a href=\"{{ request_url }}\">Voir votre demande</a></p>",
    ),
    "token_link": (
        "Merci de compléter vos informations pour {{ workflow_label }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Merci de compléter vos informations pour <strong>{{ workflow_label }}</strong> "
        "en suivant ce lien :</p>"
        "<p><a href=\"{{ token_url }}\">{{ token_url }}</a></p>",
    ),
    "verification_code": (
        "Votre code : {{ code }}",
        "<p>Bonjour,</p>"
        "<p>Le Laboratoire de Physique des Plasmas (LPP) vous a demandé de remplir vos "
        "informations pour <strong>{{ workflow_label }}</strong>. Pour vérifier que le lien "
        "vous est bien parvenu, saisissez ce code sur la page :</p>"
        "<p style=\"font-size:24px;letter-spacing:4px\"><strong>{{ code }}</strong></p>"
        "<p>Il expire dans {{ expiry_minutes }} minutes. Si vous n'avez rien demandé, ignorez ce message.</p>",
    ),
    "corrections_with_link": (
        "Corrections demandées pour votre dossier {{ workflow_label }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>L'équipe administrative demande des corrections sur votre dossier "
        "<strong>{{ workflow_label }}</strong>.</p>"
        "<p>Merci de mettre vos informations à jour ici :</p>"
        "<p><a href=\"{{ token_url }}\">{{ token_url }}</a></p>",
    ),
    "request_corrections": (
        "Corrections demandées pour votre dossier {{ workflow_label }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>L'équipe administrative demande des corrections sur votre dossier "
        "<strong>{{ workflow_label }}</strong>.</p>"
        "<p>Merci d'utiliser le lien reçu précédemment pour mettre vos informations à jour.</p>",
    ),
    "complete": (
        "Votre {{ workflow_label }} est terminée : bienvenue !",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Votre <strong>{{ workflow_label }}</strong> est terminée. "
        "Votre compte a été créé.</p>"
        "<p><a href=\"{{ app_url }}\">Se connecter à l'intranet</a></p>",
    ),
    "account_created": (
        "{{ workflow_label }} : votre compte est prêt",
        "<p>Bonjour {{ display_name }},</p>"
        "<p>Votre compte a été créé :</p>"
        "<ul>"
        "<li><strong>Identifiant :</strong> {{ sam }}</li>"
        "<li><strong>E-mail :</strong> {{ mail }}</li>"
        "</ul>"
        "<p>Votre administrateur vous donnera votre mot de passe initial ; il vous sera "
        "demandé de le changer à la première connexion.</p>"
        "<p><a href=\"{{ app_url }}\">Se connecter à l'intranet</a></p>",
    ),
    "pending_digest": (
        "{{ count }} demande(s) vous attendent",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>{{ count }} demande(s) attendent votre action, la plus ancienne depuis "
        "{{ oldest_days }} jour(s) :</p>"
        "<ul>{% for item in items %}"
        "<li><a href=\"{{ item.url }}\">{{ item.label }}</a> — {{ item.step }}, "
        "{{ item.age_days }} jour(s)</li>"
        "{% endfor %}</ul>"
        "<p><a href=\"{{ app_url }}\">Ouvrir le tableau de bord</a></p>",
    ),
    "booking_reminder": (
        "Votre réservation se termine {{ delay_label }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Votre réservation se termine bientôt.</p>"
        "<table>"
        "<tr><td><strong>Ressource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Début</strong></td><td>{{ start_date }}</td></tr>"
        "<tr><td><strong>Fin</strong></td><td>{{ end_date }}</td></tr>"
        "<tr><td><strong>Système</strong></td><td>{{ os }}</td></tr>"
        "<tr><td><strong>Logiciels</strong></td><td>{{ software }}</td></tr>"
        "</table>"
        "<p>Pensez à rendre ou libérer la ressource à la fin de votre réservation.</p>"
        "<p><a href=\"{{ bookings_url }}\">Voir vos réservations</a></p>",
    ),
    "resource_status": (
        "{{ subject_line }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>{{ headline }}</p>"
        "<table>"
        "<tr><td><strong>Ressource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Lieu</strong></td><td>{{ location }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">Voir vos réservations</a></p>",
    ),
    "booking_migrated": (
        "Votre réservation a été déplacée sur {{ new_resource_name }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>Votre réservation a été déplacée sur une autre ressource.</p>"
        "<table>"
        "<tr><td><strong>Ancienne ressource</strong></td><td>{{ old_resource_name }}</td></tr>"
        "<tr><td><strong>Nouvelle ressource</strong></td><td>{{ new_resource_name }}</td></tr>"
        "<tr><td><strong>Lieu</strong></td><td>{{ location }}</td></tr>"
        "<tr><td><strong>Début</strong></td><td>{{ start_date }}</td></tr>"
        "<tr><td><strong>Dernier jour d'utilisation</strong></td><td>{{ last_day }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">Voir vos réservations</a></p>",
    ),
    "resource_out_of_service": (
        "Ressource hors service : {{ resource_name }}",
        "<p>Bonjour {{ recipient_name }},</p>"
        "<p>{{ headline }}</p>"
        "<table>"
        "<tr><td><strong>Ressource</strong></td><td>{{ resource_name }}</td></tr>"
        "<tr><td><strong>Lieu</strong></td><td>{{ location }}</td></tr>"
        "</table>"
        "<p><a href=\"{{ bookings_url }}\">Voir les réservations</a></p>",
    ),
}

DEFAULT_TEMPLATES: dict[str, EmailTemplate] = {
    key: tpl.model_copy(update={"subject_fr": _FRENCH[key][0], "body_fr": _FRENCH[key][1]})
    for key, tpl in _ENGLISH.items()
}

# Context values holding workflow or step names: the French half reads them
# through the workflows' glossary.
WORKFLOW_NAME_KEYS = ("workflow_label", "step_label")


EMAIL_EVENTS: list[EmailEvent] = [
    EmailEvent("submit", "Workflow", "New request submitted",
               ["workflow_label", "requester_name", "request_url"],
               {"workflow_label": "VPN Access", "requester_name": "Marie Curie",
                "request_url": "http://x/workflow/request/123"}),
    EmailEvent("step_assigned", "Workflow", "Step assigned",
               ["workflow_label", "step_label", "request_url"],
               {"workflow_label": "VPN Access", "step_label": "Manager approval",
                "request_url": "http://x/workflow/request/123"}),
    EmailEvent("approve", "Workflow", "Request approved",
               ["workflow_label", "request_url"],
               {"workflow_label": "VPN Access", "request_url": "http://x/workflow/request/123"}),
    EmailEvent("reject", "Workflow", "Request rejected",
               ["workflow_label", "request_url"],
               {"workflow_label": "VPN Access", "request_url": "http://x/workflow/request/123"}),
    EmailEvent("token_link", "Workflow", "Complete your information",
               ["workflow_label", "token_url"],
               {"workflow_label": "Onboarding", "token_url": "http://x/workflow/token/abc"}),
    EmailEvent("verification_code", "Workflow", "Verification code for the newcomer link",
               ["workflow_label", "code", "expiry_minutes"],
               {"workflow_label": "Onboarding", "code": "482913", "expiry_minutes": 15}),
    EmailEvent("corrections_with_link", "Workflow", "Corrections needed (with link)",
               ["workflow_label", "token_url"],
               {"workflow_label": "Onboarding", "token_url": "http://x/workflow/token/abc"}),
    EmailEvent("request_corrections", "Workflow", "Corrections needed",
               ["workflow_label"],
               {"workflow_label": "Onboarding"}),
    EmailEvent("complete", "Workflow", "Onboarding complete",
               ["workflow_label", "app_url"],
               {"workflow_label": "Onboarding"}),
    EmailEvent("account_created", "Workflow", "Account created",
               ["workflow_label", "display_name", "sam", "mail", "app_url"],
               {"workflow_label": "Onboarding", "display_name": "Marie Curie",
                "sam": "curiem", "mail": "marie.curie@lpp.fr"}),
    EmailEvent("pending_digest", "Workflow", "Weekly reminder of pending requests",
               ["count", "oldest_days", "items"],
               {"count": 2, "oldest_days": 9, "items": [
                   {"label": "Onboarding — Wei Zhang", "step": "IT account creation",
                    "age_days": 9, "url": "http://x/workflow/request/1"},
                   {"label": "VPN Access — Yuki Tanaka", "step": "Approval",
                    "age_days": 3, "url": "http://x/workflow/request/2"}]}),
    EmailEvent("booking_reminder", "Booking", "Booking ending soon",
               ["delay_label", "resource_name", "start_date", "end_date", "os",
                "software", "bookings_url"],
               {"delay_label": "in 3 days", "resource_name": "Laptop-07",
                "start_date": "2026-07-01", "end_date": "2026-07-10",
                "os": "Ubuntu 24.04", "software": "Python, MATLAB",
                "bookings_url": "http://x/?tab=bookings"}),
    EmailEvent("resource_status", "Booking", "Resource status change",
               ["subject_line", "headline", "resource_name", "location", "bookings_url"],
               {"subject_line": "Your resource is ready for pickup",
                "headline": "Your booked resource is ready for pickup.",
                "resource_name": "Laptop-07", "location": "Room 12",
                "bookings_url": "http://x/?tab=bookings"}),
    EmailEvent("booking_migrated", "Booking", "Booking migrated to another resource",
               ["old_resource_name", "new_resource_name", "location", "start_date",
                "last_day", "bookings_url"],
               {"old_resource_name": "Laptop-07", "new_resource_name": "Laptop-09",
                "location": "Room 12", "start_date": "2026-07-10",
                "last_day": "2026-07-14", "bookings_url": "http://x/?tab=bookings"}),
    EmailEvent("resource_out_of_service", "Booking", "Resource out of service",
               ["headline", "resource_name", "location", "bookings_url"],
               {"headline": "Laptop-07 has been marked out of service.",
                "resource_name": "Laptop-07", "location": "Room 12",
                "bookings_url": "http://x/?tab=bookings"}),
]


class MailTemplatesConfig(BaseModel):
    layout: str = DEFAULT_LAYOUT
    overrides: dict[str, EmailTemplate] = Field(default_factory=dict)


mail_templates_config = section("mail_templates", MailTemplatesConfig, label="Email Templates")


async def save_mail_templates(cfg: MailTemplatesConfig, *, actor) -> None:
    """The token_link template decides where newcomers are sent: superuser-only (SEC-2)."""
    from not_dot_net.backend.permissions import check_settings_access
    await check_settings_access(actor, "mail_templates")
    await mail_templates_config.set(cfg)

_env = SandboxedEnvironment(autoescape=True)
_subject_env = SandboxedEnvironment(autoescape=False)


def _render(template: EmailTemplate, layout: str, context: dict,
            context_fr: dict | None = None) -> tuple[str, str]:
    """English, then French when the template has it (UX-4)."""
    subject = _subject_env.from_string(template.subject).render(**context)
    inner = _env.from_string(template.body).render(**context)
    if template.body_fr:
        context_fr = context_fr if context_fr is not None else context
        inner_fr = _env.from_string(template.body_fr).render(**context_fr)
        inner = (f'<div lang="en">{inner}</div>'
                 '<hr style="border:none;border-top:1px solid #ddd;margin:20px 0">'
                 f'<div lang="fr">{inner_fr}</div>')
        if template.subject_fr:
            subject += " / " + _subject_env.from_string(template.subject_fr).render(**context_fr)
    # Merge instead of a `content=` kwarg: a context key named "content" would
    # raise TypeError, which bypasses render_email's TemplateError fallback.
    body_html = _env.from_string(layout).render({**context, "content": Markup(inner)})
    return subject, body_html


async def get_template(key: str) -> EmailTemplate:
    cfg = await mail_templates_config.get()
    return cfg.overrides.get(key) or DEFAULT_TEMPLATES[key]


async def render_email(key: str, context: dict, *, fr: dict | None = None) -> tuple[str, str]:
    """`fr` replaces context values for the French half: sentences the caller wrote."""
    cfg = await mail_templates_config.get()
    template = cfg.overrides.get(key) or DEFAULT_TEMPLATES[key]
    layout = cfg.layout or DEFAULT_LAYOUT
    context_fr = {**context, **await _french_workflow_names(context), **(fr or {})}
    try:
        return _render(template, layout, context, context_fr)
    except TemplateError:
        logger.warning("Email template %r failed to render; using default", key,
                       exc_info=True)
        return _render(DEFAULT_TEMPLATES[key], DEFAULT_LAYOUT, context, context_fr)


async def _french_workflow_names(context: dict) -> dict:
    glossary = (await workflows_config.get()).translations.get("fr", {})
    return {key: glossary.get(context[key], context[key])
            for key in WORKFLOW_NAME_KEYS if isinstance(context.get(key), str)}
