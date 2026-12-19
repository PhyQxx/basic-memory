"""`bm install codebuddy|grok|zcode` writes each host's MCP, skills, hooks and project pin."""

import io
import json
import os
import stat
from pathlib import Path
from typing import IO, Any

import pytest
from typer.testing import CliRunner

from basic_memory.cli.main import app

runner = CliRunner()


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fail_writes_to(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """Make any write to ``target`` (or its ``.tmp`` sibling) die half-way, like a full disk.

    Covers both ways an installer can write — Path.write_text/io.open and the
    os.open + os.fdopen pair — so a test pins the outcome (the original file
    survives) rather than the mechanism.
    """
    prefix = str(target)
    fd_paths: dict[int, str] = {}
    real_open, real_os_open, real_fdopen = io.open, os.open, os.fdopen

    class HalfWrittenHandle:
        def __init__(self, handle: IO[Any]) -> None:
            self._handle = handle

        def write(self, content: str | bytes) -> int:
            self._handle.write(content[: len(content) // 2])
            self._handle.flush()
            raise OSError("disk full")

        def __enter__(self) -> "HalfWrittenHandle":
            return self

        def __exit__(self, *exc: object) -> None:
            self._handle.close()

    def exploding_open(
        path: Any, mode: str = "r", *args: Any, **kwargs: Any
    ) -> IO[Any] | HalfWrittenHandle:
        handle = real_open(path, mode, *args, **kwargs)
        if ("w" in mode or "a" in mode) and str(path).startswith(prefix):
            return HalfWrittenHandle(handle)
        return handle

    def recording_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        fd = real_os_open(path, flags, *args, **kwargs)
        fd_paths[fd] = str(path)
        return fd

    def exploding_fdopen(fd: int, *args: Any, **kwargs: Any) -> IO[Any] | HalfWrittenHandle:
        handle = real_fdopen(fd, *args, **kwargs)
        if handle.writable() and fd_paths.get(fd, "").startswith(prefix):
            return HalfWrittenHandle(handle)
        return handle

    monkeypatch.setattr(io, "open", exploding_open)
    monkeypatch.setattr(os, "open", recording_os_open)
    monkeypatch.setattr(os, "fdopen", exploding_fdopen)


@pytest.fixture(autouse=True)
def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep installs away from the real home and Basic Memory config.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BASIC_MEMORY_CONFIG_DIR", str(tmp_path / "bm-home"))
    monkeypatch.delenv("CODEBUDDY_CONFIG_DIR", raising=False)
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "grok-home"))
    monkeypatch.setenv("ZCODE_HOME", str(tmp_path / "zcode-home"))
    monkeypatch.delenv("WORKBUDDY_CONFIG_DIR", raising=False)


# --- CodeBuddy ---


def test_codebuddy_dry_run_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "codebuddy", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "basic-memory" in result.output
    assert not (tmp_path / "home" / ".codebuddy").exists()


def test_codebuddy_install_writes_everything_and_is_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home" / ".codebuddy"
    home.mkdir(parents=True)
    (home / "mcp.json").write_text(
        json.dumps({"mcpServers": {"context7": {"command": "npx"}}}), encoding="utf-8"
    )
    (home / "settings.json").write_text(
        json.dumps({"theme": "dark", "hooks": {"SessionStart": [{"hooks": [{"command": "x"}]}]}}),
        encoding="utf-8",
    )

    for _ in range(2):
        result = runner.invoke(app, ["install", "codebuddy", "--project", "demo"])
        assert result.exit_code == 0, result.output

    mcp = _read_json(home / "mcp.json")
    assert mcp["mcpServers"]["context7"] == {"command": "npx"}
    assert mcp["mcpServers"]["basic-memory"] == {
        "command": "uvx",
        "args": ["basic-memory", "mcp"],
    }
    settings = _read_json(home / "settings.json")
    assert settings["theme"] == "dark"
    assert settings["basicMemory"] == {"primaryProject": "demo"}
    commands = [group["hooks"][0]["command"] for group in settings["hooks"]["SessionStart"]]
    assert "x" in commands
    assert any("hook session-start --harness codebuddy" in c for c in commands)
    assert len(settings["hooks"]["SessionStart"]) == 2
    assert len(settings["hooks"]["PreCompact"]) == 1
    assert (home / "skills" / "memory-capture" / "SKILL.md").is_file()


def test_codebuddy_install_without_project_skips_pin(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "codebuddy"])

    assert result.exit_code == 0, result.output
    settings = _read_json(tmp_path / "home" / ".codebuddy" / "settings.json")
    assert "basicMemory" not in settings


