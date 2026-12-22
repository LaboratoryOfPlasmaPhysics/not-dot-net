"""Page service — CRUD for custom markdown pages."""

import re
import uuid

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from not_dot_net.backend.app_config import section
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.page_files import delete_page_files, page_files_prefix
from not_dot_net.backend.page_models import Page
from not_dot_net.backend.permissions import check_permission, permission
from not_dot_net.backend.user_errors import user_error

MANAGE_PAGES = permission("manage_pages", "Manage pages", "Create/edit/delete custom pages")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


async def list_pages(published_only: bool = True) -> list[Page]:
    async with session_scope() as session:
        query = select(Page).order_by(Page.sort_order, Page.title)
        if published_only:
            query = query.where(Page.published == True)  # noqa: E712
        result = await session.execute(query)
        return list(result.scalars().all())


SECTION_MAX = 100


def clean_section(value: str) -> str:
    return value.strip()[:SECTION_MAX]


PAGE_LANGUAGES = ("en", "fr")


def other_language(language: str) -> str:
    """simplify: a page has at most one other version, as the site has two
    languages; a third one needs a choice per language in the editor."""
    return next(lang for lang in PAGE_LANGUAGES if lang != language)


def _validate_language(language: str) -> str:
    if language not in ("", *PAGE_LANGUAGES):
        raise ValueError(f"Unknown page language '{language}'")
    return language


def for_reader(pages: list[Page], locale: str) -> list[Page]:
    """Hide a page when `pages` also holds its version in the reader's language."""
    translated = {p.translation_group for p in pages if p.translation_group and p.language == locale}
    return [p for p in pages if p.language == locale or p.translation_group not in translated]


class SectionNamesConfig(BaseModel):
    # locale -> {section as typed on the pages: name shown}; a name that is
    # missing here shows as typed, whatever the language.
    translations: dict[str, dict[str, str]] = {}


section_names_config = section("page_sections", SectionNamesConfig, label="Page sections")


async def section_glossary(locale: str) -> dict[str, str]:
    return (await section_names_config.get()).translations.get(locale, {})


async def save_section_names(names: dict[str, dict[str, str]], actor=None) -> None:
    """Merge `names` (locale -> {typed: shown}) in; an empty one forgets the translation."""
    await check_permission(actor, MANAGE_PAGES)
    saved = (await section_names_config.get()).translations
    merged = {locale: {**saved.get(locale, {}), **words} for locale, words in names.items()}
    await section_names_config.set(SectionNamesConfig(translations={**saved, **{
        locale: {typed: clean_section(shown) for typed, shown in words.items() if shown.strip()}
        for locale, words in merged.items()
    }}))
    await _audit_page("translate_sections", None, actor,
                      detail=f"sections={','.join(sorted({s for words in names.values() for s in words}))}")


def group_by_section(pages: list[Page], glossary: dict[str, str] | None = None) -> list[tuple[str, list[Page]]]:
    """Sections in the order of the names shown, pages kept in their given order;
    pages without a section come last. Two sections shown under one name are one."""
    shown = {p.section: (glossary or {}).get(p.section, p.section) for p in pages}
    names = sorted(set(shown.values()), key=lambda s: (s == "", s.casefold()))
    return [(name, [p for p in pages if shown[p.section] == name]) for name in names]


async def get_page(slug: str, published_only: bool = False) -> Page | None:
    async with session_scope() as session:
        query = select(Page).where(Page.slug == slug)
        if published_only:
            query = query.where(Page.published == True)  # noqa: E712
        result = await session.execute(query)
        return result.scalars().first()


async def translation_of(page: Page) -> Page | None:
    """The same page in the other language, published or not."""
    if not page.translation_group:
        return None
    async with session_scope() as session:
        return (await session.scalars(select(Page).where(
            Page.translation_group == page.translation_group, Page.id != page.id,
        ))).first()


async def _unlink(session, page: Page) -> None:
    if page.translation_group:
        await session.execute(
            update(Page).where(Page.translation_group == page.translation_group).values(translation_group=""))


async def link_translation(page_id: uuid.UUID, other_id: uuid.UUID | None, actor=None) -> None:
    """Make two pages the versions of one, or part them (`other_id` None).
    A page without a language gets the one `page_id` is not in."""
    await check_permission(actor, MANAGE_PAGES)
    async with session_scope() as session:
        page = await session.get(Page, page_id)
        other = await session.get(Page, other_id) if other_id else None
        if page is None or (other_id and other is None):
            raise ValueError(f"Page {page_id if page is None else other_id} not found")
        if other is not None:
            if not page.language or other.id == page.id or other.language == page.language:
                raise user_error(ValueError, "The two versions of a page must be in different languages")
            await _unlink(session, other)
        await _unlink(session, page)
        if other is not None:
            other.language = other_language(page.language)
            page.translation_group = other.translation_group = str(uuid.uuid4())
        await session.commit()
    await _audit_page("link_translation", page, actor,
                      detail=f"slug={page.slug} other={other.slug if other else ''}")


def _validate_slug(slug: str) -> str:
    if not isinstance(slug, str):
        raise ValueError("Invalid slug: use lowercase letters, numbers, and hyphens only")
    slug = slug.strip()
    if not slug or len(slug) > 200 or not _SLUG_RE.fullmatch(slug):
        raise ValueError("Invalid slug: use lowercase letters, numbers, and hyphens only")
    return slug


