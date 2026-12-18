"""Tests for the console's home-page summary."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.hooks.envelope import (
    COMPACTION_IMMINENT,
    SESSION_STARTED,
    Envelope,
    create_envelope,
)
from basic_memory.hooks.inbox import InboxEnvelopes
from basic_memory.models import Entity, Project
from basic_memory.schemas.ui import SourceCount, UiSummary
from basic_memory.services.activity_summary import (
    SUMMARY_DAYS,
    ProjectNotFound,
    build_activity_summary,
)

ZONE = datetime.now().astimezone().tzinfo
NOW = datetime(2026, 12, 17, 18, 42, tzinfo=ZONE)


def days_ago(offset: int, hour: int = 12) -> datetime:
    """A local time ``offset`` days before NOW."""
    return (NOW - timedelta(days=offset)).replace(hour=hour, minute=0, second=0, microsecond=0)


async def add_note(
    session_maker: async_sessionmaker[AsyncSession],
    project: Project,
    file_path: str,
    *,
    note_type: str,
    agent: str | None,
    created_at: datetime,
    updated_at: datetime,
) -> None:
    async with db.scoped_session(session_maker) as session:
        session.add(
            Entity(
                project_id=project.id,
                title=file_path,
                note_type=note_type,
                permalink=file_path.removesuffix(".md"),
                file_path=file_path,
                content_type="text/markdown",
                entity_metadata={"agent": agent} if agent is not None else None,
                created_at=created_at,
                updated_at=updated_at,
            )
        )


def envelope(event: str, source: str, project_hint: str, moment: datetime) -> Envelope:
    return create_envelope(
        source=source,
        event=event,
        session_id=f"{event}-{source}",
        cwd="/tmp/workdir",
        project_hint=project_hint,
        ts=moment.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def no_envelopes() -> InboxEnvelopes:
    return InboxEnvelopes(envelopes=(), unreadable=())


@pytest.mark.asyncio
async def test_summary_groups_notes_and_shares_by_local_day(
    session_maker, test_project: Project
) -> None:
    await add_note(
        session_maker,
        test_project,
        "sessions/today.md",
        note_type="qoder_session",
        agent="qoder",
        created_at=days_ago(0, 9),
        updated_at=days_ago(0, 9),
    )
    # Created days ago and edited today: it counts on both days.
    await add_note(
        session_maker,
        test_project,
        "decisions/edited.md",
        note_type="decision",
        agent="qoder",
        created_at=days_ago(3),
        updated_at=days_ago(0, 15),
    )
    await add_note(
        session_maker,
        test_project,
        "sessions/yesterday.md",
        note_type="zcode_session",
        agent=None,
        created_at=days_ago(1),
        updated_at=days_ago(1),
    )
    # Outside the window: it shows in the totals only.
    await add_note(
        session_maker,
        test_project,
        "notes/old.md",
        note_type="note",
        agent=None,
        created_at=days_ago(20),
        updated_at=days_ago(20),
    )

    envelopes = InboxEnvelopes(
        envelopes=(
            envelope(SESSION_STARTED, "qoder", "test-project", days_ago(0, 11)),
            # The hint matches the permalink, case-insensitively.
            envelope(SESSION_STARTED, "codebuddy", "Test-Project", days_ago(2)),
            envelope(SESSION_STARTED, "qoder", "other-project", days_ago(0)),
            # Only a session start counts as a share.
            envelope(COMPACTION_IMMINENT, "qoder", "test-project", days_ago(0)),
        ),
        unreadable=(),
    )

    summary = await build_activity_summary(
        session_maker=session_maker, project_name="test-project", now=NOW, envelopes=envelopes
    )
    assert isinstance(summary, UiSummary)

    assert summary.project == "test-project"
    assert summary.generated_at == NOW
    charted_days = [count.day for count in summary.notes_by_day]
    assert len(charted_days) == SUMMARY_DAYS
    assert charted_days[0] == NOW.date() - timedelta(days=SUMMARY_DAYS - 1)
    assert charted_days[-1] == NOW.date()
    # oldest → today: edited.md's creation three days ago, nothing, yesterday.md, two today
    assert [count.count for count in summary.notes_by_day][-4:] == [1, 0, 1, 2]
    assert [count.count for count in summary.shares_by_day][-4:] == [0, 1, 0, 1]

    assert summary.today.notes_written == 2
    assert summary.today.delta_vs_yesterday == 1
    assert summary.today.shares == 1
    assert summary.today.shares_total == 2

    assert summary.storage.total_notes == 4
    assert summary.storage.total_sessions == 2
    # Most notes first; the note that names no harness last.
    assert summary.storage.by_source == [
        SourceCount(source="qoder", notes=2),
        SourceCount(source="zcode", notes=1),
        SourceCount(source=None, notes=1),
    ]

    # Newest change first; the note outside the window is not listed.
    assert [(item.file_path, item.action) for item in summary.recent_activity] == [
        ("decisions/edited.md", "updated"),
        ("sessions/today.md", "created"),
        ("sessions/yesterday.md", "created"),
    ]
    assert summary.recent_activity[0].source == "qoder"
    assert summary.recent_activity[0].at == days_ago(0, 15)
    assert summary.unreadable_envelopes == 0


@pytest.mark.asyncio
async def test_summary_of_a_project_with_no_notes(session_maker, test_project: Project) -> None:
    unreadable = (Path("future.json"),)

    summary = await build_activity_summary(
        session_maker=session_maker,
        project_name="test-project",
        now=NOW,
        envelopes=InboxEnvelopes(envelopes=(), unreadable=unreadable),
    )
    assert isinstance(summary, UiSummary)

    assert len(summary.notes_by_day) == SUMMARY_DAYS
    assert all(count.count == 0 for count in summary.notes_by_day)
    assert all(count.count == 0 for count in summary.shares_by_day)
    assert summary.today.notes_written == 0
    assert summary.today.delta_vs_yesterday == 0
    assert summary.today.shares_total == 0
    assert summary.storage.total_notes == 0
    assert summary.storage.by_source == []
    assert summary.recent_activity == []
    assert summary.unreadable_envelopes == 1


@pytest.mark.asyncio
async def test_summary_of_an_unknown_project_names_it(session_maker) -> None:
    result = await build_activity_summary(
        session_maker=session_maker, project_name="nope", now=NOW, envelopes=no_envelopes()
    )

    assert result == ProjectNotFound("nope")


@pytest.mark.asyncio
async def test_summary_rejects_a_naive_now(session_maker) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await build_activity_summary(
            session_maker=session_maker,
            project_name="test-project",
            now=datetime(2026, 12, 17, 18, 42),
            envelopes=no_envelopes(),
        )
