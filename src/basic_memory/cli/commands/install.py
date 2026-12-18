"""Install packaged host resources without initializing Basic Memory's database."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from importlib.metadata import distribution
from pathlib import Path
from typing import Literal, Optional

import typer

from basic_memory.cli.app import app
from basic_memory.utils import shell_command


class InstallError(ValueError):
    """Safe installer diagnostic containing no file contents or subprocess output."""


install_app = typer.Typer(help="Install Basic Memory resources into an agent host.")
app.add_typer(install_app, name="install")


@dataclass(frozen=True, slots=True)
class HostPlugin:
    """A plugin install delegated to an agent host's own marketplace CLI."""

    executable: str
    display: str
    installer: str
    summary: str
    steps: tuple[tuple[str, ...], ...]
    next_steps: tuple[str, ...]


def delegate_install(host: HostPlugin, *, dry_run: bool, yes: bool) -> None:
    """Run a host's own plugin commands, without initializing Basic Memory.

    The host owns every message, so a preview cannot reach the lines that only
    hold once the plugin is actually installed.
    """
    typer.echo(host.summary)
    for step in host.steps:
        typer.echo(shell_command(host.executable, *step))
    if dry_run:
        return
    executable = shutil.which(host.executable)
    if executable is None:
        typer.echo(f"{host.display} CLI not found on PATH. Install {host.display} first.", err=True)
        raise typer.Exit(1)
    if not yes and not typer.confirm("Apply this installation plan?", default=False):
        raise typer.Abort()
    for step in host.steps:
        try:
            result = subprocess.run([executable, *step], check=False)
        except OSError:
            typer.echo(
                f"Cannot launch {host.display} CLI. Check its installation and permissions.",
                err=True,
            )
            raise typer.Exit(1) from None
        # A failed marketplace registration must not install from an unrelated
        # previously configured source with the same marketplace name.
        if result.returncode:
            typer.echo(
                f"{host.display} command failed: "
                + shell_command(host.executable, *step)
                + f". Resolve the error above and rerun {host.installer}.",
                err=True,
            )
            raise typer.Exit(1)
    for line in host.next_steps:
        typer.echo(line)


