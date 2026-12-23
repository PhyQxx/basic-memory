"""Tests for the console application behind `bm ui`."""

import pathlib
import shutil

from datetime import datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.models import Entity, NoteContent, Observation, Relation
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.runtime.wiki_projector_identity import WIKI_PROFILE, WIKI_PROJECTOR_NAME
from basic_memory.ui.app import CONSOLE_HEADERS, UI_TOKEN_HEADER, create_app

TOKEN = "one-launch-token"


def _console(
    engine: AsyncEngine,
    session_maker: async_sessionmaker[AsyncSession],
    *,
    default_project: str | None = "test-project",
):
    # The lifespan installs this state in a real launch; ASGITransport skips it.
    console = create_app(token=TOKEN)
    console.state.engine = engine
    console.state.session_maker = session_maker
    console.state.default_project = default_project
    return console


def _client(console) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=console), base_url="http://console")


def _authorized() -> dict[str, str]:
    return {UI_TOKEN_HEADER: TOKEN}


@pytest.mark.asyncio
async def test_index_serves_the_page_with_console_headers(engine_factory, session_maker) -> None:
    engine, _ = engine_factory

    async with _client(_console(engine, session_maker)) as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text.lstrip().startswith("<!DOCTYPE html>")
    assert response.headers["content-security-policy"] == CONSOLE_HEADERS["Content-Security-Policy"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_summary_requires_the_launch_token(engine_factory, session_maker) -> None:
    console = _console(engine_factory[0], session_maker)

    async with _client(console) as client:
        missing = await client.get("/api/ui/summary")
        wrong = await client.get("/api/ui/summary", headers={UI_TOKEN_HEADER: "nope"})
        # Starlette decodes headers as latin-1. A non-ASCII value must simply not
        # match, not crash the comparison.
        exotic = await client.get(
            "/api/ui/summary",
            headers=[(UI_TOKEN_HEADER.encode(), "pär-token".encode("latin-1"))],
        )

    assert [missing.status_code, wrong.status_code, exotic.status_code] == [401, 401, 401]
    assert "token" in missing.json()["detail"].lower()


@pytest.mark.asyncio
async def test_summary_returns_the_default_project(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory

    async with _client(_console(engine, session_maker)) as client:
        response = await client.get("/api/ui/summary", headers=_authorized())

    assert response.status_code == 200
    summary = response.json()
    assert summary["project"] == "test-project"
    assert len(summary["notes_by_day"]) == 14
    assert len(summary["shares_by_day"]) == 14
    assert summary["storage"] == {"total_notes": 0, "total_sessions": 0, "by_source": []}
    assert summary["recent_activity"] == []
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_summary_takes_the_project_from_the_query(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    console = _console(engine, session_maker, default_project=None)

    async with _client(console) as client:
        named = await client.get("/api/ui/summary?project=test-project", headers=_authorized())
        unnamed = await client.get("/api/ui/summary", headers=_authorized())
        unknown = await client.get("/api/ui/summary?project=nope", headers=_authorized())

    assert named.status_code == 200
    assert named.json()["project"] == "test-project"
    assert unnamed.status_code == 400
    assert "default" in unnamed.json()["detail"]
    assert unknown.status_code == 404
    assert "nope" in unknown.json()["detail"]


@pytest.mark.asyncio
async def test_hosts_lists_every_connectable_tool(
    engine_factory, session_maker, test_project, tmp_path, monkeypatch
) -> None:
    # A machine with no AI tool on it: every host is absent and unconnected.
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    engine, _ = engine_factory

    async with _client(_console(engine, session_maker)) as client:
        unauthorized = await client.get("/api/ui/hosts?project=test-project")
        response = await client.get("/api/ui/hosts?project=test-project", headers=_authorized())
        unknown = await client.get("/api/ui/hosts?project=nope", headers=_authorized())

    assert [unauthorized.status_code, unknown.status_code] == [401, 404]
    assert response.status_code == 200
    listed = response.json()
    assert listed["project"] == "test-project"
    assert listed["home"] == str(tmp_path)
    assert [host["key"] for host in listed["hosts"]] == [
        "qoder",
        "codebuddy",
        "workbuddy",
        "grok",
        "zcode",
        "trae",
        "claude",
        "codex",
        "pi",
    ]
    assert all(host["present"] is False and host["status"] == "none" for host in listed["hosts"])
    assert all(host["installer"].startswith("bm install ") for host in listed["hosts"])
    assert isinstance(listed["hook_runs"], list)


@pytest.mark.asyncio
async def test_hosts_exposes_recent_hook_runs(
    engine_factory, session_maker, test_project, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(
        "basic_memory.hooks.runs.recent_runs",
        lambda limit=10: [
            {
                "verb": "user-prompt-submit",
                "harness": "zcode",
                "started": "2026-12-23T01:00:00+00:00",
                "finished": "2026-12-23T01:00:01+00:00",
                "duration_s": 0.95,
                "status": "no_hit",
            },
            {
                "verb": "session-start",
                "harness": "zcode",
                "started": "2026-12-23T01:02:00+00:00",
                "finished": "2026-12-23T01:02:02+00:00",
                "duration_s": 1.35,
                "status": "ok",
            },
        ],
    )
    engine, _ = engine_factory

    async with _client(_console(engine, session_maker)) as client:
        response = await client.get("/api/ui/hosts?project=test-project", headers=_authorized())

    assert response.status_code == 200
    hook_runs = response.json()["hook_runs"]
    assert [(r["verb"], r["harness"], r["status"], r["duration_s"]) for r in hook_runs] == [
        ("session-start", "zcode", "ok", 1.35),
        ("user-prompt-submit", "zcode", "no_hit", 0.95),
    ]


def test_create_app_rejects_an_empty_token() -> None:
    with pytest.raises(ValueError, match="token"):
        create_app(token="")


@pytest.mark.asyncio
async def test_sessions_endpoint_paginates_and_filters_by_source(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    base = datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        for idx, (note_type, agent) in enumerate(
            [
                ("note", "qoder"),
                ("qoder_session", None),
                ("note", "trae"),
            ]
        ):
            session.add(
                Entity(
                    project_id=test_project.id,
                    title=f"Item {idx}",
                    note_type=note_type,
                    permalink=f"notes/item-{idx}",
                    file_path=f"notes/item-{idx}.md",
                    content_type="text/markdown",
                    entity_metadata={"agent": agent} if agent else {},
                    created_at=base + timedelta(minutes=idx),
                    updated_at=base + timedelta(minutes=idx),
                )
            )

    async with _client(_console(engine, session_maker)) as client:
        unauth = await client.get("/api/ui/sessions")
        page1 = await client.get("/api/ui/sessions?page=1&page_size=2", headers=_authorized())
        page2 = await client.get("/api/ui/sessions?page=2&page_size=2", headers=_authorized())
        filtered = await client.get("/api/ui/sessions?source=qoder", headers=_authorized())
        unknown = await client.get("/api/ui/sessions?project=nope", headers=_authorized())

    assert [unauth.status_code, unknown.status_code] == [401, 404]
    assert page1.status_code == 200
    body1 = page1.json()
    assert (body1["total"], body1["total_pages"], body1["has_prev"], body1["has_next"]) == (
        3,
        2,
        False,
        True,
    )
    assert [item["title"] for item in body1["items"]] == ["Item 2", "Item 1"]
    assert (body1["source"], body1["folder"]) == (None, None)

    body2 = page2.json()
    assert (body2["has_prev"], body2["has_next"]) == (True, False)
    assert [item["title"] for item in body2["items"]] == ["Item 0"]

    filtered_body = filtered.json()
    assert (filtered_body["source"], filtered_body["folder"]) == ("qoder", None)
    assert filtered_body["total"] == 2
    assert [item["title"] for item in filtered_body["items"]] == ["Item 1", "Item 0"]


@pytest.mark.asyncio
async def test_folders_endpoint_returns_the_tree_and_sessions_narrow_to_a_folder(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    base = datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        for idx, file_path in enumerate(["root.md", "notes/a.md", "notes/deep/b.md"]):
            session.add(
                Entity(
                    project_id=test_project.id,
                    title=f"Note {idx}",
                    note_type="note",
                    permalink=file_path.removesuffix(".md"),
                    file_path=file_path,
                    content_type="text/markdown",
                    entity_metadata={},
                    created_at=base + timedelta(minutes=idx),
                    updated_at=base + timedelta(minutes=idx),
                )
            )

    async with _client(_console(engine, session_maker)) as client:
        unauth = await client.get("/api/ui/folders")
        response = await client.get("/api/ui/folders", headers=_authorized())
        unknown = await client.get("/api/ui/folders?project=nope", headers=_authorized())
        in_folder = await client.get("/api/ui/sessions?folder=notes", headers=_authorized())
        at_root = await client.get("/api/ui/sessions?folder=", headers=_authorized())

    assert [unauth.status_code, unknown.status_code] == [401, 404]
    assert response.status_code == 200
    assert response.json() == {
        "project": "test-project",
        "total_notes": 3,
        "folders": [
            {
                "path": "notes",
                "name": "notes",
                "parent": None,
                "depth": 1,
                "notes": 1,
                "total_notes": 2,
            },
            {
                "path": "notes/deep",
                "name": "deep",
                "parent": "notes",
                "depth": 2,
                "notes": 1,
                "total_notes": 1,
            },
        ],
    }
    assert in_folder.status_code == 200
    listed = in_folder.json()
    assert (listed["folder"], listed["total"]) == ("notes", 1)
    assert [item["title"] for item in listed["items"]] == ["Note 1"]
    # An empty folder names the project root, where only the root's own notes are listed.
    assert at_root.status_code == 200
    assert (at_root.json()["folder"], at_root.json()["total"]) == ("", 1)
    assert [item["title"] for item in at_root.json()["items"]] == ["Note 0"]


@pytest.mark.asyncio
async def test_note_detail_endpoint_returns_body_observations_and_relations(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    async with db.scoped_session(session_maker) as session:
        note = Entity(
            project_id=test_project.id,
            title="Primary Note",
            note_type="note",
            permalink="notes/primary",
            file_path="notes/primary.md",
            content_type="text/markdown",
            entity_metadata={"agent": "qoder"},
        )
        linked = Entity(
            project_id=test_project.id,
            title="Linked Note",
            note_type="decision",
            permalink="decisions/linked",
            file_path="decisions/linked.md",
            content_type="text/markdown",
            entity_metadata={},
        )
        session.add_all([note, linked])
        await session.flush()
        note_ext_id = note.external_id
        linked_ext_id = linked.external_id
        session.add(
            NoteContent(
                entity_id=note.id,
                project_id=test_project.id,
                external_id=note_ext_id,
                file_path=note.file_path,
                markdown_content="---\ntitle: Primary Note\n---\n\n# Hello\nBody text",
                db_version=1,
                db_checksum="hash",
            )
        )
        session.add(
            Observation(
                project_id=test_project.id,
                entity_id=note.id,
                category="decision",
                content="Keep console read-only",
            )
        )
        session.add(
            Relation(
                project_id=test_project.id,
                from_id=note.id,
                to_id=linked.id,
                to_name="Linked Note",
                relation_type="relates_to",
            )
        )

    async with _client(_console(engine, session_maker)) as client:
        unauth = await client.get(f"/api/ui/notes/{note_ext_id}")
        by_id = await client.get(f"/api/ui/notes/{note_ext_id}", headers=_authorized())
        by_permalink = await client.get("/api/ui/notes/notes/primary", headers=_authorized())
        missing_note = await client.get("/api/ui/notes/does-not-exist", headers=_authorized())
        missing_proj = await client.get(
            f"/api/ui/notes/{note_ext_id}?project=nope", headers=_authorized()
        )

    assert [unauth.status_code, missing_note.status_code, missing_proj.status_code] == [
        401,
        404,
        404,
    ]
    assert by_id.status_code == 200
    assert by_permalink.status_code == 200
    detail = by_id.json()
    assert detail["title"] == "Primary Note"
    assert detail["source"] == "qoder"
    assert detail["body"] == "# Hello\nBody text"
    assert detail["observations"] == [
        {"category": "decision", "content": "Keep console read-only", "context": None, "tags": []}
    ]
    assert detail["relations"] == [
        {
            "relation_type": "relates_to",
            "to_name": "Linked Note",
            "target_external_id": linked_ext_id,
            "target_title": "Linked Note",
            "context": None,
        }
    ]
    assert by_permalink.json()["external_id"] == note_ext_id


@pytest.mark.asyncio
async def test_graph_endpoint_returns_nodes_edges_and_truncation(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    async with _client(_console(engine, session_maker)) as client:
        empty = await client.get("/api/ui/graph", headers=_authorized())
    assert empty.status_code == 200
    assert empty.json() == {
        "project": "test-project",
        "total_nodes": 0,
        "total_edges": 0,
        "truncated": False,
        "nodes": [],
        "edges": [],
    }

    base = datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        entities = [
            Entity(
                project_id=test_project.id,
                title=f"Node {idx}",
                note_type="note",
                permalink=f"notes/g-{idx}",
                file_path=f"notes/g-{idx}.md",
                content_type="text/markdown",
                entity_metadata={"agent": "qoder"},
                created_at=base + timedelta(minutes=idx),
                updated_at=base + timedelta(minutes=idx),
            )
            for idx in range(12)
        ]
        session.add_all(entities)
        await session.flush()
        session.add(
            Relation(
                project_id=test_project.id,
                from_id=entities[0].id,
                to_id=entities[1].id,
                to_name="Node 1",
                relation_type="relates_to",
            )
        )

    async with _client(_console(engine, session_maker)) as client:
        unauth = await client.get("/api/ui/graph")
        capped = await client.get("/api/ui/graph?limit=10", headers=_authorized())
        unknown = await client.get("/api/ui/graph?project=nope", headers=_authorized())

    assert [unauth.status_code, unknown.status_code] == [401, 404]
    assert capped.status_code == 200
    graph = capped.json()
    assert graph["total_nodes"] == 12
    assert graph["total_edges"] == 1
    assert graph["truncated"] is True
    assert len(graph["nodes"]) == 10
    assert len(graph["edges"]) == 1


async def _index_orchid_notes(session_maker, test_project, search_service) -> set[str]:
    """Three user notes and one projector page that all mention the orchid keyword."""
    base = datetime.now().astimezone()
    rows = [
        ("notes/orchid-a.md", "Orchid A", {"agent": "qoder"}),
        ("notes/orchid-b.md", "Orchid B", {"agent": "qoder"}),
        ("notes/orchid-c.md", "Orchid C", {"agent": "qoder"}),
        (
            "index.md",
            "Project index",
            {"generated": {"by": WIKI_PROJECTOR_NAME}, "bm": {"profile": WIKI_PROFILE}},
        ),
    ]
    external_ids: set[str] = set()
    for idx, (file_path, title, metadata) in enumerate(rows):
        async with db.scoped_session(session_maker) as session:
            entity = Entity(
                project_id=test_project.id,
                title=title,
                note_type="note",
                permalink=file_path.removesuffix(".md"),
                file_path=file_path,
                content_type="text/markdown",
                entity_metadata=metadata,
                created_at=base + timedelta(minutes=idx),
                updated_at=base + timedelta(minutes=idx),
            )
            session.add(entity)
            await session.flush()
            entity_id = entity.id
            external_id = entity.external_id
        if file_path != "index.md":
            external_ids.add(external_id)
        await search_service.repository.index_item(
            SearchIndexRow(
                project_id=test_project.id,
                id=entity_id,
                type="entity",
                file_path=file_path,
                title=title,
                content_snippet=f"A note about the orchid keyword: {title}.",
                permalink=file_path.removesuffix(".md"),
                created_at=base + timedelta(minutes=idx),
                updated_at=base + timedelta(minutes=idx),
                entity_id=entity_id,
                metadata={"note_type": "note"},
            )
        )
    return external_ids


@pytest.mark.asyncio
async def test_search_endpoint_requires_the_token_and_validates_its_input(
    engine_factory, session_maker, app_config
) -> None:
    # Arrange
    console = _console(engine_factory[0], session_maker)
    # The search reader is composed from config; a test installs its own on app.state.
    console.state.app_config_override = app_config
    authorized = _authorized()

    # Act
    async with _client(console) as client:
        unauth = await client.get("/api/ui/search?query=orchid")
        missing = await client.get("/api/ui/search", headers=authorized)
        blank = await client.get("/api/ui/search", params={"query": "   "}, headers=authorized)
        too_long = await client.get(
            "/api/ui/search", params={"query": "x" * 5000}, headers=authorized
        )
        bad_page = await client.get("/api/ui/search?query=orchid&page=0", headers=authorized)
        bad_size = await client.get("/api/ui/search?query=orchid&page_size=101", headers=authorized)
        unknown = await client.get("/api/ui/search?project=nope&query=orchid", headers=authorized)

    # Assert
    assert [unauth.status_code, unknown.status_code] == [401, 404]
    assert "nope" in unknown.json()["detail"]
    assert [missing.status_code, blank.status_code, too_long.status_code] == [422, 422, 422]
    assert [bad_page.status_code, bad_size.status_code] == [422, 422]
    assert "blank" in blank.json()["detail"].lower()
    assert "long" in too_long.json()["detail"].lower()


@pytest.mark.asyncio
async def test_search_endpoint_pages_user_notes_and_never_500s_on_awkward_queries(
    engine_factory, session_maker, test_project, app_config, search_service
) -> None:
    # Arrange
    user_external_ids = await _index_orchid_notes(session_maker, test_project, search_service)
    console = _console(engine_factory[0], session_maker)
    console.state.app_config_override = app_config

    # Act
    async with _client(console) as client:
        page1 = await client.get(
            "/api/ui/search?query=orchid&page=1&page_size=2", headers=_authorized()
        )
        page2 = await client.get(
            "/api/ui/search?query=orchid&page=2&page_size=2", headers=_authorized()
        )
        awkward = [
            await client.get("/api/ui/search", params={"query": query}, headers=_authorized())
            for query in ('"""', "AND OR", "(((", "<img src=x onerror=window.__xss=1>")
        ]

    # Assert
    assert page1.status_code == 200
    body = page1.json()
    assert (body["project"], body["query"]) == ("test-project", "orchid")
    assert (body["page"], body["page_size"], body["total"], body["total_pages"]) == (1, 2, 3, 2)
    assert (body["has_prev"], body["has_next"], body["truncated"]) == (False, True, False)
    assert "message" not in body
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert set(item) == {
            "external_id",
            "permalink",
            "title",
            "note_type",
            "source",
            "file_path",
            "updated_at",
            "snippet",
        }
        assert item["external_id"] in user_external_ids
        assert item["source"] == "qoder"
        assert item["note_type"] == "note"
        assert "orchid" in item["snippet"].lower()

    body2 = page2.json()
    assert (len(body2["items"]), body2["has_prev"], body2["has_next"]) == (1, True, False)
    hit_ids = {item["external_id"] for item in body["items"]} | {
        item["external_id"] for item in body2["items"]
    }
    assert hit_ids == user_external_ids

    assert [response.status_code for response in awkward] == [200, 200, 200, 200]
    assert all(isinstance(response.json()["items"], list) for response in awkward)


@pytest.mark.asyncio
async def test_sessions_endpoint_filters_by_repo_and_preserves_untagged_notes(
    engine_factory, session_maker, test_project
) -> None:
    engine, _ = engine_factory
    base = datetime.now().astimezone()
    async with db.scoped_session(session_maker) as session:
        entities = [
            Entity(
                project_id=test_project.id,
                title="Core Note",
                note_type="note",
                permalink="notes/core",
                file_path="notes/core.md",
                content_type="text/markdown",
                entity_metadata={"repo": "basic-memory"},
                created_at=base + timedelta(minutes=1),
                updated_at=base + timedelta(minutes=1),
            ),
            Entity(
                project_id=test_project.id,
                title="Legacy Note",
                note_type="note",
                permalink="notes/legacy",
                file_path="notes/legacy.md",
                content_type="text/markdown",
                entity_metadata={},
                created_at=base + timedelta(minutes=2),
                updated_at=base + timedelta(minutes=2),
            ),
        ]
        session.add_all(entities)
        await session.flush()
        core_ext_id = entities[0].external_id

    async with _client(_console(engine, session_maker)) as client:
        all_resp = await client.get("/api/ui/sessions", headers=_authorized())
        core_resp = await client.get("/api/ui/sessions?repo=basic-memory", headers=_authorized())
        untagged_resp = await client.get("/api/ui/sessions?repo=", headers=_authorized())
        detail_resp = await client.get(f"/api/ui/notes/{core_ext_id}", headers=_authorized())

    assert [all_resp.status_code, core_resp.status_code, untagged_resp.status_code] == [
        200,
        200,
        200,
    ]
    assert all_resp.json()["total"] == 2
    assert all_resp.json()["repos"] == [
        {"repo": "basic-memory", "notes": 1},
        {"repo": None, "notes": 1},
    ]
    assert [i["title"] for i in core_resp.json()["items"]] == ["Core Note"]
    assert [i["title"] for i in untagged_resp.json()["items"]] == ["Legacy Note"]
    assert detail_resp.status_code == 200
    assert detail_resp.json()["repo"] == "basic-memory"
    assert detail_resp.json()["obsidian_uri"] is None

    # Writing the file on disk enables the one-click obsidian:// edit link.
    core_file = pathlib.Path(test_project.path) / "notes" / "core.md"
    core_file.parent.mkdir(parents=True, exist_ok=True)
    core_file.write_text("# Core Note\n", encoding="utf-8")
    async with _client(_console(engine, session_maker)) as client:
        on_disk_resp = await client.get(f"/api/ui/notes/{core_ext_id}", headers=_authorized())
    assert on_disk_resp.status_code == 200
    obsidian_uri = on_disk_resp.json()["obsidian_uri"]
    assert isinstance(obsidian_uri, str)
    assert obsidian_uri.startswith("obsidian://open?path=")
