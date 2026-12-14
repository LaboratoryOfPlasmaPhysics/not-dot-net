import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from not_dot_net.backend.secrets import AppSecrets, generate_secrets_file, read_secrets_file


def test_app_secrets_has_file_encryption_key():
    s = AppSecrets(jwt_secret="j", storage_secret="s", file_encryption_key="k")
    assert s.file_encryption_key == "k"


def test_generate_secrets_file_includes_encryption_key():
    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "secrets.key"
        secrets = generate_secrets_file(path)
        assert secrets.file_encryption_key
        assert len(secrets.file_encryption_key) > 20
        reloaded = read_secrets_file(path)
        assert reloaded.file_encryption_key == secrets.file_encryption_key


from not_dot_net.backend.encrypted_storage import (
    store_encrypted, read_encrypted, mark_for_retention, delete_expired,
    EncryptedFile, ACCESS_PERSONAL_DATA,
)
from not_dot_net.backend.db import session_scope


def _reader(actor_id, email=None):
    """Someone allowed to read personal data; not an ORM user, so taken as is."""
    from types import SimpleNamespace
    return SimpleNamespace(id=actor_id, email=email, is_superuser=True, is_active=True, role="")


@pytest.mark.asyncio
async def test_store_and_read_encrypted_roundtrip():
    from not_dot_net.backend.db import User
    content = b"This is a secret document"
    filename = "id_card.pdf"
    async with session_scope() as session:
        uploader = User(email="uploader@test.local", hashed_password="x")
        session.add(uploader)
        await session.commit()
        await session.refresh(uploader)
        uploader_id = uploader.id

    enc_file = await store_encrypted(content, filename, "application/pdf", uploader_id)
    assert enc_file.id is not None
    assert enc_file.original_filename == filename
    assert enc_file.wrapped_dek is not None
    assert enc_file.nonce is not None

    decrypted, name, ctype = await read_encrypted(enc_file.id, actor=_reader(uploader_id))
    assert decrypted == content
    assert name == filename
    assert ctype == "application/pdf"


@pytest.mark.asyncio
async def test_read_encrypted_logs_personal_data_audit():
    actor_id = uuid.uuid4()
    actor_email = "admin@test.local"
    enc_file = await store_encrypted(b"personal data", "rib.pdf", "application/pdf", None)

    with patch("not_dot_net.backend.audit.log_audit", new_callable=AsyncMock) as audit:
        await read_encrypted(enc_file.id, actor=_reader(actor_id, actor_email))

    audit.assert_awaited_once_with(
        "personal_data", "download",
        actor_id=actor_id,
        actor_email=actor_email,
        target_type="encrypted_file",
        target_id=enc_file.id,
        detail="filename=rib.pdf",
    )


@pytest.mark.asyncio
async def test_encrypted_blob_is_not_plaintext():
    content = b"Super secret bank details RIB"
    enc_file = await store_encrypted(content, "rib.pdf", "application/pdf", None)
    blob = Path(enc_file.storage_path).read_bytes()
    assert blob != content


@pytest.mark.asyncio
async def test_read_encrypted_nonexistent_raises():
    with pytest.raises(ValueError, match="not found"):
        await read_encrypted(uuid.uuid4(), actor=_reader(uuid.uuid4()))


def test_access_personal_data_permission_registered():
    from not_dot_net.backend.permissions import get_permissions
    perms = get_permissions()
    assert ACCESS_PERSONAL_DATA in perms


@pytest.mark.asyncio
async def test_mark_for_retention():
    enc_file = await store_encrypted(b"data", "f.pdf", "application/pdf", None)
    await mark_for_retention(enc_file.id, days=30)
    async with session_scope() as session:
        reloaded = await session.get(EncryptedFile, enc_file.id)
        assert reloaded.retained_until is not None


@pytest.mark.asyncio
async def test_delete_expired_removes_past_retention():
    enc_file = await store_encrypted(b"old data", "old.pdf", "application/pdf", None)
    blob_path = Path(enc_file.storage_path)
    assert blob_path.exists()
    async with session_scope() as session:
        reloaded = await session.get(EncryptedFile, enc_file.id)
        reloaded.retained_until = datetime.now(timezone.utc) - timedelta(days=1)
        await session.commit()
    count = await delete_expired()
    assert count == 1
    assert not blob_path.exists()
    async with session_scope() as session:
        assert await session.get(EncryptedFile, enc_file.id) is None


@pytest.mark.asyncio
async def test_delete_expired_keeps_future_retention():
    enc_file = await store_encrypted(b"fresh data", "fresh.pdf", "application/pdf", None)
    await mark_for_retention(enc_file.id, days=30)
    count = await delete_expired()
    assert count == 0


@pytest.mark.asyncio
async def test_read_encrypted_rejects_blob_path_outside_encrypted_storage(tmp_path):
    outside = tmp_path / "outside.enc"
    outside.write_bytes(b"not an encrypted blob")

    async with session_scope() as session:
        enc_file = EncryptedFile(
            wrapped_dek=b"wrapped",
            nonce=b"nonce",
            storage_path=str(outside),
            original_filename="outside.pdf",
            content_type="application/pdf",
        )
        session.add(enc_file)
        await session.commit()
        file_id = enc_file.id

    with pytest.raises(ValueError, match="outside encrypted storage"):
        await read_encrypted(file_id, actor=_reader(uuid.uuid4()))


@pytest.mark.asyncio
async def test_delete_expired_skips_bad_row_and_purges_the_rest(tmp_path):
    """One corrupt/legacy row (path outside encrypted storage) must not abort
    the whole purge: it is skipped (never unlinked), the rest is deleted."""
    outside = tmp_path / "do-not-delete.txt"
    outside.write_text("keep me")

    good = await store_encrypted(b"old data", "old.pdf", "application/pdf", None)
    good_blob = Path(good.storage_path)
    async with session_scope() as session:
        reloaded = await session.get(EncryptedFile, good.id)
        reloaded.retained_until = datetime.now(timezone.utc) - timedelta(days=1)
        bad = EncryptedFile(
            wrapped_dek=b"wrapped",
            nonce=b"nonce",
            storage_path=str(outside),
            original_filename="outside.pdf",
            content_type="application/pdf",
            retained_until=datetime.now(timezone.utc) - timedelta(days=1),
        )
        session.add(bad)
        await session.commit()
        bad_id = bad.id

    count = await delete_expired()

    assert count == 1
    assert outside.exists()
    assert not good_blob.exists()
    async with session_scope() as session:
        assert await session.get(EncryptedFile, good.id) is None
        assert await session.get(EncryptedFile, bad_id) is not None
