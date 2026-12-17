"""codebuddy Build hook stdin adapter.

Speaks the Claude Code hook wire format (snake_case session_id, transcript_path,
cwd, hook_event_name, source/trigger), with any camelCase aliases tolerated.
"""

from __future__ import annotations

from basic_memory.hooks.adapters.base import HarnessAdapter, HookPayload, NormalizedHookEvent

SOURCE = "codebuddy"


def normalize(event: str, payload: HookPayload) -> NormalizedHookEvent:
    """Normalize a codebuddy hook payload into the shared event shape."""
    trigger = payload.get("trigger") or payload.get("source")
    return NormalizedHookEvent(
        source=SOURCE,
        event=event,
        session_id=str(payload.get("session_id") or payload.get("sessionId") or ""),
        turn_id=None,
        cwd=str(payload.get("cwd") or ""),
        transcript_path=str(payload.get("transcript_path") or payload.get("transcriptPath") or ""),
        trigger=str(trigger) if trigger else None,
        model=None,
    )


ADAPTER = HarnessAdapter(source=SOURCE, normalize=normalize)
