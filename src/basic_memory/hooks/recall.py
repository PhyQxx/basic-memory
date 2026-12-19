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


async def search_notes(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    app_config: BasicMemoryConfig,
    project: str,
    note_types: list[str],
    filters: dict[str, Any] | None = None,
    since: str | None = None,
) -> dict[str, Any]:
    """Run one brief search in this process, in the shape the ASGI client returned."""
    from basic_memory.repository import note_activity
    from basic_memory.repository.project_repository import ProjectRepository
    from basic_memory.repository.search_repository import create_search_reader
    from basic_memory.repository.search_scope import ProjectScope
    from basic_memory.schemas.base import validate_timeframe
    from basic_memory.services.search_service import prepare_search_query

    async with db.scoped_session(session_maker) as session:
        project_row = await ProjectRepository().get_by_name(session, project)
    if project_row is None:
        # An unknown project reads as "no data"; the brief's fail-open treats it the
        # same way the old client path's error did.
        return {"results": []}

    query = SearchQuery(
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
    # The same reader the scoped search route composes, over this one project.
    reader = create_search_reader(session_maker, ProjectScope.single(project_row.id), app_config)
    rows = await reader.search(prepared, limit=PAGE_SIZE + 1, offset=0)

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
