"""Default (seed) workflow definitions for WorkflowsConfig.

Pure data: these populate the `workflows` config section on first use and
are fully editable afterwards via Settings → Workflows.
"""

from typing import TYPE_CHECKING

from not_dot_net.config import (
    FieldConfig,
    TenureHookConfig,
    NotificationRuleConfig,
    StepEffectConfig,
    WorkflowConfig,
    WorkflowStepConfig,
)

if TYPE_CHECKING:
    from not_dot_net.backend.workflow_config import WorkflowsConfig


def _f(name: str, type: str = "text", required: bool = False, **kw) -> FieldConfig:
    return FieldConfig(name=name, type=type, required=required, label=name, **kw)


def _approved_request(label: str, fields: list[FieldConfig]) -> WorkflowConfig:
    """One form filled by the requester, then one approval: the shape of every ported old-intranet form."""
    return WorkflowConfig(
        label=label,
        steps=[
            WorkflowStepConfig(key="request", label="Request", type="form", assignee="requester",
                               fields=fields, actions=["submit"]),
            WorkflowStepConfig(key="approval", label="Approval", type="approval",
                               assignee_permission="approve_workflows", actions=["approve", "reject"]),
        ],
        notifications=[
            NotificationRuleConfig(event="submit", step="request", notify=["permission:approve_workflows"]),
            NotificationRuleConfig(event="approve", notify=["requester"]),
            NotificationRuleConfig(event="reject", notify=["requester"]),
        ],
    )


_IF_ZRR = {"zrr": True}

# Ported from the old intranet's forms (2026-12-15). New staff, remote access and
# loan PCs already existed as onboarding, vpn_access and Bookings; onboarding's
# returning-person picker also covers stay extensions.
PORTED_FORMS: dict[str, WorkflowConfig] = {
    "visitor": _approved_request("Visitor", [
        _f("last_name", required=True, half_width=True), _f("first_name", required=True, half_width=True),
        _f("email", "email"),
        _f("nationality", "select", required=True, options_key="nationalities", half_width=True),
        _f("home_institution", required=True, half_width=True),
        _f("site", "select", required=True, options_key="sites"),
        _f("start_date", "date", required=True, half_width=True), _f("end_date", "date", required=True, half_width=True),
        _f("zrr", "checkbox"),
        _f("birth_date", "date", required=True, half_width=True, visible_when=_IF_ZRR),
        _f("birth_place", required=True, half_width=True, visible_when=_IF_ZRR),
        _f("comments", "textarea"),
    ]),
    "external_collaborator": _approved_request("External collaborator", [
        _f("last_name", required=True, half_width=True), _f("first_name", required=True, half_width=True),
        _f("email", "email", required=True),
        _f("nationality", "select", options_key="nationalities", half_width=True),
        _f("work_address", half_width=True),
        _f("start_date", "date", required=True, half_width=True), _f("end_date", "date", required=True, half_width=True),
        _f("justification", "textarea", required=True),
    ]),
    "gas_bottle_purchase": _approved_request("Gas bottle purchase", [
        _f("gas_name", required=True, half_width=True), _f("gas_quantity", half_width=True),
        _f("room", required=True, half_width=True), _f("supplier", half_width=True),
        _f("funding_source", "select", required=True, options_key="funding_sources"),
        _f("comments", "textarea"),
    ]),
    "funding_project": _approved_request("Funding project", [
        _f("call_name", required=True), _f("project_title", required=True),
        _f("principal_investigator", required=True, half_width=True, suggest_people=True), _f("partner_labs", half_width=True),
        _f("start_date", "date", half_width=True), _f("project_duration_months", half_width=True),
        _f("requested_amount", half_width=True), _f("lpp_participants", "textarea"),
        _f("comments", "textarea"),
    ]),
}


# What each request type shows on the "New request" page.
TILES: dict[str, dict[str, str]] = {
    "visitor": {
        "icon": "badge",
        "description": "Someone from another institution visiting the lab for a few days."},
    "external_collaborator": {
        "icon": "handshake",
        "description": "Someone employed elsewhere who works with us over a longer period."},
    "gas_bottle_purchase": {
        "icon": "propane_tank",
        "description": "Order a gas bottle for a room of the lab."},
    "funding_project": {
        "icon": "request_quote",
        "description": "Tell the lab about a project you want to submit to a funding call."},
    "vpn_access": {
        "icon": "vpn_key",
        "description": "Reach the lab network from outside, for you or for someone else."},
    "onboarding": {
        "icon": "person_add",
        "description": "Someone joining the lab: staff, PhD student or intern."},
    "ordre_de_mission": {
        "icon": "flight_takeoff",
        "description": "A work trip: conference, meeting or measurement campaign."},
}


