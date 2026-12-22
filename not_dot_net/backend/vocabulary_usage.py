"""Who uses a stored vocabulary, and deleting one nobody uses."""

from not_dot_net.backend.field_definitions import field_definitions_config, resolve_step_fields
from not_dot_net.backend.permissions import check_settings_access
from not_dot_net.backend.vocabularies import vocabularies_config
from not_dot_net.backend.workflow_config import workflows_config

# Read by name in the code: people, statistics, users and bookings.
APP_VOCABULARIES = frozenset({"teams", "sites", "employers", "employment_statuses"})


class VocabularyInUse(Exception):
    def __init__(self, key: str, forms: list[str]):
        self.key = key
        self.forms = forms
        self.by_app = key in APP_VOCABULARIES
        super().__init__(f"vocabulary '{key}' is in use")


async def forms_using(key: str) -> list[str]:
    """Names of the request types and field definitions offering this list."""
    workflows = (await workflows_config.get()).workflows
    definitions = (await field_definitions_config.get()).definitions
    names = [
        wf.label for wf in workflows.values()
        if any([field.options_key == key for step in wf.steps for field in await resolve_step_fields(step)])
    ]
    return names + [d.label or d.key for d in definitions.values() if d.options_key == key]


async def delete_vocabulary(key: str, *, actor) -> None:
    await check_settings_access(actor, "vocabularies")
    forms = await forms_using(key)
    if forms or key in APP_VOCABULARIES:
        raise VocabularyInUse(key, forms)
    cfg = await vocabularies_config.get()
    cfg.vocabularies.pop(key, None)
    await vocabularies_config.set(cfg)
