"""Tests for read-only console browsing services (`ui_browse`)."""

from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.models import Entity, NoteContent, Project, Relation
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.runtime.wiki_projector_identity import WIKI_PROFILE, WIKI_PROJECTOR_NAME
from basic_memory.schemas.ui import (
    UiFolderTree,
    UiGraph,
    UiNoteDetail,
    UiSearchPage,
    UiSessionsPage,
)
from basic_memory.services.activity_summary import ProjectNotFound
from basic_memory.services.ui_browse import (
    NoteNotFound,
    build_folder_tree,
    build_knowledge_graph,
    build_note_detail,
    build_search_page,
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
    extra_metadata: dict[str, Any] | None = None,
) -> tuple[int, str]:
    now = updated_at or datetime.now().astimezone()
    metadata = {**(extra_metadata or {})}
    if agent is not None:
        metadata["agent"] = agent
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
    # DB-only note not written to disk has no obsidian:// URI.
    assert detail_db.obsidian_uri is None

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
    assert detail_disk.obsidian_uri is not None
    assert detail_disk.obsidian_uri.startswith("obsidian://open?path=")

    # 2b. Spaces and non-ASCII characters in local note paths are URL-encoded.
    from urllib.parse import parse_qs, urlparse

    cjk_file = Path(test_project.path) / "notes" / "中文 笔记.md"
    cjk_file.write_text("---\ntitle: CJK\n---\n\nHello\n", encoding="utf-8")
    _, cjk_ext = await _add_entity(
        session_maker,
        test_project,
        "notes/中文 笔记.md",
        title="CJK",
    )
    detail_cjk = await build_note_detail(
        session_maker=session_maker,
        project_name=test_project.name,
        identifier=cjk_ext,
    )
    assert isinstance(detail_cjk, UiNoteDetail)
    assert detail_cjk.obsidian_uri is not None
    parsed = urlparse(detail_cjk.obsidian_uri)
    assert (parsed.scheme, parsed.netloc) == ("obsidian", "open")
    assert parse_qs(parsed.query)["path"] == [str(cjk_file.resolve())]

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

    # 4. Missing file on disk returns empty body and no obsidian:// URI.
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
    assert detail_ghost.obsidian_uri is None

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
    assert detail_escape.obsidian_uri is None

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


async def _index_note(
    search_service,
    project: Project,
    entity_id: int,
    file_path: str,
    *,
    title: str,
    snippet: str,
) -> None:
    """Put one entity row into the full-text index, keyed the way the indexer keys it."""
    now = datetime.now().astimezone()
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
            metadata={"note_type": "note"},
        )
    )


async def _orchid_notes(session_maker, test_project: Project, search_service) -> dict[str, str]:
    """Three user notes and one projector page that all mention the orchid keyword."""
    external_ids: dict[str, str] = {}
    for variant in ("a", "b", "c"):
        file_path = f"notes/orchid-{variant}.md"
        entity_id, external_id = await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=f"Orchid {variant.upper()}",
            agent="qoder",
        )
        external_ids[variant] = external_id
        await _index_note(
            search_service,
            test_project,
            entity_id,
            file_path,
            title=f"Orchid {variant.upper()}",
            snippet=f"A note about the orchid keyword, variant {variant}.",
        )
    # The wiki projector's page is not a user note even though it mentions the keyword.
    projector_id, _ = await _add_entity(
        session_maker,
        test_project,
        "index.md",
        title="Project index",
        extra_metadata={"generated": {"by": WIKI_PROJECTOR_NAME}, "bm": {"profile": WIKI_PROFILE}},
    )
    await _index_note(
        search_service,
        test_project,
        projector_id,
        "index.md",
        title="Project index",
        snippet="Generated index that also says orchid.",
    )
    return external_ids


