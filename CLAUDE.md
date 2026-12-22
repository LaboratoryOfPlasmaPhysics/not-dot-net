# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is this

**not-dot-net** is the LPP (Laboratoire de Physique des Plasmas) intranet. NiceGUI frontend, FastAPI-Users for cookie-backed auth (local + LDAP/AD), SQLAlchemy 2.x async with PostgreSQL in production and SQLite in dev. Configuration is DB-backed via a typed `ConfigSection` registry; secrets live in a separate local file.

## Commands

```bash
# Install (uv recommended)
uv pip install -e .

# Serve (dev mode is auto-detected: no DATABASE_URL → SQLite + auto-admin)
uv run python -m not_dot_net.cli serve --host localhost --port 8088

# Production: export DATABASE_URL first, then serve
DATABASE_URL=postgresql+asyncpg://... \
  uv run python -m not_dot_net.cli serve \
    --secrets-file /secrets/secrets.key \
    --ssl-certfile /tls/cert.pem --ssl-keyfile /tls/key.pem

# Migrations (production)
uv run python -m not_dot_net.cli migrate           # → head
uv run python -m not_dot_net.cli stamp head        # mark migrations as applied

# User admin
uv run python -m not_dot_net.cli create-user <email> <password> --role admin
uv run python -m not_dot_net.cli promote <email|name>
uv run python -m not_dot_net.cli revoke <email|name>
uv run python -m not_dot_net.cli drop-user <email|name>
uv run python -m not_dot_net.cli drop-users        # nukes all non-admins

# LDAP diagnostics
uv run python -m not_dot_net.cli test-ldap <username> <password>

# Tests (NiceGUI testing plugin)
uv run pytest
```

## Architecture

### Bootstrap

`cli.py serve` → `app.main()` → `app.create_app(secrets_file)`:
1. `dev_mode` is determined by `"DATABASE_URL" not in os.environ`.
2. `init_db(database_url)` creates the async engine + session maker.
3. `load_or_create(secrets_file, dev_mode)` reads or generates `secrets.key` (JWT, storage, file_encryption).
4. `init_user_secrets(secrets)` and `set_dev_mode(dev_mode)` wire FastAPI-Users (the latter flips `cookie_secure`).
5. Production: `run_upgrade(database_url)` runs Alembic migrations synchronously *before* the event loop. Dev: `create_db_and_tables` (`Base.metadata.create_all`) on startup.
6. NiceGUI page setups (`login`, `shell`, `workflow_token`, `workflow_detail`, `public_pages`; `setup_wizard` only in production).

### No public REST API

All FastAPI-Users HTTP routers (`/users/*`, `/auth/jwt/*`, `/auth/cookie/*`) and the custom `/auth/local` JWT endpoint were removed — `PATCH /users/me` accepted `{"role":"admin"}` and FastAPI-Users only strips `is_superuser`/`is_active`/`is_verified`. The `cookie_backend` + `current_active_user` dependency are kept to power NiceGUI auth.

The remaining HTTP surface is:
- `POST /auth/login`, `GET /logout` (`frontend/login.py`)
- `GET /workflow/token/{token}` (`frontend/workflow_token.py`)
- `GET /workflow/request/{id}` (`frontend/workflow_detail.py`)
- `GET /workflow/new/{type}` (`frontend/new_request.py`) — the form of one request type; `?copy=<request id>` prefills it, for that request's creator only
- `GET /pages/{slug}` (`frontend/public_page.py`)
- `GET /change-password` (`frontend/change_password.py`) — public on purpose: an expired AD password can't log in. Throttled per username; binds as the user, never as an admin
- `GET /floorplan/image/{id}` (`frontend/floorplan.py`) — immutable, long-cached; same exposure as the guest-visible floor plan page
- `GET /directory/photo/{id}` (`frontend/directory.py`) — profile photo; public for active people like the directory, `manage_users` for inactive ones
- The NiceGUI shell at `/`

### Navigation

`frontend/shell.py` drives the main page from `DESTINATIONS`: key, label,
icon, permission, and `place` — `"bar"` (tab bar), `"admin"` (the Admin
menu) or `"hidden"` (reached by a button, e.g. New request). Tab values are
these keys, never translated labels, so `?tab=<key>` and the stored active
tab survive a language switch. Add a page by adding a row.

### Module-level dependency injection

