"""Read-only note activity for the local console.

Counts follow recent-activity search's ownership rule: a page the wiki projector
generated (``index.md`` / ``log.md`` carrying its stamps) is not a user note, so
its churn must not make a project look active.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from basic_memory.models import Entity
from basic_memory.runtime.wiki_projector_identity import (
    RESERVED_WIKI_FILENAMES,
    WIKI_PROFILE,
    WIKI_PROJECTOR_NAME,
)
from basic_memory.utils import ensure_timezone_aware

SESSION_NOTE_SUFFIX = "_session"

# The harness a hook stamped in frontmatter, when it stamped one.
_agent = Entity.entity_metadata["agent"].as_string()


@dataclass(frozen=True, slots=True)
class TypeActivity:
    """User notes sharing a note type and a frontmatter ``agent``."""

    note_type: str
    agent: str | None
    notes: int
    # The latest update among them, in the server's local zone like the column itself.
    latest_at: datetime


@dataclass(frozen=True, slots=True)
class SourceActivity:
    """User notes attributed to one harness; ``source`` is None when a note names none."""

    source: str | None
    notes: int
    latest_at: datetime


@dataclass(frozen=True, slots=True)
class ChangedNote:
    """One note created or last updated inside a time window."""

    external_id: str
    title: str
    note_type: str
    agent: str | None
    file_path: str
    created_at: datetime
    updated_at: datetime


def is_session_note(note_type: str) -> bool:
    """Whether a note type marks a harness session (``qoder_session``, ``coding_session``)."""
    return note_type.endswith(SESSION_NOTE_SUFFIX)


def note_source(note_type: str, agent: str | None) -> str | None:
    """The harness that wrote a note, or None when the note names none.

    Hook-written checkpoints stamp ``agent`` in frontmatter. Checkpoints older
    than that only carry the harness in a ``<harness>_session`` note type, which
    is the fallback.
    """
    if agent is not None and agent.strip():
        return agent.strip()
    if is_session_note(note_type):
        return note_type[: -len(SESSION_NOTE_SUFFIX)]
    return None


def user_note_clause() -> ColumnElement[bool]:
    """SQL that keeps user notes and drops pages the wiki projector generated.

    Ownership is the reserved filename *and* both projector stamps: a hand-written
    ``index.md`` is a user note. The suffix compare is case-sensitive on every
    backend, so ``my-index.md`` stays visible; SQLite's LIKE would not.
    """
    reserved_pages = [Entity.file_path == name for name in sorted(RESERVED_WIKI_FILENAMES)]
    for name in sorted(RESERVED_WIKI_FILENAMES):
        suffix = f"/{name}"
        # SUBSTR is 1-based, so this is where a suffix of that length would start.
        suffix_start = func.length(Entity.file_path) - len(suffix) + 1
        reserved_pages.append(func.substr(Entity.file_path, suffix_start) == suffix)
    # A note without the stamps reads NULL here, and NULL = value is NULL: without
    # COALESCE a hand-written index.md would fail the WHERE instead of passing it.
    generated_by = func.coalesce(Entity.entity_metadata["generated"]["by"].as_string(), "")
    profile = func.coalesce(Entity.entity_metadata["bm"]["profile"].as_string(), "")
    return not_(
        and_(
            or_(*reserved_pages),
            generated_by == WIKI_PROJECTOR_NAME,
            profile == WIKI_PROFILE,
        )
    )


async def note_activity_by_type_and_agent(
    session: AsyncSession, project_id: int
) -> list[TypeActivity]:
    """Every user note of a project, grouped by note type and frontmatter ``agent``."""
    statement = (
        select(Entity.note_type, _agent, func.count(), func.max(Entity.updated_at))
        .where(Entity.project_id == project_id, user_note_clause())
        .group_by(Entity.note_type, _agent)
        # NULLS FIRST on every backend: SQLite and Postgres order NULL differently by default.
        .order_by(Entity.note_type, _agent.nulls_first())
    )
    rows = await session.execute(statement)
    return [
        TypeActivity(
            note_type=note_type,
            agent=agent,
            notes=int(notes),
            # Core rows skip the model's timezone-aware attribute access, and
            # SQLite hands back the local wall clock without its zone.
            latest_at=ensure_timezone_aware(latest_at),
        )
        for note_type, agent, notes, latest_at in rows
    ]


def by_source(activity: Iterable[TypeActivity]) -> list[SourceActivity]:
    """Fold note types into the harness that wrote them.

    Most notes first; notes that name no harness sort last.
    """
    folded: dict[str | None, SourceActivity] = {}
    for row in activity:
        source = note_source(row.note_type, row.agent)
        known = folded.get(source)
        folded[source] = (
            SourceActivity(source=source, notes=row.notes, latest_at=row.latest_at)
            if known is None
            else SourceActivity(
                source=source,
                notes=known.notes + row.notes,
                latest_at=max(known.latest_at, row.latest_at),
            )
        )
    return sorted(
        folded.values(),
        key=lambda activity: (-activity.notes, activity.source is None, activity.source or ""),
    )


async def changed_notes_since(
    session: AsyncSession, project_id: int, *, since: datetime
) -> list[ChangedNote]:
    """User notes created or last updated at or after ``since``, newest change first.

    ``since`` must be timezone-aware in the server's local timezone: that is how
    the model writes these columns, so the compare holds on every backend.
    """
    statement = (
        select(
            Entity.external_id,
            Entity.title,
            Entity.note_type,
            _agent,
            Entity.file_path,
            Entity.created_at,
            Entity.updated_at,
        )
        .where(
            Entity.project_id == project_id,
            user_note_clause(),
            or_(Entity.created_at >= since, Entity.updated_at >= since),
        )
        .order_by(Entity.updated_at.desc(), Entity.id.desc())
    )
    rows = await session.execute(statement)
    return [
        ChangedNote(
            external_id=external_id,
            title=title,
            note_type=note_type,
            agent=agent,
            file_path=file_path,
            # Core rows skip the model's timezone-aware attribute access, and
            # SQLite hands back the local wall clock without its zone.
            created_at=ensure_timezone_aware(created_at),
            updated_at=ensure_timezone_aware(updated_at),
        )
        for external_id, title, note_type, agent, file_path, created_at, updated_at in rows
    ]
