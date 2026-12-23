"""Read-only browsing services for the local console (`bm ui`).

Backs the paginated sessions/notes list, the folder tree of the knowledge base, keyword
search, the single-note detail reader, and the capped knowledge graph view. Everything
here is read-only and scoped to one project.
"""

import asyncio
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlencode

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from basic_memory import db
from basic_memory.config import BasicMemoryConfig
from basic_memory.file_utils import ParseError, remove_frontmatter
from basic_memory.repository import note_activity
from basic_memory.repository.project_repository import ProjectRepository
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.repository.search_repository import create_search_reader
from basic_memory.repository.search_scope import ProjectScope
from basic_memory.schemas.search import SearchItemType, SearchQuery
from basic_memory.schemas.ui import (
    GraphEdge,
    GraphNode,
    NoteObservationItem,
    NoteRelationItem,
    RepoCount,
    SearchItem,
    SessionListItem,
    UiFolder,
    UiFolderTree,
    UiGraph,
    UiNoteDetail,
    UiSearchPage,
    UiSessionsPage,
)
from basic_memory.services.activity_summary import ProjectNotFound
from basic_memory.services.search_service import prepare_search_query, relaxed_fts_fallback_eligible

DEFAULT_PAGE_SIZE = 20
DEFAULT_GRAPH_LIMIT = 120
# A keyword query is typed into a one-line field; anything longer was pasted by mistake.
MAX_SEARCH_QUERY_CHARS = 200
# A search ranks every hit before it pages, because the full-text reader pages by rank and
# counts nothing. The cap keeps a one-word query over a large project from moving the whole
# index's text into memory per request; the page says when the list was cut.
MAX_SEARCH_HITS = 1000
SNIPPET_WIDTH = 160
SNIPPET_LEAD = 40
# FTS5 Boolean operators are syntax, not words to seek or to show.
_SEARCH_OPERATORS = frozenset({"and", "or", "not", "near"})


@dataclass(frozen=True, slots=True)
class NoteNotFound:
    """No user note matched the requested identifier within the project."""

    identifier: str


type SessionsPageResult = UiSessionsPage | ProjectNotFound
type FolderTreeResult = UiFolderTree | ProjectNotFound
type NoteDetailResult = UiNoteDetail | ProjectNotFound | NoteNotFound
type GraphResult = UiGraph | ProjectNotFound
type SearchResult = UiSearchPage | ProjectNotFound


def _normalize_source(source: str | None) -> str | None:
    if source is None:
        return None
    stripped = source.strip()
    return stripped or None


def _normalize_folder(folder: str | None) -> str | None:
    """A folder filter without padding or a trailing separator; ``""`` keeps the project root.

    ``None`` means no folder filter, so it stays apart from the root instead of folding
    into it.
    """
    if folder is None:
        return None
    return folder.strip().rstrip("/")


def _resolve_local_note_path(project_path: str, file_path: str) -> Path | None:
    """Resolve ``file_path`` inside ``project_path``, blocking path traversal."""
    try:
        root = Path(project_path).resolve()
        candidate = (root / file_path).resolve()
        if not candidate.is_relative_to(root):
            return None
        return candidate
    except OSError:
        return None


def _build_obsidian_uri(project_path: str, file_path: str) -> str | None:
    """Return an ``obsidian://open`` URI only when the local markdown file exists inside root."""
    candidate = _resolve_local_note_path(project_path, file_path)
    if candidate is None:
        return None
    try:
        if not candidate.is_file():
            return None
    except OSError:
        return None
    return f"obsidian://open?{urlencode({'path': str(candidate)})}"


def _read_disk_markdown(project_path: str, file_path: str) -> str:
    """Read a note's markdown from disk when DB note_content is absent.

    Guards against path traversal so a malformed relative path cannot escape the
    project root.
    """
    candidate = _resolve_local_note_path(project_path, file_path)
    if candidate is None:
        return ""
    try:
        return candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # A note saved in another encoding has no readable disk body; that is
        # an empty body, not a server error.
        return ""


