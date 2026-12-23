"""Tests for the integrations page: what each installer wires, as read from disk."""

import json
import pathlib
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import basic_memory.cli.commands.hook as hook_commands
from basic_memory import db
from basic_memory.cli.commands.hook import Harness
from basic_memory.hooks.envelope import (
    COMPACTION_IMMINENT,
    SESSION_STARTED,
    Envelope,
    create_envelope,
)
from basic_memory.hooks.inbox import InboxEnvelopes
from basic_memory.models import Entity, Project
from basic_memory.schemas.ui import UiHosts
from basic_memory.services import host_status
from basic_memory.services.activity_summary import ProjectNotFound
from basic_memory.services.host_status import build_host_status, host_specs, inspect_hosts

NOW = datetime(2026, 12, 18, 9, 30).astimezone()
HOST_KEYS = ["qoder", "codebuddy", "workbuddy", "grok", "zcode", "trae", "claude", "codex", "pi"]
HOST_ENV = (
    "QODER_HOME",
    "CODEBUDDY_CONFIG_DIR",
    "GROK_HOME",
    "ZCODE_HOME",
    "WORKBUDDY_CONFIG_DIR",
    "CLAUDE_CONFIG_DIR",
)


@pytest.fixture(autouse=True)
def no_host_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """The developer's own host profile must not leak into a fake home."""
    for name in HOST_ENV:
        monkeypatch.delenv(name, raising=False)


def nobody(_: str) -> None:
    """A PATH on which no host CLI resolves."""
    return None


