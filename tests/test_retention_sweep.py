"""No personal file may outlive its purpose (GDPR; OPS-7, OPS-12).

- A request abandoned after its link expired is cancelled, which gives its
  files a deletion deadline.
- Plain (unencrypted) uploads are purged on the same deadline as encrypted ones.
- Files on disk that no database row references are deleted.
"""

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

from not_dot_net.backend import encrypted_storage, workflow_uploads
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.encrypted_storage import EncryptedFile, store_encrypted
from not_dot_net.backend.workflow_models import RequestStatus, WorkflowFile, WorkflowRequest


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _age(path, days):
    old = time.time() - days * 86400
    os.utime(path, (old, old))


async def _creator() -> User:
    async with session_scope() as session:
        user = User(email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", is_active=True, role="")
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def _request(creator, status=RequestStatus.IN_PROGRESS, token_expires_at=None, updated_at=None):
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding", status=status, current_step="newcomer_info",
            created_by=creator.id, target_email="newbie@example.com",
            token="t" if token_expires_at else None, token_expires_at=token_expires_at,
        )
        session.add(req)
        await session.commit()
        if updated_at is not None:
            await session.execute(
                WorkflowRequest.__table__.update().where(WorkflowRequest.id == req.id).values(updated_at=updated_at)
            )
            await session.commit()
        return req.id


async def _attach_encrypted(request_id) -> uuid.UUID:
    enc = await store_encrypted(b"passport", "passport.pdf", "application/pdf", None)
    async with session_scope() as session:
        session.add(WorkflowFile(request_id=request_id, step_key="newcomer_info", field_name="id_document",
                                 filename="passport.pdf", storage_path="encrypted", encrypted_file_id=enc.id))
        await session.commit()
    return enc.id


async def _attach_plain(request_id, root):
    file_id = uuid.uuid4()
    dest = root / str(request_id) / str(file_id) / "cv.pdf"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"%PDF cv")
    async with session_scope() as session:
        session.add(WorkflowFile(id=file_id, request_id=request_id, step_key="newcomer_info",
                                 field_name="cv", filename="cv.pdf", storage_path=str(dest)))
        await session.commit()
    return file_id, dest


async def _status(request_id):
    async with session_scope() as session:
        return (await session.get(WorkflowRequest, request_id)).status


async def test_abandoned_request_is_cancelled_and_its_files_get_a_deadline(monkeypatch, tmp_path):
    from not_dot_net.backend.workflow_service import cancel_abandoned_requests

    monkeypatch.setattr(encrypted_storage, "ENCRYPTED_DIR", tmp_path)
    creator = await _creator()
    abandoned = await _request(creator, token_expires_at=_now() - timedelta(days=31))
    enc_id = await _attach_encrypted(abandoned)
    recent = await _request(creator, token_expires_at=_now() - timedelta(days=5))
    with_staff = await _request(creator)

    assert await cancel_abandoned_requests() == 1

    assert await _status(abandoned) == RequestStatus.CANCELLED
    assert await _status(recent) == RequestStatus.IN_PROGRESS
    assert await _status(with_staff) == RequestStatus.IN_PROGRESS
    async with session_scope() as session:
        assert (await session.get(EncryptedFile, enc_id)).retained_until is not None
        assert (await session.get(WorkflowRequest, abandoned)).token is None


async def test_plain_uploads_are_purged_with_their_request(monkeypatch, tmp_path):
    from not_dot_net.backend.retention import purge_expired_plain_uploads

    monkeypatch.setattr(workflow_uploads, "UPLOAD_ROOT", tmp_path)
    creator = await _creator()
    old_cancelled = await _request(creator, RequestStatus.CANCELLED, updated_at=_now() - timedelta(days=40))
    young_completed = await _request(creator, RequestStatus.COMPLETED, updated_at=_now() - timedelta(days=40))
    open_request = await _request(creator)
    gone_id, gone = await _attach_plain(old_cancelled, tmp_path)
    _, kept_completed = await _attach_plain(young_completed, tmp_path)
    _, kept_open = await _attach_plain(open_request, tmp_path)

    assert await purge_expired_plain_uploads() == 1

    assert not gone.exists()
    assert kept_completed.exists() and kept_open.exists()
    async with session_scope() as session:
        assert (await session.get(WorkflowFile, gone_id)).storage_path == "purged"


