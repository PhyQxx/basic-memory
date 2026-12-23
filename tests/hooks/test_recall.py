"""Tests for the session brief's in-process note search (``hooks/recall``)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.config import BasicMemoryConfig
from basic_memory.hooks.recall import PAGE_SIZE, read_notes_by_paths, search_notes
from basic_memory.models import Entity, Project
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.services.search_service import SearchService


async def _add_entity(
    session_maker: async_sessionmaker[AsyncSession],
    project,
    file_path: str,
    *,
    title: str,
    note_type: str = "note",
    metadata: dict[str, Any] | None = None,
    updated_at: datetime | None = None,
    markdown_content: str | None = None,
) -> tuple[int, str]:
    now = updated_at or datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        entity = Entity(
            project_id=project.id,
            title=title,
            note_type=note_type,
            permalink=file_path.removesuffix(".md"),
            file_path=file_path,
            content_type="text/markdown",
            entity_metadata=metadata or {},
            created_at=now,
            updated_at=now,
        )
        session.add(entity)
        await session.flush()
        if markdown_content is not None:
            from basic_memory.models import NoteContent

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
        await session.flush()
        return entity.id, entity.external_id


async def _index_note(
    search_service,
    project,
    entity_id: int,
    file_path: str,
    *,
    title: str,
    snippet: str,
    note_type: str,
    updated_at: datetime | None = None,
) -> None:
    """Put one entity row into the full-text index, keyed the way the indexer keys it.

    The index row carries the entity's own timestamps: a time-frame filter reads the
    row, not the entity.
    """
    now = updated_at or datetime.now().astimezone()
    await search_service.repository.index_item(
        SearchIndexRow(
            project_id=project.id,
            id=entity_id,
            type="entity",
            file_path=file_path,
            title=title,
            content_snippet=snippet,
            permalink=file_path.removesuffix(".md"),
            created_at=now,
            updated_at=now,
            entity_id=entity_id,
            metadata={"note_type": note_type},
        )
    )


@pytest.mark.asyncio
async def test_search_notes_filters_by_note_type_and_shapes_rows(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    now = datetime.now().astimezone()
    session_id, session_ext = await _add_entity(
        session_maker,
        test_project,
        "sessions/z1.md",
        title="ZCode session",
        note_type="zcode_session",
        metadata={"zcode_session_id": "s-1"},
        updated_at=now,
    )
    await _index_note(
        search_service,
        test_project,
        session_id,
        "sessions/z1.md",
        title="ZCode session",
        snippet="A checkpoint.",
        note_type="zcode_session",
    )
    decision_id, _ = await _add_entity(
        session_maker,
        test_project,
        "decisions/d1.md",
        title="A decision",
        note_type="decision",
        updated_at=now,
    )
    await _index_note(
        search_service,
        test_project,
        decision_id,
        "decisions/d1.md",
        title="A decision",
        snippet="A decision.",
        note_type="decision",
    )

    result = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["zcode_session"],
    )

    assert [(row["title"], row["external_id"]) for row in result["results"]] == [
        ("ZCode session", session_ext)
    ]
    only = result["results"][0]
    assert (only["permalink"], only["file_path"]) == ("sessions/z1", "sessions/z1.md")


@pytest.mark.asyncio
async def test_search_notes_applies_metadata_filters_and_a_time_frame(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    now = datetime.now().astimezone()
    # An active task from ten days ago, an open one from today, and a done one.
    for title, status, age in (
        ("Old active task", "active", 10),
        ("Fresh active task", "active", 0),
        ("Done task", "closed", 0),
    ):
        file_path = f"tasks/{title.lower().replace(' ', '-')}.md"
        entity_id, _ = await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=title,
            note_type="task",
            metadata={"status": status},
            updated_at=now - timedelta(days=age),
        )
        await _index_note(
            search_service,
            test_project,
            entity_id,
            file_path,
            title=title,
            snippet=f"A task that is {status}.",
            note_type="task",
            updated_at=now - timedelta(days=age),
        )

    active = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["task"],
        filters={"status": "active"},
    )
    assert sorted(row["title"] for row in active["results"]) == [
        "Fresh active task",
        "Old active task",
    ]

    recent = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["task"],
        since="1d",
    )
    assert [row["title"] for row in recent["results"]] == ["Fresh active task", "Done task"]

    both = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["task"],
        filters={"status": "active"},
        since="1d",
    )
    assert [row["title"] for row in both["results"]] == ["Fresh active task"]


@pytest.mark.asyncio
async def test_search_notes_caps_the_page_and_answers_an_unknown_project_with_no_data(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    now = datetime.now().astimezone()
    for idx in range(PAGE_SIZE + 2):
        file_path = f"sessions/z{idx}.md"
        entity_id, _ = await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=f"ZCode session {idx}",
            note_type="zcode_session",
            updated_at=now - timedelta(minutes=idx),
        )
        await _index_note(
            search_service,
            test_project,
            entity_id,
            file_path,
            title=f"ZCode session {idx}",
            snippet="A checkpoint.",
            note_type="zcode_session",
        )

    paged = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["zcode_session"],
    )
    assert len(paged["results"]) == PAGE_SIZE

    # An unknown project is a misconfiguration, not an empty memory: it raises, so
    # the brief's fail-open reports "Couldn't read from ..." instead of silence.
    with pytest.raises(LookupError, match="no-such-project"):
        await search_notes(
            session_maker=session_maker,
            app_config=app_config,
            project="no-such-project",
            note_types=["task"],
        )


@pytest.mark.asyncio
async def test_search_notes_refuses_a_database_whose_schema_is_not_this_runtime(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    """The borrowed database is read, never migrated: a foreign schema is an error."""
    from sqlalchemy import text

    # A real alembic_version row pinned to the last unnumbered revision — a valid but
    # out-of-date schema for this runtime. Postgres test workers keep alembic_version
    # stamped at head across tests, so save and restore any existing rows cleanly.
    async with db.scoped_session(session_maker) as session:
        await session.execute(
            text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        previous_versions = list(
            (await session.execute(text("SELECT version_num FROM alembic_version"))).scalars()
        )
        await session.execute(text("DELETE FROM alembic_version"))
        await session.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('z9a0b1c2d3e4')")
        )

    try:
        with pytest.raises(RuntimeError, match="not this runtime"):
            await search_notes(
                session_maker=session_maker,
                app_config=app_config,
                project=test_project.name,
                note_types=["task"],
            )
    finally:
        async with db.scoped_session(session_maker) as session:
            await session.execute(text("DELETE FROM alembic_version"))
            for version in previous_versions:
                await session.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:version)"),
                    {"version": version},
                )


@pytest.mark.asyncio
async def test_search_notes_carries_the_body_and_falls_back_to_disk(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    now = datetime.now().astimezone()
    # A note whose canonical body lives in the database…
    db_id, _ = await _add_entity(
        session_maker,
        test_project,
        "sessions/from-db.md",
        title="From DB",
        note_type="zcode_session",
        markdown_content="# From DB\n\n## Status\n\n- **现状**：done\n",
        updated_at=now,
    )
    # …and one with only a file on disk.
    disk_file = Path(test_project.path) / "sessions" / "from-disk.md"
    disk_file.parent.mkdir(parents=True, exist_ok=True)
    disk_file.write_text("# From disk\n", encoding="utf-8")
    disk_id, _ = await _add_entity(
        session_maker,
        test_project,
        "sessions/from-disk.md",
        title="From disk",
        note_type="zcode_session",
        updated_at=now,
    )
    for entity_id, file_path, title in (
        (db_id, "sessions/from-db.md", "From DB"),
        (disk_id, "sessions/from-disk.md", "From disk"),
    ):
        await _index_note(
            search_service,
            test_project,
            entity_id,
            file_path,
            title=title,
            snippet="A checkpoint.",
            note_type="zcode_session",
            updated_at=now,
        )

    result = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=["zcode_session"],
    )

    bodies = {row["title"]: row["content"] for row in result["results"]}
    assert "## Status" in bodies["From DB"]
    assert bodies["From disk"] == "# From disk\n"
    stamps = {row["title"]: row["updated_at"] for row in result["results"]}
    assert all(stamps.values())


@pytest.mark.asyncio
async def test_search_notes_answers_a_query_with_no_note_types_with_no_data(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    """No note types narrows nothing; the answer is every user note, still capped."""
    now = datetime.now().astimezone()
    entity_id, _ = await _add_entity(
        session_maker,
        test_project,
        "notes/only.md",
        title="The only note",
        updated_at=now,
    )
    await _index_note(
        search_service,
        test_project,
        entity_id,
        "notes/only.md",
        title="The only note",
        snippet="A note.",
        note_type="note",
    )

    result = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=[],
    )
    assert [row["title"] for row in result["results"]] == ["The only note"]


@pytest.mark.asyncio
async def test_search_notes_finds_notes_by_keyword(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
    search_service: SearchService,
    app_config: BasicMemoryConfig,
) -> None:
    """The keyword form ranks matching user notes and drops projector pages."""
    now = datetime.now().astimezone()
    matched: dict[str, str] = {}
    for variant in ("a", "b"):
        file_path = f"notes/lims-{variant}.md"
        entity_id, external_id = await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=f"LIMS {variant}",
            markdown_content=f"# LIMS {variant}\n\n关于 LIMS 选型的调研结论。\n",
            updated_at=now,
        )
        await _index_note(
            search_service,
            test_project,
            entity_id,
            file_path,
            title=f"LIMS {variant}",
            snippet=f"LIMS 选型调研，变体 {variant}。",
            note_type="note",
            updated_at=now,
        )
        matched[variant] = external_id
    unrelated_id, _ = await _add_entity(
        session_maker,
        test_project,
        "notes/other.md",
        title="Unrelated",
        updated_at=now,
    )
    await _index_note(
        search_service,
        test_project,
        unrelated_id,
        "notes/other.md",
        title="Unrelated",
        snippet="Something else entirely.",
        note_type="note",
        updated_at=now,
    )

    result = await search_notes(
        session_maker=session_maker,
        app_config=app_config,
        project=test_project.name,
        note_types=[],
        text="LIMS",
    )

    titles = {row["title"] for row in result["results"]}
    assert titles == {"LIMS a", "LIMS b"}
    assert all(row["external_id"] in matched.values() for row in result["results"])


def test_status_fields_parses_the_block() -> None:
    from basic_memory.hooks.recall import status_fields

    body = (
        "# Thread\n\n"
        "## Status\n\n"
        "- **现状**：已合入 main\n"
        "- **下一步**: 阶段 4–6 待做\n"
        "- **未定**：无\n"
        "- **涉及**：src/x.py\n\n"
        "## Observations\n\n- [decision] something\n"
    )
    fields = status_fields(body)
    assert fields == {
        "现状": "已合入 main",
        "下一步": "阶段 4–6 待做",
        "未定": "无",
        "涉及": "src/x.py",
    }


def test_status_fields_answers_a_body_without_the_block_with_empty() -> None:
    from basic_memory.hooks.recall import status_fields

    assert status_fields("# Thread\n\nJust prose.") == {}
    assert status_fields(None) == {}


@pytest.mark.asyncio
async def test_read_notes_by_paths_returns_exact_rows_in_requested_order(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
) -> None:
    summary_at = datetime(2026, 12, 22, 8, 0, 0, tzinfo=timezone.utc)
    await _add_entity(
        session_maker,
        test_project,
        "项目/basic-memory/项目摘要.md",
        title="项目摘要",
        markdown_content="---\nsource: vault/项目/basic-memory\n---\n\n控制台支持搜索、分页与图谱。",
        updated_at=summary_at,
    )
    await _add_entity(
        session_maker,
        test_project,
        "项目/basic-memory/最新进展.md",
        title="最新进展",
        markdown_content="窗口模式已合入 main 并推送。",
        updated_at=summary_at,
    )

    result = await read_notes_by_paths(
        session_maker=session_maker,
        project=test_project.name,
        paths=["项目/basic-memory/最新进展.md", "项目/basic-memory/项目摘要.md"],
    )

    # The caller's order wins (progress after summary in the brief), and the
    # bodies ride along like search rows do.
    assert [row["file_path"] for row in result["results"]] == [
        "项目/basic-memory/最新进展.md",
        "项目/basic-memory/项目摘要.md",
    ]
    assert "窗口模式已合入" in result["results"][0]["content"]
    assert "控制台支持搜索" in result["results"][1]["content"]
    assert datetime.fromisoformat(result["results"][1]["updated_at"]) == summary_at


@pytest.mark.asyncio
async def test_read_notes_by_paths_drops_missing_paths(
    session_maker: async_sessionmaker[AsyncSession],
    test_project: Project,
) -> None:
    await _add_entity(
        session_maker,
        test_project,
        "项目/basic-memory/项目摘要.md",
        title="项目摘要",
        markdown_content="概览正文。",
    )

    result = await read_notes_by_paths(
        session_maker=session_maker,
        project=test_project.name,
        paths=["项目/basic-memory/项目摘要.md", "项目/basic-memory/最新进展.md"],
    )

    assert [row["file_path"] for row in result["results"]] == ["项目/basic-memory/项目摘要.md"]


@pytest.mark.asyncio
async def test_read_notes_by_paths_answers_an_unknown_project_by_raising(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    # Same contract as search_notes: a typo'd project raises (the brief's fail-open
    # turns it into "Couldn't read from ...") rather than reading as "no export".
    with pytest.raises(LookupError, match="no-such-project"):
        await read_notes_by_paths(
            session_maker=session_maker,
            project="no-such-project",
            paths=["项目/basic-memory/项目摘要.md"],
        )
