"""Import/export pages, booking resources and tenures as JSON.

A content transfer between instances, not a backup: bookings, availability
windows and floor plans stay behind. Back up with pg_dump.
"""

import asyncio
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, UTC
from urllib.parse import unquote

from sqlalchemy import func, select

from not_dot_net.backend.booking_models import Resource, ResourceStatus
from not_dot_net.backend.db import session_scope, User
from not_dot_net.backend.page_files import page_file_url, save_page_file
from not_dot_net.backend.page_models import Page
from not_dot_net.backend.page_service import PAGE_LANGUAGES, _validate_slug, clean_section
from not_dot_net.backend.tenure_service import UserTenure


def _iter_import_items(data) -> tuple[list[dict], int]:
    if not isinstance(data, list):
        return [], 1
    skipped = sum(1 for item in data if not isinstance(item, dict))
    return [item for item in data if isinstance(item, dict)], skipped


def _clean_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_int(value, default: int) -> int:
    """Coerce a JSON scalar to int; fall back to `default` on garbage.

    Untyped import JSON may carry a string where an int column is expected; on
    PostgreSQL that aborts the whole batch INSERT. Coerce defensively instead.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_dict(value, default):
    """Coerce a JSON object to dict; fall back to `default` on null/garbage.

    `Resource.specs` is a JSON column, not a string — running it through
    _as_str discarded every imported resource's hardware specs silently.
    """
    return value if isinstance(value, dict) else default


def _as_str(value, default):
    """Coerce a JSON scalar to str; fall back to `default` on null/garbage.

    Same rationale as _as_int: an explicit null or a non-string in a NOT NULL
    string column aborts the whole batch at commit on PostgreSQL.
    """
    return value if isinstance(value, str) else default


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _serialize_page(p: Page) -> dict:
    return {
        "title": p.title,
        "slug": p.slug,
        "content": p.content,
        "sort_order": p.sort_order,
        "published": p.published,
        "section": p.section,
        "language": p.language,
        "translation_group": p.translation_group,
    }


def _serialize_resource(r: Resource, owner_email: str | None) -> dict:
    return {
        "name": r.name,
        "resource_type": r.resource_type,
        "description": r.description,
        "location": r.location,
        "specs": r.specs,
        "active": r.active,
        "status": r.status,
        "owner_email": owner_email,
    }


async def _emails_by_id(session, user_ids) -> dict:
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.email).where(User.id.in_(user_ids)))
    return dict(rows.all())


async def _user_id_by_email(session, email) -> uuid.UUID | None:
    email = _clean_text(email)
    if not email:
        return None
    # Case-insensitive: AD-provisioned users keep whatever case AD returned.
    return (await session.execute(
        select(User.id).where(func.lower(User.email) == email.lower())
    )).scalar_one_or_none()


def _as_status(value, default: str) -> str:
    return value if value in {s.value for s in ResourceStatus} else default


async def export_pages() -> list[dict]:
    async with session_scope() as session:
        result = await session.execute(select(Page).order_by(Page.sort_order, Page.title))
        return [_serialize_page(p) for p in result.scalars().all()]


async def export_resources() -> list[dict]:
    async with session_scope() as session:
        resources = (await session.execute(select(Resource).order_by(Resource.name))).scalars().all()
        emails = await _emails_by_id(session, {r.owner_user_id for r in resources if r.owner_user_id})
        return [_serialize_resource(r, emails.get(r.owner_user_id)) for r in resources]


def _serialize_tenure(t: UserTenure, email: str) -> dict:
    return {
        "user_email": email,
        "status": t.status,
        "employer": t.employer,
        "team": t.team,
        "start_date": t.start_date.isoformat(),
        "end_date": t.end_date.isoformat() if t.end_date else None,
        "notes": t.notes,
    }


async def export_tenures() -> list[dict]:
    async with session_scope() as session:
        result = await session.execute(
            select(UserTenure).order_by(UserTenure.user_id, UserTenure.start_date)
        )
        tenures = result.scalars().all()
        email_map = await _emails_by_id(session, {t.user_id for t in tenures})
        return [_serialize_tenure(t, email_map.get(t.user_id, "unknown")) for t in tenures]


async def export_all(*, actor) -> dict:
    """Pages and resources for `manage_settings`; tenures, which are HR
    history, only if the actor also has `manage_users` (SEC-7)."""
    from not_dot_net.backend.permissions import check_permission, has_permissions
    await check_permission(actor, "manage_settings")
    pages, resources = await asyncio.gather(export_pages(), export_resources())
    data = {
        "version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "pages": pages,
        "resources": resources,
    }
    if await has_permissions(actor, "manage_users"):
        data["tenures"] = await export_tenures()
    return data


def _is_valid_slug(slug: str) -> bool:
    try:
        _validate_slug(slug)
    except ValueError:
        return False
    return True


def _as_page_language(value, default: str) -> str:
    return value if value in ("", *PAGE_LANGUAGES) else default


async def import_pages(data: list[dict], *, replace: bool = False) -> dict[str, int]:
    items, skipped = _iter_import_items(data)
    created, updated = 0, 0
    async with session_scope() as session:
        for item in items:
            slug = _clean_text(item.get("slug"))
            title = _clean_text(item.get("title"))
            if not title or not _is_valid_slug(slug):
                skipped += 1
                continue
            existing = (await session.execute(
                select(Page).where(Page.slug == slug)
            )).scalar_one_or_none()
            if existing:
                if replace:
                    existing.title = title
                    existing.content = _as_str(item.get("content"), existing.content)
                    existing.sort_order = _as_int(item.get("sort_order", existing.sort_order), existing.sort_order)
                    existing.published = _as_bool(item.get("published", existing.published), existing.published)
                    existing.section = clean_section(_as_str(item.get("section"), existing.section))
                    existing.language = _as_page_language(item.get("language"), existing.language)
                    existing.translation_group = _as_str(
                        item.get("translation_group"), existing.translation_group)[:36]
                    updated += 1
                else:
                    skipped += 1
            else:
                session.add(Page(
                    title=title,
                    slug=slug,
                    content=_as_str(item.get("content"), ""),
                    sort_order=_as_int(item.get("sort_order", 0), 0),
                    published=_as_bool(item.get("published", False), False),
                    section=clean_section(_as_str(item.get("section"), "")),
                    language=_as_page_language(item.get("language"), ""),
                    translation_group=_as_str(item.get("translation_group"), "")[:36],
                ))
                created += 1
        await session.commit()
    return {"created": created, "updated": updated, "skipped": skipped}


async def import_resources(data: list[dict], *, replace: bool = False) -> dict[str, int]:
    items, skipped = _iter_import_items(data)
    created, updated = 0, 0
    async with session_scope() as session:
        for item in items:
            name = _clean_text(item.get("name"))
            if not name:
                skipped += 1
                continue
            existing = (await session.execute(
                select(Resource).where(Resource.name == name)
            )).scalar_one_or_none()
            if existing:
                if replace:
                    existing.resource_type = _as_str(item.get("resource_type"), existing.resource_type)
                    existing.description = _as_str(item.get("description"), existing.description)
                    existing.location = _as_str(item.get("location"), existing.location)
                    existing.specs = _as_dict(item.get("specs"), existing.specs)
                    existing.active = _as_bool(item.get("active", existing.active), existing.active)
                    existing.status = _as_status(item.get("status"), existing.status)
                    if "owner_email" in item:  # files exported before it existed keep the owner
                        existing.owner_user_id = await _user_id_by_email(session, item["owner_email"])
                    updated += 1
                else:
                    skipped += 1
            else:
                session.add(Resource(
                    name=name,
                    resource_type=_as_str(item.get("resource_type"), "desktop"),
                    description=_as_str(item.get("description"), None),
                    location=_as_str(item.get("location"), None),
                    specs=_as_dict(item.get("specs"), None),
                    active=_as_bool(item.get("active", True), True),
                    status=_as_status(item.get("status"), ResourceStatus.AVAILABLE.value),
                    owner_user_id=await _user_id_by_email(session, item.get("owner_email")),
                ))
                created += 1
        await session.commit()
    return {"created": created, "updated": updated, "skipped": skipped}


async def import_tenures(data: list[dict], *, replace: bool = False) -> dict[str, int]:
    from datetime import date as dt_date
    from not_dot_net.backend.tenure_service import _ensure_no_overlap, _validate_tenure_dates

    items, skipped = _iter_import_items(data)
    created, updated = 0, 0
    async with session_scope() as session:
        for item in items:
            email = _clean_text(item.get("user_email"))
            status = _as_str(item.get("status"), "")
            employer = _as_str(item.get("employer"), "")
            if not email or not status or not employer or not item.get("start_date"):
                skipped += 1
                continue
            user_id = await _user_id_by_email(session, email)
            if user_id is None:
                skipped += 1
                continue
            try:
                start_date = dt_date.fromisoformat(item["start_date"])
                end_date = dt_date.fromisoformat(item["end_date"]) if item.get("end_date") else None
                _validate_tenure_dates(start_date, end_date)
                same_start = await _tenure_starting(session, user_id, start_date) if replace else None
                await _ensure_no_overlap(session, user_id, start_date, end_date,
                                         exclude_id=same_start.id if same_start else None)
                fields = dict(status=status, employer=employer, end_date=end_date,
                              notes=_as_str(item.get("notes"), None))
                # An export from before tenures had a team must not wipe one.
                if "team" in item:
                    fields["team"] = _as_str(item.get("team"), None)
                if same_start:
                    for name, value in fields.items():
                        setattr(same_start, name, value)
                    updated += 1
                else:
                    session.add(UserTenure(user_id=user_id, start_date=start_date, **fields))
                    created += 1
            except (TypeError, ValueError):
                skipped += 1
        await session.commit()
    return {"created": created, "updated": updated, "skipped": skipped}


async def _tenure_starting(session, user_id, start_date) -> UserTenure | None:
    """The tenure an import row replaces: same person, same start."""
    return (await session.execute(
        select(UserTenure).where(UserTenure.user_id == user_id, UserTenure.start_date == start_date)
    )).scalars().first()


async def import_all(data: dict, *, replace: bool = False, actor=None) -> dict:
    """Bulk-import pages, resources and tenures. Requires `manage_settings`,
    plus the permission that edits each kind of data (SEC-7). Every check runs
    before anything is written, so a refused bundle leaves nothing behind."""
    from not_dot_net.backend.permissions import check_permission
    await check_permission(actor, "manage_settings")
    for key, perm in _IMPORT_PERMISSIONS.items():
        if key in data:
            await check_permission(actor, perm)
    result = {}
    if "pages" in data:
        result["pages"] = await import_pages(data["pages"], replace=replace)
    if "resources" in data:
        result["resources"] = await import_resources(data["resources"], replace=replace)
    if "tenures" in data:
        result["tenures"] = await import_tenures(data["tenures"], replace=replace)
    return result


_IMPORT_PERMISSIONS = {
    "pages": "manage_pages", "files": "manage_pages",
    "resources": "manage_bookings", "tenures": "manage_users",
}


@dataclass(frozen=True)
class BundleFile:
    page: str
    name: str
    source_url: str
    data: bytes


_MD_LINK_TARGET = re.compile(r"\]\((<[^>\n]+>|[^)\n]+)\)")


def _read_zip(content: bytes) -> tuple[dict, list[BundleFile]]:
    """bundle.json is import_all's shape plus `files`: [{page, name, source_url}],
    each stored at files/<page>/<name>. A listed file missing from the zip is dropped."""
    # simplify: the whole bundle sits in memory (~100 MB for the old intranet); stream if it grows.
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        bundle = json.loads(zf.read("bundle.json"))
        if not isinstance(bundle, dict):
            raise ValueError("bundle.json must hold an object")
        names = set(zf.namelist())
        files = [
            BundleFile(_as_str(f.get("page"), ""), _as_str(f.get("name"), ""),
                       _as_str(f.get("source_url"), ""), zf.read(f"files/{f['page']}/{f['name']}"))
            for f in _iter_import_items(bundle.get("files", []))[0]
            if f"files/{f.get('page')}/{f.get('name')}" in names
        ]
    return bundle, files


async def _page_ids_by_slug() -> dict[str, uuid.UUID]:
    async with session_scope() as session:
        return dict((await session.execute(select(Page.slug, Page.id))).all())


def _store_files(files: list[BundleFile], page_ids: dict) -> list[BundleFile]:
    stored = []
    for f in files:
        if f.page not in page_ids:
            continue
        try:
            save_page_file(page_ids[f.page], f.name, f.data)
        except ValueError:
            continue
        stored.append(f)
    return stored


def _url_key(url: str) -> str:
    # The old IIS site ignored case and links mix "InfosLPP"/"infosLPP", "%20"/" ".
    return unquote(url.strip("<>").strip()).casefold()


def _relink(content: str, slug: str, by_url: dict[str, BundleFile]) -> tuple[str, list[BundleFile]]:
    """Markdown link targets only: an imported page's plain-text source line stays."""
    hits = []

    def swap(match):
        f = by_url.get(_url_key(match.group(1)))
        if f is None:
            return match.group(0)
        hits.append(f)
        return f"]({page_file_url(slug, f.name)})"

    return _MD_LINK_TARGET.sub(swap, content), hits


async def _relink_old_urls(files: list[BundleFile]) -> list[str]:
    """Point links to an original document at a copy stored on the linking page,
    so a published page never links to a file of a draft (guests would get 404)."""
    by_url = {_url_key(f.source_url): f for f in files if f.source_url}
    relinked = []
    async with session_scope() as session:
        for page in (await session.execute(select(Page).order_by(Page.slug))).scalars():
            content, hits = _relink(page.content, page.slug, by_url)
            if not hits:
                continue
            await asyncio.to_thread(lambda: [save_page_file(page.id, f.name, f.data) for f in hits])
            page.content = content
            relinked.append(page.slug)
        await session.commit()
    return relinked


async def import_zip(content: bytes, *, replace: bool = False, actor=None) -> dict:
    """import_all, then the files of each page, then re-point old links."""
    bundle, files = await asyncio.to_thread(_read_zip, content)
    result = await import_all(bundle, replace=replace, actor=actor)
    stored = await asyncio.to_thread(_store_files, files, await _page_ids_by_slug())
    result["files"] = {
        "stored": len(stored),
        "skipped": len(files) - len(stored),
        "relinked_pages": await _relink_old_urls(stored),
    }
    return result
