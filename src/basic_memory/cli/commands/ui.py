"""``bm ui``: serve the local read-only console and open it in a browser."""

# PEP 563 lazy annotations keep uvicorn and the console app out of module import (#886).
from __future__ import annotations

import secrets
import threading
import time
import webbrowser
from typing import TYPE_CHECKING, Annotated, Optional
from urllib.parse import urlencode

import typer

from basic_memory.cli.app import app
from basic_memory.cli.container import get_container

if TYPE_CHECKING:
    import uvicorn
    from fastapi import FastAPI

# The launch address carries a per-launch token, so nothing can be bookmarked by
# port: a fixed default would only add a way to fail (a port another program holds).
DEFAULT_PORT = 0
STARTUP_TIMEOUT_SECONDS = 10.0


def _await_listening(server: uvicorn.Server, thread: threading.Thread, *, port: int) -> None:
    """Wait until the server accepts connections, or stop with an actionable message."""
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while not server.started:
        if not thread.is_alive():
            # uvicorn only logs the bind error (address in use, permission denied).
            typer.echo(
                f"Could not start the console on port {port}. "
                "Is another process using it? Try --port 0 for a free port.",
                err=True,
            )
            raise typer.Exit(code=1)
        if time.monotonic() > deadline:
            server.should_exit = True
            thread.join()
            typer.echo(f"The console did not start within {STARTUP_TIMEOUT_SECONDS:g}s.", err=True)
            raise typer.Exit(code=1)
        time.sleep(0.05)


def serve(console_app: FastAPI, *, port: int, address_path: str, open_browser: bool) -> None:
    """Serve ``console_app`` on loopback until Ctrl+C.

    The server runs on a daemon thread so this thread stays free to open the
    browser and to turn Ctrl+C into a clean shutdown; uvicorn only installs its
    own signal handlers on the main thread.
    """
    # Deferred import (#886): the CLI imports this module for every command, and a
    # hook call must not pay for a web server it never starts.
    import uvicorn

    config = uvicorn.Config(
        console_app, host="127.0.0.1", port=port, log_level="warning", log_config=None
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="basic-memory-console", daemon=True)
    thread.start()
    _await_listening(server, thread, port=port)

    listening_port = server.servers[0].sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{listening_port}{address_path}"
    typer.echo(f"Basic Memory console: {url}")
    typer.echo("Press Ctrl+C to stop.")
    try:
        if open_browser:
            webbrowser.open(url)
        # A timed join keeps Ctrl+C deliverable: an untimed join hides it until the
        # server exits on its own, which it never does.
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join()


@app.command()
def ui(
    project: Annotated[
        Optional[str], typer.Option(help="Project to open. Defaults to the default project.")
    ] = None,
    port: Annotated[
        int, typer.Option(help="Loopback port to listen on. 0 picks a free port (the default).")
    ] = DEFAULT_PORT,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="Print the address instead of opening a browser."),
    ] = False,
) -> None:
    """Serve the local read-only console and open it in a browser.

    The console reads the same projects and inbox as the MCP server and never
    writes. It listens on 127.0.0.1 only, and its address carries a secret token
    for this launch: anyone who has the address can read the memory it shows.
    """
    config = get_container().config
    if project is not None and project not in config.projects:
        raise typer.BadParameter(f"Project '{project}' is not configured", param_hint="'--project'")
    if not 0 <= port <= 65535:
        raise typer.BadParameter("Must be between 0 and 65535", param_hint="'--port'")
    # Nothing is chosen automatically, as for every other command. Stopping here
    # with the way out beats a server whose only page loads into an error.
    default = config.default_project
    if project is None and default not in config.projects:
        available = ", ".join(sorted(config.projects)) or "none configured"
        missing = (
            "none is configured as the default"
            if default is None
            else f"the default '{default}' is no longer configured"
        )
        raise typer.BadParameter(
            f"No project to open: {missing}. Configured projects: {available}. "
            "Pass --project, or run 'bm project default <name>'.",
            param_hint="'--project'",
        )

    # Deferred import (#886): the CLI imports this module for every command, and the
    # console app loads FastAPI and the database stack.
    from basic_memory.ui.app import create_app

    token = secrets.token_urlsafe(32)
    query: dict[str, str] = {"token": token}
    if project is not None:
        query["project"] = project
    serve(
        create_app(token=token),
        port=port,
        address_path=f"/?{urlencode(query)}",
        open_browser=not no_browser,
    )