def with_missing_tiles(saved: dict) -> dict:
    """Give settings saved before `WorkflowConfig.description` existed the default
    sentences and icons, with their translations.

    Only an absent key is filled: the editor always writes it, so a sentence
    that an admin removed stays removed.
    """
    workflows = saved.get("workflows")
    if not isinstance(workflows, dict):
        return saved
    legacy = [key for key, wf in workflows.items()
              if key in TILES and isinstance(wf, dict) and "description" not in wf]
    if not legacy:
        return saved
    # Copies: the caller may hand out its cached raw JSON.
    filled = {**saved, "workflows": {**workflows, **{key: {**TILES[key], **workflows[key]} for key in legacy}}}
    if "translations" in saved:
        sentences = {TILES[key]["description"] for key in legacy}
        defaults = {locale: {text: shown for text, shown in words.items() if text in sentences}
                    for locale, words in default_workflow_translations().items()}
        filled["translations"] = {
            **saved["translations"],
            **{locale: {**words, **saved["translations"].get(locale, {})} for locale, words in defaults.items()},
        }
    return filled


def with_missing_defaults(cfg: "WorkflowsConfig") -> tuple["WorkflowsConfig", list[str]]:
    """Add the default workflows a saved config lacks; saved workflows and translations win."""
    defaults = default_workflows()
    added = [key for key in defaults if key not in cfg.workflows]
    if not added:
        return cfg, []
    translations = {locale: {**words, **cfg.translations.get(locale, {})}
                    for locale, words in default_workflow_translations().items()}
    return cfg.model_copy(update={
        "workflows": {**cfg.workflows, **{key: defaults[key] for key in added}},
        "translations": {**cfg.translations, **translations},
    }), added


def default_workflows() -> dict[str, WorkflowConfig]:
    return {key: wf.model_copy(update=TILES[key]) for key, wf in _bare_workflows().items()}


def _bare_workflows() -> dict[str, WorkflowConfig]:
    return {
        **PORTED_FORMS,
        "vpn_access": WorkflowConfig(
            label="VPN Access",  # mail templates already append "request"
            target_email_field="target_email",
            steps=[
                WorkflowStepConfig(
                    key="request",
                    label="Request",
                    type="form",
                    assignee="requester",
                    fields=[
                        FieldConfig(name="target_name", type="text", required=True, label="target_name", suggest_people=True),
                        FieldConfig(name="target_email", type="email", required=True, label="target_email",
                                    suggest_people=True),
                        FieldConfig(name="justification", type="textarea", required=False, label="justification"),
                    ],
                    actions=["submit"],
                ),
                WorkflowStepConfig(
                    key="approval",
                    label="Approval",
                    type="approval",
                    assignee_permission="approve_workflows",
                    actions=["approve", "reject"],
                    effects=[
                        StepEffectConfig(
                            on_action="approve",
                            kind="ad_add_to_groups",
                            params={"groups": []},  # admin fills in via the editor
                        ),
                    ],
                ),
            ],
            notifications=[
                NotificationRuleConfig(event="submit", step="request", notify=["director"]),
                NotificationRuleConfig(event="approve", notify=["requester", "target_person"]),
                NotificationRuleConfig(event="reject", notify=["requester"]),
            ],
        ),
        "onboarding": WorkflowConfig(
            label="Onboarding",
            target_email_field="contact_email",
            tenure=TenureHookConfig(),
            computer_booking=True,
            document_instructions={
                "Intern": ["ID document", "Internship agreement", "Photo"],
                "PhD": ["ID document", "Bank details (RIB)", "Photo", "PhD enrollment certificate"],
                "_default": ["ID document", "Bank details (RIB)", "Photo"],
            },
            steps=[
                WorkflowStepConfig(
                    key="initiation",
                    label="Initiation",
                    type="form",
                    assignee="requester",
                    fields=[
                        FieldConfig(name="contact_email", type="email", required=True, label="contact_email",
                                    help="contact_email_help", suggest_people=True),
                        FieldConfig(name="status", type="select", required=True, label="status", options_key="employment_statuses"),
                        FieldConfig(name="employer", type="select", required=True, label="employer", options_key="employers"),
                        FieldConfig(name="start_date", type="date", required=True, label="start_date"),
                        FieldConfig(name="end_date", type="date", label="end_date"),
                    ],
                    actions=["submit"],
                ),
                WorkflowStepConfig(
                    key="newcomer_info",
                    label="Newcomer information",
                    type="form",
                    assignee="target_person",
                    partial_save=True,
                    fields=[
                        FieldConfig(name="first_name", type="text", required=True, label="first_name", half_width=True),
                        FieldConfig(name="last_name", type="text", required=True, label="last_name", half_width=True),
                        FieldConfig(name="phone", type="phone", label="phone", half_width=True),
                        FieldConfig(name="emergency_contact", type="phone", label="emergency_contact", half_width=True),
                        FieldConfig(name="address", type="location", label="address"),
                        FieldConfig(name="id_document", type="file", required=True, label="id_document", encrypted=True),
                        FieldConfig(name="bank_details", type="file", required=True, label="bank_details", encrypted=True),
                        FieldConfig(name="photo", type="file", label="photo", encrypted=True),
                    ],
                    actions=["submit"],
                ),
                WorkflowStepConfig(
                    key="admin_validation",
                    label="Admin validation",
                    type="approval",
                    assignee_permission="access_personal_data",
                    actions=["approve", "request_corrections", "reject"],
                    corrections_target="newcomer_info",
                ),
                WorkflowStepConfig(
                    key="it_account_creation",
                    label="IT account creation",
                    type="ad_account_creation",
                    assignee_permission="manage_users",
                    fields=[],
                    actions=["complete"],
                ),
            ],
            notifications=[
                NotificationRuleConfig(event="submit", step="initiation", notify=["target_person"]),
                NotificationRuleConfig(event="submit", step="newcomer_info", notify=["permission:access_personal_data"]),
                NotificationRuleConfig(event="approve", step="admin_validation", notify=["permission:manage_users", "requester"]),
                NotificationRuleConfig(event="request_corrections", step="admin_validation", notify=["target_person"]),
                NotificationRuleConfig(event="reject", notify=["requester"]),
                NotificationRuleConfig(event="complete", step="it_account_creation", notify=["requester", "target_person"]),
            ],
        ),
        "ordre_de_mission": WorkflowConfig(
            label="Ordre de Mission",
            steps=[
                WorkflowStepConfig(
                    key="submission",
                    label="Submission",
                    type="form",
                    assignee="requester",
                    fields=[
                        FieldConfig(name="mission_subject", type="textarea", required=True, label="mission_subject"),
                        FieldConfig(name="destination", type="location", required=True, label="destination"),
                        FieldConfig(name="conference_or_lab", type="text", required=True, label="conference_or_lab"),
                        FieldConfig(name="departure_date", type="date", required=True, label="departure_date", half_width=True),
                        FieldConfig(name="return_date", type="date", required=True, label="return_date", half_width=True),
                        FieldConfig(name="transport_mode", type="select", required=True, label="transport_mode", options_key="transport_modes", half_width=True),
                        FieldConfig(name="funding_source", type="select", required=True, label="funding_source", options_key="funding_sources", half_width=True),
                        FieldConfig(name="estimated_cost", type="text", label="estimated_cost"),
                        FieldConfig(name="additional_info", type="textarea", label="additional_info"),
                        FieldConfig(name="invitation_or_program", type="file", label="invitation_or_program"),
                    ],
                    actions=["submit"],
                ),
                WorkflowStepConfig(
                    key="admin_validation",
                    label="Admin validation",
                    type="approval",
                    assignee_permission="approve_workflows",
                    actions=["approve", "request_corrections", "reject"],
                    corrections_target="submission",
                ),
                WorkflowStepConfig(
                    key="director_approval",
                    label="Director approval",
                    type="approval",
                    assignee_permission="approve_workflows",
                    actions=["approve", "reject"],
                ),
            ],
            notifications=[
                NotificationRuleConfig(event="submit", step="submission", notify=["permission:approve_workflows"]),
                NotificationRuleConfig(event="approve", step="admin_validation", notify=["director"]),
                NotificationRuleConfig(event="request_corrections", step="admin_validation", notify=["requester"]),
                NotificationRuleConfig(event="approve", step="director_approval", notify=["requester"]),
                NotificationRuleConfig(event="reject", notify=["requester"]),
            ],
        ),
    }