@install_app.command("qoder")
def install_qoder(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin for Qoder sessions (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command Qoder runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install auto-memory into Qoder CN: MCP server, memory skills, hooks, project pin.

    Qoder reads hooks from ``~/.qoder-cn/settings.json`` (``QODER_HOME`` overrides),
    user skills from ``~/.qoder-cn/skills``, and MCP servers from ``~/.qoder-cn/mcp.json``.
    Existing entries in those files are preserved; rerunning is idempotent.
    """
    from basic_memory.cli.commands.hook import (
        Harness,
        _load_hook_config,
        _qoder_user_dir,
        _write_hook_config,
        install_harness_hooks,
    )
    from basic_memory.config import ConfigManager
    from basic_memory.distributed_skills import distributed_skills_root

    qoder_home = _qoder_user_dir()
    settings_path = qoder_home / "settings.json"
    mcp_path = qoder_home / "mcp.json"
    skills_dir = qoder_home / "skills"

    skills_root = distributed_skills_root()
    skill_names = sorted(path.name for path in skills_root.glob("memory-*") if path.is_dir())
    if not skill_names:
        raise InstallError("Packaged Basic Memory skills are missing; reinstall Basic Memory.")

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"qoder home: {qoder_home}")
    typer.echo(f"mcp server: add basic-memory ({mcp_command} basic-memory mcp) to {mcp_path}")
    typer.echo(f"skills: copy {len(skill_names)} memory-* skills to {skills_dir}")
    typer.echo(f"hooks: SessionStart + PreCompact into {settings_path}")
    if project:
        typer.echo(f"project: pin basicMemory.primaryProject={project} in {settings_path}")
    if dry_run:
        return

    # 1) MCP server registration.
    mcp_data = _load_hook_config(mcp_path)
    servers = mcp_data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        typer.echo(f"error: {mcp_path}: 'mcpServers' is not an object; fix it and retry", err=True)
        raise typer.Exit(1)
    servers["basic-memory"] = {"command": mcp_command, "args": ["basic-memory", "mcp"]}
    _write_hook_config(mcp_path, mcp_data)

    # 2) Memory skills into Qoder's user skills directory.
    for name in skill_names:
        shutil.copytree(skills_root / name, skills_dir / name, dirs_exist_ok=True)

    # 3) Lifecycle hooks (SessionStart brief, PreCompact checkpoint).
    config_path = install_harness_hooks(Harness.qoder)

    # 4) Pin the project so the session brief has a graph to read.
    if project:
        settings = _load_hook_config(config_path)
        block = settings.get("basicMemory")
        if block is None:
            block = {}
            settings["basicMemory"] = block
        if not isinstance(block, dict):
            typer.echo(
                f"error: {config_path}: 'basicMemory' is not an object; fix it and retry", err=True
            )
            raise typer.Exit(1)
        block.setdefault("primaryProject", project)
        _write_hook_config(config_path, settings)

    typer.echo("Qoder auto-memory installed. Restart Qoder and open a new session.")


@install_app.command("codebuddy")
def install_codebuddy(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin for CodeBuddy sessions (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command CodeBuddy runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install auto-memory into CodeBuddy CN: MCP server, memory skills, hooks, project pin.

    CodeBuddy reads hooks from ``~/.codebuddy/settings.json`` (``CODEBUDDY_CONFIG_DIR``
    overrides), user skills from ``~/.codebuddy/skills``, and MCP servers from
    ``~/.codebuddy/mcp.json``. Existing entries are preserved; rerunning is idempotent.
    """
    from basic_memory.cli.commands.hook import (
        Harness,
        _codebuddy_user_dir,
        _load_hook_config,
        _write_hook_config,
        install_harness_hooks,
    )
    from basic_memory.config import ConfigManager
    from basic_memory.distributed_skills import distributed_skills_root

    home = _codebuddy_user_dir()
    settings_path = home / "settings.json"
    mcp_path = home / "mcp.json"
    skills_dir = home / "skills"

    skills_root = distributed_skills_root()
    skill_names = sorted(path.name for path in skills_root.glob("memory-*") if path.is_dir())
    if not skill_names:
        raise InstallError("Packaged Basic Memory skills are missing; reinstall Basic Memory.")

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"codebuddy home: {home}")
    typer.echo(f"mcp server: add basic-memory ({mcp_command} basic-memory mcp) to {mcp_path}")
    typer.echo(f"skills: copy {len(skill_names)} memory-* skills to {skills_dir}")
    typer.echo(f"hooks: SessionStart + PreCompact into {settings_path}")
    if project:
        typer.echo(f"project: pin basicMemory.primaryProject={project} in {settings_path}")
    if dry_run:
        return

    # 1) MCP server registration.
    mcp_data = _load_hook_config(mcp_path)
    servers = mcp_data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        typer.echo(f"error: {mcp_path}: 'mcpServers' is not an object; fix it and retry", err=True)
        raise typer.Exit(1)
    servers["basic-memory"] = {"command": mcp_command, "args": ["basic-memory", "mcp"]}
    _write_hook_config(mcp_path, mcp_data)

    # 2) Memory skills into CodeBuddy's user skills directory.
    for name in skill_names:
        shutil.copytree(skills_root / name, skills_dir / name, dirs_exist_ok=True)

    # 3) Lifecycle hooks (SessionStart brief, PreCompact checkpoint).
    config_path = install_harness_hooks(Harness.codebuddy)

    # 4) Pin the project so the session brief has a graph to read.
    if project:
        settings = _load_hook_config(config_path)
        block = settings.get("basicMemory")
        if block is None:
            block = {}
            settings["basicMemory"] = block
        if not isinstance(block, dict):
            typer.echo(
                f"error: {config_path}: 'basicMemory' is not an object; fix it and retry", err=True
            )
            raise typer.Exit(1)
        block.setdefault("primaryProject", project)
        _write_hook_config(config_path, settings)

    typer.echo("CodeBuddy auto-memory installed. Restart CodeBuddy and open a new session.")


GROK_RULES = """# Basic Memory (shared auto memory)

This machine shares one Basic Memory graph across AI tools (Qoder, CodeBuddy, ZCode, Grok).
The `basic-memory` MCP server is installed; the project pinned for sessions is in
`~/.grok/basic-memory.json` (`basicMemory.primaryProject`).

## Start of a session
- Before answering "what did we decide / where did we leave off" questions, search the graph
  first with `bm_search` (pass `project` from the pinned project; add type/status filters).
- For orientation on a project, call `bm_context` or read the `memory-start` / `memory-continue`
  skills. Cite permalinks when you reference prior work.

## During work
- When the user makes a material decision, settles a config, or hits a reusable fix, save it
  with `bm_write` (decision notes use `type: decision`). Do not ask first unless the user said so.

## Before context compaction / end of work
- Capture the session with the `memory-capture` skill: write a checkpoint under `sessions/`
  with the key decisions, open items, and next steps.
"""


@install_app.command("grok")
def install_grok(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin for Grok sessions (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command Grok runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install auto-memory into Grok Build: MCP server, skills, global rules, checkpoint hook.

    Grok reads MCP servers from ``~/.grok/config.toml`` (``[mcp_servers.<name>]``, ``GROK_HOME``
    overrides the home), skills from ``~/.grok/skills``, always-on rules from ``~/.grok/rules``,
    and hooks from ``~/.grok/hooks/basic-memory.json``. Grok's SessionStart output is not
    injected into the model context, so the opening "read shared memory" instruction lives in
    the global rules file instead. Existing entries are preserved; rerunning is idempotent.
    """
    from basic_memory.cli.commands.hook import (
        Harness,
        _atomic_write,
        _grok_user_dir,
        _load_hook_config,
        _write_hook_config,
        install_harness_hooks,
    )
    from basic_memory.config import ConfigManager
    from basic_memory.distributed_skills import distributed_skills_root

    grok_home = _grok_user_dir()
    toml_path = grok_home / "config.toml"
    skills_dir = grok_home / "skills"
    rules_path = grok_home / "rules" / "basic-memory.md"
    settings_path = grok_home / "basic-memory.json"
    hooks_path = grok_home / "hooks" / "basic-memory.json"

    skills_root = distributed_skills_root()
    skill_names = sorted(path.name for path in skills_root.glob("memory-*") if path.is_dir())
    if not skill_names:
        raise InstallError("Packaged Basic Memory skills are missing; reinstall Basic Memory.")

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"grok home: {grok_home}")
    typer.echo(f"mcp server: ensure [mcp_servers.basic-memory] in {toml_path}")
    typer.echo(f"skills: copy {len(skill_names)} memory-* skills to {skills_dir}")
    typer.echo(f"rules: write global memory rules to {rules_path}")
    typer.echo(f"hooks: PreCompact checkpoint into {hooks_path}")
    if project:
        typer.echo(f"project: pin basicMemory.primaryProject={project} in {settings_path}")
    if dry_run:
        return

    # 1) MCP server registration in config.toml (append-only; never rewrites user tables).
    # Read as bytes so the user's line endings survive the rewrite untouched.
    existing = toml_path.read_bytes().decode("utf-8") if toml_path.is_file() else ""
    if "[mcp_servers.basic-memory]" not in existing:
        snippet = (
            "[mcp_servers.basic-memory]\n"
            f'command = "{mcp_command}"\n'
            'args = ["basic-memory", "mcp"]\n'
        )
        if existing and not existing.endswith("\n"):
            existing += "\n"
        if existing and not existing.endswith("\n\n"):
            existing += "\n"
        _atomic_write(toml_path, (existing + snippet).encode("utf-8"))

    # 2) Memory skills into Grok's user skills directory.
    for name in skill_names:
        shutil.copytree(skills_root / name, skills_dir / name, dirs_exist_ok=True)

    # 3) Always-on global rules: Grok scans $GROK_HOME/rules/*.md for every project.
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(GROK_RULES, encoding="utf-8")

    # 4) PreCompact checkpoint hook.
    install_harness_hooks(Harness.grok)

    # 5) Pin the project so hooks know which graph to read.
    if project:
        settings = _load_hook_config(settings_path)
        block = settings.setdefault("basicMemory", {})
        if not isinstance(block, dict):
            typer.echo(
                f"error: {settings_path}: 'basicMemory' is not an object; fix it and retry",
                err=True,
            )
            raise typer.Exit(1)
        block.setdefault("primaryProject", project)
        _write_hook_config(settings_path, settings)

    typer.echo("Grok auto-memory installed. Restart Grok and open a new session.")


@install_app.command("zcode")
def install_zcode(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin for ZCode sessions (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command ZCode runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install auto-memory into ZCode: MCP server, memory skills, hooks, project pin.

    ZCode reads global MCP servers from ``~/.agents/mcp.json``, user skills from
    ``~/.zcode/skills``, and hooks (nested under ``hooks.events``) from
    ``~/.zcode/cli/config.json`` (``ZCODE_HOME`` overrides ``~/.zcode``). ZCode has no
    PreCompact event, so the wired hooks are the SessionStart brief and the Stop
    hook that records each conversation turn. Existing entries are
    preserved; rerunning is idempotent.
    """
    from basic_memory.cli.commands.hook import (
        Harness,
        _atomic_write,
        _load_hook_config,
        _write_hook_config,
        _zcode_cli_dir,
        install_harness_hooks,
    )
    from basic_memory.config import ConfigManager
    from basic_memory.distributed_skills import distributed_skills_root

    cli_dir = _zcode_cli_dir()
    zcode_home = cli_dir.parent
    config_path = cli_dir / "config.json"
    mcp_path = Path.home() / ".agents" / "mcp.json"
    skills_dir = zcode_home / "skills"

    skills_root = distributed_skills_root()
    skill_names = sorted(path.name for path in skills_root.glob("memory-*") if path.is_dir())
    if not skill_names:
        raise InstallError("Packaged Basic Memory skills are missing; reinstall Basic Memory.")

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"zcode cli dir: {cli_dir}")
    typer.echo(f"mcp server: add basic-memory ({mcp_command} basic-memory mcp) to {mcp_path}")
    typer.echo(f"skills: copy {len(skill_names)} memory-* skills to {skills_dir}")
    typer.echo(f"hooks: SessionStart into {config_path} (hooks.events)")
    if project:
        typer.echo(f"project: pin basicMemory.primaryProject={project} in {config_path}")
    if dry_run:
        return

    # Snapshot both files before the first write: the setting.json mirror decision
    # at the end needs their pre-install shape, not our own output.
    mirror = cli_dir / "setting.json"
    config_before = config_path.read_bytes() if config_path.is_file() else None
    mirror_before = mirror.read_bytes() if mirror.is_file() else None

    # 1) Global MCP server registration (~/.agents/mcp.json is shared by ZCode projects).
    mcp_data = _load_hook_config(mcp_path)
    servers = mcp_data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        typer.echo(f"error: {mcp_path}: 'mcpServers' is not an object; fix it and retry", err=True)
        raise typer.Exit(1)
    servers["basic-memory"] = {"command": mcp_command, "args": ["basic-memory", "mcp"]}
    _write_hook_config(mcp_path, mcp_data)

    # 2) Memory skills into ZCode's user skills directory.
    for name in skill_names:
        shutil.copytree(skills_root / name, skills_dir / name, dirs_exist_ok=True)

    # 3) SessionStart hook (nested hooks.events shape).
    config_path = install_harness_hooks(Harness.zcode)

    # 4) Pin the project so the session brief has a graph to read.
    if project:
        settings = _load_hook_config(config_path)
        block = settings.setdefault("basicMemory", {})
        if not isinstance(block, dict):
            typer.echo(
                f"error: {config_path}: 'basicMemory' is not an object; fix it and retry",
                err=True,
            )
            raise typer.Exit(1)
        block.setdefault("primaryProject", project)
        _write_hook_config(config_path, settings)

    # 5) ZCode ships config.json and setting.json with identical content (written by Orca).
    # Mirror our change into setting.json only when it was a faithful copy of config.json
    # before this install, so whichever file the running ZCode build reads sees the hook.
    # A setting.json changed on its own is the user's (or ZCode's): never overwrite it.
    if mirror_before is not None:
        if config_before is not None and mirror_before == config_before:
            _atomic_write(mirror, config_path.read_bytes())
        else:
            typer.echo(
                f"note: left {mirror} untouched: it differs from {config_path}. Add the "
                "Basic Memory hooks there by hand if ZCode reads that file.",
                err=True,
            )

    typer.echo("ZCode auto-memory installed. Restart ZCode and open a new session.")


@install_app.command("workbuddy")
def install_workbuddy(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin for WorkBuddy sessions (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command WorkBuddy runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install auto-memory into WorkBuddy AI: MCP server, memory skills, hooks, project pin.

    WorkBuddy AI keeps its config in ``~/.workbuddy-ai`` (launched with
    ``WORKBUDDY_CONFIG_DIR`` pointing there); the legacy layout is ``~/.workbuddy``.
    Hooks live in ``settings.json``, MCP servers in ``mcp.json`` and user skills in
    ``skills/``. ``mcp.json`` is written to both directories when both exist, since the
    agent subprocess may resolve the legacy dir. Rerunning is idempotent.
    """
    from basic_memory.cli.commands.hook import (
        Harness,
        _load_hook_config,
        _workbuddy_user_dir,
        _write_hook_config,
        install_harness_hooks,
    )
    from basic_memory.config import ConfigManager
    from basic_memory.distributed_skills import distributed_skills_root

    home = _workbuddy_user_dir()
    settings_path = home / "settings.json"
    mcp_targets = [home / "mcp.json"]
    for candidate in (Path.home() / ".workbuddy-ai", Path.home() / ".workbuddy"):
        if candidate.is_dir() and candidate.resolve() != home.resolve():
            mcp_targets.append(candidate / "mcp.json")
    skills_dir = home / "skills"

    skills_root = distributed_skills_root()
    skill_names = sorted(path.name for path in skills_root.glob("memory-*") if path.is_dir())
    if not skill_names:
        raise InstallError("Packaged Basic Memory skills are missing; reinstall Basic Memory.")

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"workbuddy home: {home}")
    typer.echo(
        f"mcp server: add basic-memory ({mcp_command} basic-memory mcp) to "
        + ", ".join(str(path) for path in mcp_targets)
    )
    typer.echo(f"skills: copy {len(skill_names)} memory-* skills to {skills_dir}")
    typer.echo(f"hooks: SessionStart + PreCompact into {settings_path}")
    if project:
        typer.echo(f"project: pin basicMemory.primaryProject={project} in {settings_path}")
    if dry_run:
        return

    # 1) MCP server registration in every config dir WorkBuddy might resolve.
    for mcp_path in mcp_targets:
        mcp_data = _load_hook_config(mcp_path)
        servers = mcp_data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            typer.echo(
                f"error: {mcp_path}: 'mcpServers' is not an object; fix it and retry", err=True
            )
            raise typer.Exit(1)
        servers["basic-memory"] = {"command": mcp_command, "args": ["basic-memory", "mcp"]}
        _write_hook_config(mcp_path, mcp_data)

    # 2) Memory skills into WorkBuddy's user skills directory.
    for name in skill_names:
        shutil.copytree(skills_root / name, skills_dir / name, dirs_exist_ok=True)

    # 3) Lifecycle hooks (SessionStart brief, PreCompact checkpoint).
    config_path = install_harness_hooks(Harness.workbuddy)

    # 4) Pin the project so the session brief has a graph to read.
    if project:
        settings = _load_hook_config(config_path)
        block = settings.get("basicMemory")
        if block is None:
            block = {}
            settings["basicMemory"] = block
        if not isinstance(block, dict):
            typer.echo(
                f"error: {config_path}: 'basicMemory' is not an object; fix it and retry", err=True
            )
            raise typer.Exit(1)
        block.setdefault("primaryProject", project)
        _write_hook_config(config_path, settings)

    typer.echo("WorkBuddy auto-memory installed. Restart WorkBuddy and open a new session.")


TRAE_RULES_TEMPLATE = """# Basic Memory (shared auto memory)

This machine shares one Basic Memory graph across AI tools (Qoder, CodeBuddy, ZCode,
Grok, WorkBuddy, Trae). The `basic-memory` MCP server is installed.
{pin_line}

## Start of a session
- Before answering "what did we decide / where did we leave off" questions, search the graph
  first with `bm_search` (pass `project`; add type/status filters).
- For orientation on a project, call `bm_context` or read the `memory-start` / `memory-continue`
  skills from the repo (`skills/memory-*`). Cite permalinks when referencing prior work.

## During work
- When the user makes a material decision, settles a config, or hits a reusable fix, save it
  with `bm_write` (decision notes use `type: decision`). Do not ask first unless the user said so.

## Before context compaction / end of work
- Capture the session with the `memory-capture` skill: write a checkpoint under `sessions/`
  with the key decisions, open items, and next steps.
"""


@install_app.command("trae")
def install_trae(
    project: Optional[str] = typer.Option(
        None,
        "--project",
        help="Basic Memory project to pin in the Trae rules file (default: configured default project).",
    ),
    mcp_command: str = typer.Option(
        "uvx",
        "--mcp-command",
        help="Command Trae runs to launch the Basic Memory MCP server.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no writes."),
) -> None:
    """Install Basic Memory into Trae: MCP server and user rules (no hooks/skills support).

    Trae has no hook events, so there is no SessionStart brief or PreCompact checkpoint.
    It reads the user-level MCP config from ``<User>/mcp.json`` (macOS:
    ``~/Library/Application Support/Trae/User/mcp.json``) and user rules from
    ``~/.trae/user_rules/*.md``. A rules file tells the agent to search and write the
    shared Basic Memory graph, with the pinned project baked in. Rerunning is idempotent.
    """
    import sys

    from basic_memory.cli.commands.hook import _load_hook_config, _write_hook_config
    from basic_memory.config import ConfigManager

    if sys.platform == "darwin":
        user_dir = Path.home() / "Library" / "Application Support" / "Trae" / "User"
    else:
        user_dir = Path.home() / ".config" / "Trae" / "User"
    mcp_path = user_dir / "mcp.json"
    rules_path = Path.home() / ".trae" / "user_rules" / "basic-memory.md"

    if project is None:
        project = ConfigManager().config.default_project

    typer.echo(f"mcp server: add basic-memory ({mcp_command} basic-memory mcp) to {mcp_path}")
    typer.echo(f"rules: write user rules to {rules_path}")
    typer.echo("note: Trae has no hooks; the rules file is what triggers memory reads/writes")
    if dry_run:
        return

    # 1) User-level MCP server registration.
    mcp_data = _load_hook_config(mcp_path)
    servers = mcp_data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        typer.echo(f"error: {mcp_path}: 'mcpServers' is not an object; fix it and retry", err=True)
        raise typer.Exit(1)
    servers["basic-memory"] = {"command": mcp_command, "args": ["basic-memory", "mcp"]}
    _write_hook_config(mcp_path, mcp_data)

    # 2) User rules: Trae scans ~/.trae/user_rules/*.md as always-on user rules.
    if project:
        pin_line = f'Use `project="{project}"` for every `bm_*` call unless the user names another project.'
    else:
        pin_line = "Use `bm_project_list()` to discover the project before calling `bm_*` tools."
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(TRAE_RULES_TEMPLATE.format(pin_line=pin_line), encoding="utf-8")

    typer.echo("Trae auto-memory installed. Restart Trae and open a new session.")


@install_app.command("codex")
def install_codex(
    source: str = typer.Option(
        "basicmachines-co/basic-memory",
        "--source",
        help="Marketplace Git source or local repo root.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no subprocesses."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Approve the displayed installation plan."),
) -> None:
    """Install the Basic Memory plugin through Codex's user-level marketplace."""
    host = HostPlugin(
        executable="codex",
        display="Codex",
        installer="bm install codex",
        summary="Install the Basic Memory marketplace and plugin into Codex (user-level).",
        steps=(
            ("plugin", "marketplace", "add", source),
            ("plugin", "add", "codex@basic-memory"),
        ),
        next_steps=(
            "Basic Memory plugin installed. Start a new Codex thread and run $bm-setup.",
            "Open /hooks in Codex to review and trust the Basic Memory hooks (requires uv).",
        ),
    )
    delegate_install(host, dry_run=dry_run, yes=yes)


class InstallScope(StrEnum):
    """Claude Code's scopes for declaring a marketplace and installing a plugin."""

    user = "user"
    project = "project"
    local = "local"


@install_app.command("claude-code")
def install_claude_code(
    source: str = typer.Option(
        "basicmachines-co/basic-memory",
        "--source",
        help="Marketplace Git source or local repo root.",
    ),
    scope: InstallScope = typer.Option(
        InstallScope.user,
        "--scope",
        help="Where Claude Code declares the marketplace and plugin.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only; no subprocesses."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Approve the displayed installation plan."),
) -> None:
    """Install the Basic Memory plugin through Claude Code's marketplace."""
    add = ["plugin", "marketplace", "add", source, "--scope", scope.value]
    # Trigger: --source names a checkout on this machine instead of a Git remote.
    # Why: --sparse configures a git sparse-checkout, and Claude Code rejects it
    # for directory sources. Outcome: remote installs fetch only the two paths
    # the plugin needs out of the monorepo; local installs read the checkout.
    if not Path(source).is_dir():
        add += ["--sparse", ".claude-plugin", "plugins/claude-code"]
    host = HostPlugin(
        executable="claude",
        display="Claude Code",
        installer="bm install claude-code",
        summary=(
            "Install the Basic Memory marketplace and plugin into Claude Code "
            f"({scope.value}-level)."
        ),
        steps=(
            tuple(add),
            ("plugin", "install", "basic-memory@basicmachines-co", "--scope", scope.value),
        ),
        next_steps=(
            "Basic Memory plugin installed. Restart Claude Code and run /basic-memory:bm-claude-code-setup.",
            # The plugin ships no MCP server of its own, so an unconnected server
            # leaves every skill failing on its first tool call.
            "Its skills call the Basic Memory MCP server; connect it if you have not: "
            + shell_command(
                "claude",
                "mcp",
                "add",
                "basic-memory",
                "--",
                "uvx",
                "basic-memory",
                "mcp",
            ),
            "The hooks run through uv; install uv first if it is not already on PATH.",
        ),
    )
    delegate_install(host, dry_run=dry_run, yes=yes)


@dataclass(frozen=True, slots=True)
class InstallFile:
    path: Path
    content: bytes
    previous: bytes | None

    @property
    def action(self) -> Literal["create", "unchanged", "replace"]:
        if self.previous is None:
            return "create"
        return "unchanged" if self.previous == self.content else "replace"


def _resource_bundle(resource_path: str) -> Path:
    """Locate unpacked wheel/editable-install resources owned by the distribution."""
    bundle = distribution("basic-memory").locate_file(resource_path)
    if not isinstance(bundle, Path):
        raise InstallError("Host installation requires an unpacked Basic Memory distribution.")
    return bundle


def _ensure_no_home_symlink(target: Path, home: Path) -> None:
    # User-owned symlinks are not permission to write into their targets.
    if any(path.is_symlink() for path in (target, *target.parents) if path.is_relative_to(home)):
        raise InstallError("A destination contains a symlink; resolve it before installing.")


def _plan_copy(pairs: list[tuple[Path, Path]], safety_root: Path) -> list[InstallFile]:
    plan: list[InstallFile] = []
    for source, target in pairs:
        _ensure_no_home_symlink(target, safety_root)
        previous = target.read_bytes() if target.exists() else None
        plan.append(InstallFile(target, source.read_bytes(), previous))
    return plan


def _apply_file_plan(plan: list[InstallFile]) -> None:
    """Publish approved files privately, refusing drift since the preview."""
    for item in plan:
        current = item.path.read_bytes() if item.path.exists() else None
        if item.path.is_symlink() or current != item.previous:
            raise InstallError("A destination changed after preview; rerun the installer.")
    for item in plan:
        if item.action == "unchanged":
            continue
        item.path.parent.mkdir(parents=True, exist_ok=True)
        if item.previous is None:
            descriptor = os.open(item.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(item.content)
        else:
            mode = item.path.stat().st_mode & 0o777
            with tempfile.NamedTemporaryFile(dir=item.path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(item.content)
            try:
                temporary.chmod(mode)
                temporary.replace(item.path)
            finally:
                temporary.unlink(missing_ok=True)


def plan_pi_install(bundle: Path, target: Path, safety_root: Path) -> list[InstallFile]:
    """Build a read-only copy plan for the self-contained Pi package."""
    pairs: list[tuple[Path, Path]] = []
    for source in sorted(bundle.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(bundle)
        if "node_modules" in relative.parts or "test" in relative.parts:
            continue
        pairs.append((source, target / relative))
    plan = _plan_copy(pairs, safety_root)
    if not (bundle / "package.json").is_file() or not (bundle / "extensions/index.ts").is_file():
        raise InstallError("Packaged Pi resources are missing; reinstall Basic Memory.")
    return plan


def apply_pi_install(plan: list[InstallFile]) -> None:
    _apply_file_plan(plan)


@install_app.command("pi")
def install_pi(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview only; no writes or subprocesses."
    ),
    replace: bool = typer.Option(
        False, "--replace", help="Allow replacement of listed differing files."
    ),
    local: bool = typer.Option(
        False, "--local", "-l", help="Register in project-local .pi/settings.json."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Approve the displayed file/install plan."),
) -> None:
    """Install the packaged Pi extension and skills, then register them with Pi.

    Existing Basic Memory config is never changed. Workspace routing is chosen by
    creating .pi/basic-memory.json after launch, usually through the bundled setup skill.
    """
    home = Path.home()
    pi = shutil.which("pi")
    target_root = Path.cwd() / ".pi/packages" if local else home / ".pi/agent/packages"
    target = target_root / "basic-memory"
    install_command = [pi or "pi", "install", str(target)]
    if local:
        install_command.append("--local")

    typer.echo(f"pi: {'found' if pi else 'not found'}")
    typer.echo(
        "Existing Basic Memory config and credentials will not be read or changed. No notes will be written."
    )
    typer.echo("Pi package settings will be updated after the approved resources are copied.")
    try:
        bundle = _resource_bundle("basic_memory/data/pi/package")
        safety_root = Path.cwd() if local else home
        plan = plan_pi_install(bundle, target, safety_root)
        for item in plan:
            typer.echo(f"{item.action}: {item.path}")
        typer.echo("Pi registration: " + shell_command(*install_command))
        if dry_run:
            return
        if any(item.action == "replace" for item in plan) and not replace:
            raise InstallError(
                "Differing files preserved. Review them and rerun with --replace to approve replacements."
            )
        if pi is None:
            raise InstallError(
                "pi is required to register the package; install Pi explicitly first."
            )
        if not yes and not typer.confirm("Apply this installation plan?", default=False):
            raise typer.Abort()
        apply_pi_install(plan)
        result = subprocess.run(install_command, capture_output=True, check=False)
        if result.returncode:
            raise InstallError(
                "Resources installed, but Pi package registration failed. Raw output withheld; inspect pi separately."
            )
    except (OSError, ValueError) as exc:
        message = (
            str(exc)
            if isinstance(exc, InstallError)
            else "Cannot read/write installation resources. Check permissions and package contents."
        )
        typer.echo(message, err=True)
        raise typer.Exit(1) from None
    typer.echo("Resources installed and registered with Pi.")
    typer.echo("Restart Pi, then run /skill:basic-memory-pi-setup to choose project routing.")
    typer.echo("Use /bm-status, /bm-recall, and /bm-capture to verify continuity.")
    typer.echo("Connection, recall, and continuity are unverified; no Pi session was started.")