def test_codebuddy_install_rejects_non_object_basic_memory(tmp_path: Path) -> None:
    home = tmp_path / "home" / ".codebuddy"
    home.mkdir(parents=True)
    (home / "settings.json").write_text(json.dumps({"basicMemory": []}), encoding="utf-8")

    result = runner.invoke(app, ["install", "codebuddy", "--project", "demo"])

    assert result.exit_code != 0
    assert "basicMemory" in result.output


# --- Grok ---


def test_grok_dry_run_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "grok", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "grok-home").exists()


def test_grok_install_end_to_end(tmp_path: Path) -> None:
    grok = tmp_path / "grok-home"
    grok.mkdir()
    (grok / "config.toml").write_text(
        "[marketplace]\ndefault_skills_installs_purged = true\n", encoding="utf-8"
    )
    # Missing trailing newline exercises the separator path.
    (grok / "config.toml").write_text(
        "[marketplace]\ndefault_skills_installs_purged = true", encoding="utf-8"
    )

    for _ in range(2):
        result = runner.invoke(app, ["install", "grok", "--project", "demo"])
        assert result.exit_code == 0, result.output

    toml = (grok / "config.toml").read_text(encoding="utf-8")
    assert toml.count("[mcp_servers.basic-memory]") == 1
    assert "default_skills_installs_purged = true" in toml
    assert 'args = ["basic-memory", "mcp"]' in toml
    assert (grok / "skills" / "memory-capture" / "SKILL.md").is_file()
    rules = (grok / "rules" / "basic-memory.md").read_text(encoding="utf-8")
    assert "bm_search" in rules
    hooks = _read_json(grok / "hooks" / "basic-memory.json")
    assert len(hooks["hooks"]["PreCompact"]) == 1
    assert "SessionStart" not in hooks["hooks"]
    assert hooks["hooks"]["PreCompact"][0]["hooks"][0]["command"].endswith(
        "hook pre-compact --harness grok"
    )
    settings = _read_json(grok / "basic-memory.json")
    assert settings["basicMemory"] == {"primaryProject": "demo"}


def test_grok_install_without_project_and_existing_settings(tmp_path: Path) -> None:
    grok = tmp_path / "grok-home"
    grok.mkdir()
    (grok / "config.toml").write_text(
        '[mcp_servers.basic-memory]\ncommand = "custom"\nargs = []\n', encoding="utf-8"
    )
    (grok / "basic-memory.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "keep"}, "extra": 1}), encoding="utf-8"
    )

    result = runner.invoke(app, ["install", "grok"])

    assert result.exit_code == 0, result.output
    assert 'command = "custom"' in (grok / "config.toml").read_text(encoding="utf-8")
    settings = _read_json(grok / "basic-memory.json")
    assert settings["basicMemory"] == {"primaryProject": "keep"}
    assert settings["extra"] == 1


def test_grok_install_rejects_non_object_basic_memory(tmp_path: Path) -> None:
    grok = tmp_path / "grok-home"
    grok.mkdir()
    (grok / "basic-memory.json").write_text(json.dumps({"basicMemory": []}), encoding="utf-8")

    result = runner.invoke(app, ["install", "grok", "--project", "demo"])

    assert result.exit_code != 0
    assert "basicMemory" in result.output


def test_grok_install_keeps_config_toml_intact_when_the_rewrite_dies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange: the user's whole Grok config, and a disk that fills up mid-write.
    grok = tmp_path / "grok-home"
    grok.mkdir()
    toml = grok / "config.toml"
    original = "[marketplace]\ndefault_skills_installs_purged = true\n"
    toml.write_text(original, encoding="utf-8")
    _fail_writes_to(monkeypatch, toml)

    # Act
    result = runner.invoke(app, ["install", "grok", "--project", "demo"])

    # Assert: the failed rewrite must not leave the user's config short or empty.
    assert isinstance(result.exception, OSError)
    assert toml.read_text(encoding="utf-8") == original
    assert not (grok / "config.toml.tmp").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_grok_install_keeps_config_toml_mode(tmp_path: Path) -> None:
    # Arrange
    grok = tmp_path / "grok-home"
    grok.mkdir()
    toml = grok / "config.toml"
    toml.write_text("[marketplace]\n", encoding="utf-8")
    toml.chmod(0o600)

    # Act
    result = runner.invoke(app, ["install", "grok"])

    # Assert
    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(toml.stat().st_mode) == 0o600
    assert "[mcp_servers.basic-memory]" in toml.read_text(encoding="utf-8")


