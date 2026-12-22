"""What IT does to one person's AD account from the directory: unlock it, change its groups.

Superuser only, bound with the credentials IT typed: there is no service account.
"""

import asyncio
import uuid
from dataclasses import dataclass

from not_dot_net.backend.ad_account_config import ad_account_config
from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.auth.ldap import (
    LdapModifyError, ldap_add_to_groups, ldap_config, ldap_read_groups, ldap_remove_from_groups,
    ldap_unlock_account, same_dn,
)
from not_dot_net.backend.db import AuthMethod, User, session_scope
from not_dot_net.backend.permissions import is_superuser_now

Credentials = tuple[str, str]


@dataclass(frozen=True)
class PersonGroups:
    offered: dict[str, bool]  # DN -> is a member; the only ones that may be changed
    others: list[str]


async def _ad_account(person_id: uuid.UUID, actor) -> User:
    if not await is_superuser_now(actor):
        raise PermissionError("Only a superuser can change someone's AD account")
    async with session_scope() as session:
        person = await session.get(User, person_id)
    if person is None or person.auth_method != AuthMethod.LDAP or not person.ldap_dn:
        raise ValueError("This person has no AD account")
    return person


async def _audit(action: str, person: User, actor, detail: str) -> None:
    await log_audit("user", action, actor_id=actor.id, actor_email=actor.email,
                    target_type="user", target_id=person.id, detail=detail)


async def unlock_account(person_id: uuid.UUID, credentials: Credentials, *, actor) -> bool:
    """False when the account was not locked: the login problem lies elsewhere."""
    person = await _ad_account(person_id, actor)
    was_locked = await asyncio.to_thread(
        ldap_unlock_account, person.ldap_dn, *credentials, await ldap_config.get())
    await _audit("unlock_account", person, actor, f"ad_dn={person.ldap_dn} was_locked={was_locked}")
    return was_locked


async def read_groups(person_id: uuid.UUID, credentials: Credentials, *, actor) -> PersonGroups:
    """Read from AD now: the copy kept here dates from the last login or sync."""
    person = await _ad_account(person_id, actor)
    current = await asyncio.to_thread(ldap_read_groups, person.ldap_dn, *credentials, await ldap_config.get())
    eligible = (await ad_account_config.get()).eligible_groups
    return PersonGroups(
        offered={group: _is_in(group, current) for group in eligible},
        others=[group for group in current if not _is_in(group, eligible)],
    )


async def change_groups(
    person_id: uuid.UUID, credentials: Credentials, *, add: list[str], remove: list[str], actor,
) -> dict[str, str]:
    """Returns {group: reason} for the ones AD refused."""
    person = await _ad_account(person_id, actor)
    eligible = (await ad_account_config.get()).eligible_groups
    if not all(_is_in(group, eligible) for group in [*add, *remove]):
        raise ValueError("This group can't be changed from here")

    failures = {
        **await _write(ldap_add_to_groups, person.ldap_dn, add, credentials),
        **await _write(ldap_remove_from_groups, person.ldap_dn, remove, credentials),
    }
    added = [group for group in add if group not in failures]
    removed = [group for group in remove if group not in failures]
    if added or removed:
        await _remember_groups(person.id, added, removed)
        await _audit("change_groups", person, actor, f"ad_dn={person.ldap_dn} added={added} removed={removed}")
    return failures


async def _write(operation, dn: str, groups: list[str], credentials: Credentials) -> dict[str, str]:
    if not groups:
        return {}
    try:
        return await asyncio.to_thread(operation, dn, groups, *credentials, await ldap_config.get())
    except LdapModifyError as exc:  # what the other operation changed must still be recorded
        return dict.fromkeys(groups, str(exc))


async def _remember_groups(person_id: uuid.UUID, added: list[str], removed: list[str]) -> None:
    async with session_scope() as session:
        person = await session.get(User, person_id)
        kept = [group for group in person.member_of or [] if not _is_in(group, [*added, *removed])]
        person.member_of = [*kept, *added]
        await session.commit()


def _is_in(group: str, groups: list[str]) -> bool:
    return any(same_dn(group, other) for other in groups)
