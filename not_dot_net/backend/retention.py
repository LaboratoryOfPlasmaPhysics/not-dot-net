"""Daily cleanup: no personal file outlives its purpose (GDPR).

Each pass is idempotent and isolated, so one failing never blocks the others:
1. cancel requests abandoned after their link expired (gives files a deadline);
2. purge encrypted files past their deadline;
3. purge plain uploads of finished requests on the same deadline;
4. delete files on disk that no database row references.
"""

import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from not_dot_net.backend import encrypted_storage, workflow_uploads
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.workflow_models import WorkflowFile, WorkflowRequest
from not_dot_net.backend.workflow_service import (
    _RETENTION_DAYS, _TERMINAL_STATUSES, cancel_abandoned_requests,
)

logger = logging.getLogger(__name__)

# A blob is written just before its row commits; never sweep one that young.
_ORPHAN_MIN_AGE_SECONDS = 24 * 3600
_CONTENT_GONE = ("encrypted", "purged", "")


async def run_retention_purge_job() -> None:
    """APScheduler entrypoint. Every step runs even if one fails; any failure
    is then raised so scheduled_jobs records the run as failed."""
    failed = []
    for name, step in (
        ("abandoned requests cancelled", cancel_abandoned_requests),
        ("encrypted files purged", encrypted_storage.delete_expired),
        ("plain uploads purged", purge_expired_plain_uploads),
        ("orphan files swept", sweep_orphan_files),
    ):
        try:
            if count := await step():
                logger.info("Retention: %d %s", count, name)
        except Exception:
            logger.exception("Retention step failed: %s", name)
            failed.append(name)
    if failed:
        raise RuntimeError(f"retention steps failed: {', '.join(failed)}")


async def purge_expired_plain_uploads() -> int:
    """Delete plain uploads of terminal requests past their retention; keep the row."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    purged = 0
    async with session_scope() as session:
        rows = (await session.execute(
            select(WorkflowFile, WorkflowRequest.status, WorkflowRequest.updated_at)
            .join(WorkflowRequest, WorkflowRequest.id == WorkflowFile.request_id)
            .where(
                WorkflowRequest.status.in_(_TERMINAL_STATUSES),
                WorkflowFile.encrypted_file_id.is_(None),
                WorkflowFile.storage_path.not_in(_CONTENT_GONE),
            )
        )).all()
        for wf_file, status, finished_at in rows:
            if finished_at + timedelta(days=_RETENTION_DAYS[status]) > now:
                continue
            try:
                path = workflow_uploads._safe_upload_path(wf_file.storage_path)
            except ValueError:
                logger.warning("Retention skipped upload %s: path outside the upload root", wf_file.id)
                continue
            path.unlink(missing_ok=True)
            wf_file.storage_path = "purged"
            purged += 1
        await session.commit()
    return purged


async def sweep_orphan_files() -> int:
    """Delete files no row references, then the folders left empty.

    A file is kept if its id (the blob's stem, an upload's folder) OR its
    resolved path matches a row: ids survive a changed working directory,
    paths cover uploads stored before per-upload folders.
    """
    async with session_scope() as session:
        blob_ids, blob_paths = _ids_and_paths(
            (await session.execute(select(encrypted_storage.EncryptedFile.id,
                                          encrypted_storage.EncryptedFile.storage_path))).all())
        upload_ids, upload_paths = _ids_and_paths(
            (await session.execute(select(WorkflowFile.id, WorkflowFile.storage_path)
                                   .where(WorkflowFile.storage_path.not_in(_CONTENT_GONE)))).all())
    swept = _sweep(encrypted_storage.ENCRYPTED_DIR,
                   lambda p: p.stem in blob_ids or p.resolve() in blob_paths, blob_ids)
    swept += _sweep(workflow_uploads.UPLOAD_ROOT,
                    lambda p: p.parent.name in upload_ids or p.resolve() in upload_paths, upload_ids)
    return swept


def _ids_and_paths(rows) -> tuple[set[str], set[Path]]:
    return {str(row_id) for row_id, _ in rows}, {Path(p).resolve() for _, p in rows if p}


def _sweep(root: Path, referenced, known: set) -> int:
    if not root.is_dir():
        return 0
    if not known:
        # No row claims anything: far likelier a wrong or freshly bootstrapped
        # database than a store full of orphans. Deleting everything is not undoable.
        logger.warning("Orphan sweep skipped %s: the database references no file there", root)
        return 0
    cutoff = time.time() - _ORPHAN_MIN_AGE_SECONDS
    entries = list(root.rglob("*"))
    # Folder ages are read before any delete: an upload creates its folder just
    # before writing the file, and our own deletes must not make a folder look new.
    old_dirs = [d for d in entries if d.is_dir() and d.stat().st_mtime < cutoff]
    orphans = [p for p in entries
               if p.is_file() and p.stat().st_mtime < cutoff and not referenced(p)]
    for p in orphans:
        p.unlink()
    for d in sorted(old_dirs, key=lambda d: len(d.parts), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    return len(orphans)