async def test_orphan_files_are_swept_but_referenced_and_fresh_ones_stay(monkeypatch, tmp_path):
    from not_dot_net.backend.retention import sweep_orphan_files

    enc_dir, up_dir = tmp_path / "encrypted", tmp_path / "uploads"
    monkeypatch.setattr(encrypted_storage, "ENCRYPTED_DIR", enc_dir)
    monkeypatch.setattr(workflow_uploads, "UPLOAD_ROOT", up_dir)
    creator = await _creator()
    req = await _request(creator)
    enc_id = await _attach_encrypted(req)
    _, plain = await _attach_plain(req, up_dir)
    kept_blob = enc_dir / f"{enc_id}.enc"
    orphan_blob = enc_dir / f"{uuid.uuid4()}.enc"
    fresh_orphan = enc_dir / f"{uuid.uuid4()}.enc"
    orphan_upload = up_dir / str(uuid.uuid4()) / str(uuid.uuid4()) / "left.pdf"
    orphan_upload.parent.mkdir(parents=True)
    for p in (orphan_blob, fresh_orphan, orphan_upload):
        p.write_bytes(b"x")
    for p in (kept_blob, orphan_blob, plain, orphan_upload, orphan_upload.parent, orphan_upload.parent.parent):
        _age(p, 3)
    fresh_upload_dir = up_dir / str(uuid.uuid4())
    fresh_upload_dir.mkdir()

    assert await sweep_orphan_files() == 2

    assert kept_blob.exists() and plain.exists() and fresh_orphan.exists()
    assert not orphan_blob.exists() and not orphan_upload.exists()
    assert not orphan_upload.parent.parent.exists(), "empty folders are removed too"
    assert fresh_upload_dir.exists(), "an upload may be about to write into it"


async def test_a_file_kept_by_path_is_never_swept(monkeypatch, tmp_path):
    """Uploads from before per-upload folders live at <request>/<name>."""
    from not_dot_net.backend.retention import sweep_orphan_files

    monkeypatch.setattr(workflow_uploads, "UPLOAD_ROOT", tmp_path)
    monkeypatch.setattr(encrypted_storage, "ENCRYPTED_DIR", tmp_path / "enc")
    creator = await _creator()
    req = await _request(creator)
    legacy = tmp_path / str(req) / "old.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"x")
    _age(legacy, 3)
    async with session_scope() as session:
        session.add(WorkflowFile(request_id=req, step_key="s", field_name="f",
                                 filename="old.pdf", storage_path=str(legacy)))
        await session.commit()

    assert await sweep_orphan_files() == 0
    assert legacy.exists()


async def test_an_empty_database_never_sweeps_everything(monkeypatch, tmp_path):
    """A wrong DATABASE_URL bootstraps an empty schema: no row then references
    anything, and the sweep must not read that as "every file is an orphan"."""
    from not_dot_net.backend.retention import sweep_orphan_files

    enc_dir = tmp_path / "encrypted"
    monkeypatch.setattr(encrypted_storage, "ENCRYPTED_DIR", enc_dir)
    monkeypatch.setattr(workflow_uploads, "UPLOAD_ROOT", tmp_path / "uploads")
    enc_dir.mkdir()
    blob = enc_dir / f"{uuid.uuid4()}.enc"
    blob.write_bytes(b"x")
    _age(blob, 3)

    assert await sweep_orphan_files() == 0
    assert blob.exists()


def test_a_purged_file_is_shown_as_deleted_not_downloadable():
    from not_dot_net.frontend.workflow_detail import _is_purged

    assert _is_purged(WorkflowFile(request_id=uuid.uuid4(), step_key="s", field_name="f",
                                   filename="a", storage_path="purged"))
    assert _is_purged(WorkflowFile(request_id=uuid.uuid4(), step_key="s", field_name="f",
                                   filename="a", storage_path="encrypted", encrypted_file_id=None))
    assert not _is_purged(WorkflowFile(request_id=uuid.uuid4(), step_key="s", field_name="f",
                                       filename="a", storage_path="data/uploads/x/y/a"))