def _strip_frontmatter_body(raw_markdown: str) -> str:
    """Return markdown body without YAML frontmatter, tolerating malformed fences."""
    if not raw_markdown:
        return ""
    try:
        return remove_frontmatter(raw_markdown, strip=True)
    except ParseError:
        return raw_markdown.strip()


# --- Paginated Sessions / Notes ---


def _normalize_repo(repo: str | None) -> str | None:
    """Keep ``None`` as no filter and ``""`` as untagged notes; strip whitespace."""
    if repo is None:
        return None
    return repo.strip()


async def build_sessions_page(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project_name: str,
    source: str | None = None,
    folder: str | None = None,
    repo: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> SessionsPageResult:
    """Return one page of user notes for ``project_name``."""
    clean_source = _normalize_source(source)
    clean_folder = _normalize_folder(folder)
    clean_repo = _normalize_repo(repo)
    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        rows, total = await note_activity.list_user_notes_page(
            session,
            project.id,
            source=clean_source,
            folder=clean_folder,
            repo=clean_repo,
            page=page,
            page_size=page_size,
        )
        repo_counts = await note_activity.note_counts_by_repo(
            session,
            project.id,
            source=clean_source,
            folder=clean_folder,
        )

    total_pages = math.ceil(total / page_size) if total > 0 else 0
    items = [
        SessionListItem(
            external_id=row.external_id,
            permalink=row.permalink,
            title=row.title,
            note_type=row.note_type,
            source=note_activity.note_source(row.note_type, row.agent),
            repo=row.repo,
            file_path=row.file_path,
            created_at=row.created_at,
            updated_at=row.updated_at,
            observation_count=row.observation_count,
        )
        for row in rows
    ]
    return UiSessionsPage(
        project=project_name,
        source=clean_source,
        folder=clean_folder,
        repo=clean_repo,
        repos=[RepoCount(repo=item.repo, notes=item.notes) for item in repo_counts],
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        # True on any page past the first, even an empty one: results can vanish between
        # requests, and a pager with both buttons disabled would strand the reader there.
        has_prev=page > 1,
        has_next=page < total_pages,
        items=items,
    )


# --- Keyword Search ---


def search_terms(query: str) -> list[str]:
    """The literal words of a query: whitespace-split, operators and quoting dropped."""
    terms: list[str] = []
    for word in query.split():
        cleaned = word.strip('"*()')
        if cleaned and cleaned.lower() not in _SEARCH_OPERATORS and cleaned not in terms:
            terms.append(cleaned)
    return terms


def _plain_text(markdown: str) -> str:
    """Drop the markdown markers a one-line preview should not show."""
    text = re.sub(r"!?\[\[([^]]+)\]\]", r"\1", markdown)
    text = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def make_snippet(markdown: str | None, terms: Sequence[str]) -> str:
    """A short plain-text window that opens just before the first matched term."""
    text = _plain_text(markdown or "")
    if not text:
        return ""
    lowered = text.lower()
    positions = [lowered.find(term.lower()) for term in terms]
    first = min((position for position in positions if position >= 0), default=0)
    start = max(0, first - SNIPPET_LEAD)
    end = start + SNIPPET_WIDTH
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end] + suffix


def _search_page(
    project_name: str,
    query: str,
    page: int,
    page_size: int,
    hits: Sequence[tuple[SearchIndexRow, note_activity.NoteListRow]],
    *,
    repo: str | None = None,
    truncated: bool = False,
) -> UiSearchPage:
    """Cut one page from the ranked hit list; a page past the end is empty with a way back."""
    total = len(hits)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    start = (page - 1) * page_size
    terms = search_terms(query)
    items = [
        SearchItem(
            external_id=note.external_id,
            permalink=note.permalink,
            title=note.title,
            note_type=note.note_type,
            source=note_activity.note_source(note.note_type, note.agent),
            file_path=note.file_path,
            updated_at=note.updated_at,
            snippet=make_snippet(row.content_snippet, terms),
        )
        for row, note in hits[start : start + page_size]
    ]
    return UiSearchPage(
        project=project_name,
        query=query,
        repo=repo,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        # True on any page past the first, even an empty one: results can vanish between
        # requests, and a pager with both buttons disabled would strand the reader there.
        has_prev=page > 1,
        has_next=page < total_pages,
        items=items,
        truncated=truncated,
    )


