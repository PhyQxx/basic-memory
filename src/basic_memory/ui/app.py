"""Local read-only console served by ``bm ui``.

A separate FastAPI application rather than another router on the API app. It
starts no file watcher or background indexer (the MCP processes already own
those), exposes only what the console reads, and requires a per-launch token so
another local program or a browser page cannot read the memory through it.
"""

import asyncio
import secrets
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import FileResponse
from starlette.middleware.base import RequestResponseEndpoint

from basic_memory import __version__ as version
from basic_memory.deps.config import AppConfigDep
from basic_memory.deps.db import SessionMakerDep
from basic_memory.hooks import runs as hook_runs
from basic_memory.hooks.inbox import read_envelopes
from basic_memory.runtime.api_container import ApiContainer, set_container
from basic_memory.schemas.ui import (
    UiFolderTree,
    UiGraph,
    UiHosts,
    UiNoteDetail,
    UiSearchPage,
    UiSessionsPage,
    UiSummary,
)
from basic_memory.services.activity_summary import ProjectNotFound, build_activity_summary
from basic_memory.services.host_status import build_host_status
from basic_memory.services.initialization import initialize_app
from basic_memory.services.ui_browse import (
    DEFAULT_GRAPH_LIMIT,
    DEFAULT_PAGE_SIZE,
    MAX_SEARCH_QUERY_CHARS,
    NoteNotFound,
    build_folder_tree,
    build_knowledge_graph,
    build_note_detail,
    build_search_page,
    build_sessions_page,
)

INDEX_FILE = Path(__file__).parent / "static" / "index.html"
UI_TOKEN_HEADER = "X-Basic-Memory-UI-Token"

# The console is loopback-only and single-origin. Its page is one inline script,
# so 'unsafe-inline' has to stay; every other source is pinned to self, which
# keeps a hostile note title from loading remote code.
CONSOLE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

router = APIRouter()

# --- Lifecycle ---


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # --- Composition Root ---
    # The one place the console reads global config.
    container = ApiContainer.create()
    set_container(container)
    app.state.default_project = container.config.default_project

    # Migrations and the config-to-database project reconciliation run here, as
    # for any entrypoint. The watcher and background indexers deliberately do not.
    await initialize_app(container.config)
    engine, session_maker = await container.init_database()
    app.state.engine = engine
    app.state.session_maker = session_maker
    try:
        yield
    finally:
        await container.shutdown_database()


async def add_console_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response = await call_next(request)
    response.headers.update(CONSOLE_HEADERS)
    return response


# --- Access ---


async def require_ui_token(request: Request) -> None:
    # Compared as bytes: compare_digest rejects a non-ASCII str, and a header can
    # carry one.
    supplied = request.headers.get(UI_TOKEN_HEADER, "").encode()
    if not secrets.compare_digest(supplied, request.app.state.ui_token.encode()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Console token missing or invalid. Open the console from its bm ui address.",
        )


UiTokenDep = Annotated[None, Depends(require_ui_token)]


# --- Routes ---


def _requested_project(request: Request, project: str | None) -> str:
    """The project a request names, or the default one; 400 when there is neither."""
    project_name = project or request.app.state.default_project
    if not project_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No project was given and none is configured as the default.",
        )
    return project_name


def _not_found(project_name: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail=f"Project '{project_name}' not found."
    )


@router.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(INDEX_FILE, media_type="text/html")


ProjectQuery = Annotated[
    str | None, Query(description="Project name. Defaults to the default project.")
]


