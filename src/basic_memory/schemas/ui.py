"""Response models for the local console (`bm ui`).

The console is a read-only view of one project. These models carry what the home
page charts; nothing here is written back.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

type NoteAction = Literal["created", "updated"]


class DayCount(BaseModel):
    """How many times something happened on one local calendar day."""

    day: date
    count: int


class TodaySummary(BaseModel):
    """Today against yesterday, in the server's local timezone."""

    notes_written: int
    delta_vs_yesterday: int
    shares: int
    # Every share still on disk, not only today's. Processed envelopes are pruned
    # after the inbox retention window, so this is a lower bound on all time.
    shares_total: int


class SourceCount(BaseModel):
    """Notes attributed to one harness; ``source`` is None when a note names none."""

    source: str | None
    notes: int


class StorageSummary(BaseModel):
    total_notes: int
    total_sessions: int
    by_source: list[SourceCount]


class ActivityItem(BaseModel):
    """One recently changed note, newest first."""

    external_id: str
    title: str
    note_type: str
    source: str | None
    action: NoteAction
    file_path: str
    at: datetime


class UiSummary(BaseModel):
    """Everything the home page shows for one project."""

    project: str
    generated_at: datetime
    notes_by_day: list[DayCount]
    shares_by_day: list[DayCount]
    today: TodaySummary
    storage: StorageSummary
    recent_activity: list[ActivityItem]
    # Inbox files that are not readable envelopes (a newer envelope_version or a
    # corrupt file). They are left out of the share counts above.
    unreadable_envelopes: int


type CapabilityKey = Literal["mcp", "skills", "brief", "checkpoint", "rules", "pin", "plugin"]
type HostConnection = Literal["connected", "partial", "none"]
type HookRunStatus = Literal["ok", "no_hit", "error", "unfinished", "unknown"]


class HookRunItem(BaseModel):
    """One recorded local hook execution, distinguishing hit, no-hit, and unknown states."""

    verb: str
    harness: str | None = None
    started: datetime | None = None
    finished: datetime | None = None
    duration_s: float | None = None
    status: HookRunStatus


class HostCapability(BaseModel):
    """One thing an installer wires for a host, and whether it is in place."""

    key: CapabilityKey
    # False when the tool has no such ability at all (Trae fires no hook events).
    supported: bool
    ready: bool
    # Where it was found, or what is missing.
    detail: str


class HostStatus(BaseModel):
    """One AI tool Basic Memory can plug into, as wired on this machine."""

    key: str
    name: str
    # Whether the tool itself is on this machine.
    present: bool
    # connected: every route the installers offer is complete. partial: some
    # pieces are in place. none: nothing is.
    status: HostConnection
    capabilities: list[HostCapability]
    # The config file worth opening to repair a missing piece.
    config_path: str | None
    pinned_project: str | None
    # The latest hook event the tool fired, whatever the project.
    last_event_at: datetime | None
    # This project's notes the tool wrote.
    notes: int
    last_write_at: datetime | None
    installer: str
    wires: str


class UiHosts(BaseModel):
    """The integrations page for one project."""

    project: str
    generated_at: datetime
    # Paths are reported as they are on disk; the page shortens this prefix to "~".
    home: str
    hosts: list[HostStatus]
    # Recent local hook runs (newest first), so the operator sees latency and outcome.
    hook_runs: list[HookRunItem] = Field(default_factory=list)


class RepoCount(BaseModel):
    """Notes attributed to one repository; ``repo`` is None for legacy untagged notes."""

    repo: str | None
    notes: int


class SessionListItem(BaseModel):
    """One user note row in the paginated sessions/notes list."""

    external_id: str
    permalink: str | None
    title: str
    note_type: str
    source: str | None
    repo: str | None = None
    file_path: str
    created_at: datetime
    updated_at: datetime
    observation_count: int = 0


class UiSessionsPage(BaseModel):
    """One page of user notes for a project, narrowed by source harness, folder, and/or repo."""

    project: str
    source: str | None
    # The folder the notes are stored directly in; "" is the project root and None is no
    # folder filter.
    folder: str | None
    # The repository filter; "" selects untagged notes and None leaves every note in.
    repo: str | None = None
    repos: list[RepoCount] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int
    has_prev: bool
    has_next: bool
    items: list[SessionListItem]


class UiFolder(BaseModel):
    """One folder that holds user notes; ``parent`` is None directly under the project root."""

    path: str
    name: str
    parent: str | None
    # 1 for a top-level folder.
    depth: int
    # Notes stored directly in this folder, and in it together with every folder below it.
    notes: int
    total_notes: int


class UiFolderTree(BaseModel):
    """Every folder of user notes in a project, for the console's knowledge-base tree."""

    project: str
    total_notes: int
    # Sorted by path, which puts a folder after its parent.
    folders: list[UiFolder]


class SearchItem(BaseModel):
    """One user note hit by a keyword search."""

    external_id: str
    permalink: str | None
    title: str
    note_type: str
    source: str | None
    file_path: str
    updated_at: datetime
    # Plain text around the first matched term, with markdown markers removed.
    snippet: str


class UiSearchPage(BaseModel):
    """One page of keyword search hits among a project's user notes."""

    project: str
    query: str
    repo: str | None = None
    page: int
    page_size: int
    total: int
    total_pages: int
    has_prev: bool
    has_next: bool
    items: list[SearchItem]
    # True when the ranked hit list was cut at the console's cap: ``total`` is then a floor.
    truncated: bool = False


class NoteObservationItem(BaseModel):
    """One categorized observation extracted from a note."""

    category: str
    content: str
    context: str | None = None
    tags: list[str] = Field(default_factory=list)


class NoteRelationItem(BaseModel):
    """One outgoing relation from a note, with target identity when resolved."""

    relation_type: str
    to_name: str
    target_external_id: str | None = None
    target_title: str | None = None
    context: str | None = None


class UiNoteDetail(BaseModel):
    """Full read-only detail view for a single user note."""

    external_id: str
    permalink: str | None
    title: str
    note_type: str
    source: str | None
    repo: str | None = None
    file_path: str
    obsidian_uri: str | None = None
    created_at: datetime
    updated_at: datetime
    body: str
    observations: list[NoteObservationItem]
    relations: list[NoteRelationItem]


class GraphNode(BaseModel):
    """One user note node in the project knowledge graph."""

    id: str
    title: str
    note_type: str
    source: str | None
    file_path: str
    degree: int


class GraphEdge(BaseModel):
    """One directed resolved relation between two graph nodes."""

    source: str
    target: str
    relation_type: str


class UiGraph(BaseModel):
    """Capped knowledge graph projection for one project."""

    project: str
    total_nodes: int
    total_edges: int
    truncated: bool
    nodes: list[GraphNode]
    edges: list[GraphEdge]
