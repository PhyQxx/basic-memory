"""``bm recall``: ask the shared memory a question from the terminal.

The Gemini desktop app, the session brief and the console each read memory their
own way; this command is the shell's turn. It searches the project the way the
console's search page does, then renders what matters about each hit: the title
and — for capture notes — the Status block the next session actually reads.
Decisions and tasks matching the keywords come first, because "what did we
decide" is what a person at a shell is usually after.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Optional

import typer

from basic_memory.cli.app import app
from basic_memory.cli.commands.command_utils import run_with_cleanup
from basic_memory.cli.container import get_container

# One line per shown Status field; the rest lives in the note.
STATUS_FIELD_CHARS = 100


@app.command()
def recall(
    query: Annotated[str, typer.Argument(help="Keywords to search the memory for.")],
    project: Annotated[
        Optional[str], typer.Option(help="Project to search. Defaults to the default project.")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=20, help="Max notes to show.")] = 5,
) -> None:
    """Search the shared memory and show where things stand.

    Decisions and tasks matching the keywords come first; capture notes follow
    with their Status block (现状 / 下一步 / 未定).
    """
    config = get_container().config
    if project is not None and project not in config.projects:
        raise typer.BadParameter(f"Project '{project}' is not configured", param_hint="'--project'")
    resolved = project or config.default_project
    if resolved is None or resolved not in config.projects:
        available = ", ".join(sorted(config.projects)) or "none configured"
        raise typer.BadParameter(
            f"No project to search: pass --project, or run 'bm project default <name>'. "
            f"Configured projects: {available}.",
            param_hint="'--project'",
        )

    rows = run_with_cleanup(
        _recall_notes(config=config, project=resolved, query=query, limit=limit)
    )
    if not rows:
        typer.echo("没有命中的记忆。换个说法再试，或在控制台的搜索页查全文。")
        return

    for i, row in enumerate(rows, 1):
        typer.echo(f"{i}. {row['title']}")
        ref = row.get("permalink") or row.get("file_path") or ""
        if ref:
            typer.echo(f"   {ref}")
        for field in ("现状", "下一步", "未定"):
            value = row["status"].get(field)
            if value:
                typer.echo(f"   {field}: {_clip(value, STATUS_FIELD_CHARS)}")


async def _recall_notes(*, config, project: str, query: str, limit: int) -> list[dict[str, Any]]:
    """Two keyword searches — decisions/tasks first, then everything — merged and
    hydrated, each row carrying its parsed Status block."""
    from basic_memory import db
    from basic_memory.hooks.recall import search_notes, status_fields

    _, session_maker = await db.get_or_create_db(config.database_path)

    async def run(**search: Any) -> list[dict[str, Any]]:
        result = await search_notes(
            session_maker=session_maker,
            app_config=config,
            project=project,
            text=query,
            **search,
        )
        return result["results"]

    typed, general = await asyncio.gather(
        run(note_types=["decision", "task"]),
        run(note_types=[]),
    )

    # Priority: matching decisions/tasks, then other hits that carry a Status block
    # (someone's current thread state beats an arbitrary note), then the rest —
    # same note never shown twice.
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for tier in (typed, general):
        for row in tier:
            if row["external_id"] in seen:
                continue
            row["status"] = status_fields(row.get("content"))
            seen.add(row["external_id"])
            rows.append(row)

    typed_ids = {row["external_id"] for row in typed}
    rows.sort(key=lambda row: (row["external_id"] not in typed_ids, not row["status"]))
    return rows[:limit]


def _clip(value: str, limit: int) -> str:
    compact = " ".join(value.split())
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"
