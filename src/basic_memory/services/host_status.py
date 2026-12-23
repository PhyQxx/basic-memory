"""Which AI tools Basic Memory can plug into, and what is wired on this machine.

A read-only mirror of ``bm install <host>`` and ``bm hook install``: each host
declares where its MCP entry, skills, hooks, rules and project pin live, and
this module reports which of those are in place. Nothing here writes. The
installers keep their paths inline in the command bodies, so
``tests/services/test_host_status.py`` pins this table against theirs.
"""

import asyncio
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.hooks import runs as hook_runs_store
from basic_memory.hooks.inbox import InboxEnvelopes
from basic_memory.repository import note_activity
from basic_memory.repository.project_repository import ProjectRepository
from basic_memory.schemas.ui import (
    CapabilityKey,
    HookRunItem,
    HostCapability,
    HostConnection,
    HostStatus,
    UiHosts,
)
from basic_memory.services.activity_summary import ProjectNotFound

# The tag ``bm hook install`` leaves in every hook command it writes. Group 1 is
# the harness, so a host's config only counts hooks that name that host.
OWNED_HOOK_COMMAND_RE = re.compile(
    r"\bhook\s+(?:session-start|pre-compact|stop)\s+--harness\s+"
    r"(claude|codex|pi|qoder|codebuddy|grok|zcode|workbuddy)\b"
)
MCP_SERVER_NAME = "basic-memory"
SKILL_GLOB = "memory-*"
# Codex names a marketplace after ``name`` in the repository's
# .agents/plugins/marketplace.json and caches its plugins under
# ~/.codex/plugins/cache/<marketplace>/<plugin>.
CODEX_MARKETPLACE = "basic-memory"
CAPABILITY_OF_EVENT: dict[str, CapabilityKey] = {
    "SessionStart": "brief",
    "PreCompact": "checkpoint",
}
EVENT_OF_CAPABILITY: dict[CapabilityKey, str] = {
    capability: event for event, capability in CAPABILITY_OF_EVENT.items()
}
BRIEF_AND_CHECKPOINT: tuple[CapabilityKey, ...] = ("brief", "checkpoint")

CONNECTION_ORDER: dict[HostConnection, int] = {"connected": 0, "partial": 1, "none": 2}

type Which = Callable[[str], str | None]
type HostStatusResult = UiHosts | ProjectNotFound


@dataclass(frozen=True, slots=True)
class McpSpec:
    """A host's MCP server table: JSON files, or one TOML file for Grok."""

    files: tuple[Path, ...]
    toml: bool = False
    # Claude Code also keeps servers added without ``--scope user`` under
    # ``projects.<directory>.mcpServers``, where they apply to that project alone.
    project_tables: bool = False


@dataclass(frozen=True, slots=True)
class HookSpec:
    """The hook config ``bm hook install`` writes for a host."""

    path: Path
    # The events Basic Memory wires for this host.
    events: tuple[str, ...]
    harness: str
    # ZCode keeps the event groups under ``hooks.events`` and reads ``hooks.enabled``.
    nested: bool = False


@dataclass(frozen=True, slots=True)
class PluginSpec:
    """Where a host's own package manager keeps the Basic Memory plugin."""

    path: Path
    kind: Literal["registry", "directory", "file"]


@dataclass(frozen=True, slots=True)
class HostSpec:
    """One connectable AI tool and everything its installers write."""

    key: str
    name: str
    # The tool is on this machine when one of these directories exists...
    dirs: tuple[Path, ...]
    # ...or when this CLI resolves on PATH.
    cli: str | None
    mcp: McpSpec | None
    skills_dir: Path | None
    hooks: HookSpec | None
    rules: Path | None
    # A JSON file holding ``basicMemory.primaryProject``.
    pin: Path | None
    plugin: PluginSpec | None
    # Each route is one complete way to connect this host; the host is connected
    # when any of them has every capability in place.
    routes: tuple[tuple[CapabilityKey, ...], ...]
    installer: str
    # Whether the installer takes ``--project`` to pin this project.
    pins_project: bool
    wires: str


@dataclass(frozen=True, slots=True)
class HostInspection:
    """What is on disk for one host."""

    spec: HostSpec
    present: bool
    capabilities: list[HostCapability]
    pinned_project: str | None
    config_path: str | None


