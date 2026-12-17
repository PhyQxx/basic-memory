"""Adapter tests against recorded harness hook payload fixtures."""

import json
from pathlib import Path

import pytest

from basic_memory.hooks.adapters import for_harness
from basic_memory.hooks.envelope import COMPACTION_IMMINENT, SESSION_STARTED
from typing import Any

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


# --- Claude Code ---


def test_claude_session_start_fixture_normalizes() -> None:
    payload = load_fixture("claude_session_start.json")

    event = for_harness("claude").normalize(SESSION_STARTED, payload)

    assert event.source == "claude-code"
    assert event.event == SESSION_STARTED
    assert event.session_id == "3f9a2b1c-4d5e-6f70-8a9b-0c1d2e3f4a5b"
    assert event.cwd == "/Users/dev/projects/demo"
    assert event.transcript_path.endswith("3f9a2b1c.jsonl")
    assert event.trigger == "startup"  # SessionStart reports its cause as `source`
    assert event.turn_id is None
    assert event.model is None


def test_claude_pre_compact_fixture_normalizes() -> None:
    payload = load_fixture("claude_pre_compact.json")

    event = for_harness("claude").normalize(COMPACTION_IMMINENT, payload)

    assert event.event == COMPACTION_IMMINENT
    assert event.trigger == "auto"
    assert event.session_id == "3f9a2b1c-4d5e-6f70-8a9b-0c1d2e3f4a5b"


def test_claude_missing_fields_normalize_to_defaults() -> None:
    event = for_harness("claude").normalize(SESSION_STARTED, {})

    assert event.session_id == ""
    assert event.cwd == ""
    assert event.transcript_path == ""
    assert event.trigger is None


# --- Codex ---


def test_codex_session_start_fixture_normalizes() -> None:
    payload = load_fixture("codex_session_start.json")

    event = for_harness("codex").normalize(SESSION_STARTED, payload)

    assert event.source == "codex"
    assert event.session_id == "0198f2b4-77aa-7bbf-9c2d-51e60a92d3c4"
    assert event.trigger == "startup"
    assert event.turn_id is None
    assert event.model is None


def test_codex_pre_compact_fixture_normalizes() -> None:
    payload = load_fixture("codex_pre_compact.json")

    event = for_harness("codex").normalize(COMPACTION_IMMINENT, payload)

    assert event.turn_id == "turn-42"
    assert event.trigger == "auto"
    assert event.model == "gpt-5.2-codex"


def test_codex_missing_fields_normalize_to_defaults() -> None:
    event = for_harness("codex").normalize(COMPACTION_IMMINENT, {})

    assert event.session_id == ""
    assert event.turn_id is None
    assert event.model is None


# --- Qoder ---


def test_qoder_session_start_fixture_normalizes() -> None:
    payload = load_fixture("qoder_session_start.json")

    event = for_harness("qoder").normalize(SESSION_STARTED, payload)

    assert event.source == "qoder"
    assert event.event == SESSION_STARTED
    assert event.session_id == "7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f"
    assert event.cwd == "/Users/dev/projects/demo"
    assert event.transcript_path.endswith("7c1d2e3f.jsonl")
    assert event.trigger == "startup"
    assert event.turn_id is None
    assert event.model is None


def test_qoder_pre_compact_fixture_normalizes() -> None:
    payload = load_fixture("qoder_pre_compact.json")

    event = for_harness("qoder").normalize(COMPACTION_IMMINENT, payload)

    assert event.source == "qoder"
    assert event.event == COMPACTION_IMMINENT
    assert event.trigger == "auto"
    assert event.session_id == "7c1d2e3f-4a5b-6c7d-8e9f-0a1b2c3d4e5f"


def test_qoder_missing_fields_normalize_to_defaults() -> None:
    event = for_harness("qoder").normalize(SESSION_STARTED, {})

    assert event.session_id == ""
    assert event.cwd == ""
    assert event.transcript_path == ""
    assert event.trigger is None


# --- Claude-format GUI hosts (CodeBuddy, Grok, ZCode, WorkBuddy) ---


@pytest.mark.parametrize("source", ["codebuddy", "grok", "zcode", "workbuddy"])
def test_claude_format_hosts_normalize_snake_case_payload(source: str) -> None:
    payload = {
        "session_id": "abc-123",
        "transcript_path": "/tmp/abc.jsonl",
        "cwd": "/Users/dev/projects/demo",
        "hook_event_name": "SessionStart",
        "source": "startup",
    }

    event = for_harness(source).normalize(SESSION_STARTED, payload)

    assert event.source == source
    assert event.session_id == "abc-123"
    assert event.cwd == "/Users/dev/projects/demo"
    assert event.transcript_path == "/tmp/abc.jsonl"
    assert event.trigger == "startup"
    assert event.turn_id is None
    assert event.model is None


def test_grok_camel_case_aliases_normalize() -> None:
    payload = {
        "sessionId": "grok-sess",
        "transcriptPath": "/tmp/grok.jsonl",
        "cwd": "/Users/dev/projects/demo",
        "trigger": "new",
    }

    event = for_harness("grok").normalize(COMPACTION_IMMINENT, payload)

    assert event.session_id == "grok-sess"
    assert event.transcript_path == "/tmp/grok.jsonl"
    assert event.trigger == "new"


@pytest.mark.parametrize("source", ["codebuddy", "grok", "zcode", "workbuddy"])
def test_claude_format_hosts_missing_fields_normalize_to_defaults(source: str) -> None:
    event = for_harness(source).normalize(SESSION_STARTED, {})

    assert event.session_id == ""
    assert event.cwd == ""
    assert event.transcript_path == ""
    assert event.trigger is None


# --- Registry ---


def test_for_harness_rejects_unknown_harness() -> None:
    with pytest.raises(ValueError, match="Unknown harness 'cursor'"):
        for_harness("cursor")
