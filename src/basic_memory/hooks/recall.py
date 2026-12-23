"""The session brief's note searches, read in this process instead of over HTTP.

``bm hook`` used to send each of the brief's four filtered searches through the local
ASGI client: the hook built the whole API application, wrapped it in a transport, and
made HTTP requests to itself. Measured on 2026-12-20, that stack cost more CPU than
everything else in the hook together — importing the API application (0.9 s), the ASGI
transport and its per-request modules (0.8 s, among them a Redis client the brief never
uses), and the MCP server package — while the searches themselves take milliseconds.
A session-start hook runs under a timeout the host enforces, so that import weight
decides whether the next session sees its brief at all.

This module composes the same search pipeline the search route runs — ``SearchQuery``
through ``prepare_search_query`` into a ``SearchReader`` scoped to one project — without
the web stack. The route keeps every behaviour it has; the caller decides when a project
is local (``hook._search_notes`` keeps the client for everything else, because a cloud
project has no local database to read here).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.config import BasicMemoryConfig
from basic_memory.models import NoteContent
from basic_memory.schemas.search import SearchItemType, SearchQuery

# The brief reads five rows per query (``BriefSearch``); one row past the page tells a
# full page from one the ranking cut.
PAGE_SIZE = 5

# A capture note (memory-capture skill) opens its body with a Status block: four
# fixed lines carrying where the thread stands. Anything that reads memory for a
# person — the session brief, ``bm recall`` — shows these instead of a raw excerpt.
STATUS_HEADER = "## Status"
# "- **现状**：..." / "- **现状**: ..." — either full-width or ASCII colon.
STATUS_FIELD_RE = re.compile(r"^-\s+\*\*(.+?)\*\*\s*[：:]\s*(.+)$", re.MULTILINE)


def status_fields(content: str | None) -> dict[str, str]:
    """The Status block of a note body, as ``field -> value`` in written order.

    The block ends at the next heading; a body without the header returns empty.
    """
    if not content or STATUS_HEADER not in content:
        return {}
    section = content.split(STATUS_HEADER, 1)[1]
    next_heading = section.find("\n## ")
    if next_heading >= 0:
        section = section[:next_heading]
    fields: dict[str, str] = {}
    for match in STATUS_FIELD_RE.finditer(section):
        fields.setdefault(match.group(1).strip(), match.group(2).strip())
    return fields


async def _project_for_read(session_maker: async_sessionmaker[AsyncSession], project: str) -> Any:
    """Resolve one project row for a direct read, refusing a foreign schema.

    The hook borrows the database without migrating it, so the client path failed
    loudly on a schema this runtime did not own. This read must fail the same way:
    a partial read of an older schema would pass stale columns off as content, and
    an unknown project would pass a typo off as an empty memory. Callers (`_query`)
    catch both as "no data" and the brief then says "Couldn't read from `project`".
    """
    from functools import lru_cache

    from sqlalchemy import text as sql_text

    from basic_memory.alembic.migrations import get_script_directory, schema_version
    from basic_memory.repository.project_repository import ProjectRepository
    from sqlalchemy.exc import OperationalError

    @lru_cache(maxsize=1)
    def runtime_schema_version() -> int:
        (head,) = get_script_directory().get_heads()
        return schema_version(head)

    version_num: str | None = None
    async with db.scoped_session(session_maker) as session:
        try:
            row = (
                await session.execute(sql_text("SELECT version_num FROM alembic_version"))
            ).first()
            version_num = str(row[0]) if row is not None else None
        except OperationalError:
            version_num = None
        project_row = await ProjectRepository().get_by_name(session, project)
    if version_num is not None:
        database_version = schema_version(version_num)
        if database_version != runtime_schema_version():
            raise RuntimeError(
                f"the database schema (v{database_version}) is not this runtime's "
                f"(v{runtime_schema_version()}); refusing to read it without migrating"
            )
    return project_row


async def search_notes(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    app_config: BasicMemoryConfig,
    project: str,
    note_types: list[str],
    filters: dict[str, Any] | None = None,
    since: str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Run one brief search in this process, in the shape the ASGI client returned.

    ``text`` turns the search into a ranked keyword query (``bm recall`` uses it);
    without it the query is purely structural — note types, metadata filters, time
    frame — which is what the session brief runs.
    """
    from basic_memory.repository import note_activity
    from basic_memory.repository.search_repository import create_search_reader
    from basic_memory.repository.search_scope import ProjectScope
    from basic_memory.schemas.base import validate_timeframe
    from basic_memory.services.search_service import (
        prepare_search_query,
        relaxed_fts_fallback_eligible,
    )

    project_row = await _project_for_read(session_maker, project)
    if project_row is None:
        raise LookupError(f"project {project!r} is not configured")

    query = SearchQuery(
        text=text,
        note_types=note_types,
        metadata_filters=filters,
        after_date=validate_timeframe(since) if since else None,
        # Note rows only, as bm_search defaults: observations and relations would
        # otherwise fill the five slots with fragments of the same notes. The entity
        # rows also always give the query a criterion, so the prepared form exists.
        entity_types=[SearchItemType.ENTITY],
    )
    prepared = prepare_search_query(query)
    assert prepared is not None, "the entity rows always give the query a criterion"
    # A keyword query also drops projector pages (index.md / log.md rank high on
    # their own text but are not user notes), and an awkward query is answered by
    # the relaxed fallback instead of empty — the console's search page does both.
    if text:
        prepared = replace(prepared, exclude_projector_owned=True)
        allow_relaxed = relaxed_fts_fallback_eligible(
            query, prepared.search_text, prepared.retrieval_mode
        )
    else:
        allow_relaxed = False
    # The same reader the scoped search route composes, over this one project.
    reader = create_search_reader(session_maker, ProjectScope.single(project_row.id), app_config)
    rows = await reader.search(prepared, limit=PAGE_SIZE + 1, offset=0, allow_relaxed=allow_relaxed)

    note_ids = [row.id for row in rows]
    async with db.scoped_session(session_maker) as session:
        notes = await note_activity.list_user_notes_by_ids(session, project_row.id, note_ids)
        # Bodies ride along so the brief can read structured state from a note without
        # a second pass per note (the Status block of stage 2). DB-first, like the
        # console's reader; a note the indexer has not materialized is read from disk.
        bodies = {
            entity_id: markdown
            for entity_id, markdown in (
                await session.execute(
                    select(NoteContent.entity_id, NoteContent.markdown_content).where(
                        NoteContent.project_id == project_row.id,
                        NoteContent.entity_id.in_(note_ids),
                    )
                )
            )
            if markdown
        }

    # Keep the reader's order; drop rows whose note has since been deleted.
    results = []
    for row in rows:
        note = notes.get(row.id)
        if note is None:
            continue
        content = bodies.get(row.id)
        if content is None:
            content = await asyncio.to_thread(_read_from_disk, project_row.path, note.file_path)
        results.append(
            {
                "title": note.title,
                "permalink": note.permalink,
                "file_path": note.file_path,
                "external_id": note.external_id,
                "content": content,
                "updated_at": note.updated_at.isoformat(timespec="seconds"),
            }
        )
    return {"results": results[:PAGE_SIZE]}