@pytest.mark.asyncio
async def test_build_search_page_returns_only_user_notes_in_a_stable_order(
    session_maker, test_project: Project, search_service, app_config
) -> None:
    # Arrange
    external_ids = await _orchid_notes(session_maker, test_project, search_service)
    search = partial(
        build_search_page,
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
    )

    # Act
    page1 = await search(query="orchid", page=1, page_size=2)
    page1_again = await search(query=" orchid ", page=1, page_size=2)
    page2 = await search(query="orchid", page=2, page_size=2)

    # Assert
    assert isinstance(page1, UiSearchPage)
    assert (page1.query, page1.total, page1.total_pages, page1.has_prev, page1.has_next) == (
        "orchid",
        3,
        2,
        False,
        True,
    )
    assert isinstance(page1_again, UiSearchPage)
    assert page1.items == page1_again.items
    first_page_ids = [item.external_id for item in page1.items]
    assert len(first_page_ids) == 2
    for item in page1.items:
        assert item.external_id in external_ids.values()
        assert item.source == "qoder"
        assert item.note_type == "note"
        assert item.file_path == f"notes/orchid-{item.title[-1].lower()}.md"
        assert item.permalink == item.file_path.removesuffix(".md")
        assert "orchid" in item.snippet.lower()

    assert isinstance(page2, UiSearchPage)
    assert (page2.has_prev, page2.has_next) == (True, False)
    second_page_ids = [item.external_id for item in page2.items]
    assert len(second_page_ids) == 1
    # Every user-note hit appears on exactly one page; the projector page appears on none.
    assert set(first_page_ids) | set(second_page_ids) == set(external_ids.values())
    assert not set(first_page_ids) & set(second_page_ids)


@pytest.mark.asyncio
async def test_build_search_page_answers_a_blank_or_awkward_query_with_an_empty_page(
    session_maker, test_project: Project, search_service, app_config
) -> None:
    # Arrange: a note the keyword would hit, so an empty page is the query's doing.
    await _orchid_notes(session_maker, test_project, search_service)
    search = partial(
        build_search_page,
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
    )

    # Act
    blank = await search(query="   ")
    awkward_pages = [
        await search(query=query)
        for query in ('"""', "(((", "!!!", "<img src=x onerror=window.__xss=1>")
    ]

    # Assert: the route rejects a blank query first; the service answers one with a bare
    # empty page rather than searching for nothing.
    assert isinstance(blank, UiSearchPage)
    assert (blank.query, blank.total, blank.total_pages, blank.items) == ("", 0, 0, [])
    for page in awkward_pages:
        assert isinstance(page, UiSearchPage)
        assert (page.total, page.total_pages, page.items, page.has_prev, page.has_next) == (
            0,
            0,
            [],
            False,
            False,
        )


@pytest.mark.asyncio
async def test_build_search_page_caps_the_ranked_candidate_list(
    session_maker, test_project: Project, search_service, app_config, monkeypatch
) -> None:
    # Arrange
    await _orchid_notes(session_maker, test_project, search_service)
    monkeypatch.setattr("basic_memory.services.ui_browse.MAX_SEARCH_HITS", 2)

    # Act
    page = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="orchid",
    )

    # Assert: the page says the hit list was cut instead of pretending there are only two.
    assert isinstance(page, UiSearchPage)
    assert (page.total, page.total_pages, page.truncated) == (2, 1, True)
    assert len(page.items) == 2


@pytest.mark.asyncio
async def test_build_search_page_reports_an_unknown_project(session_maker, app_config) -> None:
    missing = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name="missing-proj",
        query="orchid",
    )
    assert missing == ProjectNotFound("missing-proj")


@pytest.mark.asyncio
async def test_build_sessions_page_keeps_a_way_back_when_results_vanish(
    session_maker, test_project: Project
) -> None:
    # Arrange: three notes read while on page 2; then another tool deletes them all.
    entity_ids = []
    for idx in range(3):
        entity_id, _ = await _add_entity(
            session_maker, test_project, f"notes/vanish-{idx}.md", title=f"Vanish {idx}"
        )
        entity_ids.append(entity_id)
    before = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name, page=2, page_size=2
    )
    assert isinstance(before, UiSessionsPage)
    assert (before.total, before.has_prev) == (3, True)
    async with db.scoped_session(session_maker) as session:
        await session.execute(delete(Entity).where(Entity.id.in_(entity_ids)))

    # Act
    after = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name, page=2, page_size=2
    )

    # Assert: the page is empty, but "上一页" must still work or the reader is stranded.
    assert isinstance(after, UiSessionsPage)
    assert (after.page, after.total, after.total_pages, after.items) == (2, 0, 0, [])
    assert (after.has_prev, after.has_next) == (True, False)