# --- The catalog ---


def _override(name: str, default: Path) -> Path:
    """The directory a host's env var selects, or ``default`` when unset or blank."""
    value = os.environ.get(name)
    return Path(value) if value else default


def _claude_dir(home: Path) -> Path:
    # Claude Code treats CLAUDE_CONFIG_DIR as a literal replacement, even when blank.
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(override) if override is not None else home / ".claude"


def _workbuddy_dir(home: Path) -> Path:
    """The WorkBuddy config directory its launcher points at, or the legacy layout."""
    override = os.environ.get("WORKBUDDY_CONFIG_DIR")
    if override:
        return Path(override)
    overseas = home / ".workbuddy-ai"
    return overseas if overseas.is_dir() else home / ".workbuddy"


def host_specs(home: Path) -> tuple[HostSpec, ...]:
    """The connectable hosts, in the order the integrations page lists them."""
    qoder = _override("QODER_HOME", home / ".qoder-cn")
    codebuddy = _override("CODEBUDDY_CONFIG_DIR", home / ".codebuddy")
    grok = _override("GROK_HOME", home / ".grok")
    zcode = _override("ZCODE_HOME", home / ".zcode")
    workbuddy = _workbuddy_dir(home)
    claude = _claude_dir(home)
    codex = home / ".codex"
    trae_user = (
        home / "Library" / "Application Support" / "Trae" / "User"
        if sys.platform == "darwin"
        else home / ".config" / "Trae" / "User"
    )
    # The agent subprocess may resolve either WorkBuddy directory, so the
    # installer writes mcp.json to both when both exist.
    workbuddy_homes = (workbuddy, home / ".workbuddy-ai", home / ".workbuddy")
    workbuddy_mcp = (workbuddy / "mcp.json",) + tuple(
        directory / "mcp.json"
        for directory in workbuddy_homes[1:]
        if directory.is_dir() and directory.resolve() != workbuddy.resolve()
    )
    workbuddy_settings = HookSpec(
        path=workbuddy / "settings.json",
        events=("SessionStart", "PreCompact"),
        harness="workbuddy",
    )
    # A plugin install and a standalone ``bm hook install`` each connect these
    # two hosts on their own.
    plugin_or_hooks: tuple[tuple[CapabilityKey, ...], ...] = (
        ("plugin",),
        ("brief", "checkpoint"),
    )
    return (
        HostSpec(
            key="qoder",
            name="Qoder CN",
            dirs=(qoder,),
            cli=None,
            mcp=McpSpec(files=(qoder / "mcp.json",)),
            skills_dir=qoder / "skills",
            hooks=HookSpec(
                path=qoder / "settings.json",
                events=("SessionStart", "PreCompact"),
                harness="qoder",
            ),
            rules=None,
            pin=qoder / "settings.json",
            plugin=None,
            routes=(("mcp", "skills", "brief", "checkpoint", "pin"),),
            installer="bm install qoder",
            pins_project=True,
            wires="MCP 服务、记忆 skills、SessionStart 简报、PreCompact checkpoint、项目 pin",
        ),
        HostSpec(
            key="codebuddy",
            name="CodeBuddy CN",
            dirs=(codebuddy,),
            cli=None,
            mcp=McpSpec(files=(codebuddy / "mcp.json",)),
            skills_dir=codebuddy / "skills",
            hooks=HookSpec(
                path=codebuddy / "settings.json",
                events=("SessionStart", "PreCompact"),
                harness="codebuddy",
            ),
            rules=None,
            pin=codebuddy / "settings.json",
            plugin=None,
            routes=(("mcp", "skills", "brief", "checkpoint", "pin"),),
            installer="bm install codebuddy",
            pins_project=True,
            wires="MCP 服务、记忆 skills、SessionStart 简报、PreCompact checkpoint、项目 pin",
        ),
        HostSpec(
            key="workbuddy",
            name="WorkBuddy AI",
            dirs=tuple(dict.fromkeys(workbuddy_homes)),
            cli=None,
            mcp=McpSpec(files=workbuddy_mcp),
            skills_dir=workbuddy / "skills",
            hooks=workbuddy_settings,
            rules=None,
            pin=workbuddy / "settings.json",
            plugin=None,
            routes=(("mcp", "skills", "brief", "checkpoint", "pin"),),
            installer="bm install workbuddy",
            pins_project=True,
            wires="MCP 服务、记忆 skills、SessionStart 简报、PreCompact checkpoint、项目 pin",
        ),
        HostSpec(
            key="grok",
            name="Grok Build",
            dirs=(grok,),
            cli=None,
            mcp=McpSpec(files=(grok / "config.toml",), toml=True),
            skills_dir=grok / "skills",
            # Grok's SessionStart cannot inject a brief, so the opening instruction
            # is a global rules file instead.
            hooks=HookSpec(
                path=grok / "hooks" / "basic-memory.json", events=("PreCompact",), harness="grok"
            ),
            rules=grok / "rules" / "basic-memory.md",
            pin=grok / "basic-memory.json",
            plugin=None,
            routes=(("mcp", "skills", "checkpoint", "rules", "pin"),),
            installer="bm install grok",
            pins_project=True,
            wires="MCP 服务、记忆 skills、全局规则、PreCompact checkpoint、项目 pin",
        ),
        HostSpec(
            key="zcode",
            name="ZCode",
            dirs=(zcode,),
            cli=None,
            # ZCode shares this global MCP table across every project.
            mcp=McpSpec(files=(home / ".agents" / "mcp.json",)),
            skills_dir=zcode / "skills",
            # ZCode has no PreCompact event.
            hooks=HookSpec(
                path=zcode / "cli" / "config.json",
                events=("SessionStart",),
                harness="zcode",
                nested=True,
            ),
            rules=None,
            pin=zcode / "cli" / "config.json",
            plugin=None,
            routes=(("mcp", "skills", "brief", "pin"),),
            installer="bm install zcode",
            pins_project=True,
            wires="MCP 服务、记忆 skills、SessionStart 简报、每轮对话记录、项目 pin",
        ),
        HostSpec(
            key="trae",
            name="Trae",
            dirs=(trae_user, home / ".trae"),
            cli=None,
            mcp=McpSpec(files=(trae_user / "mcp.json",)),
            skills_dir=None,
            # Trae fires no hook event; a rules file is what makes it use memory.
            hooks=None,
            rules=home / ".trae" / "user_rules" / "basic-memory.md",
            pin=None,
            plugin=None,
            routes=(("mcp", "rules"),),
            installer="bm install trae",
            pins_project=True,
            wires="MCP 服务、用户规则（Trae 没有钩子事件）",
        ),
        HostSpec(
            key="claude",
            name="Claude Code",
            dirs=(claude,),
            cli="claude",
            # The plugin ships no MCP server: ``claude mcp add`` writes ~/.claude.json,
            # beside the config directory rather than inside it.
            mcp=McpSpec(files=(claude.parent / ".claude.json",), project_tables=True),
            skills_dir=None,
            hooks=HookSpec(
                path=claude / "settings.json",
                events=("SessionStart", "PreCompact"),
                harness="claude",
            ),
            rules=None,
            pin=claude / "settings.json",
            plugin=PluginSpec(path=claude / "plugins" / "installed_plugins.json", kind="registry"),
            routes=plugin_or_hooks,
            installer="bm install claude-code",
            pins_project=False,
            wires="经插件市场安装 Basic Memory 插件（skills 与 hooks）；MCP 需另行 claude mcp add",
        ),
        HostSpec(
            key="codex",
            name="Codex",
            dirs=(codex,),
            cli="codex",
            # The plugin carries its own MCP entry; a standalone setup declares one here.
            mcp=McpSpec(files=(codex / "config.toml",), toml=True),
            skills_dir=None,
            hooks=HookSpec(
                path=codex / "hooks.json", events=("SessionStart", "PreCompact"), harness="codex"
            ),
            rules=None,
            pin=codex / "basic-memory.json",
            plugin=PluginSpec(
                path=codex / "plugins" / "cache" / CODEX_MARKETPLACE / "codex", kind="directory"
            ),
            routes=plugin_or_hooks,
            installer="bm install codex",
            pins_project=False,
            wires="经插件市场安装 Basic Memory 插件（skills、MCP 配置与 hooks）",
        ),
        HostSpec(
            key="pi",
            name="Pi",
            dirs=(home / ".pi",),
            cli="pi",
            mcp=None,
            skills_dir=None,
            hooks=None,
            rules=None,
            pin=None,
            plugin=PluginSpec(
                path=home / ".pi" / "agent" / "packages" / MCP_SERVER_NAME / "package.json",
                kind="file",
            ),
            routes=(("plugin",),),
            installer="bm install pi",
            pins_project=False,
            wires="Pi 扩展包与记忆 skills",
        ),
    )


