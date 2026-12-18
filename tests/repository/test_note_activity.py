"""Tests for the console's read-only note activity queries."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.models import Entity, NoteContent, Observation, Project, Relation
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


@pytest.mark.asyncio
async def test_list_user_notes_page_paginates_filters_source_and_counts_observations(
    session_maker, test_project: Project
) -> None:
    now = datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        n1 = Entity(
            project_id=test_project.id,
            title="Newest Qoder Note",
            note_type="note",
            permalink="notes/newest",
            file_path="notes/newest.md",
            content_type="text/markdown",
            entity_metadata={"agent": "qoder"},
            created_at=now - timedelta(hours=1),
            updated_at=now,
        )
        n2 = Entity(
            project_id=test_project.id,
            title="Older Qoder Session",
            note_type="qoder_session",
            permalink="sessions/older",
            file_path="sessions/older.md",
            content_type="text/markdown",
            entity_metadata={},
            created_at=now - timedelta(hours=3),
            updated_at=now - timedelta(hours=2),
        )
        # Agent frontmatter overrides *_session fallback, so this belongs to trae, not qoder.
        n3 = Entity(
            project_id=test_project.id,
            title="Trae Override",
            note_type="qoder_session",
            permalink="sessions/trae-override",
            file_path="sessions/trae-override.md",
            content_type="text/markdown",
            entity_metadata={"agent": "trae"},
            created_at=now - timedelta(hours=4),
            updated_at=now - timedelta(hours=3),
        )
        # Wiki projector page must be excluded.
        wiki_index = Entity(
            project_id=test_project.id,
            title="Index",
            note_type="note",
            permalink="index",
            file_path="index.md",
            content_type="text/markdown",
            entity_metadata=_projector_page_metadata(),
            created_at=now,
            updated_at=now + timedelta(minutes=1),
        )
        session.add_all([n1, n2, n3, wiki_index])
        await session.flush()
        session.add_all(
            [
                Observation(
                    project_id=test_project.id,
                    entity_id=n1.id,
                    category="decision",
                    content="Use pagination",
                ),
                Observation(
                    project_id=test_project.id,
                    entity_id=n1.id,
                    category="fact",
                    content="Includes plain notes",
                ),
            ]
        )

    async with db.scoped_session(session_maker) as session:
        page1, total_all = await note_activity.list_user_notes_page(
            session, test_project.id, page=1, page_size=2
        )
        page2, _ = await note_activity.list_user_notes_page(
            session, test_project.id, page=2, page_size=2
        )
        qoder_items, total_qoder = await note_activity.list_user_notes_page(
            session, test_project.id, source="qoder", page=1, page_size=10
        )
        empty_items, total_empty = await note_activity.list_user_notes_page(
            session, test_project.id, source="nonexistent", page=1, page_size=10
        )

    assert total_all == 3
    assert [(row.title, row.observation_count) for row in page1] == [
        ("Newest Qoder Note", 2),
        ("Older Qoder Session", 0),
    ]
    assert [row.title for row in page2] == ["Trae Override"]
    assert total_qoder == 2
    assert [row.title for row in qoder_items] == ["Newest Qoder Note", "Older Qoder Session"]
    assert (empty_items, total_empty) == ([], 0)


@pytest.mark.asyncio
async def test_get_user_note_detail_resolves_external_id_permalink_and_relations(
    session_maker, test_project: Project
) -> None:
    async with db.scoped_session(session_maker) as session:
        source_note = Entity(
            project_id=test_project.id,
            title="Source Note",
            note_type="note",
            permalink="notes/source",
            file_path="notes/source.md",
            content_type="text/markdown",
            entity_metadata={"agent": "qoder"},
        )
        target_note = Entity(
            project_id=test_project.id,
            title="Target Note",
            note_type="decision",
            permalink="decisions/target",
            file_path="decisions/target.md",
            content_type="text/markdown",
            entity_metadata={},
        )
        session.add_all([source_note, target_note])
        await session.flush()
        source_ext_id = source_note.external_id
        target_ext_id = target_note.external_id
        session.add(
            NoteContent(
                entity_id=source_note.id,
                project_id=test_project.id,
                external_id=source_ext_id,
                file_path=source_note.file_path,
                markdown_content="---\ntitle: Source Note\n---\n\nHello body",
                db_version=1,
                db_checksum="abc123",
            )
        )
        session.add(
            Observation(
                project_id=test_project.id,
                entity_id=source_note.id,
                category="fact",
                content="Atomic fact",
                context="extra",
                tags=["ui"],
            )
        )
        session.add_all(
            [
                Relation(
                    project_id=test_project.id,
                    from_id=source_note.id,
                    to_id=target_note.id,
                    to_name="Target Note",
                    relation_type="relates_to",
                    context="linked",
                ),
                Relation(
                    project_id=test_project.id,
                    from_id=source_note.id,
                    to_id=None,
                    to_name="Missing Note",
                    relation_type="references",
                ),
            ]
        )

    async with db.scoped_session(session_maker) as session:
        by_id = await note_activity.get_user_note_detail(session, test_project.id, source_ext_id)
        by_permalink = await note_activity.get_user_note_detail(
            session, test_project.id, "notes/source"
        )
        missing = await note_activity.get_user_note_detail(
            session, test_project.id, "does-not-exist"
        )

    assert by_id is not None
    assert by_permalink == by_id
    assert missing is None
    assert by_id.markdown_content == "---\ntitle: Source Note\n---\n\nHello body"
    assert len(by_id.observations) == 1
    assert by_id.observations[0].category == "fact"
    assert by_id.observations[0].tags == ("ui",)
    assert len(by_id.relations) == 2
    assert by_id.relations[0].target_external_id == target_ext_id
    assert by_id.relations[0].target_title == "Target Note"
    assert by_id.relations[1].target_external_id is None
    assert by_id.relations[1].to_name == "Missing Note"
