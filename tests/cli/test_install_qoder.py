"""`bm install qoder` writes MCP config, skills, hooks and project pin."""

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from basic_memory.cli.main import app

runner = CliRunner()


@pytest.fixture
def qoder_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "qoder-home"
    home.mkdir()
    monkeypatch.setenv("QODER_HOME", str(home))
    # Keep the install away from any real Basic Memory config.
    monkeypatch.setenv("BASIC_MEMORY_CONFIG_DIR", str(tmp_path / "bm-home"))
    return home


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_dry_run_writes_nothing(qoder_home: Path) -> None:
    result = runner.invoke(app, ["install", "qoder", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "basic-memory" in result.output
    assert list(qoder_home.iterdir()) == []


def test_install_writes_mcp_skills_hooks_and_project(qoder_home: Path) -> None:
    (qoder_home / "mcp.json").write_text(
        json.dumps({"mcpServers": {"context7": {"command": "npx"}}}), encoding="utf-8"
    )
    (qoder_home / "settings.json").write_text(
        json.dumps({"theme": "dark", "hooks": {"SessionStart": [{"hooks": [{"command": "x"}]}]}}),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["install", "qoder", "--project", "demo"])

    assert result.exit_code == 0, result.output
    mcp = _read_json(qoder_home / "mcp.json")
    assert mcp["mcpServers"]["context7"] == {"command": "npx"}
    assert mcp["mcpServers"]["basic-memory"] == {
        "command": "uvx",
        "args": ["basic-memory", "mcp"],
    }
    settings = _read_json(qoder_home / "settings.json")
    assert settings["theme"] == "dark"
    assert settings["basicMemory"] == {"primaryProject": "demo"}
    commands = [group["hooks"][0]["command"] for group in settings["hooks"]["SessionStart"]]
    assert "x" in commands
    assert any("hook session-start --harness qoder" in command for command in commands)
    assert settings["hooks"]["PreCompact"][0]["hooks"][0]["command"].endswith(
        "hook pre-compact --harness qoder"
    )
    skills = sorted(path.name for path in (qoder_home / "skills").iterdir())
    assert "memory-capture" in skills
    assert "memory-continue" in skills


def test_install_is_idempotent(qoder_home: Path) -> None:
    runner.invoke(app, ["install", "qoder", "--project", "demo"])
    result = runner.invoke(app, ["install", "qoder", "--project", "demo"])

    assert result.exit_code == 0, result.output
    settings = _read_json(qoder_home / "settings.json")
    assert len(settings["hooks"]["SessionStart"]) == 1
    assert len(settings["hooks"]["PreCompact"]) == 1
