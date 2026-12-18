"""Tests for `bm ui` wiring: address, token, browser, startup failures."""

import time
from types import SimpleNamespace
from typing import override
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
