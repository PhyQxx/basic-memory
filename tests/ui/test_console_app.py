"""Tests for the console application behind `bm ui`."""

import pathlib
import shutil

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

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


def test_create_app_rejects_an_empty_token() -> None:
    with pytest.raises(ValueError, match="token"):
        create_app(token="")
