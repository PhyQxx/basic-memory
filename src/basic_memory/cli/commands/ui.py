"""``bm ui``: serve the local read-only console in a browser tab or in a window of its own."""

# PEP 563 lazy annotations keep uvicorn and the console app out of module import (#886).
from __future__ import annotations

import contextlib
import html
import io
import os
import secrets
import shlex
import signal
import sys
import threading
import time
import webbrowser
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Optional, Protocol, cast
from urllib.parse import urlencode

import typer

from basic_memory.cli.app import app
from basic_memory.cli.container import get_container

if TYPE_CHECKING:
    import uvicorn
    from fastapi import FastAPI

    from basic_memory.ui.hotkey import HotkeySpec

# The launch address carries a per-launch token, so nothing can be bookmarked by
# port: a fixed default would only add a way to fail (a port another program holds).
DEFAULT_PORT = 0
STARTUP_TIMEOUT_SECONDS = 10.0

WINDOW_TITLE = "Basic Memory"
# Below this width the page drops into the layout it keeps for phones.
WINDOW_SIZE = (1200, 780)
WINDOW_MIN_SIZE = (880, 600)
# One line per way basic-memory is installed (the README starts with uv tool): the extra
# has to land in the installation that provides the very ``bm`` that was run.
DESKTOP_EXTRA_HINT = (
    "Opening a window needs the desktop extra (pywebview). Add it with one of:\n"
    "  pip install 'basic-memory[desktop]'\n"
    "  uv sync --extra desktop                  (a uv project)\n"
    '  uv tool install "basic-memory[desktop]"  (a uv tool)'
)
APP_NAME = "Basic Memory"
HOTKEY_ENV_VAR = "BASIC_MEMORY_UI_HOTKEY"

APP_INFO_PLIST = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key><string>en</string>
    <key>CFBundleExecutable</key><string>{APP_NAME}</string>
    <key>CFBundleIdentifier</key><string>local.basic-memory.console</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleName</key><string>{APP_NAME}</string>
    <key>CFBundleDisplayName</key><string>{APP_NAME}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
"""


class WindowLib(Protocol):
    """What the window mode uses of pywebview, the optional ``desktop`` extra."""

    def create_window(
        self,
        title: str,
        *,
        url: str | None = None,
        html: str | None = None,
        width: int,
        height: int,
        min_size: tuple[int, int],
        text_select: bool,
        js_api: object | None = None,
    ) -> object: ...

    def start(self) -> None: ...


def _window_lib() -> WindowLib:
    """pywebview, or a stop with the way out: it is an optional install."""
    try:
        module = import_module("webview")
    except ImportError:
        typer.echo(DESKTOP_EXTRA_HINT, err=True)
        raise typer.Exit(code=1) from None
    # Loaded by name and named as WindowLib here: a plain import would leave the type
    # checker with an unresolved module wherever the extra is not installed.
    return cast("WindowLib", module)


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


def serve(
    console_app: FastAPI,
    *,
    port: int,
    address_path: str,
    open_browser: bool,
    window: WindowLib | None = None,
    hotkey: HotkeySpec | None = None,
) -> None:
    """Serve ``console_app`` on loopback until Ctrl+C, or until its window is closed.

    The server runs on a daemon thread so this thread stays free: to open the
    browser and to turn Ctrl+C into a clean shutdown (uvicorn only installs its
    own signal handlers on the main thread), or to run the window's event loop.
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
    try:
        if window is not None:
            if hotkey is not None:
                typer.echo(f"Hotkey: {hotkey.canonical} (show/hide and focus search).")
            typer.echo("Close the window to stop.")
            _show_in_window(window, url, hotkey=hotkey)
        else:
            typer.echo("Press Ctrl+C to stop.")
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


