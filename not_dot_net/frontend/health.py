"""Probe targets for k8s (OPS-4). Unauthenticated, and they say nothing but up or down.

Liveness fails only on what a restart fixes (the mail worker died); readiness
fails on the database, which a restart would not fix and would loop on."""

import logging

from fastapi import APIRouter
from sqlalchemy import text
from starlette.responses import PlainTextResponse

from not_dot_net.backend import mail_outbox
from not_dot_net.backend.db import session_scope

logger = logging.getLogger(__name__)

health_router = APIRouter(tags=["health"])


@health_router.get("/healthz", include_in_schema=False)
async def healthz():
    if not mail_outbox.worker_running():
        return PlainTextResponse("mail worker stopped", status_code=503)
    return PlainTextResponse("ok")


@health_router.get("/readyz", include_in_schema=False)
async def readyz():
    try:
        async with session_scope() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Readiness check: database unreachable: %s", exc)
        return PlainTextResponse("database unreachable", status_code=503)
    return PlainTextResponse("ok")