async def build_search_page(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    app_config: BasicMemoryConfig,
    project_name: str,
    query: str,
    repo: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> SearchResult:
    """Return one page of user notes whose title or text matches the keywords in ``query``."""
    clean_query = query.strip()
    clean_repo = _normalize_repo(repo)
    # The route is the gate that rejects a blank query with a 422; reached past it, a blank
    # query is simply a page with nothing on it.
    if not clean_query:
        return _search_page(project_name, clean_query, page, page_size, [], repo=clean_repo)

    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
    if project is None:
        return ProjectNotFound(project_name)

    search_query = SearchQuery(text=clean_query, entity_types=[SearchItemType.ENTITY])
    # The normalisation every search surface applies. It reports "no criteria" only for an
    # empty query, which the gate above already answered.
    prepared = prepare_search_query(search_query)
    assert prepared is not None, "a non-blank text always leaves something to search for"
    # Projector pages (index.md / log.md) are not user notes: drop them inside the ranking.
    prepared = replace(prepared, exclude_projector_owned=True)
    # The same reader the scoped search route composes, over this one project. FTS syntax the
    # backends cannot run is answered with no rows there, so an awkward query never raises.
    reader = create_search_reader(session_maker, ProjectScope.single(project.id), app_config)
    # One row past the cap tells an exactly-full hit list from a cut one.
    rows = await reader.search(
        prepared,
        limit=MAX_SEARCH_HITS + 1,
        offset=0,
        allow_relaxed=relaxed_fts_fallback_eligible(
            search_query, prepared.search_text, prepared.retrieval_mode
        ),
    )
    async with db.scoped_session(session_maker) as session:
        notes = await note_activity.list_user_notes_by_ids(
            session, project.id, (row.id for row in rows)
        )

    # Keep the reader's order (rank, then search-row id): every page is cut from one sequence,
    # so a hit can neither repeat across pages nor fall between them.
    expected_repo = None if clean_repo == "" else clean_repo
    hits = [
        (row, notes[row.id])
        for row in rows
        if row.id in notes and (clean_repo is None or notes[row.id].repo == expected_repo)
    ]
    # Truncation is a fact about the ranking, not about the hydrated hits: a stale index row
    # among the ranked ones must not hide that the list was cut.
    return _search_page(
        project_name,
        clean_query,
        page,
        page_size,
        hits[:MAX_SEARCH_HITS],
        repo=clean_repo,
        truncated=len(rows) > MAX_SEARCH_HITS,
    )


# --- Folder Tree ---


def _folder_tree(file_paths: Sequence[str]) -> tuple[int, list[UiFolder]]:
    """Fold note paths into folders: the project root's note count and every folder below it."""
    direct: dict[str, int] = {}
    for file_path in file_paths:
        folder = file_path.rsplit("/", 1)[0] if "/" in file_path else ""
        direct[folder] = direct.get(folder, 0) + 1
    totals: dict[str, int] = {}
    for folder, count in direct.items():
        parts = folder.split("/") if folder else []
        # A note counts for the root and for each ancestor of its folder, itself included.
        for depth in range(len(parts) + 1):
            ancestor = "/".join(parts[:depth])
            totals[ancestor] = totals.get(ancestor, 0) + count
    # The root is not a folder in the tree: it is where the top-level folders hang.
    folders = [
        UiFolder(
            path=path,
            name=path.rsplit("/", 1)[-1],
            parent=path.rsplit("/", 1)[0] if "/" in path else None,
            depth=path.count("/") + 1,
            notes=direct.get(path, 0),
            total_notes=total,
        )
        for path, total in sorted(totals.items())
        if path
    ]
    return totals.get("", 0), folders


async def build_folder_tree(
    *, session_maker: async_sessionmaker[AsyncSession], project_name: str
) -> FolderTreeResult:
    """Return every folder of user notes in ``project_name``, with direct and nested counts."""
    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        file_paths = await note_activity.list_user_note_file_paths(session, project.id)
    total, folders = _folder_tree(file_paths)
    return UiFolderTree(project=project_name, total_notes=total, folders=folders)


# --- Note Detail ---


async def build_note_detail(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project_name: str,
    identifier: str,
) -> NoteDetailResult:
    """Return full read-only detail for one user note by external_id or permalink."""
    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        project_path = project.path
        record = await note_activity.get_user_note_detail(session, project.id, identifier)
        if record is None:
            return NoteNotFound(identifier)

    # Prefer canonical note_content stored in DB; fall back to disk when unmaterialized.
    raw_markdown = (
        record.markdown_content
        if record.markdown_content is not None
        # The fallback reads a whole file: keep that off the event loop.
        else await asyncio.to_thread(_read_disk_markdown, project_path, record.file_path)
    )
    body = _strip_frontmatter_body(raw_markdown)
    obsidian_uri = await asyncio.to_thread(_build_obsidian_uri, project_path, record.file_path)

    return UiNoteDetail(
        external_id=record.external_id,
        permalink=record.permalink,
        title=record.title,
        note_type=record.note_type,
        source=note_activity.note_source(record.note_type, record.agent),
        repo=record.repo,
        file_path=record.file_path,
        obsidian_uri=obsidian_uri,
        created_at=record.created_at,
        updated_at=record.updated_at,
        body=body,
        observations=[
            NoteObservationItem(
                category=obs.category,
                content=obs.content,
                context=obs.context,
                tags=list(obs.tags),
            )
            for obs in record.observations
        ],
        relations=[
            NoteRelationItem(
                relation_type=rel.relation_type,
                to_name=rel.to_name,
                target_external_id=rel.target_external_id,
                target_title=rel.target_title,
                context=rel.context,
            )
            for rel in record.relations
        ],
    )


# --- Knowledge Graph ---


async def build_knowledge_graph(
    *,
    session_maker: async_sessionmaker[AsyncSession],
    project_name: str,
    source: str | None = None,
    limit: int = DEFAULT_GRAPH_LIMIT,
) -> GraphResult:
    """Build a capped knowledge graph of highest-degree / most-recent user notes."""
    clean_source = _normalize_source(source)
    async with db.scoped_session(session_maker) as session:
        project = await ProjectRepository().get_by_name(session, project_name)
        if project is None:
            return ProjectNotFound(project_name)
        notes, raw_edges = await note_activity.list_graph_notes_and_edges(
            session,
            project.id,
            source=clean_source,
        )

    if not notes:
        return UiGraph(
            project=project_name,
            total_nodes=0,
            total_edges=0,
            truncated=False,
            nodes=[],
            edges=[],
        )

    note_by_id = {note.id: note for note in notes}
    resolved_edges = [
        edge for edge in raw_edges if edge.from_id in note_by_id and edge.to_id in note_by_id
    ]

    degree: dict[int, int] = {note.id: 0 for note in notes}
    for edge in resolved_edges:
        degree[edge.from_id] += 1
        degree[edge.to_id] += 1

    # Rank by degree first so hubs stay visible when capped, breaking ties by recency.
    ranked_notes = sorted(
        notes,
        key=lambda n: (-degree[n.id], -n.updated_at.timestamp(), -n.id),
    )
    truncated = len(ranked_notes) > limit
    selected_notes = ranked_notes[:limit]
    selected_ids = {note.id for note in selected_notes}

    graph_nodes = [
        GraphNode(
            id=note.external_id,
            title=note.title,
            note_type=note.note_type,
            source=note_activity.note_source(note.note_type, note.agent),
            file_path=note.file_path,
            degree=degree[note.id],
        )
        for note in selected_notes
    ]
    graph_edges = [
        GraphEdge(
            source=note_by_id[edge.from_id].external_id,
            target=note_by_id[edge.to_id].external_id,
            relation_type=edge.relation_type,
        )
        for edge in resolved_edges
        if edge.from_id in selected_ids and edge.to_id in selected_ids
    ]

    return UiGraph(
        project=project_name,
        total_nodes=len(notes),
        total_edges=len(resolved_edges),
        truncated=truncated,
        nodes=graph_nodes,
        edges=graph_edges,
    )