def _show_in_window(window: WindowLib, url: str, *, hotkey: HotkeySpec | None = None) -> None:
    """Show the console in a native window, and return once that window is closed.

    The window's event loop has to own the main thread, which is free here because
    the server has a thread of its own.
    """
    if hotkey is None:
        window.create_window(
            WINDOW_TITLE,
            url=url,
            width=WINDOW_SIZE[0],
            height=WINDOW_SIZE[1],
            min_size=WINDOW_MIN_SIZE,
            # Titles, paths and snippets are there to be copied.
            text_select=True,
        )
        # Ctrl+C must still stop a console started from a terminal. The native event loop
        # never hands control back to Python, so Python's own handler would wait forever;
        # the default action ends the process at once, which costs nothing: the console
        # only reads.
        previous = signal.signal(signal.SIGINT, signal.SIG_DFL)
        try:
            window.start()
        finally:
            signal.signal(signal.SIGINT, previous)
        return

    from basic_memory.ui.hotkey import (
        HotkeyConflictError,
        StatefulHotkeyWindow,
        WindowToggleController,
        attach_hide_signal,
        register_macos_hotkey,
    )

    controller_ref: list[WindowToggleController] = []

    class _WindowJsApi:
        def hide_window(self) -> None:  # pragma: no cover
            if controller_ref:
                controller_ref[0].hide_window()

    handle = window.create_window(
        WINDOW_TITLE,
        url=url,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=WINDOW_MIN_SIZE,
        text_select=True,
        js_api=_WindowJsApi(),
    )
    window_handle = cast("StatefulHotkeyWindow", handle)
    controller = WindowToggleController(window_handle)
    controller_ref.append(controller)
    attach_hide_signal(window_handle.state, controller)

    try:
        registration = register_macos_hotkey(hotkey, controller.toggle)
    except HotkeyConflictError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None

    previous = signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        with registration:
            window.start()
    finally:
        signal.signal(signal.SIGINT, previous)


# --- The application behind a double-click ---


def _install_app(*, hotkey: str | None = None) -> None:
    """Write the macOS application that opens the window, and say where it is."""
    if sys.platform != "darwin":
        raise typer.BadParameter(
            "An application bundle is a macOS thing. On Windows, put a shortcut to "
            "basic-memory-ui.exe (in the Scripts folder of this environment) in the Start menu.",
            param_hint="'--install-app'",
        )
    hotkey_spec: HotkeySpec | None = None
    if hotkey is not None:
        from basic_memory.ui.hotkey import InvalidHotkeyError, parse_hotkey

        try:
            hotkey_spec = parse_hotkey(hotkey)
        except InvalidHotkeyError as error:
            raise typer.BadParameter(str(error), param_hint="'--hotkey'") from None
    # Checked first: an application whose first start fails with nothing on screen helps nobody.
    _window_lib()
    launcher = Path(sys.executable).with_name("basic-memory-ui")
    if not launcher.is_file():
        raise typer.BadParameter(
            f"No windowed launcher at '{launcher}'. It is looked for next to the interpreter "
            "that runs this bm, where a virtual environment or 'uv tool install' puts it. "
            "Install basic-memory that way, then run this again.",
            param_hint="'--install-app'",
        )
    destination = Path.home() / "Applications" / f"{APP_NAME}.app"
    if destination.exists():
        raise typer.BadParameter(
            f"'{destination}' already exists. Remove it to install again.",
            param_hint="'--install-app'",
        )
    _write_app_bundle(launcher, destination, hotkey=hotkey_spec)
    if hotkey_spec is not None:
        typer.echo(
            f"Installed {destination} (hotkey: {hotkey_spec.canonical}). "
            "Open it like any other application: it opens the console in a window."
        )
    else:
        typer.echo(
            f"Installed {destination}. Open it like any other application: it opens the console in a window."
        )


def _write_app_bundle(
    launcher: Path, destination: Path, *, hotkey: HotkeySpec | None = None
) -> None:
    """A macOS application is two text files, so nothing is compiled or signed.

    It runs the windowed launcher next to this interpreter: the application and the
    ``bm`` that every AI tool runs stay the same installation, and so the same
    database schema.
    """
    contents = destination / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Info.plist").write_text(APP_INFO_PLIST, encoding="utf-8")
    executable = contents / "MacOS" / APP_NAME
    if hotkey is None:
        script = f"#!/bin/sh\nexec {shlex.quote(str(launcher))}\n"
    else:
        script = (
            "#!/bin/sh\n"
            f"export {HOTKEY_ENV_VAR}={shlex.quote(hotkey.canonical)}\n"
            f"exec {shlex.quote(str(launcher))}\n"
        )
    executable.write_text(script, encoding="utf-8")
    executable.chmod(0o755)


def _failure_page(message: str) -> str:
    """What a start that failed shows when no terminal is there to print it."""
    return (
        '<!doctype html><meta charset="utf-8"><title>Basic Memory</title>'
        "<body style=\"font:14px -apple-system, 'Segoe UI', sans-serif;margin:24px;color:#1d1d1f\">"
        "<h2>Basic Memory could not start</h2>"
        '<pre style="white-space:pre-wrap;font:12.5px ui-monospace, Menlo, Consolas, monospace">'
        f"{html.escape(message)}</pre></body>"
    )