# --- ZCode ---


def test_zcode_dry_run_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "zcode", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "zcode-home").exists()


def test_zcode_install_writes_nested_hooks_and_mirrors_setting(tmp_path: Path) -> None:
    cli = tmp_path / "zcode-home" / "cli"
    cli.mkdir(parents=True)
    existing = {
        "hooks": {"enabled": True, "events": {"SessionStart": [{"hooks": [{"command": "x"}]}]}},
        "plugins": {"enabledPlugins": {}},
    }
    (cli / "config.json").write_text(json.dumps(existing), encoding="utf-8")
    (cli / "setting.json").write_text(json.dumps(existing), encoding="utf-8")

    for _ in range(2):
        result = runner.invoke(app, ["install", "zcode", "--project", "demo"])
        assert result.exit_code == 0, result.output

    config = _read_json(cli / "config.json")
    assert config["plugins"] == {"enabledPlugins": {}}
    assert config["basicMemory"] == {"primaryProject": "demo"}
    assert config["hooks"]["enabled"] is True
    groups = config["hooks"]["events"]["SessionStart"]
    assert len(groups) == 2
    assert "x" in groups[0]["hooks"][0]["command"]
    assert any("hook session-start --harness zcode" in g["hooks"][0]["command"] for g in groups)
    # Stop records each conversation turn; ZCode has no PreCompact event at all.
    stop_groups = config["hooks"]["events"]["Stop"]
    assert any("hook stop --harness zcode" in g["hooks"][0]["command"] for g in stop_groups)
    assert "PreCompact" not in config["hooks"]["events"]
    # setting.json mirrors config.json so either file the app reads sees the hook.
    assert _read_json(cli / "setting.json") == config
    assert (tmp_path / "zcode-home" / "skills" / "memory-capture" / "SKILL.md").is_file()
    mcp = _read_json(tmp_path / "home" / ".agents" / "mcp.json")
    assert mcp["mcpServers"]["basic-memory"] == {
        "command": "uvx",
        "args": ["basic-memory", "mcp"],
    }


def test_zcode_install_without_project_or_setting_mirror(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "zcode"])

    assert result.exit_code == 0, result.output
    cli = tmp_path / "zcode-home" / "cli"
    config = _read_json(cli / "config.json")
    assert "basicMemory" not in config
    assert config["hooks"]["enabled"] is True
    assert len(config["hooks"]["events"]["SessionStart"]) == 1
    assert "Stop" in config["hooks"]["events"]
    assert not (cli / "setting.json").exists()


def test_zcode_install_rejects_non_object_basic_memory(tmp_path: Path) -> None:
    cli = tmp_path / "zcode-home" / "cli"
    cli.mkdir(parents=True)
    (cli / "config.json").write_text(json.dumps({"basicMemory": []}), encoding="utf-8")

    result = runner.invoke(app, ["install", "zcode", "--project", "demo"])

    assert result.exit_code != 0
    assert "basicMemory" in result.output


def test_zcode_install_preserves_existing_mcp_servers(tmp_path: Path) -> None:
    agents = tmp_path / "home" / ".agents"
    agents.mkdir(parents=True)
    (agents / "mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "npx"}}}), encoding="utf-8"
    )

    result = runner.invoke(app, ["install", "zcode", "--project", "demo"])

    assert result.exit_code == 0, result.output
    mcp = _read_json(agents / "mcp.json")
    assert mcp["mcpServers"]["other"] == {"command": "npx"}
    assert "basic-memory" in mcp["mcpServers"]