@pytest.mark.asyncio
async def test_build_search_page_keeps_a_way_back_when_results_vanish(
    session_maker, test_project: Project, search_service, app_config
) -> None:
    # Arrange: hits on page 2, then the notes are deleted between two requests.
    await _orchid_notes(session_maker, test_project, search_service)
    search = partial(
        build_search_page,
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
    )
    before = await search(query="orchid", page=2, page_size=2)
    assert isinstance(before, UiSearchPage)
    assert (before.total, before.has_prev) == (3, True)
    async with db.scoped_session(session_maker) as session:
        await session.execute(delete(Entity).where(Entity.project_id == test_project.id))

    # Act
    after = await search(query="orchid", page=2, page_size=2)

    # Assert: an empty page past page 1 keeps the way back.
    assert isinstance(after, UiSearchPage)
    assert (after.page, after.total, after.total_pages, after.items) == (2, 0, 0, [])
    assert (after.has_prev, after.has_next) == (True, False)


@pytest.mark.asyncio
async def test_build_search_page_at_exactly_the_cap_is_not_truncated(
    session_maker, test_project: Project, search_service, app_config, monkeypatch
) -> None:
    # Arrange: as many hits as the cap allows, and no more.
    await _orchid_notes(session_maker, test_project, search_service)
    monkeypatch.setattr("basic_memory.services.ui_browse.MAX_SEARCH_HITS", 3)

    # Act
    page = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="orchid",
    )

    # Assert
    assert isinstance(page, UiSearchPage)
    assert (page.total, page.total_pages, page.truncated) == (3, 1, False)
    assert len(page.items) == 3


@pytest.mark.asyncio
async def test_build_search_page_flags_truncation_from_the_ranked_rows(
    session_maker, test_project: Project, search_service, app_config, monkeypatch
) -> None:
    # Arrange: three user hits at the cap, plus a stale index row whose note is gone. The
    # reader ranks four rows and is cut there, so more hits may exist beyond the cut.
    await _orchid_notes(session_maker, test_project, search_service)
    await _index_note(
        search_service,
        test_project,
        999_001,
        "notes/orchid-ghost.md",
        title="Orchid ghost",
        snippet="A stale orchid row whose note was deleted.",
    )
    monkeypatch.setattr("basic_memory.services.ui_browse.MAX_SEARCH_HITS", 3)

    # Act
    page = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="orchid",
    )

    # Assert: the ghost is not a hit, but the ranking was cut, and the page must say so.
    assert isinstance(page, UiSearchPage)
    assert all(item.title != "Orchid ghost" for item in page.items)
    assert (page.total, page.truncated) == (3, True)


@pytest.mark.asyncio
async def test_build_search_page_gives_a_hit_without_stored_text_an_empty_snippet(
    session_maker, test_project: Project, search_service, app_config
) -> None:
    # Arrange: a note the keyword finds by its title alone; its stored text is empty.
    entity_id, external_id = await _add_entity(
        session_maker, test_project, "notes/orchid-blank.md", title="Orchid blank", agent="qoder"
    )
    await _index_note(
        search_service,
        test_project,
        entity_id,
        "notes/orchid-blank.md",
        title="Orchid blank",
        snippet="",
    )

    # Act
    page = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="orchid",
    )

    # Assert: the hit is listed, and there is no text to quote from.
    assert isinstance(page, UiSearchPage)
    assert [(item.external_id, item.snippet) for item in page.items] == [(external_id, "")]


async def _folder_notes(session_maker, test_project: Project) -> None:
    """Notes at the root and two levels down, plus a projector page that is never a user note."""
    base = datetime.now().astimezone()
    for idx, file_path in enumerate(
        ["root-a.md", "root-b.md", "notes/a.md", "notes/b.md", "notes/deep/c.md"]
    ):
        await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=f"Note {idx}",
            updated_at=base + timedelta(minutes=idx),
        )
    await _add_entity(
        session_maker,
        test_project,
        "index.md",
        title="Project index",
        extra_metadata={"generated": {"by": WIKI_PROJECTOR_NAME}, "bm": {"profile": WIKI_PROFILE}},
    )