def write_json(path: pathlib.Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def owned(event_command: str, harness: str) -> dict[str, Any]:
    """The hooks block ``bm hook install`` writes for ``harness``."""
    verb = "session-start" if event_command == "SessionStart" else "pre-compact"
    return {
        "hooks": {
            event_command: [
                {"hooks": [{"type": "command", "command": f"bm hook {verb} --harness {harness}"}]}
            ]
        }
    }


def mcp_table() -> dict[str, Any]:
    return {"mcpServers": {"basic-memory": {"command": "uvx", "args": ["basic-memory", "mcp"]}}}


def host(home: pathlib.Path, key: str, which: Callable[[str], str | None] = nobody):
    return next(found for found in inspect_hosts(home=home, which=which) if found.spec.key == key)


def pieces(found) -> list[tuple[str, bool, bool]]:
    return [
        (capability.key, capability.supported, capability.ready)
        for capability in found.capabilities
    ]


def detail(found, key: str) -> str:
    return next(capability.detail for capability in found.capabilities if capability.key == key)


def wire_qoder(home: pathlib.Path) -> pathlib.Path:
    """Everything ``bm install qoder`` writes."""
    qoder = home / ".qoder-cn"
    settings = owned("SessionStart", "qoder")
    settings["hooks"]["PreCompact"] = owned("PreCompact", "qoder")["hooks"]["PreCompact"]
    settings["basicMemory"] = {"primaryProject": "main"}
    write_json(qoder / "settings.json", settings)
    write_json(qoder / "mcp.json", mcp_table())
    (qoder / "skills" / "memory-start").mkdir(parents=True)
    (qoder / "skills" / "memory-capture").mkdir()
    (qoder / "skills" / "unrelated").mkdir()
    return qoder


def test_a_fully_wired_host_has_every_piece_ready(tmp_path: pathlib.Path) -> None:
    qoder = wire_qoder(tmp_path)

    found = host(tmp_path, "qoder")

    assert found.present is True
    assert pieces(found) == [
        ("brief", True, True),
        ("checkpoint", True, True),
        ("mcp", True, True),
        ("skills", True, True),
        ("pin", True, True),
    ]
    assert found.pinned_project == "main"
    assert found.config_path == str(qoder / "settings.json")
    assert detail(found, "skills") == "2 个 memory-* skills"


def test_each_missing_piece_names_what_and_where(tmp_path: pathlib.Path) -> None:
    codebuddy = tmp_path / ".codebuddy"
    # The host's own settings exist; none of Basic Memory's pieces are in them.
    settings = codebuddy / "settings.json"
    write_json(settings, {"theme": "dark"})
    write_json(codebuddy / "mcp.json", mcp_table())

    found = host(tmp_path, "codebuddy")

    assert [(key, ready) for key, _, ready in pieces(found)] == [
        ("brief", False),
        ("checkpoint", False),
        ("mcp", True),
        ("skills", False),
        ("pin", False),
    ]
    assert detail(found, "brief") == f"{settings} 里没有 hooks"
    assert detail(found, "checkpoint") == f"{settings} 里没有 hooks"
    assert detail(found, "mcp") == f"已登记在 {codebuddy / 'mcp.json'}"
    assert f"{codebuddy / 'skills'} 里没有 memory-* skills" in detail(found, "skills")
    assert detail(found, "pin") == f"{settings} 里没有 basicMemory.primaryProject"
    assert found.pinned_project is None
    assert found.config_path == str(settings)

    # A host with no config on this machine names the file each piece would be in.
    bare = host(tmp_path, "qoder")
    qoder = tmp_path / ".qoder-cn"
    assert bare.present is False
    assert detail(bare, "brief") == f"{qoder / 'settings.json'} 文件不存在"
    assert detail(bare, "mcp") == f"{qoder / 'mcp.json'} 文件不存在"


def test_a_half_wired_hooks_block_names_the_missing_event(tmp_path: pathlib.Path) -> None:
    settings = tmp_path / ".qoder-cn" / "settings.json"
    write_json(settings, owned("SessionStart", "qoder"))

    found = host(tmp_path, "qoder")

    assert detail(found, "brief") == f"{settings} 里已配置 SessionStart"
    assert detail(found, "checkpoint") == f"{settings} 里没有 PreCompact"


def test_a_hook_written_for_another_harness_does_not_count(tmp_path: pathlib.Path) -> None:
    write_json(tmp_path / ".qoder-cn" / "settings.json", owned("SessionStart", "claude"))

    found = host(tmp_path, "qoder")

    # Present, wired, but tagged for another host: it would never run Qoder's brief.
    assert found.present is True
    assert detail(found, "brief").endswith("里没有 SessionStart")


def test_zcode_reads_nested_events_and_honors_the_enabled_switch(tmp_path: pathlib.Path) -> None:
    config = tmp_path / ".zcode" / "cli" / "config.json"
    nested = {"enabled": True, "events": owned("SessionStart", "zcode")["hooks"]}
    write_json(config, {"hooks": nested, "basicMemory": {"primaryProject": "main"}})
    write_json(tmp_path / ".agents" / "mcp.json", mcp_table())

    enabled = host(tmp_path, "zcode")
    assert [(key, supported, ready) for key, supported, ready in pieces(enabled)] == [
        ("brief", True, True),
        # ZCode fires no PreCompact event at all.
        ("checkpoint", False, False),
        ("mcp", True, True),
        ("skills", True, False),
        ("pin", True, True),
    ]

    # The turn-record hook is not a capability; its entry must not confuse the count.
    with_stop = {
        **nested,
        "events": {
            **nested["events"],
            "Stop": [{"hooks": [{"command": "bm hook stop --harness zcode"}]}],
        },
    }
    write_json(config, {"hooks": with_stop, "basicMemory": {"primaryProject": "main"}})
    assert [(key, ready) for key, _, ready in pieces(host(tmp_path, "zcode"))] == [
        ("brief", True),
        ("checkpoint", False),
        ("mcp", True),
        ("skills", False),
        ("pin", True),
    ]

    # The entries are still there, but with the switch off they never fire.
    write_json(config, {"hooks": {**with_stop, "enabled": False}})
    disabled = host(tmp_path, "zcode")
    assert detail(disabled, "brief") == f"{config} 里的 hooks.enabled 为 false"


def test_grok_reads_its_toml_table_rules_and_pin(tmp_path: pathlib.Path) -> None:
    grok = tmp_path / ".grok"
    write_json(grok / "hooks" / "basic-memory.json", owned("PreCompact", "grok"))
    write_json(grok / "basic-memory.json", {"basicMemory": {"primaryProject": "main"}})
    (grok / "rules").mkdir(parents=True)
    (grok / "rules" / "basic-memory.md").write_text("# Basic Memory", encoding="utf-8")

    missing = host(tmp_path, "grok")
    assert detail(missing, "mcp") == f"{grok / 'config.toml'} 文件不存在"

    (grok / "config.toml").write_text('[mcp_servers.other]\ncommand = "x"\n', encoding="utf-8")
    assert "里没有 [mcp_servers.basic-memory]" in detail(host(tmp_path, "grok"), "mcp")

    (grok / "config.toml").write_text(
        '[mcp_servers.basic-memory]\ncommand = "uvx"\n', encoding="utf-8"
    )
    (grok / "skills" / "memory-capture").mkdir(parents=True)
    found = host(tmp_path, "grok")
    assert pieces(found) == [
        # Grok's SessionStart cannot inject a brief; global rules carry the instruction.
        ("brief", False, False),
        ("checkpoint", True, True),
        ("mcp", True, True),
        ("skills", True, True),
        ("rules", True, True),
        ("pin", True, True),
    ]


def test_trae_is_connected_by_its_mcp_entry_and_rules_alone(tmp_path: pathlib.Path) -> None:
    user = tmp_path / (
        "Library/Application Support/Trae/User" if sys.platform == "darwin" else ".config/Trae/User"
    )
    write_json(user / "mcp.json", mcp_table())

    found = host(tmp_path, "trae")
    assert found.present is True
    assert pieces(found) == [
        ("brief", False, False),
        ("checkpoint", False, False),
        ("mcp", True, True),
        ("rules", True, False),
    ]

    (tmp_path / ".trae" / "user_rules").mkdir(parents=True)
    (tmp_path / ".trae" / "user_rules" / "basic-memory.md").write_text("rules", encoding="utf-8")
    assert detail(host(tmp_path, "trae"), "rules") == "已写入 " + str(
        tmp_path / ".trae" / "user_rules" / "basic-memory.md"
    )


@pytest.mark.parametrize("wiring", ["plugin", "hooks", "neither"])
def test_claude_code_connects_through_its_plugin_or_standalone_hooks(
    tmp_path: pathlib.Path, wiring: str
) -> None:
    claude = tmp_path / ".claude"
    if wiring == "plugin":
        write_json(
            claude / "plugins" / "installed_plugins.json",
            {"version": 2, "plugins": {"other@market": [], "basic-memory@basicmachines-co": []}},
        )
    if wiring == "hooks":
        settings = owned("SessionStart", "claude")
        settings["hooks"]["PreCompact"] = owned("PreCompact", "claude")["hooks"]["PreCompact"]
        write_json(claude / "settings.json", settings)

    found = host(tmp_path, "claude", lambda name: "/usr/bin/claude" if name == "claude" else None)

    assert found.present is True
    expected = {
        # The plugin ships both hooks, so they are in place once it is installed.
        "plugin": [
            ("brief", True, True),
            ("checkpoint", True, True),
            ("mcp", True, False),
            ("pin", True, False),
            ("plugin", True, True),
        ],
        "hooks": [
            ("brief", True, True),
            ("checkpoint", True, True),
            ("mcp", True, False),
            ("pin", True, False),
            ("plugin", True, False),
        ],
        "neither": [
            ("brief", True, False),
            ("checkpoint", True, False),
            ("mcp", True, False),
            ("pin", True, False),
            ("plugin", True, False),
        ],
    }
    assert pieces(found) == expected[wiring]
    settings = claude / "settings.json"
    shipped = "由 Basic Memory 插件的 hook 提供"
    hook_details = {
        "plugin": (shipped, shipped),
        "hooks": (f"{settings} 里已配置 SessionStart", f"{settings} 里已配置 PreCompact"),
        "neither": (f"{settings} 文件不存在", f"{settings} 文件不存在"),
    }
    assert (detail(found, "brief"), detail(found, "checkpoint")) == hook_details[wiring]


def claude_on_path(name: str) -> str | None:
    return "/usr/bin/claude" if name == "claude" else None


def test_claude_code_reads_its_mcp_entry_beside_its_config_directory(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The plugin ships no MCP server. `claude mcp add` writes ~/.claude.json: the
    # user table at the top, and a server added for one project under that project.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home" / ".claude"))
    config = tmp_path / "home" / ".claude.json"
    write_json(config, {"mcpServers": {"other": {}}, "projects": {"/code/app": {}}})

    specs = {spec.key: spec for spec in host_specs(tmp_path)}
    assert specs["claude"].mcp is not None and specs["claude"].mcp.files == (config,)
    found = host(tmp_path, "claude", claude_on_path)
    assert detail(found, "mcp") == f"{config} 里没有 mcpServers.basic-memory"

    write_json(config, {"projects": {"/code/app": {"mcpServers": {"basic-memory": {}}}}})
    assert detail(host(tmp_path, "claude", claude_on_path), "mcp") == f"已登记在 {config}"

    write_json(config, {"mcpServers": {"basic-memory": {}}})
    assert detail(host(tmp_path, "claude", claude_on_path), "mcp") == f"已登记在 {config}"

    config.write_text("{ not json", encoding="utf-8")
    assert detail(host(tmp_path, "claude", claude_on_path), "mcp") == (
        f"{config} 无法读取或不是合法 JSON"
    )


def test_claude_code_and_codex_pin_their_project_in_their_own_settings(
    tmp_path: pathlib.Path,
) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    write_json(settings, {"theme": "dark"})
    found = host(tmp_path, "claude", claude_on_path)
    assert detail(found, "pin") == f"{settings} 里没有 basicMemory.primaryProject"
    assert found.pinned_project is None

    write_json(settings, {"theme": "dark", "basicMemory": {"primaryProject": "main"}})
    found = host(tmp_path, "claude", claude_on_path)
    assert detail(found, "pin") == "已 pin 到 main"
    assert found.pinned_project == "main"

    # Codex keeps the block in a Basic Memory file of its own.
    config = tmp_path / ".codex" / "basic-memory.json"
    assert detail(host(tmp_path, "codex"), "pin") == f"{config} 文件不存在"
    write_json(config, {"basicMemory": {"primaryProject": "main"}})
    found = host(tmp_path, "codex")
    assert detail(found, "pin") == "已 pin 到 main"
    assert found.pinned_project == "main"


def test_codex_finds_an_mcp_entry_declared_outside_its_plugin(tmp_path: pathlib.Path) -> None:
    # The plugin ships an MCP entry of its own; `bm install codex` users may instead
    # disable it and declare the server in Codex's own config.
    config = tmp_path / ".codex" / "config.toml"

    assert detail(host(tmp_path, "codex"), "mcp") == f"{config} 文件不存在"

    config.parent.mkdir(parents=True)
    config.write_text('[mcp_servers.other]\ncommand = "x"\n', encoding="utf-8")
    found = host(tmp_path, "codex")
    assert detail(found, "mcp") == f"{config} 里没有 [mcp_servers.basic-memory]"
    assert found.pinned_project is None

    config.write_text('[mcp_servers.basic-memory]\ncommand = "bm"\n', encoding="utf-8")
    assert detail(host(tmp_path, "codex"), "mcp") == f"已登记在 {config}"


def test_codex_plugin_is_looked_up_under_the_marketplace_its_installer_registers(
    tmp_path: pathlib.Path,
) -> None:
    # `bm install codex` runs `codex plugin add codex@basic-memory`: the marketplace
    # is the one this repository declares for Codex, not the Claude Code one.
    repository = pathlib.Path(__file__).parents[2]
    declared = json.loads(
        (repository / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8")
    )
    assert declared["name"] == host_status.CODEX_MARKETPLACE
    installed = tmp_path / ".codex" / "plugins" / "cache" / declared["name"] / "codex"

    assert detail(host(tmp_path, "codex"), "plugin") == f"{installed} 不存在"
    installed.mkdir(parents=True)
    assert detail(host(tmp_path, "codex"), "plugin") == f"已安装在 {installed}"


def test_pi_plugin_is_found_where_its_installer_puts_it(tmp_path: pathlib.Path) -> None:
    assert detail(host(tmp_path, "pi"), "plugin").endswith("不存在")
    package = tmp_path / ".pi" / "agent" / "packages" / "basic-memory" / "package.json"
    write_json(package, {"name": "basic-memory"})
    assert detail(host(tmp_path, "pi"), "plugin") == f"已安装在 {package}"


def test_an_absent_host_is_absent_until_its_directory_or_cli_appears(
    tmp_path: pathlib.Path,
) -> None:
    assert host(tmp_path, "pi").present is False
    assert host(tmp_path, "pi", lambda name: "/opt/bin/pi").present is True
    assert host(tmp_path, "pi", lambda name: None).present is False

    # Both WorkBuddy layouts count as the tool being installed.
    (tmp_path / ".workbuddy").mkdir()
    assert host(tmp_path, "workbuddy").present is True


@pytest.mark.parametrize(
    ("content", "reason"),
    [("{ not json", "无法读取或不是合法 JSON"), ("[]", "不是 JSON 对象")],
)
def test_an_unreadable_config_is_a_missing_piece_not_a_crash(
    tmp_path: pathlib.Path, content: str, reason: str
) -> None:
    settings = tmp_path / ".qoder-cn" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(content, encoding="utf-8")
    (tmp_path / ".qoder-cn" / "mcp.json").write_text(content, encoding="utf-8")

    found = host(tmp_path, "qoder")

    assert detail(found, "brief") == f"{settings} {reason}"
    assert detail(found, "checkpoint") == f"{settings} {reason}"
    assert detail(found, "pin") == f"{settings} {reason}"
    assert detail(found, "mcp") == f"{tmp_path / '.qoder-cn' / 'mcp.json'} {reason}"


def test_malformed_hook_shapes_count_as_no_hook(tmp_path: pathlib.Path) -> None:
    settings = tmp_path / ".qoder-cn" / "settings.json"
    write_json(settings, {"hooks": "not an object"})
    assert "里没有 hooks" in detail(host(tmp_path, "qoder"), "brief")

    write_json(
        settings,
        {"hooks": {"SessionStart": ["a string", {"hooks": "not a list"}, {"hooks": [1, {}]}]}},
    )
    assert "里没有 SessionStart" in detail(host(tmp_path, "qoder"), "brief")


def test_a_directory_where_a_toml_file_should_be_is_reported_unreadable(
    tmp_path: pathlib.Path,
) -> None:
    (tmp_path / ".grok" / "config.toml").mkdir(parents=True)
    assert detail(host(tmp_path, "grok"), "mcp") == f"{tmp_path / '.grok' / 'config.toml'} 无法读取"


def test_an_empty_rules_file_is_no_rules(tmp_path: pathlib.Path) -> None:
    rules = tmp_path / ".grok" / "rules" / "basic-memory.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("", encoding="utf-8")
    assert detail(host(tmp_path, "grok"), "rules") == f"{rules} 不存在"


def test_host_profile_env_vars_relocate_a_host(tmp_path: pathlib.Path, monkeypatch) -> None:
    moved = tmp_path / "elsewhere"
    monkeypatch.setenv("QODER_HOME", str(moved))
    write_json(moved / "mcp.json", mcp_table())

    specs = {spec.key: spec for spec in host_specs(tmp_path)}

    assert specs["qoder"].dirs == (moved,)
    assert specs["qoder"].mcp is not None and specs["qoder"].mcp.files == (moved / "mcp.json",)
    # A blank value selects the default layout, as it does for the host itself.
    monkeypatch.setenv("QODER_HOME", "")
    specs = {spec.key: spec for spec in host_specs(tmp_path)}
    assert specs["qoder"].dirs == (tmp_path / ".qoder-cn",)


def test_workbuddy_writes_mcp_to_both_of_its_layouts(tmp_path: pathlib.Path) -> None:
    (tmp_path / ".workbuddy").mkdir()
    write_json(tmp_path / ".workbuddy" / "mcp.json", mcp_table())
    # The overseas layout, when present, is the one the installed app writes to.
    (tmp_path / ".workbuddy-ai").mkdir()
    write_json(tmp_path / ".workbuddy-ai" / "mcp.json", mcp_table())

    specs = {spec.key: spec for spec in host_specs(tmp_path)}

    assert specs["workbuddy"].mcp is not None
    assert specs["workbuddy"].mcp.files == (
        tmp_path / ".workbuddy-ai" / "mcp.json",
        tmp_path / ".workbuddy" / "mcp.json",
    )
    assert specs["workbuddy"].pin == tmp_path / ".workbuddy-ai" / "settings.json"


def test_hook_configs_match_what_the_hook_installer_writes(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / ".workbuddy-ai").mkdir(parents=True)
    monkeypatch.setattr(pathlib.Path, "home", lambda: home)
    for name in HOST_ENV:
        monkeypatch.setenv(name, str(tmp_path / name.lower()))

    specs = {spec.key: spec for spec in host_specs(home)}

    for harness in (
        Harness.claude,
        Harness.codex,
        Harness.qoder,
        Harness.codebuddy,
        Harness.grok,
        Harness.zcode,
        Harness.workbuddy,
    ):
        hooks = specs[harness.value].hooks
        assert hooks is not None
        assert hooks.path == hook_commands._hook_config_path(harness)
        assert hooks.harness == harness.value
    # The same ownership tag decides what `bm hook remove` cleans up.
    for verb in ("session-start", "pre-compact", "stop"):
        for harness in [member.value for member in Harness] + ["nope"]:
            command = f"/usr/local/bin/bm hook {verb} --harness {harness}"
            assert bool(host_status.OWNED_HOOK_COMMAND_RE.search(command)) == bool(
                hook_commands.OWNED_HOOK_COMMAND_RE.search(command)
            ), command


def test_the_catalog_lists_every_host_the_installers_offer() -> None:
    assert [spec.key for spec in host_specs(pathlib.Path("/unused"))] == HOST_KEYS


async def add_note(
    session_maker: async_sessionmaker[AsyncSession],
    project: Project,
    file_path: str,
    *,
    agent: str | None,
    updated_at: datetime,
) -> None:
    async with db.scoped_session(session_maker) as session:
        session.add(
            Entity(
                project_id=project.id,
                title=file_path,
                note_type="note",
                permalink=file_path.removesuffix(".md"),
                file_path=file_path,
                content_type="text/markdown",
                entity_metadata={"agent": agent} if agent is not None else None,
                created_at=updated_at,
                updated_at=updated_at,
            )
        )


def envelope(event: str, source: str, moment: datetime) -> Envelope:
    return create_envelope(
        source=source,
        event=event,
        session_id=f"{event}-{source}",
        cwd="/tmp/workdir",
        project_hint="test-project",
        ts=moment.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


@pytest.mark.asyncio
async def test_status_ranks_hosts_and_attaches_their_activity(
    session_maker, test_project: Project, tmp_path: pathlib.Path
) -> None:
    wire_qoder(tmp_path)
    written = NOW - timedelta(hours=2)
    await add_note(session_maker, test_project, "notes/a.md", agent="qoder", updated_at=written)
    await add_note(
        session_maker,
        test_project,
        "notes/b.md",
        agent="qoder",
        updated_at=written - timedelta(days=1),
    )
    await add_note(session_maker, test_project, "notes/c.md", agent="trae", updated_at=written)
    started = NOW - timedelta(hours=1)
    envelopes = InboxEnvelopes(
        envelopes=(
            envelope(SESSION_STARTED, "zcode", started - timedelta(minutes=5)),
            envelope(SESSION_STARTED, "qoder", started),
            # A PreCompact checkpoint is the latest thing Grok did.
            envelope(COMPACTION_IMMINENT, "grok", started + timedelta(minutes=1)),
            envelope(COMPACTION_IMMINENT, "qoder", started - timedelta(minutes=30)),
        ),
        unreadable=(),
    )

    result = await build_host_status(
        session_maker=session_maker,
        project_name="test-project",
        now=NOW,
        envelopes=envelopes,
        home=tmp_path,
        which=nobody,
    )

    assert isinstance(result, UiHosts)
    assert result.project == "test-project"
    assert result.generated_at == NOW
    assert result.home == str(tmp_path)
    # Connected first; the catalog order otherwise holds.
    assert [item.key for item in result.hosts] == HOST_KEYS
    qoder, _, _, grok, zcode, trae, *_ = result.hosts
    assert qoder.status == "connected"
    assert qoder.present is True
    assert qoder.pinned_project == "main"
    assert qoder.notes == 2
    assert qoder.last_write_at == written
    assert qoder.last_event_at == started
    assert qoder.installer == "bm install qoder --project test-project"
    assert grok.last_event_at == started + timedelta(minutes=1)
    assert grok.notes == 0 and grok.last_write_at is None
    assert zcode.last_event_at == started - timedelta(minutes=5)
    assert trae.notes == 1 and trae.last_event_at is None
    assert trae.installer == "bm install trae --project test-project"
    # Nothing is wired for Trae in this home, so it is not connected.
    assert trae.status == "none"
    assert result.hosts[-1].installer == "bm install pi"


@pytest.mark.asyncio
async def test_status_calls_a_host_partial_while_pieces_are_missing(
    session_maker, test_project: Project, tmp_path: pathlib.Path
) -> None:
    write_json(tmp_path / ".codebuddy" / "mcp.json", mcp_table())

    result = await build_host_status(
        session_maker=session_maker,
        project_name="test-project",
        now=NOW,
        envelopes=InboxEnvelopes(envelopes=(), unreadable=()),
        home=tmp_path,
        which=nobody,
    )

    assert isinstance(result, UiHosts)
    assert [item.status for item in result.hosts] == [
        "partial",
        *["none"] * (len(HOST_KEYS) - 1),
    ]
    assert result.hosts[0].key == "codebuddy"


@pytest.mark.asyncio
async def test_status_of_an_unknown_project_names_it(session_maker, tmp_path: pathlib.Path) -> None:
    result = await build_host_status(
        session_maker=session_maker,
        project_name="nope",
        now=NOW,
        envelopes=InboxEnvelopes(envelopes=(), unreadable=()),
        home=tmp_path,
        which=nobody,
    )

    assert result == ProjectNotFound("nope")


@pytest.mark.asyncio
async def test_status_rejects_a_naive_now(session_maker, tmp_path: pathlib.Path) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await build_host_status(
            session_maker=session_maker,
            project_name="test-project",
            now=datetime(2026, 12, 18, 9, 30),
            envelopes=InboxEnvelopes(envelopes=(), unreadable=()),
            home=tmp_path,
            which=nobody,
        )


@pytest.mark.asyncio
async def test_status_reports_recent_hook_runs_with_distinguished_outcomes(
    session_maker, test_project: Project, tmp_path: pathlib.Path
) -> None:
    raw_runs = [
        {
            "verb": "session-start",
            "harness": "zcode",
            "started": "2026-12-23T01:00:00+00:00",
            "finished": "2026-12-23T01:00:01+00:00",
            "duration_s": 1.12,
            "status": "ok",
        },
        {
            "verb": "user-prompt-submit",
            "harness": "zcode",
            "started": "2026-12-23T01:01:00+00:00",
            "finished": "2026-12-23T01:01:01+00:00",
            "duration_s": 0.92,
            "status": "no_hit",
        },
        {
            "verb": "session-start",
            "started": "2026-12-23T01:02:00+00:00",
            "finished": None,
            "status": "unfinished",
        },
        {
            "verb": "stop",
            "started": "not-a-timestamp",
            "finished": None,
            "status": None,
            "duration_s": "bad",
        },
    ]

    result = await build_host_status(
        session_maker=session_maker,
        project_name="test-project",
        now=NOW,
        envelopes=InboxEnvelopes(envelopes=(), unreadable=()),
        home=tmp_path,
        which=nobody,
        hook_runs=raw_runs,
    )

    assert isinstance(result, UiHosts)
    # Newest first so the operator sees the latest run at the top.
    assert [(r.verb, r.harness, r.status, r.duration_s) for r in result.hook_runs] == [
        ("stop", None, "unknown", None),
        ("session-start", None, "unfinished", None),
        ("user-prompt-submit", "zcode", "no_hit", 0.92),
        ("session-start", "zcode", "ok", 1.12),
    ]
    assert result.hook_runs[0].started is None
    assert result.hook_runs[-1].started == datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
