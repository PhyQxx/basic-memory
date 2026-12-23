"""Tests for the macOS global window hotkey module (U01)."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from typing import Any

import pytest

from basic_memory.ui.hotkey import (
    CMD_KEY,
    CONTROL_KEY,
    DEFAULT_HOTKEY,
    EVENT_HOTKEY_EXISTS_ERR,
    HIDE_STATE_KEY,
    OPTION_KEY,
    SHIFT_KEY,
    HotkeyConflictError,
    InvalidHotkeyError,
    WindowToggleController,
    attach_hide_signal,
    parse_hotkey,
    register_macos_hotkey,
)


def test_parse_hotkey_parses_default_and_aliases() -> None:
    default = parse_hotkey(DEFAULT_HOTKEY)
    assert default.modifiers == OPTION_KEY
    assert default.key_code == 49  # kVK_Space
    assert default.canonical == "option+space"

    combo = parse_hotkey("  Cmd + Shift + K ")
    assert combo.modifiers == (CMD_KEY | SHIFT_KEY)
    assert combo.key_code == 40  # kVK_ANSI_K
    assert combo.canonical == "cmd+shift+k"

    ctrl_alt = parse_hotkey("control+alt+f2")
    assert ctrl_alt.modifiers == (CONTROL_KEY | OPTION_KEY)
    assert ctrl_alt.canonical == "ctrl+option+f2"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "space",  # no modifier
        "cmd+shift",  # no key
        "cmd+unknownkey",
        "hyper+space",
        "cmd+a+b",  # two keys
    ],
)
def test_parse_hotkey_rejects_invalid_specs(bad: str) -> None:
    with pytest.raises(InvalidHotkeyError):
        parse_hotkey(bad)


class _FakeWindowHandle:
    def __init__(self) -> None:
        self.events: list[str] = []

    def show(self) -> None:
        self.events.append("show")

    def hide(self) -> None:
        self.events.append("hide")

    def run_js(self, script: str) -> None:
        self.events.append(f"js:{script}")


def test_window_toggle_controller_shows_focuses_and_hides() -> None:
    win = _FakeWindowHandle()
    activated: list[str] = []
    controller = WindowToggleController(win, activate=lambda: activated.append("front"))

    # Window starts visible: first press hides it.
    controller.toggle()
    assert win.events == ["hide"]
    assert activated == []

    # Second press shows, activates the app, and focuses the search box.
    controller.toggle()
    assert win.events[1] == "show"
    assert activated == ["front"]
    assert "__bmFocusSearch" in win.events[2]

    # Esc from JS hides it and keeps toggle state aligned so next hotkey shows it.
    controller.hide_window()
    assert win.events[-1] == "hide"
    controller.toggle()
    assert win.events[-2] == "show"


def test_attach_hide_signal_hides_only_on_hide_state_key() -> None:
    handlers: list[Callable[[Any, str, Any], None]] = []

    class _FakeState:
        def __iadd__(self, handler: Callable[[Any, str, Any], None]) -> "_FakeState":
            handlers.append(handler)
            return self

    win = _FakeWindowHandle()
    controller = WindowToggleController(win, activate=lambda: None)
    attach_hide_signal(_FakeState(), controller)
    assert len(handlers) == 1

    # Unrelated state updates must not hide the window.
    handlers[0]("change", "other_key", 1)
    assert win.events == []

    # Updating bm_hide_seq hides the window cleanly.
    handlers[0]("change", HIDE_STATE_KEY, 1)
    assert win.events == ["hide"]

    # Next toggle shows and focuses search again.
    controller.toggle()
    assert win.events[1] == "show"


class _FakeCarbon:
    """In-memory stub for Carbon HIToolbox hotkey C functions."""

    def __init__(self, *, register_status: int = 0) -> None:
        self.register_status = register_status
        self.installed = 0
        self.removed = 0
        self.registered: list[tuple[int, int]] = []
        self.unregistered = 0

    def GetApplicationEventTarget(self) -> int:
        return 0x1234

    def InstallEventHandler(self, target, callback, count, spec_ptr, user_data, out_ref) -> int:
        self.installed += 1
        ctypes.cast(out_ref, ctypes.POINTER(ctypes.c_void_p))[0] = 0x5678
        return 0

    def RegisterEventHotKey(self, key_code, modifiers, hotkey_id, target, options, out_ref) -> int:
        self.registered.append((int(key_code), int(modifiers)))
        if self.register_status != 0:
            return self.register_status
        ctypes.cast(out_ref, ctypes.POINTER(ctypes.c_void_p))[0] = 0x9ABC
        return 0

    def UnregisterEventHotKey(self, ref) -> int:
        self.unregistered += 1
        return 0

    def RemoveEventHandler(self, ref) -> int:
        self.removed += 1
        return 0


def test_register_macos_hotkey_registers_and_releases_cleanly_on_exit() -> None:
    carbon = _FakeCarbon()
    spec = parse_hotkey("option+space")

    with register_macos_hotkey(spec, lambda: None, carbon_lib=carbon) as reg:
        assert carbon.installed == 1
        assert carbon.registered == [(spec.key_code, spec.modifiers)]
        assert carbon.unregistered == 0
        assert reg.spec == spec

    assert carbon.unregistered == 1
    assert carbon.removed == 1
    # Unregistering again is a safe no-op.
    reg.unregister()
    assert carbon.unregistered == 1
    assert carbon.removed == 1


def test_register_macos_hotkey_reports_conflict_and_cleans_up_handler() -> None:
    carbon = _FakeCarbon(register_status=EVENT_HOTKEY_EXISTS_ERR)
    spec = parse_hotkey("option+space")

    with pytest.raises(HotkeyConflictError, match="option\\+space"):
        register_macos_hotkey(spec, lambda: None, carbon_lib=carbon)

    # Event handler installed before RegisterEventHotKey must be removed on conflict.
    assert carbon.installed == 1
    assert carbon.removed == 1
    assert carbon.unregistered == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Carbon integration check")
def test_register_macos_hotkey_real_carbon_register_and_release() -> None:
    # Smoke-test real Carbon registration + release on macOS with an uncommon combo.
    spec = parse_hotkey("ctrl+option+shift+f12")
    with register_macos_hotkey(spec, lambda: None):
        pass
