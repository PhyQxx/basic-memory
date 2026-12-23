"""Tests for `bm ui` wiring: address, token, browser, window, startup failures."""

import plistlib
import shlex
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast, override
from urllib.parse import parse_qs, urlparse

import pytest
import typer
import uvicorn
from fastapi import FastAPI
from typer.testing import CliRunner

import basic_memory.cli.commands.ui as ui_cmd
from basic_memory.cli.app import app

runner = CliRunner()


class _FakeSocket:
    def getsockname(self) -> tuple[str, int]:
        return ("127.0.0.1", 43123)


class FakeServer:
    """Stands in for ``uvicorn.Server``: listens, then stops when told to."""

    last: "FakeServer"

    def __init__(self, config) -> None:
        self.config = config
        self.started = False
        self.should_exit = False
        self.servers: list[SimpleNamespace] = []
        FakeServer.last = self

    def run(self) -> None:
        self.servers = [SimpleNamespace(sockets=[_FakeSocket()])]
        self.started = True
        while not self.should_exit:
            time.sleep(0.005)


class _ServerThatQuits(FakeServer):
    @override
    def run(self) -> None:
        self.servers = [SimpleNamespace(sockets=[_FakeSocket()])]
        self.started = True


class _ServerThatNeverBinds(FakeServer):
    @override
    def run(self) -> None:
        return


class _ServerThatNeverStarts(FakeServer):
    @override
    def run(self) -> None:
        while not self.should_exit:
            time.sleep(0.005)


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query)


