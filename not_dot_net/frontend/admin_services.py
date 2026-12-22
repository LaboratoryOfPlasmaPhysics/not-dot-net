"""Services edited with a form (UX-12). Their glossary keeps the YAML editor."""

from nicegui import ui
from pydantic import ValidationError

from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.permissions import check_settings_access
from not_dot_net.config import ServiceEntry, services_config
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.i18n import t
from not_dot_net.frontend.leaving import guard_dialog
from not_dot_net.frontend.widgets import chip_list_editor, confirm_dialog

# Form order: what every service needs first, then the optional extras.
TEXT_FIELDS = ("name", "url", "category", "description", "doc_url", "icon", "image")


async def render_services_editor(user) -> None:
    async def save(change) -> bool:
        """Apply `change` to the stored list and save it. False if refused."""
        try:
            await check_settings_access(user, "services")
            cfg = await services_config.get()
            services = list(cfg.services)
            change(services)
            await services_config.set(cfg.model_copy(update={"services": services}))
        except (PermissionError, ValidationError, ValueError) as exc:
            notify_error(exc)
            return False
        await log_audit("settings", "update", actor_id=user.id, actor_email=user.email, detail="section=services")
        ui.notify(t("settings_saved"), color="positive")
        await service_list.refresh()
        return True

    async def open_form(index: int | None) -> None:
        services = (await services_config.get()).services
        entry = services[index] if index is not None else ServiceEntry.model_construct(name="")
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-xl"):
            inputs = {name: ui.input(t(f"service_{name}"), value=getattr(entry, name))
                      .props("outlined dense stack-label").classes("w-full").mark(f"service-{name}")
                      for name in TEXT_FIELDS}
            tags = chip_list_editor(entry.tags, label=t("service_tags"))

            def put(services: list) -> None:
                # simplify: edits by position in the list as it is saved; two admins
                # reordering at once could edit the wrong row. Key on name if it matters.
                new = ServiceEntry(**{name: (w.value or "").strip() for name, w in inputs.items()},
                                   tags=list(tags.value))
                if index is None:
                    services.append(new)
                else:
                    services[index] = new

            async def submit():
                if await save(put):
                    dialog.close()

            with ui.row().classes("w-full justify-end"):
                ui.button(t("cancel"), on_click=dialog.close).props("flat")
                ui.button(t("save"), on_click=submit).props("color=primary").mark("service-save")
        guard_dialog(dialog, "service")
        dialog.open()

    @ui.refreshable
    async def service_list() -> None:
        services = (await services_config.get()).services
        if not services:
            ui.label(t("services_none_yet")).classes("text-sm text-grey-8")
        for index, entry in enumerate(services):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon(entry.icon or "apps").classes("text-primary")
                ui.label(entry.name).classes("font-medium")
                ui.label(entry.category).classes("text-sm text-grey-8")
                ui.label(entry.url).classes("text-sm text-grey-8 ellipsis")
                ui.space()
                edit = ui.button(icon="edit", on_click=lambda i=index: open_form(i)
                                 ).props("flat dense").mark(f"service-edit-{index}")
                edit.props["aria-label"] = f"{t('edit')} {entry.name}"
                remove = confirm_dialog(t("confirm_delete_service", name=entry.name),
                                        lambda i=index: save(lambda services: services.pop(i)),
                                        confirm_label=t("delete"))
                delete = ui.button(icon="delete", on_click=remove.open
                                   ).props("flat dense color=negative").mark(f"service-delete-{index}")
                delete.props["aria-label"] = f"{t('delete')} {entry.name}"

    await service_list()
    ui.button(t("add_service"), icon="add", on_click=lambda: open_form(None)
              ).props("flat color=primary").mark("service-add")
