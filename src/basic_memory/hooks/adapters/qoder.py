"""Qoder (Qoder CN / Qoder) hook stdin adapter.

Qoder's lifecycle hooks follow the Claude Code hook wire format: one JSON
object on stdin carrying ``session_id``, ``transcript_path``, ``cwd``,
``hook_event_name`` plus a ``source`` (SessionStart) or ``trigger``
(PreCompact) cause field. Qoder stores its transcripts as Claude-style JSONL
under ``~/.qoder-cn/projects/<project>/<session>.jsonl``, so the shared
transcript parser handles them unchanged.
"""

from __future__ import annotations

from basic_memory.hooks.adapters.base import HarnessAdapter, HookPayload, NormalizedHookEvent

SOURCE = "qoder"


def normalize(event: str, payload: HookPayload) -> NormalizedHookEvent:
    """Normalize a Qoder hook payload into the shared event shape."""
    trigger = payload.get("trigger") or payload.get("source")
    return NormalizedHookEvent(
        source=SOURCE,
        event=event,
        session_id=str(payload.get("session_id") or ""),
        turn_id=None,
        cwd=str(payload.get("cwd") or ""),
        transcript_path=str(payload.get("transcript_path") or ""),
        trigger=str(trigger) if trigger else None,
        model=None,
    )


ADAPTER = HarnessAdapter(source=SOURCE, normalize=normalize)
