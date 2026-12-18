"""Home-page summary for the local console.

One project's last two weeks by local calendar day: notes written, harness
sessions that started against the project (the console calls them "shares"), the
storage split by the harness that wrote each note, and the most recent changes.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.hooks.envelope import SESSION_STARTED, Envelope
from basic_memory.hooks.inbox import InboxEnvelopes
from basic_memory.repository import note_activity
from basic_memory.repository.project_repository import ProjectRepository
from basic_memory.schemas.ui import (
    ActivityItem,
    DayCount,
    SourceCount,
    StorageSummary,
    TodaySummary,
    UiSummary,
)

SUMMARY_DAYS = 14
RECENT_ACTIVITY_LIMIT = 8

# created_at and updated_at default to separate datetime.now() calls, so even a
# note nobody edited lands microseconds apart. Anything closer than this is a
# creation, not an edit.
CREATED_WITHIN = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class ProjectNotFound:
    """No project has the requested name."""

    name: str


type ActivitySummaryResult = UiSummary | ProjectNotFound


def _count_by_day(days: tuple[date, ...], local_days: Iterable[date]) -> list[DayCount]:
    """Count one per local day, oldest first; days outside ``days`` are dropped."""
    counts = dict.fromkeys(days, 0)
    for local_day in local_days:
        if local_day in counts:
            counts[local_day] += 1
    return [DayCount(day=day, count=count) for day, count in counts.items()]


def _names_project(envelope: Envelope, project_names: frozenset[str]) -> bool:
    """Whether a session-started envelope was captured against this project."""
    return (
        envelope.event == SESSION_STARTED
        and envelope.project_hint.strip().casefold() in project_names
    )


async def build_activity_summary(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project_name: str,
    now: datetime,
    envelopes: InboxEnvelopes,
) -> ActivitySummaryResult:
    """Summarize ``project_name`` as of the aware local time ``now``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware: the summary groups by local calendar day")

    today = now.date()
    days = tuple(today - timedelta(days=ago) for ago in reversed(range(SUMMARY_DAYS)))
    since = datetime.combine(days[0], time.min, tzinfo=now.tzinfo)

    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        # The scoped session commits and expires the row on exit; copy what the
        # envelope matching needs while the row is still attached.
        project_names = frozenset({project.name.casefold(), project.permalink.casefold()})
        activity = await note_activity.note_activity_by_type_and_agent(session, project.id)
        changed = await note_activity.changed_notes_since(session, project.id, since=since)

    local_zone: tzinfo = now.tzinfo

    # A note counts on the day it was created and again on the day it was last edited.
    notes_by_day = _count_by_day(
        days,
        (
            local_day
            for note in changed
            for local_day in {
                note.created_at.astimezone(local_zone).date(),
                note.updated_at.astimezone(local_zone).date(),
            }
        ),
    )
    shares = [
        envelope for envelope in envelopes.envelopes if _names_project(envelope, project_names)
    ]
    shares_by_day = _count_by_day(
        days,
        (datetime.fromisoformat(envelope.ts).astimezone(local_zone).date() for envelope in shares),
    )

    by_source = note_activity.by_source(activity)
    total_sessions = sum(
        row.notes for row in activity if note_activity.is_session_note(row.note_type)
    )

    # ``changed`` arrives newest first.
    recent_activity = [
        ActivityItem(
            external_id=note.external_id,
            title=note.title,
            note_type=note.note_type,
            source=note_activity.note_source(note.note_type, note.agent),
            action="created" if note.updated_at - note.created_at < CREATED_WITHIN else "updated",
            file_path=note.file_path,
            at=note.updated_at,
        )
        for note in changed[:RECENT_ACTIVITY_LIMIT]
    ]

    today_notes, yesterday_notes = notes_by_day[-1].count, notes_by_day[-2].count
    return UiSummary(
        project=project_name,
        generated_at=now,
        notes_by_day=notes_by_day,
        shares_by_day=shares_by_day,
        today=TodaySummary(
            notes_written=today_notes,
            delta_vs_yesterday=today_notes - yesterday_notes,
            shares=shares_by_day[-1].count,
            shares_total=len(shares),
        ),
        storage=StorageSummary(
            total_notes=sum(item.notes for item in by_source),
            total_sessions=total_sessions,
            by_source=[SourceCount(source=item.source, notes=item.notes) for item in by_source],
        ),
        recent_activity=recent_activity,
        unreadable_envelopes=len(envelopes.unreadable),
    )