Following idiomatic FastAPI-Users:
- `backend/db.py`: `init_db()`, `get_async_session()`, `get_user_db()`, `session_scope()` (for non-DI services).
- `backend/users.py`: `init_user_secrets()`, `set_dev_mode()`, `get_user_manager()`, `current_active_user`, `current_active_user_optional`.

Both must be initialized before dependencies are usable. `create_app()` orchestrates the order.

### Configuration & secrets

- `backend/app_config.py`: `ConfigSection[T]` generic backed by an `app_setting` JSON row per prefix. Each module declares its schema (`section("ldap", LdapConfig, ...)`, etc.). Admin UI at `/` → Settings auto-renders forms from the registry. Its menu is `_settings_groups()` in `admin_settings.py` (add a section by adding a row; an unplaced registry section lands under System), drawn by `settings_menu.py`; a section opens at `/?tab=settings&section=<key>`.
- `backend/secrets.py`: `AppSecrets` lives in a 0o600 JSON file (`secrets.key` by default). Library functions raise (`FileNotFoundError`, `RuntimeError`); `app.create_app` translates failures into `SystemExit(1)`.
- The only env var is `DATABASE_URL` (and optional `ALLOWED_ORIGINS` for Socket.IO CORS, `TRUSTED_PROXIES` for which peers may set `X-Forwarded-For`; default: private ranges, i.e. the cluster's pods). Without `DATABASE_URL` the app is in dev mode and refuses to listen on anything but loopback.

### Workflow modules

The request lifecycle is split across four modules — importing the wrong one is
the usual mistake:

- `backend/workflow_config.py` — the `workflows` `ConfigSection` (`WorkflowsConfig`,
  `workflows_config`). Separate from the service so `field_definitions` and
  `verification` can import it at module level; importing it from the service
  created a cycle both sides dodged with function-local imports.
- `backend/workflow_uploads.py` — `UPLOAD_ROOT`, `validate_upload`,
  `_safe_upload_path`, `persist_workflow_upload`.
- `backend/workflow_ad_account.py` — the `ad_account_creation` step type:
  sAM/mail/home derivation, password generation, `handle_ad_account_creation`.
- `backend/workflow_service.py` — create/submit/cancel/delete/save_draft, queries,
  notification fan-out.

**Service-layer authorization is mandatory, never opt-in.** `check_permission`
and `has_permissions` treat a `None` actor as *no permissions*, so a service
guard is a plain `await check_permission(actor, PERM)` — there is no
`if actor is not None:` wrapper to forget. An internal caller with genuinely no
user (the workflow engine recording a tenure, dev seeding) passes
`permissions.SYSTEM_ACTOR`, which is named and greppable. A test in
`test_service_authorization.py` fails if the opt-in pattern is reintroduced.

**The engine knows no workflow keys.** A workflow that should record a
`UserTenure` on completion declares `tenure: TenureHookConfig` (in `config.py`),
which also names the request-data keys to read — `submit_step` gates on
`wf.tenure` and `status == COMPLETED`, never on `req.type == "onboarding"`.
Likewise the new-request returning-person picker keys off `wf.tenure` and
`wf.target_email_field` rather than literals. `WorkflowsConfig` carries a
`model_validator(mode="before")` that back-fills the hook for an onboarding
config saved before the field existed; it is inert once the editor re-saves
(`model_dump` always writes the key). `compute_warnings` flags a hook field that
matches no declared field.

**Test seams live where the name is used, not where it is defined.** The LDAP
primitives are imported into `workflow_ad_account`'s namespace so tests
monkeypatch them *there*; `UPLOAD_ROOT` is patched on `workflow_uploads` (and
`delete_request` reads it as `workflow_uploads.UPLOAD_ROOT`, never a copy); and
`_send_token_link` calls `mail.send_mail` through the module so
`patch("not_dot_net.backend.mail.send_mail")` still reaches it. Patch the wrong
module and the AD tests hit real DNS.

### Workflow tokens

- `WorkflowRequest.token` is a UUID4 string. `submit_step` regenerates it whenever the next step is assigned to `target_person`; the matching email goes out via `_fire_notifications` / `_send_token_link`.
- The `WorkflowEvent.actor_token` column was dropped (migration 0009) — `save_draft` had been persisting the cleartext target_person token in every event row, leaking it to anyone with audit-log access.
- Regenerating a token resets `verification_code_hash` so the previous code can't be reused on the new URL.
- Only `sha256(token)` is stored (migration 0026); the clear link exists on the instance as `link_token` just long enough to be mailed. A token actor must also have entered the email code within 12 h (`token_verified_at`); `_check_token` enforces both, so the page structure is no longer the gate. At most `MAX_CODES_PER_LINK` codes per link.
- Session JWTs carry the user's `session_version`; logout and password change bump it (`end_sessions`), which ends every session of that user.

### Email handling

Emails are normalized to lowercase on write (e.g. `target_email`); auth-relevant comparisons (`target_person` step, actionable filters) use case-insensitive lookups. AD-provisioned users keep whatever case AD returned, but lookups still match.

### Encrypted file storage

`backend/encrypted_storage.py` — AES-256-GCM envelope encryption per file, DEK wrapped with the master key from `secrets.key`. `access_personal_data` permission gates download. `mark_for_retention` schedules eventual deletion.

Plain-file workflow uploads land in `data/uploads/<request_id>/`. `_safe_upload_path` validates the resolved path stays under `UPLOAD_ROOT` before serving — guards against corrupted DB rows pointing at arbitrary paths.

### Frontend pages

NiceGUI pages in `frontend/` expose a `setup()` or `render(user)` that registers `@ui.page` routes. They import dependencies from `backend/users.py` and use `check_permission` for callback-level guards.

Shared look and behaviour (UX review 2026-12-22):
- `frontend/theme.py` owns colours, shared CSS and titles. Never call `ui.colors()` on a page: it resets every other colour. Titles go through `heading()` / `page_heading()`, never a big `ui.label`; the shell draws each tab's title. Text greys: `text-grey-8` or darker.
- `ui.notify` followed by `ui.navigate.to` loses the message: use `leaving.leave_to(url, message)`; the target page calls `show_message_left()`.
- `render_step_form` arms a "leave this page?" warning on the first change; every successful save must call `leaving.nothing_unsaved()`.
- New request is a tab of tiles (plain links) plus one page per form. A tile's sentence and icon are `WorkflowConfig.description` / `icon`; defaults live in `default_workflows.TILES` and also fill settings saved before the fields existed.
- Custom pages may declare a `language`; two pages sharing a `translation_group` are versions of one page (set only through `link_translation`). Reader-facing lists go through `for_reader()`; addresses open the reader's version unless `?exact=1`. Drafts are collapsed among themselves only, so one whose translation is already published stays listed. Section names are translated by a glossary (`section_names_config`, edited from the Pages tab); one without an entry shows as typed in every language.
- Text searches compare `backend/text.plain()` on both sides, so accents and case never matter.
- `frontend/search.py` is the header search. Each group loads only what that person may already see; a new kind of content is one loader added to `load_groups`.
- Details of a card open in `widgets.SidePanel` (People, Bookings), never inside the card.
- `_render_form` returns `on_screen()`, the values typed but not saved; the mail and LDAP tests use it and re-check the right on each click.
- A new permission needs `perm_<key>` and `perm_<key>_help` in both languages (a test checks).
- A form in Settings uses `leaving.UnsavedChanges(widgets, form=key)` (`draw_note()` beside Save, `saved()` after a save); an edit window calls `leaving.guard_dialog(dialog, key)`.
- A vocabulary is deleted only through `vocabulary_usage.delete_vocabulary`, which refuses one that a form or the app reads.
- `User.other_phones` is comma-separated here and multi-valued in AD (`otherTelephone`); AD writes go through `ldap.modify_payload()`.
- IT acts on one person's AD account through `backend/ad_person_actions.py` (superuser, checked there): unlock, groups. Only `ad_account.eligible_groups` can be changed; compare DNs with `ldap.same_dn()`.
- "Label: value" goes through `i18n.labelled()` (French spaces its colon).
- The address follows the tab (`_Navigation._put_in_address`), and Back/Forward come back as `HISTORY_EVENT`.
- Emails, phones and dates are checked by the form *and* by `submit_step` (`_refuse_unreadable_values`).

### Audit log

`list_audit_events()` returns `AuditEventView` DTOs (not the ORM rows) — resolved display names live in `actor_display`/`target_display`, the persisted `actor_id`/`actor_email`/`target_id` columns are never overwritten. Non-UUID actor/target ids are tolerated (skipped during resolution rather than crashing).

### Testing

Tests use `nicegui.testing.User` (configured via pytest plugin in `pyproject.toml`: `-p nicegui.testing.user_plugin`). The test entry point is `not_dot_net/app.py`. Shared `conftest.py` provides an autouse in-memory SQLite fixture and dev secrets.