def test_zcode_install_leaves_a_diverged_setting_mirror_untouched(tmp_path: Path) -> None:
    # Arrange: setting.json is no longer a copy of config.json — the user (or
    # ZCode itself) changed it on its own.
    cli = tmp_path / "zcode-home" / "cli"
    cli.mkdir(parents=True)
    (cli / "config.json").write_text(
        json.dumps({"plugins": {"enabledPlugins": {}}}), encoding="utf-8"
    )
    diverged = json.dumps({"plugins": {"enabledPlugins": {}}, "theme": "user-set"}, indent=2) + "\n"
    (cli / "setting.json").write_text(diverged, encoding="utf-8")

    # Act
    result = runner.invoke(app, ["install", "zcode", "--project", "demo"])

    # Assert: config.json got the hook; the user's setting.json is theirs to merge.
    assert result.exit_code == 0, result.output
    assert (cli / "setting.json").read_text(encoding="utf-8") == diverged
    assert "setting.json" in result.output
    assert "untouched" in result.output
    config = _read_json(cli / "config.json")
    assert "SessionStart" in config["hooks"]["events"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_zcode_install_replaces_a_faithful_setting_mirror_atomically(tmp_path: Path) -> None:
    # Arrange: setting.json still mirrors config.json, and the user keeps it private.
    cli = tmp_path / "zcode-home" / "cli"
    cli.mkdir(parents=True)
    original = json.dumps({"plugins": {"enabledPlugins": {}}}) + "\n"
    (cli / "config.json").write_text(original, encoding="utf-8")
    mirror = cli / "setting.json"
    mirror.write_text(original, encoding="utf-8")
    mirror.chmod(0o600)
    inode_before = mirror.stat().st_ino

    # Act
    result = runner.invoke(app, ["install", "zcode"])

    # Assert: published by replace (a fresh inode), never truncated in place, so
    # a crash mid-copy cannot leave the user's file short; mode and dir intact.
    assert result.exit_code == 0, result.output
    assert mirror.stat().st_ino != inode_before
    assert stat.S_IMODE(mirror.stat().st_mode) == 0o600
    assert mirror.read_bytes() == (cli / "config.json").read_bytes()
    assert sorted(path.name for path in cli.iterdir()) == ["config.json", "setting.json"]


# --- WorkBuddy ---


def test_workbuddy_dry_run_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "workbuddy", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "home" / ".workbuddy").exists()


def test_workbuddy_install_writes_everything_and_mirrors_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    active = home / ".workbuddy-ai"
    legacy = home / ".workbuddy"
    active.mkdir(parents=True)
    legacy.mkdir(parents=True)
    (active / "settings.json").write_text(
        json.dumps({"claw": {}, "hooks": {"SessionEnd": [{"hooks": [{"command": "x"}]}]}}),
        encoding="utf-8",
    )

    for _ in range(2):
        result = runner.invoke(app, ["install", "workbuddy", "--project", "demo"])
        assert result.exit_code == 0, result.output

    settings = _read_json(active / "settings.json")
    assert settings["claw"] == {}
    assert settings["basicMemory"] == {"primaryProject": "demo"}
    assert len(settings["hooks"]["SessionEnd"]) == 1
    assert len(settings["hooks"]["SessionStart"]) == 1
    assert len(settings["hooks"]["PreCompact"]) == 1
    assert settings["hooks"]["SessionStart"][0]["hooks"][0]["command"].endswith(
        "hook session-start --harness workbuddy"
    )
    assert (active / "skills" / "memory-capture" / "SKILL.md").is_file()
    for target in (active / "mcp.json", legacy / "mcp.json"):
        mcp = _read_json(target)
        assert mcp["mcpServers"]["basic-memory"] == {
            "command": "uvx",
            "args": ["basic-memory", "mcp"],
        }


def test_workbuddy_install_without_project_and_env_override(tmp_path: Path) -> None:
    override = tmp_path / "custom-wb"
    current = dict(__import__("os").environ)
    try:
        __import__("os").environ["WORKBUDDY_CONFIG_DIR"] = str(override)
        result = runner.invoke(app, ["install", "workbuddy"])
    finally:
        __import__("os").environ.clear()
        __import__("os").environ.update(current)

    assert result.exit_code == 0, result.output
    settings = _read_json(override / "settings.json")
    assert "basicMemory" not in settings
    assert "basic-memory" in _read_json(override / "mcp.json")["mcpServers"]


def test_workbuddy_install_rejects_non_object_basic_memory(tmp_path: Path) -> None:
    active = tmp_path / "home" / ".workbuddy-ai"
    active.mkdir(parents=True)
    (active / "settings.json").write_text(json.dumps({"basicMemory": []}), encoding="utf-8")

    result = runner.invoke(app, ["install", "workbuddy", "--project", "demo"])

    assert result.exit_code != 0
    assert "basicMemory" in result.output


def test_workbuddy_loader_reads_active_dir(tmp_path: Path) -> None:
    from basic_memory.cli.commands.hook import load_workbuddy_settings

    active = tmp_path / "home" / ".workbuddy-ai"
    active.mkdir(parents=True)
    (active / "settings.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "wb-pin"}}), encoding="utf-8"
    )
    settings, found = load_workbuddy_settings(tmp_path)
    assert found is True
    assert settings["primaryProject"] == "wb-pin"


# --- Trae ---


def test_trae_dry_run_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "trae", "--project", "demo", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "home" / ".trae").exists()


