"""Tests for read-only console browsing services (`ui_browse`)."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.models import Entity, NoteContent, Project, Relation
from basic_memory.schemas.ui import UiGraph, UiNoteDetail, UiSessionsPage
from basic_memory.services.activity_summary import ProjectNotFound
from basic_memory.services.ui_browse import (
    NoteNotFound,
    build_knowledge_graph,
    build_note_detail,
    build_sessions_page,
)


async def _add_entity(
    session_maker: async_sessionmaker[AsyncSession],
    project: Project,
    file_path: str,
    *,
    title: str | None = None,
    note_type: str = "note",
    agent: str | None = None,
    updated_at: datetime | None = None,
    markdown_content: str | None = None,
) -> tuple[int, str]:
    now = updated_at or datetime.now().astimezone()
    metadata = {"agent": agent} if agent is not None else {}
    async with db.scoped_session(session_maker) as session:
        entity = Entity(
            project_id=project.id,
            title=title or file_path,
            note_type=note_type,
            permalink=file_path.removesuffix(".md"),
            file_path=file_path,
            content_type="text/markdown",
            entity_metadata=metadata,
            created_at=now,
            updated_at=now,
        )
        session.add(entity)
        await session.flush()
        if markdown_content is not None:
            session.add(
                NoteContent(
                    entity_id=entity.id,
                    project_id=project.id,
                    external_id=entity.external_id,
                    file_path=entity.file_path,
                    markdown_content=markdown_content,
                    db_version=1,
                    db_checksum="sum",
                )
            )
        return entity.id, entity.external_id


@pytest.mark.asyncio
async def test_build_sessions_page_pagination_and_source_filter(
    session_maker, test_project: Project
) -> None:
    base = datetime.now().astimezone()
    for idx in range(5):
        await _add_entity(
            session_maker,
            test_project,
            f"notes/n{idx}.md",
            title=f"Note {idx}",
            note_type="note",
            agent="qoder" if idx % 2 == 0 else "trae",
            updated_at=base + timedelta(minutes=idx),
        )

    page1 = await build_sessions_page(
        session_maker=session_maker,
        project_name=test_project.name,
        page=1,
        page_size=2,
    )
    assert isinstance(page1, UiSessionsPage)
    assert (page1.total, page1.total_pages, page1.has_prev, page1.has_next) == (5, 3, False, True)
    assert [item.title for item in page1.items] == ["Note 4", "Note 3"]

    page3 = await build_sessions_page(
        session_maker=session_maker,
        project_name=test_project.name,
        page=3,
        page_size=2,
    )
    assert isinstance(page3, UiSessionsPage)
    assert (page3.has_prev, page3.has_next) == (True, False)
    assert [item.title for item in page3.items] == ["Note 0"]

    filtered = await build_sessions_page(
        session_maker=session_maker,
        project_name=test_project.name,
        source=" qoder ",
        page=1,
        page_size=10,
    )
    assert isinstance(filtered, UiSessionsPage)
    assert filtered.source == "qoder"
    assert filtered.total == 3
    assert [item.title for item in filtered.items] == ["Note 4", "Note 2", "Note 0"]

    missing = await build_sessions_page(session_maker=session_maker, project_name="missing-proj")
    assert missing == ProjectNotFound("missing-proj")


@pytest.mark.asyncio
async def test_build_note_detail_strips_frontmatter_and_falls_back_to_disk(
    session_maker, test_project: Project
) -> None:
    # 1. Canonical DB NoteContent preferred and frontmatter stripped.
    _, db_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/from-db.md",
        title="DB Note",
        agent="qoder",
        markdown_content="---\ntitle: DB Note\nagent: qoder\n---\n\n## Heading\nBody from DB",
    )
    detail_db = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=db_ext,
    )
    assert isinstance(detail_db, UiNoteDetail)
    assert detail_db.source == "qoder"
    assert detail_db.body == "## Heading\nBody from DB"

    # 2. Disk fallback when NoteContent row is absent.
    disk_file = Path(test_project.path) / "notes" / "from-disk.md"
    disk_file.parent.mkdir(parents=True, exist_ok=True)
    disk_file.write_text("---\ntitle: Disk Note\n---\n\nBody from disk\n", encoding="utf-8")
    _, disk_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/from-disk.md",
        title="Disk Note",
    )
    detail_disk = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=disk_ext,
    )
    assert isinstance(detail_disk, UiNoteDetail)
    assert detail_disk.body == "Body from disk"

    # 3. Malformed frontmatter fence tolerated without crashing.
    _, bad_fm_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/unclosed.md",
        title="Unclosed",
        markdown_content="---\nunclosed frontmatter without end",
    )
    detail_bad = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=bad_fm_ext,
    )
    assert isinstance(detail_bad, UiNoteDetail)
    assert detail_bad.body == "---\nunclosed frontmatter without end"

    # 4. Missing file on disk returns empty body.
    _, missing_file_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/never-written.md",
        title="Ghost",
    )
    detail_ghost = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=missing_file_ext,
    )
    assert isinstance(detail_ghost, UiNoteDetail)
    assert detail_ghost.body == ""

    # 5. Path traversal outside project root is blocked.
    _, escape_ext = await _add_entity(
        session_maker,
        test_project,
        "../outside.md",
        title="Escape",
    )
    detail_escape = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=escape_ext,
    )
    assert isinstance(detail_escape, UiNoteDetail)
    assert detail_escape.body == ""

    # 6. Not found cases.
    assert await build_note_detail(
        session_maker=session_maker, project_name=test_project.name, identifier="missing-id"
    ) == NoteNotFound("missing-id")
    assert await build_note_detail(
        session_maker=session_maker, project_name="unknown", identifier=db_ext
    ) == ProjectNotFound("unknown")


@pytest.mark.asyncio
async def test_build_note_detail_tolerates_a_note_saved_in_another_encoding(
    session_maker, test_project: Project
) -> None:
    """A file that is not UTF-8 reads as "no disk body"; it must never be a 500."""
    legacy_file = Path(test_project.path) / "notes" / "legacy.md"
    legacy_file.parent.mkdir(parents=True, exist_ok=True)
    legacy_file.write_bytes("---\ntitle: Legacy\n---\n\nCafé in Latin-1\n".encode("latin-1"))
    _, legacy_ext = await _add_entity(
        session_maker, test_project, "notes/legacy.md", title="Legacy"
    )

    detail = await build_note_detail(
        session_maker=session_maker, project_name=test_project.name, identifier=legacy_ext
    )

    assert isinstance(detail, UiNoteDetail)
    assert detail.body == ""


@pytest.mark.asyncio
async def test_build_knowledge_graph_ranks_by_degree_and_truncates(
    session_maker, test_project: Project
) -> None:
    empty = await build_knowledge_graph(session_maker=session_maker, project_name=test_project.name)
    assert isinstance(empty, UiGraph)
    assert (empty.total_nodes, empty.total_edges, empty.truncated) == (0, 0, False)

    base = datetime.now().astimezone()
    hub_id, hub_ext = await _add_entity(
        session_maker, test_project, "notes/hub.md", title="Hub", agent="qoder", updated_at=base
    )
    leaf1_id, leaf1_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/leaf1.md",
        title="Leaf 1",
        agent="qoder",
        updated_at=base + timedelta(minutes=1),
    )
    leaf2_id, leaf2_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/leaf2.md",
        title="Leaf 2",
        agent="trae",
        updated_at=base + timedelta(minutes=2),
    )
    isolated_old_id, _ = await _add_entity(
        session_maker,
        test_project,
        "notes/isolated.md",
        title="Isolated",
        agent="trae",
        updated_at=base - timedelta(days=10),
    )

    async with db.scoped_session(session_maker) as session:
        session.add_all(
            [
                Relation(
                    project_id=test_project.id,
                    from_id=hub_id,
                    to_id=leaf1_id,
                    to_name="Leaf 1",
                    relation_type="links_to",
                ),
                Relation(
                    project_id=test_project.id,
                    from_id=hub_id,
                    to_id=leaf2_id,
                    to_name="Leaf 2",
                    relation_type="links_to",
                ),
                # Unresolved relation must not appear in graph edges.
                Relation(
                    project_id=test_project.id,
                    from_id=isolated_old_id,
                    to_id=None,
                    to_name="Missing",
                    relation_type="references",
                ),
            ]
        )

    capped = await build_knowledge_graph(
        session_maker=session_maker, project_name=test_project.name, limit=2
    )
    assert isinstance(capped, UiGraph)
    assert capped.total_nodes == 4
    assert capped.total_edges == 2
    assert capped.truncated is True
    assert len(capped.nodes) == 2
    # Hub has degree 2; Leaf 2 and Leaf 1 have degree 1 and Leaf 2 is more recent.
    assert [n.id for n in capped.nodes] == [hub_ext, leaf2_ext]
    assert capped.nodes[0].degree == 2
    assert len(capped.edges) == 1
    assert (capped.edges[0].source, capped.edges[0].target) == (hub_ext, leaf2_ext)

    qoder_only = await build_knowledge_graph(
        session_maker=session_maker, project_name=test_project.name, source="qoder", limit=10
    )
    assert isinstance(qoder_only, UiGraph)
    assert qoder_only.total_nodes == 2
    assert qoder_only.total_edges == 1
    assert qoder_only.truncated is False
    assert {n.id for n in qoder_only.nodes} == {hub_ext, leaf1_ext}

    missing = await build_knowledge_graph(session_maker=session_maker, project_name="nope")
    assert missing == ProjectNotFound("nope")
