"""Read-only note activity for the local console.

Counts follow recent-activity search's ownership rule: a page the wiki projector
generated (``index.md`` / ``log.md`` carrying its stamps) is not a user note, so
its churn must not make a project look active.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import ColumnElement, and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from basic_memory.models import Entity, NoteContent, Observation, Relation
from basic_memory.repository.repository import SELECT_BY_IDS_CHUNK_SIZE
from basic_memory.runtime.wiki_projector_identity import (
    RESERVED_WIKI_FILENAMES,
    WIKI_PROFILE,
    WIKI_PROJECTOR_NAME,
)
from basic_memory.utils import ensure_timezone_aware

SESSION_NOTE_SUFFIX = "_session"

# The harness a hook stamped in frontmatter, when it stamped one.
_agent = Entity.entity_metadata["agent"].as_string()
# The repository a note belongs to, supporting both ``repo`` and ``repository`` keys.
_repo = Entity.entity_metadata["repo"].as_string()
_repository = Entity.entity_metadata["repository"].as_string()


@dataclass(frozen=True, slots=True)
class TypeActivity:
    """User notes sharing a note type and a frontmatter ``agent``."""

    note_type: str
    agent: str | None
    notes: int
    # The latest update among them, in the server's local zone like the column itself.
    latest_at: datetime


@dataclass(frozen=True, slots=True)
class SourceActivity:
    """User notes attributed to one harness; ``source`` is None when a note names none."""

    source: str | None
    notes: int
    latest_at: datetime


@dataclass(frozen=True, slots=True)
class RepoActivity:
    """User notes attributed to one repository; ``repo`` is None when untagged."""

    repo: str | None
    notes: int


@dataclass(frozen=True, slots=True)
class ChangedNote:
    """One note created or last updated inside a time window."""

    external_id: str
    title: str
    note_type: str
    agent: str | None
    file_path: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class NoteListRow:
    """One user note row for paginated console browsing."""

    external_id: str
    permalink: str | None
    title: str
    note_type: str
    agent: str | None
    file_path: str
    created_at: datetime
    updated_at: datetime
    observation_count: int
    repo: str | None = None


@dataclass(frozen=True, slots=True)
class NoteObservationRow:
    """One observation belonging to a note."""

    category: str
    content: str
    context: str | None
    tags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NoteRelationRow:
    """One outgoing relation from a note, with resolved target fields when present."""

    relation_type: str
    to_name: str
    target_external_id: str | None
    target_title: str | None
    context: str | None


@dataclass(frozen=True, slots=True)
class NoteDetailRecord:
    """Full database projection for a single user note."""

    external_id: str
    permalink: str | None
    title: str
    note_type: str
    agent: str | None
    file_path: str
    created_at: datetime
    updated_at: datetime
    markdown_content: str | None
    observations: tuple[NoteObservationRow, ...]
    relations: tuple[NoteRelationRow, ...]
    repo: str | None = None


@dataclass(frozen=True, slots=True)
class GraphNoteRow:
    """Lightweight user note row for knowledge graph assembly."""

    id: int
    external_id: str
    title: str
    note_type: str
    agent: str | None
    file_path: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class GraphRelationRow:
    """One resolved relation edge between two entity IDs."""

    from_id: int
    to_id: int
    relation_type: str


def is_session_note(note_type: str) -> bool:
    """Whether a note type marks a harness session (``qoder_session``, ``coding_session``)."""
    return note_type.endswith(SESSION_NOTE_SUFFIX)


def note_source(note_type: str, agent: str | None) -> str | None:
    """The harness that wrote a note, or None when the note names none.

    Hook-written checkpoints stamp ``agent`` in frontmatter. Checkpoints older
    than that only carry the harness in a ``<harness>_session`` note type, which
    is the fallback.
    """
    if agent is not None and agent.strip():
        return agent.strip()
    if is_session_note(note_type):
        return note_type[: -len(SESSION_NOTE_SUFFIX)]
    return None


def note_repo(repo: str | None, repository: str | None) -> str | None:
    """The repository a note declares in frontmatter (``repo`` over ``repository``), or None."""
    if repo is not None and repo.strip():
        return repo.strip()
    if repository is not None and repository.strip():
        return repository.strip()
    return None


def repo_clause(repo: str) -> ColumnElement[bool]:
    """SQL predicate matching ``note_repo(repo, repository) == (repo or None)``.

    ``""`` selects legacy untagged notes; any non-empty string selects notes tagged
    with that repository via ``repo`` or ``repository``.
    """
    trimmed_repo = func.trim(func.coalesce(_repo, ""))
    trimmed_repository = func.trim(func.coalesce(_repository, ""))
    if not repo:
        return and_(trimmed_repo == "", trimmed_repository == "")
    return or_(
        trimmed_repo == repo,
        and_(trimmed_repo == "", trimmed_repository == repo),
    )


def source_clause(source: str) -> ColumnElement[bool]:
    """SQL predicate matching ``note_source(note_type, agent) == source``.

    Mirrors ``note_source``: a non-blank frontmatter ``agent`` takes precedence;
    only when ``agent`` is absent or blank does ``<source>_session`` match.
    """
    trimmed_agent = func.trim(func.coalesce(_agent, ""))
    return or_(
        trimmed_agent == source,
        and_(trimmed_agent == "", Entity.note_type == f"{source}{SESSION_NOTE_SUFFIX}"),
    )


def folder_clause(folder: str) -> ColumnElement[bool]:
    """SQL that keeps notes stored directly inside ``folder``; ``""`` is the project root.

    Folders below it are not included: a folder lists its own notes, the way a file
    manager does. ``rtrim`` with every non-separator character of the path drops the
    file name and leaves the directory with its trailing separator, on SQLite and
    Postgres alike.
    """
    directory = func.rtrim(Entity.file_path, func.replace(Entity.file_path, "/", ""))
    return directory == f"{folder}/" if folder else directory == ""


def user_note_clause() -> ColumnElement[bool]:
    """SQL that keeps user notes and drops pages the wiki projector generated.

    Ownership is the reserved filename *and* both projector stamps: a hand-written
    ``index.md`` is a user note. The suffix compare is case-sensitive on every
    backend, so ``my-index.md`` stays visible; SQLite's LIKE would not.
    """
    reserved_pages = [Entity.file_path == name for name in sorted(RESERVED_WIKI_FILENAMES)]
    for name in sorted(RESERVED_WIKI_FILENAMES):
        suffix = f"/{name}"
        # SUBSTR is 1-based, so this is where a suffix of that length would start.
        suffix_start = func.length(Entity.file_path) - len(suffix) + 1
        reserved_pages.append(func.substr(Entity.file_path, suffix_start) == suffix)
    # A note without the stamps reads NULL here, and NULL = value is NULL: without
    # COALESCE a hand-written index.md would fail the WHERE instead of passing it.
    generated_by = func.coalesce(Entity.entity_metadata["generated"]["by"].as_string(), "")
    profile = func.coalesce(Entity.entity_metadata["bm"]["profile"].as_string(), "")
    return not_(
        and_(
            or_(*reserved_pages),
            generated_by == WIKI_PROJECTOR_NAME,
            profile == WIKI_PROFILE,
        )
    )


async def note_activity_by_type_and_agent(
    session: AsyncSession, project_id: int
) -> list[TypeActivity]:
    """Every user note of a project, grouped by note type and frontmatter ``agent``."""
    statement = (
        select(Entity.note_type, _agent, func.count(), func.max(Entity.updated_at))
        .where(Entity.project_id == project_id, user_note_clause())
        .group_by(Entity.note_type, _agent)
        # NULLS FIRST on every backend: SQLite and Postgres order NULL differently by default.
        .order_by(Entity.note_type, _agent.nulls_first())
    )
    rows = await session.execute(statement)
    return [
        TypeActivity(
            note_type=note_type,
            agent=agent,
            notes=int(notes),
            # Core rows skip the model's timezone-aware attribute access, and
            # SQLite hands back the local wall clock without its zone.
            latest_at=ensure_timezone_aware(latest_at),
        )
        for note_type, agent, notes, latest_at in rows
    ]


def by_source(activity: Iterable[TypeActivity]) -> list[SourceActivity]:
    """Fold note types into the harness that wrote them.

    Most notes first; notes that name no harness sort last.
    """
    folded: dict[str | None, SourceActivity] = {}
    for row in activity:
        source = note_source(row.note_type, row.agent)
        known = folded.get(source)
        folded[source] = (
            SourceActivity(source=source, notes=row.notes, latest_at=row.latest_at)
            if known is None
            else SourceActivity(
                source=source,
                notes=known.notes + row.notes,
                latest_at=max(known.latest_at, row.latest_at),
            )
        )
    return sorted(
        folded.values(),
        key=lambda activity: (-activity.notes, activity.source is None, activity.source or ""),
    )


async def changed_notes_since(
    session: AsyncSession, project_id: int, *, since: datetime
) -> list[ChangedNote]:
    """User notes created or last updated at or after ``since``, newest change first.

    ``since`` must be timezone-aware in the server's local timezone: that is how
    the model writes these columns, so the compare holds on every backend.
    """
    statement = (
        select(
            Entity.external_id,
            Entity.title,
            Entity.note_type,
            _agent,
            Entity.file_path,
            Entity.created_at,
            Entity.updated_at,
        )
        .where(
            Entity.project_id == project_id,
            user_note_clause(),
            or_(Entity.created_at >= since, Entity.updated_at >= since),
        )
        .order_by(Entity.updated_at.desc(), Entity.id.desc())
    )
    rows = await session.execute(statement)
    return [
        ChangedNote(
            external_id=external_id,
            title=title,
            note_type=note_type,
            agent=agent,
            file_path=file_path,
            # Core rows skip the model's timezone-aware attribute access, and
            # SQLite hands back the local wall clock without its zone.
            created_at=ensure_timezone_aware(created_at),
            updated_at=ensure_timezone_aware(updated_at),
        )
        for external_id, title, note_type, agent, file_path, created_at, updated_at in rows
    ]


async def note_counts_by_repo(
    session: AsyncSession,
    project_id: int,
    *,
    source: str | None = None,
    folder: str | None = None,
) -> list[RepoActivity]:
    """Counts of user notes grouped by repository; untagged notes sort last."""
    predicates: list[ColumnElement[bool]] = [
        Entity.project_id == project_id,
        user_note_clause(),
    ]
    clean_source = source.strip() if source is not None else ""
    if clean_source:
        predicates.append(source_clause(clean_source))
    if folder is not None:
        predicates.append(folder_clause(folder))

    statement = (
        select(_repo, _repository, func.count()).where(*predicates).group_by(_repo, _repository)
    )
    rows = await session.execute(statement)
    counts: dict[str | None, int] = {}
    for repo_val, repository_val, count in rows:
        key = note_repo(repo_val, repository_val)
        counts[key] = counts.get(key, 0) + int(count)
    return [
        RepoActivity(repo=key, notes=count)
        for key, count in sorted(
            counts.items(),
            key=lambda item: (-item[1], item[0] is None, item[0] or ""),
        )
    ]


async def list_user_notes_page(
    session: AsyncSession,
    project_id: int,
    *,
    source: str | None = None,
    folder: str | None = None,
    repo: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[NoteListRow], int]:
    """Return one page of user notes ordered newest-updated first, plus total count.

    ``folder`` narrows the page to the notes stored directly in that folder (``""`` is
    the project root); ``None`` leaves every folder in. ``repo`` narrows to notes
    tagged with that repository (``""`` selects untagged notes, ``None`` leaves all).
    """
    predicates: list[ColumnElement[bool]] = [
        Entity.project_id == project_id,
        user_note_clause(),
    ]
    clean_source = source.strip() if source is not None else ""
    if clean_source:
        predicates.append(source_clause(clean_source))
    if folder is not None:
        predicates.append(folder_clause(folder))
    if repo is not None:
        predicates.append(repo_clause(repo))

    total_result = await session.execute(
        select(func.count()).select_from(Entity).where(*predicates)
    )
    total = int(total_result.scalar_one())
    if total == 0:
        return [], 0

    obs_count = (
        select(func.count(Observation.id))
        .where(Observation.entity_id == Entity.id)
        .correlate(Entity)
        .scalar_subquery()
    )
    offset = (page - 1) * page_size
    statement = (
        select(
            Entity.external_id,
            Entity.permalink,
            Entity.title,
            Entity.note_type,
            _agent,
            _repo,
            _repository,
            Entity.file_path,
            Entity.created_at,
            Entity.updated_at,
            obs_count,
        )
        .where(*predicates)
        .order_by(Entity.updated_at.desc(), Entity.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = await session.execute(statement)
    items = [
        NoteListRow(
            external_id=external_id,
            permalink=permalink,
            title=title,
            note_type=note_type,
            agent=agent,
            file_path=file_path,
            created_at=ensure_timezone_aware(created_at),
            updated_at=ensure_timezone_aware(updated_at),
            observation_count=int(observation_count or 0),
            repo=note_repo(repo_val, repository_val),
        )
        for (
            external_id,
            permalink,
            title,
            note_type,
            agent,
            repo_val,
            repository_val,
            file_path,
            created_at,
            updated_at,
            observation_count,
        ) in rows
    ]
    return items, total


async def list_user_note_file_paths(session: AsyncSession, project_id: int) -> list[str]:
    """File paths of every user note in a project, to fold into a folder tree."""
    rows = await session.execute(
        select(Entity.file_path).where(Entity.project_id == project_id, user_note_clause())
    )
    return list(rows.scalars())


async def list_user_notes_by_ids(
    session: AsyncSession,
    project_id: int,
    ids: Iterable[int],
) -> dict[int, NoteListRow]:
    """User notes whose primary keys are in ``ids``, keyed by that id.

    The same ownership rule as the list pages, so a caller that ranked ids elsewhere
    (full-text search) drops projector pages without re-implementing the rule.
    """
    wanted = list(ids)
    if not wanted:
        return {}
    found: dict[int, NoteListRow] = {}
    # One bound parameter per id: stay under the per-statement parameter bound.
    for start in range(0, len(wanted), SELECT_BY_IDS_CHUNK_SIZE):
        statement = (
            select(
                Entity.id,
                Entity.external_id,
                Entity.permalink,
                Entity.title,
                Entity.note_type,
                _agent,
                _repo,
                _repository,
                Entity.file_path,
                Entity.created_at,
                Entity.updated_at,
            )
            .where(
                Entity.project_id == project_id,
                user_note_clause(),
                Entity.id.in_(wanted[start : start + SELECT_BY_IDS_CHUNK_SIZE]),
            )
            .order_by(Entity.id.asc())
        )
        rows = await session.execute(statement)
        for (
            entity_id,
            external_id,
            permalink,
            title,
            note_type,
            agent,
            repo_val,
            repository_val,
            file_path,
            created_at,
            updated_at,
        ) in rows:
            found[entity_id] = NoteListRow(
                external_id=external_id,
                permalink=permalink,
                title=title,
                note_type=note_type,
                agent=agent,
                file_path=file_path,
                created_at=ensure_timezone_aware(created_at),
                updated_at=ensure_timezone_aware(updated_at),
                observation_count=0,
                repo=note_repo(repo_val, repository_val),
            )
    return found


async def list_user_notes_by_paths(
    session: AsyncSession,
    project_id: int,
    file_paths: Iterable[str],
) -> dict[int, NoteListRow]:
    """User notes whose file paths are in ``file_paths``, keyed by id.

    Exact reads for callers that already know which notes they want (the brief's
    project-overview read), so no ranking decides whether a note shows up. The
    same ownership rule as ``list_user_notes_by_ids``: a projector page named in
    the paths is dropped, not served.
    """
    wanted = [Path(fp).as_posix() for fp in file_paths]
    if not wanted:
        return {}
    found: dict[int, NoteListRow] = {}
    # One bound parameter per path: stay under the per-statement parameter bound.
    for start in range(0, len(wanted), SELECT_BY_IDS_CHUNK_SIZE):
        statement = (
            select(
                Entity.id,
                Entity.external_id,
                Entity.permalink,
                Entity.title,
                Entity.note_type,
                _agent,
                Entity.file_path,
                Entity.created_at,
                Entity.updated_at,
            )
            .where(
                Entity.project_id == project_id,
                user_note_clause(),
                Entity.file_path.in_(wanted[start : start + SELECT_BY_IDS_CHUNK_SIZE]),
            )
            .order_by(Entity.id.asc())
        )
        rows = await session.execute(statement)
        for (
            entity_id,
            external_id,
            permalink,
            title,
            note_type,
            agent,
            file_path,
            created_at,
            updated_at,
        ) in rows:
            found[entity_id] = NoteListRow(
                external_id=external_id,
                permalink=permalink,
                title=title,
                note_type=note_type,
                agent=agent,
                file_path=file_path,
                created_at=ensure_timezone_aware(created_at),
                updated_at=ensure_timezone_aware(updated_at),
                observation_count=0,
            )
    return found


async def get_user_note_detail(
    session: AsyncSession,
    project_id: int,
    identifier: str,
) -> NoteDetailRecord | None:
    """Fetch a single user note by ``external_id`` (falling back to ``permalink``)."""
    base_select = select(
        Entity.id,
        Entity.external_id,
        Entity.permalink,
        Entity.title,
        Entity.note_type,
        _agent,
        _repo,
        _repository,
        Entity.file_path,
        Entity.created_at,
        Entity.updated_at,
    ).where(Entity.project_id == project_id, user_note_clause())

    row = (await session.execute(base_select.where(Entity.external_id == identifier))).first()
    if row is None:
        row = (await session.execute(base_select.where(Entity.permalink == identifier))).first()
    if row is None:
        return None

    (
        entity_id,
        external_id,
        permalink,
        title,
        note_type,
        agent,
        repo_val,
        repository_val,
        file_path,
        created_at,
        updated_at,
    ) = row

    content_result = await session.execute(
        select(NoteContent.markdown_content).where(NoteContent.entity_id == entity_id)
    )
    markdown_content = content_result.scalar_one_or_none()

    obs_rows = await session.execute(
        select(
            Observation.category,
            Observation.content,
            Observation.context,
            Observation.tags,
        )
        .where(Observation.entity_id == entity_id)
        .order_by(Observation.id.asc())
    )
    observations = tuple(
        NoteObservationRow(
            category=category,
            content=content,
            context=context,
            tags=tuple(str(tag) for tag in (tags or ())),
        )
        for category, content, context, tags in obs_rows
    )

    target = aliased(Entity)
    rel_rows = await session.execute(
        select(
            Relation.relation_type,
            Relation.to_name,
            target.external_id,
            target.title,
            Relation.context,
        )
        .outerjoin(target, Relation.to_id == target.id)
        .where(Relation.from_id == entity_id)
        .order_by(Relation.id.asc())
    )
    relations = tuple(
        NoteRelationRow(
            relation_type=relation_type,
            to_name=to_name,
            target_external_id=target_external_id,
            target_title=target_title,
            context=context,
        )
        for relation_type, to_name, target_external_id, target_title, context in rel_rows
    )

    return NoteDetailRecord(
        external_id=external_id,
        permalink=permalink,
        title=title,
        note_type=note_type,
        agent=agent,
        file_path=file_path,
        created_at=ensure_timezone_aware(created_at),
        updated_at=ensure_timezone_aware(updated_at),
        markdown_content=markdown_content,
        observations=observations,
        relations=relations,
        repo=note_repo(repo_val, repository_val),
    )


async def list_graph_notes_and_edges(
    session: AsyncSession,
    project_id: int,
    *,
    source: str | None = None,
) -> tuple[list[GraphNoteRow], list[GraphRelationRow]]:
    """Return all matching user notes and resolved intra-project relations."""
    predicates: list[ColumnElement[bool]] = [
        Entity.project_id == project_id,
        user_note_clause(),
    ]
    clean_source = source.strip() if source is not None else ""
    if clean_source:
        predicates.append(source_clause(clean_source))

    note_rows = await session.execute(
        select(
            Entity.id,
            Entity.external_id,
            Entity.title,
            Entity.note_type,
            _agent,
            Entity.file_path,
            Entity.updated_at,
        ).where(*predicates)
    )
    notes = [
        GraphNoteRow(
            id=entity_id,
            external_id=external_id,
            title=title,
            note_type=note_type,
            agent=agent,
            file_path=file_path,
            updated_at=ensure_timezone_aware(updated_at),
        )
        for entity_id, external_id, title, note_type, agent, file_path, updated_at in note_rows
    ]
    if not notes:
        return [], []

    edge_rows = await session.execute(
        select(Relation.from_id, Relation.to_id, Relation.relation_type).where(
            Relation.project_id == project_id,
            Relation.to_id.is_not(None),
            Relation.from_id != Relation.to_id,
        )
    )
    edges = [
        GraphRelationRow(from_id=from_id, to_id=to_id, relation_type=relation_type)
        for from_id, to_id, relation_type in edge_rows
        if to_id is not None
    ]
    return notes, edges