def default_workflow_translations() -> dict[str, dict[str, str]]:
    """locale -> {text as written in the config: text shown}, for the names above.

    Keyed on the text, like the Services glossary, so a config saved before
    translations existed is covered too.
    """
    return {
        "fr": {
            "VPN Access": "Accès VPN",
            "Request": "Demande",
            "Approval": "Validation",
            "Onboarding": "Arrivée",
            "Initiation": "Lancement",
            "Newcomer information": "Informations de la personne qui arrive",
            "Admin validation": "Validation administrative",
            "IT account creation": "Création du compte informatique",
            "Submission": "Dépôt",
            "Director approval": "Validation de la direction",
            "ID document": "Pièce d'identité",
            "Internship agreement": "Convention de stage",
            "Photo": "Photo",
            "PhD enrollment certificate": "Certificat d'inscription en doctorat",
            "Bank details (RIB)": "RIB (relevé d'identité bancaire)",
            "Visitor": "Visiteur ou visiteuse",
            "External collaborator": "Collaboration extérieure",
            "Gas bottle purchase": "Achat de bouteille de gaz",
            "Funding project": "Projet de financement",
            TILES["visitor"]["description"]:
                "Une personne d'un autre établissement qui vient au laboratoire quelques jours.",
            TILES["external_collaborator"]["description"]:
                "Une personne employée ailleurs qui travaille avec nous sur une plus longue période.",
            TILES["gas_bottle_purchase"]["description"]:
                "Commander une bouteille de gaz pour une salle du laboratoire.",
            TILES["funding_project"]["description"]:
                "Signaler un projet que vous voulez déposer à un appel à financement.",
            TILES["vpn_access"]["description"]:
                "Accéder au réseau du laboratoire depuis l'extérieur, pour vous ou une autre personne.",
            TILES["onboarding"]["description"]:
                "Une personne qui rejoint le laboratoire : personnel, doctorat ou stage.",
            TILES["ordre_de_mission"]["description"]:
                "Un déplacement professionnel : conférence, réunion ou campagne de mesures.",
        },
        "en": {
            "Ordre de Mission": "Mission order",
        },
    }