async def read_notes_by_paths(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project: str,
    paths: list[str],
) -> dict[str, Any]:
    """Read exact notes by file path, in the requested order, search-shaped.

    The project-overview section of the brief needs two named notes (the exported
    项目摘要 / 最新进展), not a ranked query: a keyword or filter search can miss
    them on ranking and would put export noise in the brief. Missing paths simply
    drop out of the results; a bad project or foreign schema raises, like
    ``search_notes`` does.
    """
    from basic_memory.repository import note_activity

    project_row = await _project_for_read(session_maker, project)
    if project_row is None:
        raise LookupError(f"project {project!r} is not configured")

    wanted = [Path(p).as_posix() for p in paths if isinstance(p, str) and p.strip()]
    if not wanted:
        return {"results": []}

    async with db.scoped_session(session_maker) as session:
        notes = await note_activity.list_user_notes_by_paths(session, project_row.id, wanted)
        bodies = {
            entity_id: markdown
            for entity_id, markdown in (
                await session.execute(
                    select(NoteContent.entity_id, NoteContent.markdown_content).where(
                        NoteContent.project_id == project_row.id,
                        NoteContent.entity_id.in_(list(notes)),
                    )
                )
            )
            if markdown
        }

    by_path = {note.file_path: (entity_id, note) for entity_id, note in notes.items()}
    results = []
    for path in wanted:
        found = by_path.get(path)
        if found is None:
            continue
        entity_id, note = found
        content = bodies.get(entity_id)
        if content is None:
            content = await asyncio.to_thread(_read_from_disk, project_row.path, note.file_path)
        results.append(
            {
                "title": note.title,
                "permalink": note.permalink,
                "file_path": note.file_path,
                "external_id": note.external_id,
                "content": content,
                "updated_at": note.updated_at.isoformat(timespec="seconds"),
            }
        )
    return {"results": results}


def _read_from_disk(project_home: str, file_path: str) -> str:
    """Read a note's markdown from disk when DB note_content is absent.

    Guards against path traversal so a malformed relative path cannot escape the
    project root.
    """
    try:
        root = Path(project_home).resolve()
        candidate = (root / file_path).resolve()
        if not candidate.is_relative_to(root):
            return ""
        return candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # A note saved in another encoding has no readable disk body; that is
        # an empty body, not a server error.
        return ""