@pytest.mark.asyncio
async def test_build_sessions_page_lists_the_notes_stored_directly_in_a_folder(
    session_maker, test_project: Project
) -> None:
    # Arrange
    await _folder_notes(session_maker, test_project)
    listing = partial(
        build_sessions_page,
        session_maker=session_maker,
        project_name=test_project.name,
        page_size=10,
    )

    # Act
    root = await listing(folder="")
    notes = await listing(folder="notes")
    padded = await listing(folder=" notes/ ")
    deep = await listing(folder="notes/deep")
    empty = await listing(folder="nowhere")
    every = await listing()

    # Assert: a folder lists its own notes the way a file manager does, not those below it.
    assert isinstance(root, UiSessionsPage)
    assert isinstance(notes, UiSessionsPage)
    assert isinstance(padded, UiSessionsPage)
    assert isinstance(deep, UiSessionsPage)
    assert isinstance(empty, UiSessionsPage)
    assert isinstance(every, UiSessionsPage)
    assert (root.folder, root.total, [item.title for item in root.items]) == (
        "",
        2,
        ["Note 1", "Note 0"],
    )
    assert (notes.folder, notes.total, [item.title for item in notes.items]) == (
        "notes",
        2,
        ["Note 3", "Note 2"],
    )
    assert (padded.folder, padded.total) == ("notes", 2)
    assert (deep.folder, deep.total, [item.title for item in deep.items]) == (
        "notes/deep",
        1,
        ["Note 4"],
    )
    assert (empty.folder, empty.total, empty.total_pages, empty.has_prev, empty.has_next) == (
        "nowhere",
        0,
        0,
        False,
        False,
    )
    # No folder filter is not the same as the root folder: it lists every note.
    assert (every.folder, every.total) == (None, 5)


@pytest.mark.asyncio
async def test_build_folder_tree_counts_each_folder_and_the_folders_below_it(
    session_maker, test_project: Project
) -> None:
    # Arrange
    base = datetime.now().astimezone()
    for idx, file_path in enumerate(
        ["root.md", "sessions/a.md", "sessions/b.md", "kb/guides/x.md", "kb/guides/y.md"]
    ):
        await _add_entity(
            session_maker,
            test_project,
            file_path,
            title=f"Note {idx}",
            updated_at=base + timedelta(minutes=idx),
        )

    # Act
    tree = await build_folder_tree(session_maker=session_maker, project_name=test_project.name)
    missing = await build_folder_tree(session_maker=session_maker, project_name="missing-proj")

    # Assert: a parent before the folders inside it, each with its own and its nested count.
    assert isinstance(tree, UiFolderTree)
    assert (tree.project, tree.total_notes) == (test_project.name, 5)
    assert [
        (folder.path, folder.name, folder.parent, folder.depth, folder.notes, folder.total_notes)
        for folder in tree.folders
    ] == [
        ("kb", "kb", None, 1, 0, 2),
        ("kb/guides", "guides", "kb", 2, 2, 2),
        ("sessions", "sessions", None, 1, 2, 2),
    ]
    assert missing == ProjectNotFound("missing-proj")


@pytest.mark.asyncio
async def test_build_folder_tree_with_only_root_notes_has_no_folders(
    session_maker, test_project: Project
) -> None:
    # Arrange
    await _add_entity(session_maker, test_project, "root.md", title="Root")

    # Act
    tree = await build_folder_tree(session_maker=session_maker, project_name=test_project.name)

    # Assert: the notes are counted, and there is nothing to nest under the root.
    assert isinstance(tree, UiFolderTree)
    assert (tree.total_notes, tree.folders) == (1, [])