@router.get("/api/ui/summary", response_model=UiSummary)
async def summary(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
) -> UiSummary:
    project_name = _requested_project(request, project)
    result = await build_activity_summary(
        session_maker=session_maker,
        project_name=project_name,
        now=datetime.now().astimezone(),
        envelopes=await asyncio.to_thread(read_envelopes),
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiSummary():
            return result


@router.get("/api/ui/hosts", response_model=UiHosts)
async def hosts(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
) -> UiHosts:
    """Every AI tool Basic Memory can plug into, as wired on this machine."""
    project_name = _requested_project(request, project)
    result = await build_host_status(
        session_maker=session_maker,
        project_name=project_name,
        now=datetime.now().astimezone(),
        envelopes=await asyncio.to_thread(read_envelopes),
        home=Path.home(),
        which=shutil.which,
        hook_runs=await asyncio.to_thread(hook_runs.recent_runs, 10),
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiHosts():
            return result


@router.get("/api/ui/sessions", response_model=UiSessionsPage)
async def sessions(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
    source: Annotated[str | None, Query(description="Filter by source harness.")] = None,
    folder: Annotated[
        str | None,
        Query(description='Notes stored directly in this folder; "" is the project root.'),
    ] = None,
    repo: Annotated[
        str | None,
        Query(description='Filter by repository; "" selects untagged notes.'),
    ] = None,
    page: Annotated[int, Query(ge=1, description="1-based page number.")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="Items per page.")] = (
        DEFAULT_PAGE_SIZE
    ),
) -> UiSessionsPage:
    """Paginated user notes for one project, narrowed by source harness, folder, and/or repo."""
    project_name = _requested_project(request, project)
    result = await build_sessions_page(
        session_maker=session_maker,
        project_name=project_name,
        source=source,
        folder=folder,
        repo=repo,
        page=page,
        page_size=page_size,
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiSessionsPage():
            return result


@router.get("/api/ui/folders", response_model=UiFolderTree)
async def folders(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
) -> UiFolderTree:
    """Every folder of user notes in one project, for the console's knowledge-base tree."""
    project_name = _requested_project(request, project)
    result = await build_folder_tree(session_maker=session_maker, project_name=project_name)
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiFolderTree():
            return result


@router.get("/api/ui/search", response_model=UiSearchPage)
async def search(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    app_config: AppConfigDep,
    query: Annotated[str, Query(description="Keywords to find in user notes.")],
    project: ProjectQuery = None,
    repo: Annotated[
        str | None,
        Query(description='Filter hits by repository; "" selects untagged notes.'),
    ] = None,
    page: Annotated[int, Query(ge=1, description="1-based page number.")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="Items per page.")] = (
        DEFAULT_PAGE_SIZE
    ),
) -> UiSearchPage:
    """Paginated keyword search over one project's user notes."""
    project_name = _requested_project(request, project)
    # A blank query, or a wall of pasted text, is a validation error with a reason the page can show.
    clean_query = query.strip()
    if not clean_query:
        raise HTTPException(
            status_code=422,
            detail="The search query is blank: type at least one word.",
        )
    if len(query) > MAX_SEARCH_QUERY_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"The search query is longer than {MAX_SEARCH_QUERY_CHARS} characters.",
        )
    result = await build_search_page(
        session_maker=session_maker,
        app_config=app_config,
        project_name=project_name,
        query=clean_query,
        repo=repo,
        page=page,
        page_size=page_size,
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiSearchPage():
            return result


@router.get("/api/ui/notes/{external_id:path}", response_model=UiNoteDetail)
async def note_detail(
    external_id: str,
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
) -> UiNoteDetail:
    """Single user note detail (body, observations, resolved relations)."""
    project_name = _requested_project(request, project)
    result = await build_note_detail(
        session_maker=session_maker,
        project_name=project_name,
        identifier=external_id,
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case NoteNotFound():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Note '{external_id}' not found in project '{project_name}'.",
            )
        case UiNoteDetail():
            return result


@router.get("/api/ui/graph", response_model=UiGraph)
async def graph(
    request: Request,
    _token: UiTokenDep,
    session_maker: SessionMakerDep,
    project: ProjectQuery = None,
    source: Annotated[str | None, Query(description="Filter by source harness.")] = None,
    limit: Annotated[
        int, Query(ge=10, le=300, description="Maximum number of nodes to return.")
    ] = DEFAULT_GRAPH_LIMIT,
) -> UiGraph:
    """Capped knowledge graph of highest-degree / most-recent user notes."""
    project_name = _requested_project(request, project)
    result = await build_knowledge_graph(
        session_maker=session_maker,
        project_name=project_name,
        source=source,
        limit=limit,
    )
    match result:
        case ProjectNotFound():
            raise _not_found(project_name)
        case UiGraph():
            return result


def create_app(*, token: str) -> FastAPI:
    """Build the console app bound to the secret ``token`` of one launch."""
    if not token:
        raise ValueError("The console token must not be empty")
    app = FastAPI(
        title="Basic Memory Console",
        description="Local read-only console for basic-memory",
        version=version,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.ui_token = token
    app.middleware("http")(add_console_headers)
    app.include_router(router)
    return app
