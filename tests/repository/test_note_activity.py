"""Tests for the console's read-only note activity queries."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.models import Entity, Project
from basic_memory.repository import note_activity
from basic_memory.repository.project_repository import ProjectRepository
from basic_memory.runtime.wiki_projector_identity import WIKI_PROFILE, WIKI_PROJECTOR_NAME

LAST_WEEK = datetime.now().astimezone() - timedelta(days=7)


def _projector_page_metadata() -> dict[str, Any]:
    return {"generated": {"by": WIKI_PROJECTOR_NAME}, "bm": {"profile": WIKI_PROFILE}}


async def add_note(
    session_maker: async_sessionmaker[AsyncSession],
    project: Project,
    file_path: str,
    *,
    note_type: str = "note",
    agent: str | None = None,
    created_at: datetime = LAST_WEEK,
    updated_at: datetime = LAST_WEEK,
    entity_metadata: dict[str, Any] | None = None,
) -> None:
    metadata = dict(entity_metadata or {})
    if agent is not None:
        metadata["agent"] = agent
    async with db.scoped_session(session_maker) as session:
        session.add(
            Entity(
                project_id=project.id,
                title=file_path,
                note_type=note_type,
                permalink=file_path.removesuffix(".md"),
                file_path=file_path,
                content_type="text/markdown",
                entity_metadata=metadata,
                created_at=created_at,
                updated_at=updated_at,
            )
        )


def test_note_source_prefers_the_stamped_agent_and_falls_back_to_the_type() -> None:
    assert note_activity.note_source("qoder_session", "qoder") == "qoder"
    assert note_activity.note_source("coding_session", None) == "coding"
    # A blank agent is no agent.
    assert note_activity.note_source("decision", "  ") is None
    assert note_activity.note_source("decision", None) is None
    assert note_activity.is_session_note("qoder_session")
    assert not note_activity.is_session_note("decision")


@pytest.mark.asyncio
async def test_activity_groups_by_note_type_and_agent(session_maker, test_project: Project) -> None:
    await add_note(
        session_maker, test_project, "sessions/a.md", note_type="qoder_session", agent="qoder"
    )
    await add_note(session_maker, test_project, "sessions/b.md", note_type="qoder_session")
    await add_note(session_maker, test_project, "sessions/c.md", note_type="qoder_session")
    await add_note(session_maker, test_project, "decisions/d.md", note_type="decision")
    await add_note(session_maker, test_project, "notes/e.md", note_type="note", agent="trae")
    # Another project's notes are not this project's activity.
    async with db.scoped_session(session_maker) as session:
        other_project = await ProjectRepository().create(
            session, {"name": "other-project", "path": "/tmp/other-project", "is_active": True}
        )
    await add_note(session_maker, other_project, "sessions/other.md", note_type="qoder_session")

    async with db.scoped_session(session_maker) as session:
        activity = await note_activity.note_activity_by_type_and_agent(session, test_project.id)

    assert activity == [
        note_activity.TypeActivity(note_type="decision", agent=None, notes=1, latest_at=LAST_WEEK),
        note_activity.TypeActivity(note_type="note", agent="trae", notes=1, latest_at=LAST_WEEK),
        note_activity.TypeActivity(
            note_type="qoder_session", agent=None, notes=2, latest_at=LAST_WEEK
        ),
        note_activity.TypeActivity(
            note_type="qoder_session", agent="qoder", notes=1, latest_at=LAST_WEEK
        ),
    ]


@pytest.mark.asyncio
async def test_activity_reports_the_latest_change_in_each_group(
    session_maker, test_project: Project
) -> None:
    edited = LAST_WEEK + timedelta(days=2)
    await add_note(session_maker, test_project, "sessions/a.md", note_type="qoder_session")
    await add_note(
        session_maker,
        test_project,
        "sessions/b.md",
        note_type="qoder_session",
        created_at=LAST_WEEK - timedelta(days=1),
        updated_at=edited,
    )

    async with db.scoped_session(session_maker) as session:
        activity = await note_activity.note_activity_by_type_and_agent(session, test_project.id)

    # max(), not the creation time and not the last row: the group's latest change.
    assert [(row.notes, row.latest_at) for row in activity] == [(2, edited)]


@pytest.mark.asyncio
async def test_counts_drop_pages_the_wiki_projector_generated(
    session_maker, test_project: Project
) -> None:
    await add_note(
        session_maker, test_project, "index.md", entity_metadata=_projector_page_metadata()
    )
    # Ownership follows the page into any folder.
    await add_note(
        session_maker, test_project, "notes/log.md", entity_metadata=_projector_page_metadata()
    )
    # ...but a hand-written index.md, a differently cased page, and a name that merely
    # ends the same way are user notes.
    await add_note(session_maker, test_project, "notes/index.md")
    await add_note(
        session_maker, test_project, "notes/Index.md", entity_metadata=_projector_page_metadata()
    )
    await add_note(
        session_maker, test_project, "my-index.md", entity_metadata=_projector_page_metadata()
    )
    await add_note(session_maker, test_project, "notes/keep.md", note_type="note", agent="qoder")

    async with db.scoped_session(session_maker) as session:
        activity = await note_activity.note_activity_by_type_and_agent(session, test_project.id)

    assert [(row.note_type, row.agent, row.notes) for row in activity] == [
        ("note", None, 3),
        ("note", "qoder", 1),
    ]


def test_by_source_folds_note_types_into_the_harness_that_wrote_them() -> None:
    activity = [
        note_activity.TypeActivity(
            note_type="qoder_session", agent="qoder", notes=2, latest_at=LAST_WEEK
        ),
        # A checkpoint that names its harness only through the note type.
        note_activity.TypeActivity(
            note_type="trae_session", agent=None, notes=1, latest_at=LAST_WEEK + timedelta(hours=3)
        ),
        note_activity.TypeActivity(
            note_type="decision", agent="trae", notes=2, latest_at=LAST_WEEK + timedelta(hours=1)
        ),
        note_activity.TypeActivity(note_type="note", agent=None, notes=1, latest_at=LAST_WEEK),
    ]

    assert note_activity.by_source(activity) == [
        # Most notes first, with the latest change across the harness's note types.
        note_activity.SourceActivity(
            source="trae", notes=3, latest_at=LAST_WEEK + timedelta(hours=3)
        ),
        note_activity.SourceActivity(source="qoder", notes=2, latest_at=LAST_WEEK),
        # Notes that name no harness sort last.
        note_activity.SourceActivity(source=None, notes=1, latest_at=LAST_WEEK),
    ]
    # A tie keeps the unnamed source behind the named one.
    tied = [
        note_activity.TypeActivity(note_type="note", agent=None, notes=2, latest_at=LAST_WEEK),
        note_activity.TypeActivity(note_type="note", agent="qoder", notes=2, latest_at=LAST_WEEK),
    ]
    assert [item.source for item in note_activity.by_source(tied)] == ["qoder", None]


@pytest.mark.asyncio
async def test_changed_notes_since_keeps_the_window_newest_first(
    session_maker, test_project: Project
) -> None:
    now = datetime.now().astimezone()
    await add_note(
        session_maker,
        test_project,
        "sessions/new.md",
        note_type="qoder_session",
        agent="qoder",
        created_at=now,
        updated_at=now,
    )
    await add_note(
        session_maker,
        test_project,
        "decisions/edited.md",
        note_type="decision",
        created_at=now - timedelta(days=40),
        updated_at=now - timedelta(hours=1),
    )
    await add_note(
        session_maker,
        test_project,
        "sessions/touched-then-idle.md",
        note_type="zcode_session",
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=2),
    )
    # Created before the window and never touched inside it.
    await add_note(
        session_maker,
        test_project,
        "notes/old.md",
        created_at=now - timedelta(days=30),
        updated_at=now - timedelta(days=30),
    )
    await add_note(
        session_maker,
        test_project,
        "index.md",
        created_at=now,
        updated_at=now,
        entity_metadata=_projector_page_metadata(),
    )

    since = (now - timedelta(days=14)).replace(hour=0, minute=0, second=0, microsecond=0)
    async with db.scoped_session(session_maker) as session:
        changed = await note_activity.changed_notes_since(session, test_project.id, since=since)

    assert [(note.file_path, note.agent) for note in changed] == [
        ("sessions/new.md", "qoder"),
        ("decisions/edited.md", None),
        ("sessions/touched-then-idle.md", None),
    ]
    newest = changed[0]
    assert newest.title == "sessions/new.md"
    assert newest.note_type == "qoder_session"
    assert newest.external_id
    # SQLite hands back naive local wall-clock values; callers get aware ones.
    assert all(note.created_at.tzinfo is not None for note in changed)
    assert all(note.updated_at.tzinfo is not None for note in changed)