# --- Reading one host's config ---


def _read_config(path: Path) -> dict[str, Any] | str:
    """The JSON object at ``path``, or a short reason it could not be read.

    A host config is the user's to fix: an unreadable one is reported as a
    missing piece, never as a failure of the whole page.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "文件不存在"
    except (OSError, ValueError):
        return "无法读取或不是合法 JSON"
    return data if isinstance(data, dict) else "不是 JSON 对象"


def _is_our_hook(hook: Any, harness: str) -> bool:
    if not isinstance(hook, dict) or not isinstance(hook.get("command"), str):
        return False
    owned = OWNED_HOOK_COMMAND_RE.search(hook["command"])
    return owned is not None and owned.group(1) == harness


def _owned_hook_counts(
    spec: HookSpec, data: dict[str, Any] | str | None
) -> tuple[dict[CapabilityKey, int], str | None]:
    """How many of our entries each expected event has, and why that could not be told."""
    counts: dict[CapabilityKey, int] = dict.fromkeys(
        (CAPABILITY_OF_EVENT[event] for event in spec.events), 0
    )
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if isinstance(data, str):
        return counts, data
    if not isinstance(hooks, dict):
        return counts, "里没有 hooks"
    if spec.nested and hooks.get("enabled") is False:
        # ZCode reads hooks.enabled: the entries exist but never fire.
        return counts, "里的 hooks.enabled 为 false"
    events = hooks.get("events") if spec.nested else hooks
    for event in spec.events:
        groups = events.get(event) if isinstance(events, dict) else None
        counts[CAPABILITY_OF_EVENT[event]] = sum(
            1
            for group in groups or []
            if isinstance(group, dict) and isinstance(group.get("hooks"), list)
            for hook in group["hooks"]
            if _is_our_hook(hook, spec.harness)
        )
    return counts, None


def _hook_capabilities(
    spec: HookSpec | None,
    data: dict[str, Any] | str | None,
    *,
    from_plugin: bool = False,
) -> list[HostCapability]:
    """The brief and the checkpoint, each ready when its hook entry is in place.

    A host that fires no such event gets the capability as unsupported. One
    connected through its plugin gets both from the hooks the plugin ships.
    """
    if spec is None:
        return [
            HostCapability(
                key=key, supported=False, ready=False, detail="这个工具没有对应的钩子事件"
            )
            for key in BRIEF_AND_CHECKPOINT
        ]
    counts, problem = _owned_hook_counts(spec, data)

    def detail(key: CapabilityKey) -> str:
        event = EVENT_OF_CAPABILITY[key]
        if counts.get(key):
            return f"{spec.path} 里已配置 {event}"
        if from_plugin and key in counts:
            return "由 Basic Memory 插件的 hook 提供"
        if problem:
            return f"{spec.path} {problem}"
        if key not in counts:
            return "这个工具没有对应的钩子事件"
        return f"{spec.path} 里没有 {event}"

    return [
        HostCapability(
            key=key,
            supported=key in counts,
            ready=counts.get(key, 0) > 0 or (from_plugin and key in counts),
            detail=detail(key),
        )
        for key in BRIEF_AND_CHECKPOINT
    ]


def _mcp_registered(spec: McpSpec, path: Path) -> tuple[bool, str]:
    """Whether ``path`` holds the Basic Memory server, and why not when it does not."""
    entry = f"[mcp_servers.{MCP_SERVER_NAME}]"
    if spec.toml:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False, "文件不存在"
        except (OSError, ValueError):
            return False, "无法读取"
        return entry in text, "" if entry in text else f"里没有 {entry}"

    data = _read_config(path)
    if isinstance(data, str):
        return False, data
    tables: list[Any] = [data]
    if spec.project_tables:
        projects = data.get("projects")
        tables += list(projects.values()) if isinstance(projects, dict) else []
    registered = any(_has_server(table) for table in tables)
    return registered, "" if registered else f"里没有 mcpServers.{MCP_SERVER_NAME}"


def _has_server(table: Any) -> bool:
    servers = table.get("mcpServers") if isinstance(table, dict) else None
    return isinstance(servers, dict) and MCP_SERVER_NAME in servers


def _mcp(spec: McpSpec | None) -> HostCapability | None:
    if spec is None:
        return None
    verdicts = [(path, *_mcp_registered(spec, path)) for path in spec.files]
    for path, registered, _ in verdicts:
        if registered:
            return HostCapability(key="mcp", supported=True, ready=True, detail=f"已登记在 {path}")
    path, _, reason = verdicts[0]
    return HostCapability(key="mcp", supported=True, ready=False, detail=f"{path} {reason}")


def _skills(directory: Path | None) -> HostCapability | None:
    if directory is None:
        return None
    found = sorted(path.name for path in directory.glob(SKILL_GLOB) if path.is_dir())
    return HostCapability(
        key="skills",
        supported=True,
        ready=bool(found),
        detail=f"{len(found)} 个 {SKILL_GLOB} skills"
        if found
        else f"{directory} 里没有 {SKILL_GLOB} skills",
    )


def _rules(path: Path | None) -> HostCapability | None:
    if path is None:
        return None
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return HostCapability(
        key="rules",
        supported=True,
        ready=size > 0,
        detail=f"已写入 {path}" if size else f"{path} 不存在",
    )


def _pin(path: Path | None) -> tuple[HostCapability | None, str | None]:
    """The project-pin capability, and the project it names when it names one."""
    if path is None:
        return None, None
    data = _read_config(path)
    block = data.get("basicMemory") if isinstance(data, dict) else None
    project = str(block.get("primaryProject") or "").strip() if isinstance(block, dict) else ""
    if project:
        detail = f"已 pin 到 {project}"
    elif isinstance(data, dict):
        detail = f"{path} 里没有 basicMemory.primaryProject"
    else:
        detail = f"{path} {data}"
    return HostCapability(
        key="pin", supported=True, ready=bool(project), detail=detail
    ), project or None


def _plugin(spec: PluginSpec | None) -> HostCapability | None:
    if spec is None:
        return None
    if spec.kind != "registry":
        present = spec.path.is_dir() if spec.kind == "directory" else spec.path.is_file()
        return HostCapability(
            key="plugin",
            supported=True,
            ready=present,
            detail=f"已安装在 {spec.path}" if present else f"{spec.path} 不存在",
        )

    # Claude Code keys its registry "<plugin>@<marketplace>".
    data = _read_config(spec.path)
    plugins = data.get("plugins") if isinstance(data, dict) else None
    installed = (
        sorted(name for name in plugins if name.startswith(f"{MCP_SERVER_NAME}@"))
        if isinstance(plugins, dict)
        else []
    )
    if installed:
        detail = f"{spec.path} 里已安装 {installed[0]}"
    elif isinstance(data, dict):
        detail = f"{spec.path} 里没有 Basic Memory 插件"
    else:
        detail = f"{spec.path} {data}"
    return HostCapability(key="plugin", supported=True, ready=bool(installed), detail=detail)


def _config_path(spec: HostSpec) -> str | None:
    """The first config file of this host that exists, hooks before the rest."""
    candidates: tuple[Path | None, ...] = (
        spec.hooks.path if spec.hooks else None,
        *(spec.mcp.files if spec.mcp else ()),
        spec.plugin.path if spec.plugin else None,
        spec.rules,
    )
    return next((str(path) for path in candidates if path is not None and path.exists()), None)


def inspect_hosts(*, home: Path, which: Which) -> list[HostInspection]:
    """Read every host's config on disk. Never writes, never runs a host's CLI."""
    inspected: list[HostInspection] = []
    for spec in host_specs(home):
        hook_data = _read_config(spec.hooks.path) if spec.hooks else None
        pin, pinned_project = _pin(spec.pin)
        plugin = _plugin(spec.plugin)
        # The plugin route connects a host on its own because the plugin ships the
        # hooks that brief it and checkpoint it.
        from_plugin = plugin is not None and plugin.ready and ("plugin",) in spec.routes
        optional = (_mcp(spec.mcp), _skills(spec.skills_dir), _rules(spec.rules), pin, plugin)
        inspected.append(
            HostInspection(
                spec=spec,
                present=any(path.is_dir() for path in spec.dirs)
                or (spec.cli is not None and which(spec.cli) is not None),
                capabilities=[
                    *_hook_capabilities(spec.hooks, hook_data, from_plugin=from_plugin),
                    *(capability for capability in optional if capability is not None),
                ],
                pinned_project=pinned_project,
                config_path=_config_path(spec),
            )
        )
    return inspected


# --- The page's answer ---


def _connection(
    capabilities: list[HostCapability], routes: tuple[tuple[CapabilityKey, ...], ...]
) -> HostConnection:
    ready = {capability.key for capability in capabilities if capability.ready}
    if any(set(route) <= ready for route in routes):
        return "connected"
    return "partial" if ready else "none"


def _last_events(envelopes: InboxEnvelopes) -> dict[str, datetime]:
    """When each harness last fired a hook, taken from its envelopes' capture times."""
    latest: dict[str, datetime] = {}
    for envelope in envelopes.envelopes:
        at = datetime.fromisoformat(envelope.ts)
        if envelope.source not in latest or at > latest[envelope.source]:
            latest[envelope.source] = at
    return latest


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _normalize_hook_runs(raw_runs: Sequence[dict[str, Any]]) -> list[HookRunItem]:
    """Turn rolling runs.json entries into typed items, newest first."""
    items: list[HookRunItem] = []
    for entry in reversed(raw_runs):
        if not isinstance(entry, dict):
            continue
        verb = str(entry.get("verb") or "").strip() or "unknown"
        raw_harness = entry.get("harness")
        harness = (
            raw_harness.strip() if isinstance(raw_harness, str) and raw_harness.strip() else None
        )
        raw_duration = entry.get("duration_s")
        duration_s = (
            float(raw_duration)
            if isinstance(raw_duration, (int, float)) and not isinstance(raw_duration, bool)
            else None
        )
        items.append(
            HookRunItem(
                verb=verb,
                harness=harness,
                started=_parse_iso(entry.get("started")),
                finished=_parse_iso(entry.get("finished")),
                duration_s=duration_s,
                status=hook_runs_store.classify_run_status(entry),
            )
        )
    return items