@pytest.mark.asyncio
async def test_build_sessions_page_filters_by_repo_and_keeps_untagged_notes_visible(
    session_maker, test_project: Project
) -> None:
    base = datetime.now().astimezone()
    await _add_entity(
        session_maker,
        test_project,
        "decisions/core.md",
        title="Fix session timeout (core)",
        extra_metadata={"repo": "basic-memory"},
        updated_at=base + timedelta(minutes=1),
    )
    await _add_entity(
        session_maker,
        test_project,
        "decisions/ui.md",
        title="Fix session timeout (ui)",
        extra_metadata={"repository": "console"},
        updated_at=base + timedelta(minutes=2),
    )
    await _add_entity(
        session_maker,
        test_project,
        "notes/legacy.md",
        title="Legacy untagged note",
        updated_at=base + timedelta(minutes=3),
    )

    all_notes = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name
    )
    only_core = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name, repo=" basic-memory "
    )
    only_console = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name, repo="console"
    )
    only_untagged = await build_sessions_page(
        session_maker=session_maker, project_name=test_project.name, repo=""
    )

    assert isinstance(all_notes, UiSessionsPage)
    assert isinstance(only_core, UiSessionsPage)
    assert isinstance(only_console, UiSessionsPage)
    assert isinstance(only_untagged, UiSessionsPage)

    # Without a repo filter, untagged legacy notes remain visible alongside tagged notes.
    assert (all_notes.repo, all_notes.total) == (None, 3)
    assert [(r.repo, r.notes) for r in all_notes.repos] == [
        ("basic-memory", 1),
        ("console", 1),
        (None, 1),
    ]
    assert [item.repo for item in all_notes.items] == [None, "console", "basic-memory"]

    assert (only_core.repo, only_core.total, [i.title for i in only_core.items]) == (
        "basic-memory",
        1,
        ["Fix session timeout (core)"],
    )
    assert (only_console.repo, only_console.total, [i.title for i in only_console.items]) == (
        "console",
        1,
        ["Fix session timeout (ui)"],
    )
    assert (only_untagged.repo, only_untagged.total, [i.title for i in only_untagged.items]) == (
        "",
        1,
        ["Legacy untagged note"],
    )


@pytest.mark.asyncio
async def test_search_indexes_repo_metadata_and_filters_by_repo(
    session_maker, test_project: Project, app_config, search_service
) -> None:
    """M05/U03: repo frontmatter is searchable and console search can scope by repo."""
    base = datetime.now().astimezone()
    specs = [
        (
            "decisions/timeout-core.md",
            "Fix session timeout",
            {"repo": "basic-memory"},
            "src/auth/session.py",
        ),
        (
            "decisions/timeout-ui.md",
            "Fix session timeout",
            {"repo": "console"},
            "ui/auth/session.ts",
        ),
        ("notes/timeout-old.md", "Fix session timeout", {}, "legacy notes"),
    ]
    for idx, (file_path, title, metadata, body) in enumerate(specs):
        async with db.scoped_session(session_maker) as session:
            entity = Entity(
                project_id=test_project.id,
                title=title,
                note_type="decision" if metadata else "note",
                permalink=file_path.removesuffix(".md"),
                file_path=file_path,
                content_type="text/markdown",
                entity_metadata=metadata,
                created_at=base + timedelta(minutes=idx),
                updated_at=base + timedelta(minutes=idx),
                observations=[],
                outgoing_relations=[],
            )
            session.add(entity)
            await session.flush()
            await search_service.index_entity_markdown(entity, body, session=session)

    # Full-text query naming the repo finds the console note directly (previously 0 hits in M05).
    by_text = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="timeout console",
    )
    assert isinstance(by_text, UiSearchPage)
    assert [item.file_path for item in by_text.items] == ["decisions/timeout-ui.md"]

    # Explicit repo filter narrows search results; "" selects untagged notes.
    by_repo = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="timeout",
        repo="basic-memory",
    )
    by_untagged = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=test_project.name,
        query="timeout",
        repo="",
    )
    assert isinstance(by_repo, UiSearchPage)
    assert isinstance(by_untagged, UiSearchPage)
    assert (by_repo.repo, [item.file_path for item in by_repo.items]) == (
        "basic-memory",
        ["decisions/timeout-core.md"],
    )
    assert (by_untagged.repo, [item.file_path for item in by_untagged.items]) == (
        "",
        ["notes/timeout-old.md"],
    )