def test_ui_opens_a_tokenized_loopback_address(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    def open_then_interrupt(url: str) -> bool:
        opened.append(url)
        raise KeyboardInterrupt

    monkeypatch.setattr(ui_cmd.webbrowser, "open", open_then_interrupt)

    result = runner.invoke(app, ["ui"])

    assert result.exit_code == 0, result.output
    (url,) = opened
    assert url.startswith("http://127.0.0.1:43123/?")
    token = _query(url)["token"][0]
    assert FakeServer.last.config.app.state.ui_token == token
    # The default project is the server's business; only an explicit choice rides in the URL.
    assert "project" not in _query(url)
    # A browser tab is the page's default; it says nothing about a host window.
    assert "window" not in _query(url)
    # Loopback only, and uvicorn must not reconfigure the project's logging.
    assert FakeServer.last.config.host == "127.0.0.1"
    # A free port by default: the per-launch token makes the address unbookmarkable,
    # so a fixed default would only add a way to fail.
    assert ui_cmd.DEFAULT_PORT == 0
    assert FakeServer.last.config.port == 0
    assert FakeServer.last.config.log_config is None
    # Ctrl+C anywhere after startup is a clean shutdown.
    assert FakeServer.last.should_exit is True


def test_ui_honors_port_project_and_no_browser(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(uvicorn, "Server", _ServerThatQuits)
    monkeypatch.setattr(ui_cmd.webbrowser, "open", opened.append)

    result = runner.invoke(app, ["ui", "--port", "0", "--project", "main", "--no-browser"])

    assert result.exit_code == 0, result.output
    assert opened == []
    assert "Basic Memory console: http://127.0.0.1:43123/?" in result.output
    assert _query(_address(result.output)) == {
        "project": ["main"],
        "token": [FakeServer.last.config.app.state.ui_token],
    }
    assert FakeServer.last.config.port == 0


def test_ui_rejects_a_project_that_is_not_configured() -> None:
    result = runner.invoke(app, ["ui", "--project", "nope"])

    assert result.exit_code != 0
    assert "not configured" in result.output


@pytest.mark.parametrize("default", [None, "removed"])
def test_ui_refuses_to_start_when_no_project_can_be_chosen(monkeypatch, default) -> None:
    created: list[object] = []
    monkeypatch.setattr(uvicorn, "Server", lambda config: created.append(config))
    config = SimpleNamespace(
        projects={"notes": "/tmp/notes", "main": "/tmp/main"}, default_project=default
    )
    monkeypatch.setattr(ui_cmd, "get_container", lambda: SimpleNamespace(config=config))

    result = runner.invoke(app, ["ui"])

    # The terminal is where the person still is: refuse here, with the way out.
    assert result.exit_code != 0
    shown = " ".join(result.output.split())
    assert "No project to open" in shown
    assert ("none is configured as the default" in shown) == (default is None)
    assert ("the default 'removed' is no longer configured" in shown) == (default == "removed")
    assert "Configured projects: main, notes." in shown
    assert "--project" in shown
    assert "bm project default <name>" in shown
    assert created == []


def test_ui_rejects_an_out_of_range_port() -> None:
    result = runner.invoke(app, ["ui", "--port", "70000"])

    assert result.exit_code != 0


def test_ui_reports_a_port_it_cannot_bind(monkeypatch) -> None:
    monkeypatch.setattr(uvicorn, "Server", _ServerThatNeverBinds)

    result = runner.invoke(app, ["ui", "--port", "8765", "--no-browser"])

    assert result.exit_code == 1
    assert "Could not start the console on port 8765" in result.output
    assert "--port 0" in result.output


def test_serve_gives_up_when_the_server_never_starts(monkeypatch) -> None:
    monkeypatch.setattr(uvicorn, "Server", _ServerThatNeverStarts)
    monkeypatch.setattr(ui_cmd, "STARTUP_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(typer.Exit) as stopped:
        ui_cmd.serve(FastAPI(), port=0, address_path="/?token=t", open_browser=False)

    assert stopped.value.exit_code == 1
    assert FakeServer.last.should_exit is True


def _address(output: str) -> str:
    for line in output.splitlines():
        if line.startswith("Basic Memory console: "):
            return line.removeprefix("Basic Memory console: ").strip()
    raise AssertionError(f"no console address in output: {output!r}")


# --- The window mode ---


@dataclass
class AskedWindow:
    """One window the window mode asked its library for."""

    title: str
    url: str | None
    html: str | None
    size: tuple[int, int]
    min_size: tuple[int, int]
    text_select: bool


class FakeWindow:
    """Stands in for pywebview: remembers the windows asked for, and closes them at once."""

    def __init__(self) -> None:
        self.created: list[AskedWindow] = []
        self.starts = 0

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
    ) -> object:
        self.created.append(AskedWindow(title, url, html, (width, height), min_size, text_select))
        return object()

    def start(self) -> None:
        self.starts += 1


def _use_window_lib(monkeypatch, window_lib: FakeWindow | None) -> None:
    # The command loads pywebview by name, so whatever sys.modules holds under that name
    # is what it gets; None there is an import that failed.
    monkeypatch.setitem(sys.modules, "webview", cast("ModuleType | None", window_lib))


def test_ui_window_shows_the_address_in_a_window_and_stops_when_it_closes(monkeypatch) -> None:
    window = FakeWindow()
    _use_window_lib(monkeypatch, window)
    opened: list[str] = []
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(ui_cmd.webbrowser, "open", opened.append)
    sigint_before = signal.getsignal(signal.SIGINT)

    result = runner.invoke(app, ["ui", "--window"])

    assert result.exit_code == 0, result.output
    (created,) = window.created
    url = created.url
    assert created.title == "Basic Memory"
    assert created.html is None
    assert url is not None
    assert url.startswith("http://127.0.0.1:43123/?")
    assert _query(url)["token"] == [FakeServer.last.config.app.state.ui_token]
    # Told it has a window, the page drops the window buttons it draws for a browser tab.
    assert _query(url)["window"] == ["1"]
    # Wide enough for the page's desktop layout, and with text left selectable to copy.
    assert created.size == ui_cmd.WINDOW_SIZE
    assert created.min_size[0] >= 860
    assert created.text_select is True
    assert window.starts == 1
    assert opened == []
    assert "Close the window to stop." in result.output
    assert "Ctrl+C" not in result.output
    # Closing the window is the shutdown.
    assert FakeServer.last.should_exit is True
    # Ctrl+C is only set aside while the window's event loop runs.
    assert signal.getsignal(signal.SIGINT) is sigint_before


def test_ui_window_without_the_desktop_extra_stops_with_the_way_out(monkeypatch) -> None:
    created: list[object] = []
    _use_window_lib(monkeypatch, None)
    monkeypatch.setattr(uvicorn, "Server", lambda config: created.append(config))

    result = runner.invoke(app, ["ui", "--window"])

    assert result.exit_code == 1
    shown = " ".join(result.output.split())
    assert "needs the desktop extra" in shown
    assert "pip install 'basic-memory[desktop]'" in shown
    # The README installs with uv tool, where an extra belongs to the requirement itself.
    assert 'uv tool install "basic-memory[desktop]"' in shown
    # Nothing is started, so no database is opened either.
    assert created == []


# --- The launcher behind a double-click ---


def test_open_window_keeps_the_console_address_to_itself(monkeypatch, capsys) -> None:
    window = FakeWindow()
    _use_window_lib(monkeypatch, window)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    with pytest.raises(SystemExit) as stopped:
        ui_cmd.open_window()

    assert stopped.value.code == 0
    (shown,) = window.created
    assert shown.url is not None
    assert shown.url.startswith("http://127.0.0.1:43123/?")
    assert window.starts == 1
    # The address carries the token of the launch; with no terminal it would only end up in a log.
    assert "token=" not in capsys.readouterr().out


def test_open_window_shows_a_failed_start_in_a_window(monkeypatch, capsys) -> None:
    window = FakeWindow()
    _use_window_lib(monkeypatch, window)
    config = SimpleNamespace(projects={}, default_project=None)
    monkeypatch.setattr(ui_cmd, "get_container", lambda: SimpleNamespace(config=config))

    with pytest.raises(SystemExit) as stopped:
        ui_cmd.open_window()

    # The status is the command's own, passed on untouched.
    assert stopped.value.code != 0
    (shown,) = window.created
    assert shown.html is not None
    assert "could not start" in shown.html
    assert "No project to open" in shown.html
    # The usage lines name a command that exists; the launcher takes no arguments.
    assert "Usage: bm ui [OPTIONS]" in shown.html
    # Room for a message laid out in the 80 columns a terminal is assumed to have.
    assert shown.size[0] >= 700
    assert window.starts == 1
    # There is no terminal in front of the person: the message belongs in that window.
    assert "No project to open" not in capsys.readouterr().out


def test_open_window_without_the_desktop_extra_leaves_the_hint_on_stderr(
    monkeypatch, capsys
) -> None:
    _use_window_lib(monkeypatch, None)

    with pytest.raises(SystemExit) as stopped:
        ui_cmd.open_window()

    # Nothing can be put on screen without the window library; a terminal still shows this.
    assert stopped.value.code == 1
    assert "needs the desktop extra" in capsys.readouterr().err


def test_run_cli_counts_an_exit_that_only_carries_a_message_as_a_failure(monkeypatch) -> None:
    def stop_with_a_message(arguments: list[str], **options: object) -> None:
        raise SystemExit("something went wrong")

    monkeypatch.setattr("basic_memory.cli.main.app", stop_with_a_message)

    # The interpreter exits with 1 for a message; the launcher reports the same.
    assert ui_cmd._run_cli(["ui", "--window"]) == 1


# --- The macOS application behind a double-click ---


def _mac_with_windowed_launcher(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    """A macOS machine whose interpreter sits next to a windowed launcher; (launcher, home)."""
    launcher = tmp_path / "env" / "bin" / "basic-memory-ui"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n", encoding="utf-8")
    home = tmp_path / "home"
    _use_window_lib(monkeypatch, FakeWindow())
    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    monkeypatch.setattr(ui_cmd.sys, "executable", str(launcher.with_name("python")))
    monkeypatch.setattr(Path, "home", lambda: home)
    return launcher, home


def test_install_app_writes_a_bundle_that_runs_the_windowed_launcher(monkeypatch, tmp_path) -> None:
    created: list[object] = []
    monkeypatch.setattr(uvicorn, "Server", lambda config: created.append(config))
    launcher, home = _mac_with_windowed_launcher(monkeypatch, tmp_path)

    result = runner.invoke(app, ["ui", "--install-app"])

    assert result.exit_code == 0, result.output
    bundle = home / "Applications" / "Basic Memory.app"
    info = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "Basic Memory"
    assert info["CFBundlePackageType"] == "APPL"
    executable = bundle / "Contents" / "MacOS" / "Basic Memory"
    assert (
        executable.read_text(encoding="utf-8") == f"#!/bin/sh\nexec {shlex.quote(str(launcher))}\n"
    )
    assert executable.stat().st_mode & 0o777 == 0o755
    assert str(bundle) in result.output
    # Installing only writes files; it is the application that starts a console.
    assert created == []


def test_install_app_refuses_to_overwrite_an_existing_application(monkeypatch, tmp_path) -> None:
    launcher, home = _mac_with_windowed_launcher(monkeypatch, tmp_path)
    bundle = home / "Applications" / "Basic Memory.app"
    bundle.mkdir(parents=True)
    (bundle / "mine").write_text("keep", encoding="utf-8")

    result = runner.invoke(app, ["ui", "--install-app"])

    assert result.exit_code != 0
    assert "already exists" in result.output
    assert not (bundle / "Contents").exists()
    assert (bundle / "mine").read_text(encoding="utf-8") == "keep"


def test_install_app_needs_the_windowed_launcher(monkeypatch, tmp_path) -> None:
    _use_window_lib(monkeypatch, FakeWindow())
    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    monkeypatch.setattr(ui_cmd.sys, "executable", str(tmp_path / "nowhere" / "python"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")

    result = runner.invoke(app, ["ui", "--install-app"])

    assert result.exit_code != 0
    assert "No windowed launcher" in result.output
    # Said where the launcher is looked for, and which installations put it there.
    # The panel's border sits between two lines of one sentence, so it is not part of the text.
    said = " ".join(result.output.replace("│", " ").split())
    assert "next to the interpreter" in said
    assert "uv tool install" in said
    assert not (tmp_path / "home" / "Applications").exists()


def test_install_app_points_windows_at_a_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(ui_cmd.sys, "platform", "win32")

    result = runner.invoke(app, ["ui", "--install-app"])

    assert result.exit_code != 0
    assert "basic-memory-ui.exe" in result.output


def test_install_app_writes_canonical_hotkey_env_when_requested(monkeypatch, tmp_path) -> None:
    launcher, home = _mac_with_windowed_launcher(monkeypatch, tmp_path)

    result = runner.invoke(app, ["ui", "--install-app", "--hotkey", " Option + Space "])

    assert result.exit_code == 0, result.output
    executable = home / "Applications" / "Basic Memory.app" / "Contents" / "MacOS" / "Basic Memory"
    assert executable.read_text(encoding="utf-8") == (
        "#!/bin/sh\n"
        "export BASIC_MEMORY_UI_HOTKEY=option+space\n"
        f"exec {shlex.quote(str(launcher))}\n"
    )
    assert executable.stat().st_mode & 0o777 == 0o755
    assert "option+space" in result.output


def test_install_app_rejects_invalid_hotkey_before_creating_bundle(monkeypatch, tmp_path) -> None:
    _launcher, home = _mac_with_windowed_launcher(monkeypatch, tmp_path)

    result = runner.invoke(app, ["ui", "--install-app", "--hotkey", "space"])

    assert result.exit_code != 0
    assert "modifier" in result.output.lower()
    assert not (home / "Applications").exists()


def test_open_window_forwards_hotkey_from_env(monkeypatch) -> None:
    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    monkeypatch.setenv(ui_cmd.HOTKEY_ENV_VAR, "option+space")
    window = FakeHotkeyWindow()
    _use_window_lib(monkeypatch, window)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    registered: list[str] = []

    class _Reg:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    def fake_register(spec, callback):
        registered.append(spec.canonical)
        return _Reg()

    monkeypatch.setattr("basic_memory.ui.hotkey.register_macos_hotkey", fake_register)

    with pytest.raises(SystemExit) as stopped:
        ui_cmd.open_window()

    assert stopped.value.code == 0
    assert registered == ["option+space"]
    assert "hotkey=1" in (window.created[0].url or "")


# --- macOS window hotkey (--hotkey) ---


class _FakeState:
    def __init__(self) -> None:
        self.handlers: list[Callable[[Any, str, Any], None]] = []

    def __iadd__(self, handler: Callable[[Any, str, Any], None]) -> "_FakeState":
        self.handlers.append(handler)
        return self

    def emit(self, key: str, value: object) -> None:
        for handler in self.handlers:
            handler("change", key, value)


class FakeHotkeyWindow(FakeWindow):
    """Fake pywebview supporting ``js_api``, ``state`` signals, and show/hide/run_js."""

    def __init__(self) -> None:
        super().__init__()
        self.js_apis: list[object | None] = []
        self.state = _FakeState()
        self.hidden_calls = 0
        self.last_handle = SimpleNamespace(
            show=lambda: None,
            hide=self._record_hide,
            run_js=lambda script: None,
            state=self.state,
        )

    def _record_hide(self) -> None:
        self.hidden_calls += 1

    @override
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
    ) -> object:
        self.js_apis.append(js_api)
        super().create_window(
            title,
            url=url,
            html=html,
            width=width,
            height=height,
            min_size=min_size,
            text_select=text_select,
        )
        return self.last_handle


def test_ui_hotkey_requires_window_and_macos(monkeypatch) -> None:
    no_window = runner.invoke(app, ["ui", "--hotkey", "option+space"])
    assert no_window.exit_code != 0
    assert "--window" in no_window.output

    monkeypatch.setattr(ui_cmd.sys, "platform", "linux")
    non_mac = runner.invoke(app, ["ui", "--window", "--hotkey", "option+space"])
    assert non_mac.exit_code != 0
    assert "macOS" in non_mac.output


def test_ui_hotkey_rejects_invalid_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    _use_window_lib(monkeypatch, FakeHotkeyWindow())

    result = runner.invoke(app, ["ui", "--window", "--hotkey", "space"])
    assert result.exit_code != 0
    assert "modifier" in result.output.lower()


def test_ui_hotkey_registers_and_releases_around_window_loop(monkeypatch) -> None:
    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    window = FakeHotkeyWindow()
    _use_window_lib(monkeypatch, window)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    events: list[str] = []

    class _Reg:
        def __enter__(self):
            events.append("enter")
            return self

        def __exit__(self, *exc):
            events.append("exit")

    def fake_register(spec, callback):
        events.append(f"register:{spec.canonical}")
        return _Reg()

    monkeypatch.setattr("basic_memory.ui.hotkey.register_macos_hotkey", fake_register)

    result = runner.invoke(app, ["ui", "--window", "--hotkey", "option+space"])

    assert result.exit_code == 0, result.output
    assert events == ["register:option+space", "enter", "exit"]
    assert window.js_apis[0] is not None
    assert "hotkey=1" in (window.created[0].url or "")
    assert "Hotkey: option+space" in result.output
    window.state.emit("other_key", 1)
    assert window.hidden_calls == 0
    window.state.emit("bm_hide_seq", 1)
    assert window.hidden_calls == 1


def test_ui_window_without_hotkey_omits_hotkey_query_param(monkeypatch) -> None:
    window = FakeWindow()
    _use_window_lib(monkeypatch, window)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    result = runner.invoke(app, ["ui", "--window"])

    assert result.exit_code == 0, result.output
    assert "window=1" in (window.created[0].url or "")
    assert "hotkey=1" not in (window.created[0].url or "")


def test_ui_hotkey_conflict_exits_cleanly_without_hanging_server(monkeypatch) -> None:
    from basic_memory.ui.hotkey import HotkeyConflictError

    monkeypatch.setattr(ui_cmd.sys, "platform", "darwin")
    window = FakeHotkeyWindow()
    _use_window_lib(monkeypatch, window)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    def fail_conflict(spec, callback):
        raise HotkeyConflictError(f"Shortcut '{spec.canonical}' is already in use.")

    monkeypatch.setattr("basic_memory.ui.hotkey.register_macos_hotkey", fail_conflict)

    result = runner.invoke(app, ["ui", "--window", "--hotkey", "option+space"])

    assert result.exit_code == 1
    assert "already in use" in result.output
    assert window.starts == 0
    assert FakeServer.last.should_exit is True
