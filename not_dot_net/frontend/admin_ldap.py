"""Settings, Directory: try the connection, and pull everyone from AD."""

from nicegui import ui

from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.auth.ldap import count_directory_accounts
from not_dot_net.backend.permissions import check_settings_access
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.i18n import labelled, t
from not_dot_net.frontend.theme import heading


def render_ldap_test(user, on_screen) -> None:
    """`on_screen` gives the config typed in the form, saved or not."""
    ui.separator().classes("my-3")
    ui.label(t("ldap_test_help")).classes("text-sm text-grey-8 mb-2")
    with ui.row().classes("items-center gap-2"):
        username = ui.input(t("ad_admin_username")).props("outlined dense").mark("ldap-test-user")
        password = ui.input(t("password"), password=True).props("outlined dense").mark("ldap-test-password")

        async def test():
            if not username.value or not password.value:
                ui.notify(t("username_password_required"), color="negative")
                return
            try:
                await check_settings_access(user, "ldap")
                cfg = await on_screen()
            except (PermissionError, TypeError, ValueError) as exc:
                notify_error(exc)
                return
            ui.notify(t("ldap_test_running"))
            try:
                count = await count_directory_accounts(cfg, username.value.strip(), password.value)
            except Exception as exc:  # DNS, network, TLS, bind, search: the admin needs the reason
                ui.notify(labelled(t("ldap_test_failed"), exc), color="negative", multi_line=True)
                return
            if count:
                ui.notify(t("ldap_test_success", count=count), color="positive")
            else:
                ui.notify(t("ldap_test_empty"), color="warning", multi_line=True)

        ui.button(t("ldap_test"), icon="cable", on_click=test).props("outline color=primary").mark("ldap-test")


def render_ldap_sync(user):
    """Sync all AD users button — placed inside the LDAP settings expansion."""
    ui.separator().classes("my-3")
    ui.label(t("sync_ad_help")).classes("text-sm text-grey-8 mb-2")

    def open_sync_dialog():
        from not_dot_net.backend.auth.ldap import sync_all_from_ldap, LdapModifyError

        dialog = ui.dialog()
        with dialog, ui.card().classes("w-96"):
            heading(t("sync_ad_users"))
            username_input = ui.input(t("ad_admin_username")).props("outlined dense")
            password_input = ui.input(t("password"), password=True).props("outlined dense")
            error_label = ui.label("").classes("text-negative")
            result_label = ui.label("").classes("text-sm")

            async def do_sync():
                bind_user = username_input.value.strip()
                if not bind_user or not password_input.value:
                    error_label.set_text(t("username_password_required"))
                    return
                error_label.set_text("")
                result_label.set_text(t("sync_ad_running"))
                try:
                    result = await sync_all_from_ldap(bind_user, password_input.value, actor=user)
                except PermissionError as e:
                    notify_error(e)
                    result_label.set_text("")
                    return
                except LdapModifyError as e:
                    msg = str(e)
                    error_label.set_text(
                        t("ad_bind_failed") if "bind" in msg.lower() else msg
                    )
                    result_label.set_text("")
                    return
                summary = t("sync_ad_result",
                            synced=result.synced,
                            provisioned=result.provisioned,
                            skipped=result.skipped,
                            deactivated=result.deactivated)
                if result.errors:
                    summary += f"\n{t('sync_ad_errors', count=len(result.errors))}"
                result_label.set_text(summary)
                ui.notify(summary, color="positive", multi_line=True)
                await log_audit(
                    "settings", "ldap_sync",
                    actor_id=user.id, actor_email=user.email,
                    detail=f"synced={result.synced} provisioned={result.provisioned} "
                           f"skipped={result.skipped} deactivated={result.deactivated} "
                           f"errors={len(result.errors)}",
                )

            with ui.row():
                ui.button(t("sync_ad_users"), on_click=do_sync).props("color=primary")
                ui.button(t("cancel"), on_click=dialog.close).props("flat")

        dialog.open()

    ui.button(t("sync_ad_users"), icon="sync", on_click=open_sync_dialog).props("color=primary")
