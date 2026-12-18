"""Unit tests for the inbox WAL: atomicity, ordering, retention."""

import os
import stat
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from basic_memory.hooks import _uuid7, inbox
from basic_memory.hooks.envelope import SESSION_STARTED, create_envelope


def _envelope(session_id: str = "s-1"):
    return create_envelope(
        source="claude-code",
        event=SESSION_STARTED,
        session_id=session_id,
        cwd="/tmp/workdir",
        project_hint="demo",
    )


def test_write_envelope_is_atomic_and_named_by_id(bm_home: Path) -> None:
    envelope = _envelope()

    path = inbox.write_envelope(envelope)

    assert path == bm_home / "inbox" / f"{envelope.id}.json"
    assert path.is_file()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_write_envelope_uses_private_permissions(bm_home: Path) -> None:
    # The WAL holds cwd/project/session/model trace, so the state dir, inbox, and
    # envelope files must be owner-only — the hook may create ~/.basic-memory
    # before config init would lock it down.
    path = inbox.write_envelope(_envelope())

    assert stat.S_IMODE(bm_home.stat().st_mode) == 0o700  # state root
    assert stat.S_IMODE((bm_home / "inbox").stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # tmp + rename leaves no stragglers behind
    assert list(path.parent.glob("*.tmp")) == []


def test_list_envelopes_sorts_by_filename(bm_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base_ns = time.time_ns()
    paths = []
    # Write out of wall-clock order to prove the listing sorts by name alone.
    for offset_ms in (5, 1, 9):
        monkeypatch.setattr(_uuid7.time, "time_ns", lambda ns=base_ns + offset_ms * 1_000_000: ns)
        paths.append(inbox.write_envelope(_envelope()))

    listed = inbox.list_envelopes()

    assert listed == sorted(paths)


def test_list_envelopes_ignores_processed_and_non_json(bm_home: Path) -> None:
    kept = inbox.write_envelope(_envelope())
    inbox.mark_processed(inbox.write_envelope(_envelope(session_id="s-2")))
    (bm_home / "inbox" / "notes.txt").write_text("not an envelope", encoding="utf-8")

    assert inbox.list_envelopes() == [kept]


def test_list_envelopes_handles_missing_inbox(bm_home: Path) -> None:
    assert inbox.list_envelopes() == []


def test_mark_processed_moves_into_processed_dir(bm_home: Path) -> None:
    path = inbox.write_envelope(_envelope())

    destination = inbox.mark_processed(path)

    assert not path.exists()
    assert destination == bm_home / "inbox" / "processed" / path.name
    assert destination.is_file()


def _write_processed_with_age(days_old: int) -> Path:
    """Plant a processed envelope whose uuid7 filename encodes a capture age."""
    captured = datetime.now(timezone.utc) - timedelta(days=days_old)
    captured_ms = int(captured.timestamp() * 1000)
    value = (captured_ms & 0xFFFF_FFFF_FFFF) << 80
    value |= 0x7 << 76
    value |= 0b10 << 62
    file_id = uuid.UUID(int=value)
    directory = inbox.processed_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{file_id}.json"
    path.write_text("{}", encoding="utf-8")
    return path


def test_prune_processed_removes_only_expired_envelopes(bm_home: Path) -> None:
    old = _write_processed_with_age(days_old=45)
    fresh = _write_processed_with_age(days_old=5)

    removed = inbox.prune_processed(older_than_days=30)

    assert removed == 1
    assert not old.exists()
    assert fresh.exists()


def test_prune_processed_never_deletes_non_uuid_files(bm_home: Path) -> None:
    directory = inbox.processed_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stray = directory / "not-a-uuid.json"
    stray.write_text("{}", encoding="utf-8")

    assert inbox.prune_processed(older_than_days=0) == 0
    assert stray.exists()


def test_prune_processed_never_deletes_non_v7_uuid_files(bm_home: Path) -> None:
    """A parseable but non-v7 UUID name has no capture time — never age it out.

    A blind 80-bit shift of a v4 UUID yields a garbage timestamp that could
    fall before any cutoff; retention must not act on data it can't date.
    """
    directory = inbox.processed_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stray = directory / f"{uuid.uuid4()}.json"
    stray.write_text("{}", encoding="utf-8")

    assert inbox.prune_processed(older_than_days=0) == 0
    assert stray.exists()


def test_mark_processed_tolerates_already_retired_envelope(bm_home: Path) -> None:
    """Regression: a concurrent sweep that already moved the envelope must not crash.

    Two flushes can retire the same envelope; the loser sees a missing source but
    the destination already present, and returns it instead of aborting midway.
    """
    path = inbox.write_envelope(_envelope())

    first = inbox.mark_processed(path)
    second = inbox.mark_processed(path)

    assert first == second
    assert second.exists()


def test_mark_processed_reraises_when_source_and_dest_missing(bm_home: Path) -> None:
    """A genuinely missing envelope (no source, no destination) is a real error."""
    inbox.inbox_dir().mkdir(parents=True, exist_ok=True)
    missing = inbox.inbox_dir() / f"{uuid.uuid4()}.json"

    with pytest.raises(FileNotFoundError):
        inbox.mark_processed(missing)


def test_prune_processed_handles_missing_dir(bm_home: Path) -> None:
    assert inbox.prune_processed() == 0


def test_flush_marker_roundtrip(bm_home: Path) -> None:
    assert inbox.last_flush() is None

    inbox.record_flush(ts="2026-07-15T10:00:00+00:00")

    assert inbox.last_flush() == "2026-07-15T10:00:00+00:00"


def test_record_flush_defaults_to_now(bm_home: Path) -> None:
    inbox.record_flush()

    stamp = inbox.last_flush()
    assert stamp is not None and stamp.startswith("20")


def test_read_envelopes_reads_pending_then_processed_in_capture_order(
    bm_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # uuid7 names order by millisecond and then by random bits: pin the clock a
    # step apart per write, or two writes landing in one millisecond could swap.
    base_ns = time.time_ns()
    written = []
    for offset_ms, session_id in ((1, "s-1"), (2, "s-2"), (3, "s-3")):
        monkeypatch.setattr(_uuid7.time, "time_ns", lambda ns=base_ns + offset_ms * 1_000_000: ns)
        path = inbox.write_envelope(_envelope(session_id=session_id))
        written.append(path)
        if session_id == "s-2":
            inbox.mark_processed(path)
    first, second, third = written

    read = inbox.read_envelopes()

    assert [envelope.id for envelope in read.envelopes] == [first.stem, third.stem, second.stem]
    assert read.unreadable == ()


def test_read_envelopes_reports_junk_and_skips_stragglers(bm_home: Path) -> None:
    kept = inbox.write_envelope(_envelope())
    # A crash mid-write leaves a tmp straggler that is never an envelope.
    (bm_home / "inbox" / "crash.json.tmp").write_text("{", encoding="utf-8")
    processed = inbox.processed_dir()
    processed.mkdir(parents=True)
    corrupt = processed / "corrupt.json"
    corrupt.write_text("{ not json", encoding="utf-8")
    # A newer envelope_version is a forward-compat signal, not a readable envelope.
    future = processed / "future.json"
    future.write_text('{"envelope_version": 99}', encoding="utf-8")

    read = inbox.read_envelopes()

    assert [envelope.id for envelope in read.envelopes] == [kept.stem]
    assert read.unreadable == (corrupt, future)


def test_read_envelopes_handles_missing_inbox(bm_home: Path) -> None:
    assert inbox.read_envelopes() == inbox.InboxEnvelopes(envelopes=(), unreadable=())
