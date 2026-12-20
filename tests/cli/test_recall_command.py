"""Tests for ``bm recall``: the terminal's one-line ask to the shared memory."""

from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from basic_memory.cli.commands import recall as recall_cmd
from basic_memory.cli.main import app as cli_app

runner = CliRunner()


def _hit(external_id: str, title: str, *, status: dict[str, str] | None = None) -> dict[str, Any]:
    content = None
    if status:
        lines = "\n".join(f"- **{field}**：{value}" for field, value in status.items())
        content = f"# {title}\n\n## Status\n\n{lines}\n"
    return {
        "title": title,
        "permalink": f"notes/{external_id}",
        "file_path": f"notes/{external_id}.md",
        "external_id": external_id,
        "content": content,
        "updated_at": "2026-12-20T08:24:00+00:00",
    }


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> dict[list, list]:
    """A configured project whose two searches answer from canned results.

    Returns the holder the fake search reads its canned tiers from: keys
    ``typed`` and ``general``, each a list of result rows.
    """
    canned: dict[str, list] = {"typed": [], "general": []}

    async def fake_search_notes(**kwargs: Any) -> dict[str, Any]:
        results = (
            canned["typed"] if kwargs["note_types"] == ["decision", "task"] else canned["general"]
        )
        return {"results": results}

    home = tmp_path / "bm-home"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    config = SimpleNamespace(
        database_path=home / "memory.db",
        projects={"main"},
        default_project="main",
    )
    monkeypatch.setattr(recall_cmd, "get_container", lambda: SimpleNamespace(config=config))

    async def fake_get_or_create_db(*args, **kwargs):
        return object(), object()

    monkeypatch.setattr("basic_memory.db.get_or_create_db", fake_get_or_create_db)
    monkeypatch.setattr("basic_memory.hooks.recall.search_notes", fake_search_notes)
    return canned


def test_recall_puts_decisions_then_status_notes_first(wired) -> None:
    wired["typed"] = [_hit("dec-1", "The decision")]
    wired["general"] = [
        _hit("plain-1", "A plain note"),
        _hit("status-1", "Thread state", status={"现状": "已合入", "下一步": "推送"}),
    ]

    result = runner.invoke(cli_app, ["recall", "关键词"])

    assert result.exit_code == 0, result.output
    order = [
        line[3:] for line in result.output.splitlines() if line.startswith(("1. ", "2. ", "3. "))
    ]
    assert order == ["The decision", "Thread state", "A plain note"]
    # The Status block renders under its title, fields in order.
    assert "现状: 已合入" in result.output
    assert "下一步: 推送" in result.output
    # Plain hits show a path but no Status lines.
    assert "notes/plain-1" in result.output


def test_recall_shows_a_note_once_when_both_searches_hit_it(wired) -> None:
    same = _hit("dec-1", "The decision", status={"现状": "open"})
    wired["typed"] = [same]
    wired["general"] = [same]

    result = runner.invoke(cli_app, ["recall", "关键词"])

    assert result.exit_code == 0
    assert result.output.count("The decision") == 1


def test_recall_caps_the_list_at_the_limit(wired) -> None:
    wired["general"] = [_hit(f"note-{i}", f"Note {i}") for i in range(4)]

    result = runner.invoke(cli_app, ["recall", "关键词", "--limit", "2"])

    assert result.exit_code == 0
    assert (
        len([line for line in result.output.splitlines() if line.startswith(("1. ", "2. "))]) == 2
    )


def test_recall_answers_no_hits_with_a_way_back(wired) -> None:
    result = runner.invoke(cli_app, ["recall", "关键词"])

    assert result.exit_code == 0
    assert "没有命中" in result.output


def test_recall_rejects_an_unconfigured_project(monkeypatch: pytest.MonkeyPatch) -> None:
    config = SimpleNamespace(database_path="/tmp/x.db", projects={"main"}, default_project="main")
    monkeypatch.setattr(recall_cmd, "get_container", lambda: SimpleNamespace(config=config))

    result = runner.invoke(cli_app, ["recall", "关键词", "--project", "nope"])

    assert result.exit_code != 0
    assert "not configured" in result.output
