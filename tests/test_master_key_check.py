"""A wrong file_encryption_key is refused at startup (review 2026-12-14, OPS-5).

A recreated k8s Secret with a fresh secrets.key started fine: JWTs just logged
everyone out, and every encrypted download failed later with a generic error.
Worse, new uploads were then encrypted under the second key."""

import pytest

from not_dot_net.backend import encrypted_storage, users
from not_dot_net.backend.encrypted_storage import EncryptedFile, check_master_key
from not_dot_net.backend.migrate import _create_all
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


async def _store_file(url: str):
    _data, wrapped, nonce = encrypted_storage._encrypt_file(b"id card", encrypted_storage._get_master_key())
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(EncryptedFile.__table__.insert().values(
                id=encrypted_storage.uuid.uuid4(), wrapped_dek=wrapped, nonce=nonce,
                storage_path="x.enc", original_filename="id.pdf", content_type="application/pdf",
            ))
    finally:
        await engine.dispose()


async def _empty_database(tmp_path) -> str:
    url = f"sqlite+aiosqlite:///{tmp_path / 'k.db'}"
    await _create_all(url)
    return url


async def test_the_key_that_encrypted_the_files_is_accepted(tmp_path):
    url = await _empty_database(tmp_path)
    await _store_file(url)
    await check_master_key(url)


async def test_another_key_is_refused(tmp_path, monkeypatch):
    url = await _empty_database(tmp_path)
    await _store_file(url)
    monkeypatch.setattr(users, "_secrets", users._secrets.model_copy(update={"file_encryption_key": "a-different-key"}))
    with pytest.raises(RuntimeError, match="file_encryption_key"):
        await check_master_key(url)


async def test_with_no_stored_file_any_key_is_fine(tmp_path, monkeypatch):
    url = await _empty_database(tmp_path)
    monkeypatch.setattr(users, "_secrets", users._secrets.model_copy(update={"file_encryption_key": "a-different-key"}))
    await check_master_key(url)


async def test_an_old_secrets_file_without_a_key_still_starts_when_nothing_is_stored(tmp_path, monkeypatch):
    url = await _empty_database(tmp_path)
    monkeypatch.setattr(users, "_secrets", users._secrets.model_copy(update={"file_encryption_key": ""}))
    await check_master_key(url)
