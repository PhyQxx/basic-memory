"""Tests for the rolling record of hook verb runs (``hooks/runs``)."""

import json

import pytest

from basic_memory.hooks import runs


@pytest.fixture(autouse=True)
def runs_dir(monkeypatch: pytest.MonkeyPatch, tmp_path) -> object:
    """A throwaway state directory, so tests never touch the real runs record."""
    monkeypatch.setattr(runs, "_runs_path", lambda: tmp_path / "hooks" / "runs.json")
    return tmp_path / "hooks"


def test_a_finished_run_records_its_duration_and_status() -> None:
    import time

    started = time.monotonic()
    runs.record_start("session-start")
    runs.record_finish("session-start", started, ok=True)

    (entry,) = runs.recent_runs()
    assert entry["verb"] == "session-start"
    assert entry["status"] == "ok"
    assert isinstance(entry["duration_s"], float)
    assert entry["finished"] is not None


def test_a_failing_run_is_recorded_as_an_error() -> None:
    import time

    started = time.monotonic()
    runs.record_start("pre-compact")
    runs.record_finish("pre-compact", started, ok=False)

    (entry,) = runs.recent_runs()
    assert entry["status"] == "error"


def test_a_run_stuck_at_started_is_promoted_by_the_next_run(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """The host kills a timed-out run mid-flight; only the next run can say so."""
    started = runs._load()
    started.append(
        {"verb": "session-start", "started": "2026-12-20T00:00:00+00:00", "finished": None}
    )
    runs._save(started)

    runs.record_start("stop")

    # The promotion is the one trace a lost brief leaves, and it goes to stderr:
    # the one channel that never lands in session context.
    err = capsys.readouterr().err
    assert "never finished" in err
    assert "session-start" in err

    promoted, fresh = runs.recent_runs()
    assert promoted["status"] == "unfinished"
    assert promoted["finished"] is None
    assert fresh["verb"] == "stop"


def test_a_finished_entry_is_not_promoted(capsys) -> None:
    runs.record_start("session-start")
    runs.record_finish("session-start", 0.0, ok=True)
    runs.record_start("stop")

    assert capsys.readouterr().err == ""
    first, second = runs.recent_runs()
    assert first["status"] == "ok"
    assert second["status"] is None


def test_the_record_caps_its_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "MAX_RUNS", 3)
    for _ in range(5):
        runs.record_start("stop")
        runs.record_finish("stop", 0.0, ok=True)

    assert len(runs.recent_runs()) == 3


def test_a_corrupt_or_missing_record_reads_as_empty() -> None:
    # Missing: nothing recorded yet.
    assert runs.recent_runs() == []

    # Corrupt: the file cannot be parsed; the record starts over rather than failing.
    runs._runs_path().parent.mkdir(parents=True, exist_ok=True)
    runs._runs_path().write_text("{not json", encoding="utf-8")
    assert runs.recent_runs() == []
    runs.record_start("stop")
    assert len(runs.recent_runs()) == 1


def test_a_finish_without_a_matching_start_changes_nothing() -> None:
    """A finish whose started entry is gone (capped away, another host's file) is a no-op."""
    runs.record_start("stop")
    runs.record_finish("session-start", 0.0, ok=True)  # a different verb: nothing matches

    (entry,) = runs.recent_runs()
    assert entry["verb"] == "stop"
    assert entry["finished"] is None


def test_an_unwritable_record_never_fails_the_verb(monkeypatch: pytest.MonkeyPatch) -> None:
    """The record is advisory: a read-only home must not break a hook verb."""
    runs.record_start("stop")

    def refuse_write(self, data, *, encoding="utf-8"):
        raise OSError("read-only")

    monkeypatch.setattr(type(runs._runs_path()), "write_text", refuse_write)
    runs.record_finish("stop", 0.0, ok=True)  # must not raise

    # The started entry survived the failed finish.
    (entry,) = json.loads(runs._runs_path().read_text(encoding="utf-8"))
    assert entry["finished"] is None


def test_run_records_harness_and_distinguishes_no_hit_from_ok() -> None:
    import time

    started = time.monotonic()
    runs.record_start("user-prompt-submit", harness="zcode")
    runs.record_finish("user-prompt-submit", started, ok=True, hit=False, harness="zcode")

    (entry,) = runs.recent_runs()
    assert entry["verb"] == "user-prompt-submit"
    assert entry["harness"] == "zcode"
    assert entry["status"] == "no_hit"
    assert isinstance(entry["duration_s"], float)
    assert runs.classify_run_status(entry) == "no_hit"


def test_classify_run_status_covers_all_outcomes_and_unknown() -> None:
    assert (
        runs.classify_run_status({"status": "ok", "finished": "2026-12-23T01:00:00+00:00"}) == "ok"
    )
    assert (
        runs.classify_run_status({"status": "no_hit", "finished": "2026-12-23T01:00:00+00:00"})
        == "no_hit"
    )
    assert (
        runs.classify_run_status({"status": "error", "finished": "2026-12-23T01:00:00+00:00"})
        == "error"
    )
    assert runs.classify_run_status({"status": "unfinished", "finished": None}) == "unfinished"
    # An in-flight / never-promoted entry or a legacy/corrupt status cannot be judged conclusively.
    assert runs.classify_run_status({"status": None, "finished": None}) == "unknown"
    assert runs.classify_run_status({"status": "mystery"}) == "unknown"
    assert runs.classify_run_status({}) == "unknown"