async def build_host_status(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project_name: str,
    now: datetime,
    envelopes: InboxEnvelopes,
    home: Path,
    which: Which,
    hook_runs: Sequence[dict[str, Any]] = (),
) -> HostStatusResult:
    """Report every connectable host as wired on this machine, for ``project_name``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        activity = await note_activity.note_activity_by_type_and_agent(session, project.id)

    written = {item.source: item for item in note_activity.by_source(activity)}
    last_events = _last_events(envelopes)
    hosts: list[HostStatus] = []
    # inspect_hosts only stats and reads config files: keep it off the event loop.
    for found in await asyncio.to_thread(inspect_hosts, home=home, which=which):
        spec = found.spec
        notes = written.get(spec.key)
        hosts.append(
            HostStatus(
                key=spec.key,
                name=spec.name,
                present=found.present,
                status=_connection(found.capabilities, spec.routes),
                capabilities=found.capabilities,
                config_path=found.config_path,
                pinned_project=found.pinned_project,
                last_event_at=last_events.get(spec.key),
                notes=notes.notes if notes else 0,
                last_write_at=notes.latest_at if notes else None,
                installer=f"{spec.installer} --project {project_name}"
                if spec.pins_project
                else spec.installer,
                wires=spec.wires,
            )
        )
    # Connected first; the catalog order holds within each status.
    hosts.sort(key=lambda host: CONNECTION_ORDER[host.status])
    return UiHosts(
        project=project_name,
        generated_at=now,
        home=str(home),
        hosts=hosts,
        hook_runs=_normalize_hook_runs(hook_runs),
    )