def _run_cli(arguments: list[str]) -> int:
    """Run one ``bm`` command line the way the ``bm`` script does, and return its exit status."""
    # basic_memory.cli.main imports this module to register ``ui``.
    from basic_memory.cli.main import app as cli_app

    try:
        # Named ``bm`` in what it prints: the usage lines then name a command the person
        # can run, which the launcher behind a double-click is not (it takes no arguments).
        cli_app(arguments, prog_name="bm")
    except SystemExit as stopped:
        # A status that is not a number is a message; the interpreter exits with 1 for it.
        return 1 if isinstance(stopped.code, str) else (stopped.code or 0)
    return 0


def open_window() -> None:
    """``basic-memory-ui``: the console window for a shortcut or the Applications folder.

    Started that way there is no terminal, so a start that fails is shown in a window
    of its own instead of being lost.
    """
    try:
        window = _window_lib()
    except typer.Exit as stopped:
        # A command line turns this exit into a status; nothing else does that here.
        raise SystemExit(stopped.exit_code) from None
    # The console address carries the token of this launch; it is kept only to be shown
    # when something went wrong.
    report = io.StringIO()
    cli_args = ["ui", "--window"]
    configured_hotkey = os.environ.get(HOTKEY_ENV_VAR, "").strip()
    if configured_hotkey:
        cli_args.extend(["--hotkey", configured_hotkey])
    with contextlib.redirect_stdout(report), contextlib.redirect_stderr(report):
        status = _run_cli(cli_args)
    if status != 0:
        window.create_window(
            WINDOW_TITLE,
            html=_failure_page(report.getvalue()),
            # Wide enough for a message laid out in the 80 columns a terminal is assumed
            # to have when there is none.
            width=720,
            height=420,
            min_size=(400, 240),
            text_select=True,
        )
        window.start()
    raise SystemExit(status)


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
    window: Annotated[
        bool,
        typer.Option(
            "--window",
            help="Open the console in a window of its own instead of a browser tab. "
            "Needs the desktop extra.",
        ),
    ] = False,
    install_app: Annotated[
        bool,
        typer.Option(
            "--install-app",
            help="Write a Basic Memory application into ~/Applications that opens the window, "
            "then exit. macOS only.",
        ),
    ] = False,
    hotkey: Annotated[
        Optional[str],
        typer.Option(
            "--hotkey",
            help="Global macOS shortcut to show/hide the window and focus search "
            "(e.g. 'option+space'). Requires --window or --install-app on macOS.",
        ),
    ] = None,
) -> None:
    """Serve the local read-only console in a browser tab, or in a window with --window.

    The console reads the same projects and inbox as the MCP server and never
    writes. It listens on 127.0.0.1 only, and its address carries a secret token
    for this launch: anyone who has the address can read the memory it shows.
    """
    # Installing asks nothing about projects: the application starts the console later,
    # with whatever is the default by then.
    if install_app:
        _install_app(hotkey=hotkey)
        return
    hotkey_spec: HotkeySpec | None = None
    if hotkey is not None:
        if not window:
            raise typer.BadParameter(
                "--hotkey can only be used together with --window.",
                param_hint="'--hotkey'",
            )
        if sys.platform != "darwin":
            raise typer.BadParameter(
                "Global window hotkeys are currently supported on macOS only.",
                param_hint="'--hotkey'",
            )
        from basic_memory.ui.hotkey import InvalidHotkeyError, parse_hotkey

        try:
            hotkey_spec = parse_hotkey(hotkey)
        except InvalidHotkeyError as error:
            raise typer.BadParameter(str(error), param_hint="'--hotkey'") from None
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
    window_lib = _window_lib() if window else None
    query: dict[str, str] = {"token": token}
    if project is not None:
        query["project"] = project
    if window_lib is not None:
        # The page then drops the window buttons it draws for a browser tab: the real
        # title bar has its own.
        query["window"] = "1"
        if hotkey_spec is not None:
            # Signals the page to use the CSP-safe WKWebView jsBridge for Esc-to-hide.
            query["hotkey"] = "1"
    serve(
        create_app(token=token),
        port=port,
        address_path=f"/?{urlencode(query)}",
        open_browser=not no_browser,
        window=window_lib,
        hotkey=hotkey_spec,
    )
