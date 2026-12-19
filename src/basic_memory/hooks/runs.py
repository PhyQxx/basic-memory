"""A small rolling record of hook verb runs, so a lost brief is visible.

A hook verb that the host kills on timeout never reaches its own error handling:
fail-open writes nothing, and the session starts with no brief and no trace — which
reads exactly like "the memory has nothing", and nobody can tell the difference.
This record is written twice per verb run: *started* at entry, *finished* with the
duration at exit. An entry stuck at started is a run the host killed; the next run
of any verb promotes it, and ``bm hook status`` shows the recent runs.

The file lives next to the envelope WAL under the per-user state directory
(``resolve_data_dir``), holds a handful of entries, and is advisory: a record that
cannot be written never fails the verb.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any

from basic_memory.hooks.inbox import resolve_data_dir

RUNS_DIR_NAME = "hooks"
RUNS_FILE_NAME = "runs.json"
# Six verbs' worth of history is more than `bm hook status` shows; the cap keeps a
# machine that runs many hosts from growing the file without bound.
MAX_RUNS = 12

# Statuses of a recorded run. "unfinished" is only ever written by promotion: the
# process that could set it is the one the host already killed.
_STATUS_OK = "ok"
_STATUS_ERROR = "error"
_STATUS_UNFINISHED = "unfinished"


def _runs_path():
    return resolve_data_dir() / RUNS_DIR_NAME / RUNS_FILE_NAME


def _load() -> list[dict[str, Any]]:
    try:
        entries = json.loads(_runs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return entries if isinstance(entries, list) else []


def _save(entries: list[dict[str, Any]]) -> None:
    path = _runs_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write-and-replace: a concurrent verb of another host then sees either the
        # old list or the new one, never a torn file.
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(entries[-MAX_RUNS:], ensure_ascii=False, indent=1), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError:
        pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_start(verb: str) -> None:
    """Record that ``verb`` began, promoting a previous run the host killed."""
    entries = _load()
    if entries and entries[-1].get("finished") is None:
        killed = entries[-1]
        killed["status"] = _STATUS_UNFINISHED
        # The only reader in front of a terminal is the next hook run's operator;
        # stderr is the one channel that never lands in session context.
        print(
            f"basic-memory: the previous `bm hook {killed.get('verb', '?')}` never "
            "finished — the host likely timed it out. Recent runs: `bm hook status`.",
            file=sys.stderr,
        )
    entries.append({"verb": verb, "started": _now_iso(), "finished": None, "status": None})
    _save(entries)


def record_finish(verb: str, started_monotonic: float, *, ok: bool) -> None:
    """Complete the entry ``record_start`` opened for this run."""
    entries = _load()
    for entry in reversed(entries):
        if entry.get("verb") == verb and entry.get("finished") is None:
            entry["finished"] = _now_iso()
            entry["duration_s"] = round(time.monotonic() - started_monotonic, 2)
            entry["status"] = _STATUS_OK if ok else _STATUS_ERROR
            _save(entries)
            return


def recent_runs(limit: int = 5) -> list[dict[str, Any]]:
    """The last ``limit`` recorded runs, oldest first, for `bm hook status`."""
    return _load()[-limit:]
