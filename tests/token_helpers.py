"""The newcomer link only acts after its email code was entered (SR-1)."""

from not_dot_net.backend.verification import generate_verification_code, verify_code


async def unlocked(req) -> str:
    """Enter the email code for `req`'s current link; return the link in clear."""
    assert await verify_code(req.id, await generate_verification_code(req.id))
    return req.link_token


async def accept_any_code(request_id, _code) -> bool:
    """Stand-in for verify_code in page tests: any code passes, and the
    backend's verified mark is set the way the real check sets it."""
    from datetime import datetime, timezone
    from not_dot_net.backend.db import session_scope
    from not_dot_net.backend.workflow_models import WorkflowRequest
    async with session_scope() as session:
        req = await session.get(WorkflowRequest, request_id)
        req.token_verified_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
    return True