async def _audit_page(action: str, page, actor, detail: str = "") -> None:
    from not_dot_net.backend.audit import log_audit

    await log_audit(
        "pages", action,
        actor_id=getattr(actor, "id", None),
        actor_email=getattr(actor, "email", None),
        target_type="page", target_id=getattr(page, "id", None),
        detail=detail or f"slug={getattr(page, 'slug', '?')}",
    )


async def create_page(
    title: str,
    slug: str,
    content: str,
    author_id: uuid.UUID | None,
    sort_order: int = 0,
    published: bool = False,
    section: str = "",
    language: str = "",
    actor=None,
) -> Page:
    await check_permission(actor, MANAGE_PAGES)
    slug = _validate_slug(slug)
    language = _validate_language(language)
    existing = await get_page(slug)
    if existing is not None:
        raise user_error(ValueError, "Page with slug '{slug}' already exists", slug=slug)

    async with session_scope() as session:
        page = Page(
            title=title,
            slug=slug,
            content=content,
            author_id=author_id,
            sort_order=sort_order,
            published=published,
            section=clean_section(section),
            language=language,
        )
        session.add(page)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise user_error(ValueError, "Page with slug '{slug}' already exists", slug=slug) from exc
        await session.refresh(page)
    await _audit_page("create", page, actor)
    return page


_PAGE_MUTABLE = frozenset({"title", "slug", "content", "sort_order", "published", "section", "language"})


async def update_page(page_id: uuid.UUID, actor=None, **kwargs) -> Page:
    await check_permission(actor, MANAGE_PAGES)
    async with session_scope() as session:
        page = await session.get(Page, page_id)
        if page is None:
            raise ValueError(f"Page {page_id} not found")
        old_slug = page.slug
        for key, value in kwargs.items():
            if key not in _PAGE_MUTABLE:
                raise ValueError(f"Cannot update field '{key}'")
            if key == "slug":
                value = _validate_slug(value)
                existing = await session.execute(
                    select(Page.id).where(Page.slug == value, Page.id != page_id)
                )
                if existing.scalar_one_or_none() is not None:
                    raise user_error(ValueError, "Page with slug '{slug}' already exists", slug=value)
            if key == "language" and _validate_language(value) != page.language:
                await _unlink(session, page)  # its translation may now be in the same language
            setattr(page, key, clean_section(value) if key == "section" else value)
        if page.slug != old_slug:
            # simplify: only the page's own links follow; another page linking here keeps the old URL.
            page.content = page.content.replace(page_files_prefix(old_slug), page_files_prefix(page.slug))
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise ValueError("Page update violates a uniqueness constraint") from exc
        await session.refresh(page)
    await _audit_page(
        "update", page, actor,
        detail=f"slug={page.slug} fields={','.join(sorted(kwargs))}",
    )
    return page


async def delete_page(page_id: uuid.UUID, actor=None) -> None:
    await check_permission(actor, MANAGE_PAGES)
    async with session_scope() as session:
        page = await session.get(Page, page_id)
        if page is None:
            raise ValueError(f"Page {page_id} not found")
        slug, title, published = page.slug, page.title, page.published
        await session.delete(page)
        await session.commit()
    delete_page_files(page_id)
    # Audited after the fact: the row is gone, so record what it was.
    from not_dot_net.backend.audit import log_audit

    await log_audit(
        "pages", "delete",
        actor_id=getattr(actor, "id", None),
        actor_email=getattr(actor, "email", None),
        target_type="page", target_id=page_id,
        detail=f"slug={slug} title={title} published={published}",
    )


PAGE_FILE_MAX_MB = 25


def _base_name(name: str) -> str:
    # Some browsers send the client's full path, with either separator.
    return name.replace("\\", "/").rsplit("/", 1)[-1]


async def attach_page_file(page_id: uuid.UUID, name: str, content: bytes, actor=None) -> str:
    """Store a file on a page, replacing one of the same name. Returns the stored name."""
    from not_dot_net.backend.page_files import page_file_path, save_page_file

    await check_permission(actor, MANAGE_PAGES)
    name = _base_name(name)
    page_file_path(page_id, name)  # raises ValueError for a name that leaves the folder
    if len(content) > PAGE_FILE_MAX_MB * 1024 * 1024:
        raise ValueError(f"File too large (max {PAGE_FILE_MAX_MB} MB)")
    async with session_scope() as session:
        page = await session.get(Page, page_id)
    if page is None:
        raise ValueError(f"Page {page_id} not found")
    save_page_file(page_id, name, content)
    await _audit_page("attach_file", page, actor, detail=f"slug={page.slug} file={name}")
    return name


async def remove_page_file(page_id: uuid.UUID, name: str, actor=None) -> None:
    from not_dot_net.backend.page_files import delete_page_file

    await check_permission(actor, MANAGE_PAGES)
    async with session_scope() as session:
        page = await session.get(Page, page_id)
    if page is None:
        raise ValueError(f"Page {page_id} not found")
    delete_page_file(page_id, name)
    await _audit_page("remove_file", page, actor, detail=f"slug={page.slug} file={name}")
