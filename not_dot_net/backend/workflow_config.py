"""The `workflows` config section.

Lives apart from `workflow_service` so that modules needing only the workflow
*definitions* (field_definitions, verification) can import them at module level:
importing them from the service created a cycle that both sides worked around
with function-local imports.
"""

from pydantic import BaseModel, Field, model_validator

from not_dot_net.backend.app_config import section
from not_dot_net.backend.default_workflows import default_workflow_translations, default_workflows, with_missing_tiles
from not_dot_net.config import TenureHookConfig, WorkflowConfig, step_display


class WorkflowsConfig(BaseModel):
    token_expiry_days: int = 30
    # Days after the newcomer's link expired before the unfinished request is
    # cancelled, which schedules its personal documents for deletion.
    abandoned_after_days: int = 30
    verification_code_expiry_minutes: int = 15
    max_upload_size_mb: int = 10
    workflows: dict[str, WorkflowConfig] = Field(default_factory=default_workflows)
    # locale -> {text as written above: text shown}; names only, never keys (UX-4).
    translations: dict[str, dict[str, str]] = Field(default_factory=default_workflow_translations)

    def localized(self, locale: str) -> "WorkflowsConfig":
        """A copy for display, with workflow, step and document names in `locale`.

        Keys and logic are untouched, so never save it: it would freeze one language.
        """
        glossary = self.translations.get(locale, {})
        return self.model_copy(update={"workflows": {
            key: _localized_workflow(wf, lambda text: glossary.get(text, text))
            for key, wf in self.workflows.items()
        }})

    @model_validator(mode="before")
    @classmethod
    def _backfill_legacy_tiles(cls, data):
        return with_missing_tiles(data) if isinstance(data, dict) else data

    @model_validator(mode="before")
    @classmethod
    def _backfill_legacy_tenure_hook(cls, data):
        """Give a pre-hook saved onboarding config its tenure hook back.

        Configs stored before `WorkflowConfig.tenure` existed carry no `tenure`
        key, which would parse as None and silently stop recording tenures on
        upgrade. Only the absent case is filled: the editor always writes the
        key (`model_dump` emits None), so an admin who deliberately clears the
        hook keeps it cleared.
        """
        if not isinstance(data, dict):
            return data
        workflows = data.get("workflows")
        if not isinstance(workflows, dict):
            return data
        legacy = workflows.get("onboarding")
        if not isinstance(legacy, dict) or "tenure" in legacy:
            return data
        # Copy rather than mutate — `get()` hands out the cached raw JSON.
        return {
            **data,
            "workflows": {
                **workflows,
                "onboarding": {**legacy, "tenure": TenureHookConfig().model_dump(mode="json")},
            },
        }


workflows_config = section("workflows", WorkflowsConfig, label="Workflows")


def config_texts(cfg: WorkflowsConfig) -> list[str]:
    """Every text `localized` translates, once each, in config order."""
    names = (
        name
        for wf in cfg.workflows.values()
        for name in (wf.label, wf.description, *map(step_display, wf.steps),
                     *(doc for docs in wf.document_instructions.values() for doc in docs))
    )
    return list(dict.fromkeys(name for name in names if name))


def _localized_workflow(wf: WorkflowConfig, translate) -> WorkflowConfig:
    return wf.model_copy(update={
        "label": translate(wf.label),
        "description": translate(wf.description),
        "steps": [s.model_copy(update={"label": translate(step_display(s))}) for s in wf.steps],
        "document_instructions": {
            status: [translate(doc) for doc in docs] for status, docs in wf.document_instructions.items()
        },
    })