def test_trae_install_writes_mcp_and_rules(tmp_path: Path) -> None:
    home = tmp_path / "home"
    mcp_dir = home / "Library" / "Application Support" / "Trae" / "User"
    mcp_dir.mkdir(parents=True)
    (mcp_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "npx"}}}), encoding="utf-8"
    )

    for _ in range(2):
        result = runner.invoke(app, ["install", "trae", "--project", "demo"])
        assert result.exit_code == 0, result.output

    import sys

    if sys.platform == "darwin":
        mcp_path = mcp_dir / "mcp.json"
    else:
        alt = home / ".config" / "Trae" / "User" / "mcp.json"
        if alt.is_file():
            mcp_path = alt
    mcp = _read_json(mcp_path)
    if "other" in mcp["mcpServers"]:
        assert mcp["mcpServers"]["other"] == {"command": "npx"}
    assert mcp["mcpServers"]["basic-memory"] == {
        "command": "uvx",
        "args": ["basic-memory", "mcp"],
    }
    rules = (home / ".trae" / "user_rules" / "basic-memory.md").read_text(encoding="utf-8")
    assert "bm_search" in rules
    assert 'project="demo"' in rules


def test_trae_install_without_project_uses_project_list(tmp_path: Path) -> None:
    result = runner.invoke(app, ["install", "trae"])

    assert result.exit_code == 0, result.output
    rules = (tmp_path / "home" / ".trae" / "user_rules" / "basic-memory.md").read_text(
        encoding="utf-8"
    )
    assert "bm_project_list" in rules


def test_trae_install_rejects_non_object_mcp_servers(tmp_path: Path) -> None:
    import sys

    home = tmp_path / "home"
    user_dir = (
        home / "Library" / "Application Support" / "Trae" / "User"
        if sys.platform == "darwin"
        else home / ".config" / "Trae" / "User"
    )
    user_dir.mkdir(parents=True)
    (user_dir / "mcp.json").write_text(json.dumps({"mcpServers": []}), encoding="utf-8")

    result = runner.invoke(app, ["install", "trae", "--project", "demo"])

    assert result.exit_code != 0
    assert "mcpServers" in result.output


# --- Hook settings loaders ---


def test_grok_and_zcode_settings_loaders(tmp_path: Path) -> None:
    from basic_memory.cli.commands.hook import (
        load_codebuddy_settings,
        load_grok_settings,
        load_zcode_settings,
    )

    project = tmp_path / "project"
    project.mkdir()
    (project / ".grok").mkdir()
    (project / ".grok" / "basic-memory.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "proj-pin"}}), encoding="utf-8"
    )
    grok_home = tmp_path / "grok-home"
    grok_home.mkdir()
    (grok_home / "basic-memory.json").write_text(
        json.dumps({"basicMemory": {"captureEvents": True}}), encoding="utf-8"
    )
    settings, found = load_grok_settings(project)
    assert found is True
    assert settings["primaryProject"] == "proj-pin"
    assert settings["captureEvents"] is True

    (project / ".zcode").mkdir()
    (project / ".zcode" / "settings.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "z-pin"}}), encoding="utf-8"
    )
    zcli = tmp_path / "zcode-home" / "cli"
    zcli.mkdir(parents=True)
    (zcli / "config.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "z-user", "captureEvents": False}}),
        encoding="utf-8",
    )
    settings, found = load_zcode_settings(project)
    assert found is True
    assert settings["primaryProject"] == "z-pin"
    assert settings["captureEvents"] is False

    cb = tmp_path / "home" / ".codebuddy"
    cb.mkdir(parents=True)
    (cb / "settings.json").write_text(
        json.dumps({"basicMemory": {"primaryProject": "cb-pin"}}), encoding="utf-8"
    )
    settings, found = load_codebuddy_settings(project)
    assert found is True
    assert settings["primaryProject"] == "cb-pin"


def test_grok_and_zcode_settings_disable_capture_when_block_not_object(tmp_path: Path) -> None:
    from basic_memory.cli.commands.hook import load_grok_settings, load_zcode_settings

    (tmp_path / ".grok").mkdir()
    (tmp_path / ".grok" / "basic-memory.json").write_text(
        json.dumps({"basicMemory": None}), encoding="utf-8"
    )
    assert load_grok_settings(tmp_path) == ({"captureEvents": False}, True)

    (tmp_path / ".zcode").mkdir()
    (tmp_path / ".zcode" / "settings.json").write_text(
        json.dumps({"basicMemory": None}), encoding="utf-8"
    )
    assert load_zcode_settings(tmp_path) == ({"captureEvents": False, "captureTurns": False}, True)
