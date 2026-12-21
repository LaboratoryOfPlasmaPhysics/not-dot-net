import asyncio
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from not_dot_net.backend.db import Base
import not_dot_net.backend.db as db_module
from not_dot_net.backend.secrets import AppSecrets
from not_dot_net.backend.users import init_user_secrets


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
    # Match production PostgreSQL semantics so FK violations surface in tests.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@pytest.fixture()
async def mock_ad_effects(monkeypatch):
    """Monkeypatch AD effect handlers to avoid requiring real LDAP credentials in tests."""
    from not_dot_net.backend.workflow_effects import EFFECT_REGISTRY, EffectResult
    
    async def fake_run(request, step, action, params, ad_creds, actor):
        return EffectResult(kind="ad_add_to_groups", succeeded=True)
    
    monkeypatch.setattr(EFFECT_REGISTRY["ad_add_to_groups"], "run", fake_run)


@pytest.fixture(autouse=True)
async def setup_db(request, monkeypatch):
    """Set up an in-memory SQLite DB and dev secrets for each test."""
    init_user_secrets(AppSecrets(jwt_secret="test-secret-that-is-long-enough-for-hs256", storage_secret="test-storage", file_encryption_key="test-file-encryption-key-32bytes!"))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    event.listen(engine.sync_engine, "connect", _enable_sqlite_foreign_keys)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    old_engine, old_session = db_module._engine, db_module._async_session_maker
    db_module._engine = engine
    db_module._async_session_maker = session_maker

    # The NiceGUI user fixture executes not_dot_net/app.py main(): its
    # init_db() would rebind the engine to ./dev.db mid-test, and its dev
    # startup work (create_all, default-admin seeding, outbox worker) runs
    # as NiceGUI background tasks racing the test body and teardown
    # (refresh on a disposed engine, concurrent commits on the shared
    # in-memory SQLite connection). Patch it all out — but only for tests
    # that use the user fixture; other tests call these functions directly
    # and need the real ones. The user fixture runs app.py via runpy
    # (__mp_main__), which re-imports names at exec time, so the patches
    # must go on the SOURCE modules.
    if "user" in request.fixturenames:
        import not_dot_net.app as app_module
        import not_dot_net.backend.mail_outbox as mail_outbox_module
        import not_dot_net.backend.users as users_module

        async def _noop_create_tables():
            return None

        async def _noop_default_admin(email, password):
            return None

        async def _noop_worker():
            # Idles like the real worker: /healthz reads a finished one as dead.
            await asyncio.Event().wait()

        monkeypatch.setattr(db_module, "init_db", lambda url: None)
        monkeypatch.setattr(app_module, "init_db", lambda url: None)
        monkeypatch.setattr(db_module, "create_db_and_tables", _noop_create_tables)
        monkeypatch.setattr(app_module, "create_db_and_tables", _noop_create_tables)
        monkeypatch.setattr(users_module, "ensure_default_admin", _noop_default_admin)
        monkeypatch.setattr(app_module, "ensure_default_admin", _noop_default_admin)
        monkeypatch.setattr(mail_outbox_module, "run_outbox_worker", _noop_worker)

        import not_dot_net.backend.vocabularies as vocabularies_module

        async def _noop_seed_vocabularies():
            return None

        monkeypatch.setattr(vocabularies_module, "ensure_vocabularies_seeded",
                            _noop_seed_vocabularies)
        monkeypatch.setattr(vocabularies_module, "ensure_default_term_labels",
                            _noop_seed_vocabularies)

    from not_dot_net.backend.models import register_all_models
    register_all_models()

    # Each test gets a fresh in-memory DB, but the ConfigSection cache is module
    # state — without this a section read in one test is served to the next.
    from not_dot_net.backend.app_config import invalidate_config_cache
    from not_dot_net.backend.auth import login_throttle
    invalidate_config_cache()
    login_throttle.reset()

    # create_app's include_router nests each router's lifespan into the app's.
    # NiceGUI's per-test reset drops the routes but keeps that nesting, so it
    # grew with every `user` test until startup hit RecursionError.
    from nicegui import app as nicegui_app
    app_lifespan = nicegui_app.router.lifespan_context

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    nicegui_app.router.lifespan_context = app_lifespan
    invalidate_config_cache()
    login_throttle.reset()
    await engine.dispose()
    db_module._engine, db_module._async_session_maker = old_engine, old_session
