"""Optional macOS global hotkey support for ``bm ui --window --hotkey`` (stage 6b).

Uses macOS Carbon's ``RegisterEventHotKey`` via ``ctypes`` so global shortcuts work
without Accessibility permission prompts, report conflicts directly through OSStatus,
and require no extra packages beyond the ``desktop`` extra.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from typing import Any, Protocol

DEFAULT_HOTKEY = "option+space"
HIDE_STATE_KEY = "bm_hide_seq"

# Carbon modifier bitmasks (Events.h).
CMD_KEY = 1 << 8
SHIFT_KEY = 1 << 9
OPTION_KEY = 1 << 11
CONTROL_KEY = 1 << 12

# Carbon event constants (CarbonEvents.h).
_K_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_K_EVENT_HOTKEY_PRESSED = 5
_HOTKEY_SIGNATURE = int.from_bytes(b"BMUI", "big")
EVENT_HOTKEY_EXISTS_ERR = -9878

_MODIFIER_ALIASES: dict[str, tuple[str, int]] = {
    "cmd": ("cmd", CMD_KEY),
    "command": ("cmd", CMD_KEY),
    "meta": ("cmd", CMD_KEY),
    "super": ("cmd", CMD_KEY),
    "ctrl": ("ctrl", CONTROL_KEY),
    "control": ("ctrl", CONTROL_KEY),
    "option": ("option", OPTION_KEY),
    "opt": ("option", OPTION_KEY),
    "alt": ("option", OPTION_KEY),
    "shift": ("shift", SHIFT_KEY),
}
_MODIFIER_ORDER = ("cmd", "ctrl", "option", "shift")

# ANSI macOS virtual keycodes (HIToolbox/Events.h).
_KEY_CODES: dict[str, tuple[str, int]] = {
    "a": ("a", 0),
    "s": ("s", 1),
    "d": ("d", 2),
    "f": ("f", 3),
    "h": ("h", 4),
    "g": ("g", 5),
    "z": ("z", 6),
    "x": ("x", 7),
    "c": ("c", 8),
    "v": ("v", 9),
    "b": ("b", 11),
    "q": ("q", 12),
    "w": ("w", 13),
    "e": ("e", 14),
    "r": ("r", 15),
    "y": ("y", 16),
    "t": ("t", 17),
    "1": ("1", 18),
    "2": ("2", 19),
    "3": ("3", 20),
    "4": ("4", 21),
    "6": ("6", 22),
    "5": ("5", 23),
    "9": ("9", 25),
    "7": ("7", 26),
    "8": ("8", 28),
    "0": ("0", 29),
    "o": ("o", 31),
    "u": ("u", 32),
    "i": ("i", 34),
    "p": ("p", 35),
    "return": ("return", 36),
    "enter": ("return", 36),
    "l": ("l", 37),
    "j": ("j", 38),
    "k": ("k", 40),
    "n": ("n", 45),
    "m": ("m", 46),
    "tab": ("tab", 48),
    "space": ("space", 49),
    "escape": ("escape", 53),
    "esc": ("escape", 53),
    "f5": ("f5", 96),
    "f6": ("f6", 97),
    "f7": ("f7", 98),
    "f3": ("f3", 99),
    "f8": ("f8", 100),
    "f9": ("f9", 101),
    "f11": ("f11", 103),
    "f10": ("f10", 109),
    "f12": ("f12", 111),
    "f4": ("f4", 118),
    "f2": ("f2", 120),
    "f1": ("f1", 122),
}


class InvalidHotkeyError(ValueError):
    """Raised when a user-supplied hotkey string cannot be parsed."""


class HotkeyConflictError(RuntimeError):
    """Raised when macOS refuses to register a global hotkey (typically a shortcut conflict)."""


@dataclass(frozen=True, slots=True)
class HotkeySpec:
    """Validated macOS global shortcut specification."""

    canonical: str
    key_code: int
    modifiers: int


def parse_hotkey(spec: str) -> HotkeySpec:
    """Parse a shortcut string such as ``option+space`` or ``cmd+shift+k``."""
    parts = [part.strip().lower() for part in spec.split("+") if part.strip()]
    if not parts:
        raise InvalidHotkeyError("Hotkey cannot be empty (example: 'option+space').")

    seen_mods: set[str] = set()
    modifiers = 0
    key_name: str | None = None
    key_code: int | None = None

    for part in parts:
        if part in _MODIFIER_ALIASES:
            canonical_mod, mask = _MODIFIER_ALIASES[part]
            seen_mods.add(canonical_mod)
            modifiers |= mask
            continue
        if part in _KEY_CODES:
            if key_name is not None:
                raise InvalidHotkeyError(
                    f"Hotkey '{spec}' names more than one key ('{key_name}' and '{part}')."
                )
            key_name, key_code = _KEY_CODES[part]
            continue
        raise InvalidHotkeyError(
            f"Unknown key or modifier '{part}' in hotkey '{spec}' (example: 'option+space')."
        )

    if not seen_mods:
        raise InvalidHotkeyError(
            f"Hotkey '{spec}' must include at least one modifier (cmd, option, ctrl, or shift)."
        )
    if key_name is None or key_code is None:
        raise InvalidHotkeyError(
            f"Hotkey '{spec}' is missing a main key (example: 'option+space')."
        )

    ordered_mods = [mod for mod in _MODIFIER_ORDER if mod in seen_mods]
    canonical = "+".join([*ordered_mods, key_name])
    return HotkeySpec(canonical=canonical, key_code=key_code, modifiers=modifiers)


class HotkeyWindow(Protocol):
    """Minimum pywebview Window surface used by the toggle controller."""

    def show(self) -> None: ...
    def hide(self) -> None: ...
    # pywebview's evaluate_js wraps code in eval(...), which the console's strict CSP
    # rejects; run_js invokes WKWebView.evaluateJavaScript directly without eval.
    def run_js(self, script: str) -> Any: ...


class WindowStateChannel(Protocol):
    """Subset of pywebview's ``Window.state`` used to receive CSP-safe hide signals."""

    def __iadd__(self, handler: Callable[[Any, str, Any], None]) -> Any: ...


class StatefulHotkeyWindow(HotkeyWindow, Protocol):
    """Hotkey window handle exposing pywebview's state event channel."""

    state: WindowStateChannel


def _activate_macos_app() -> None:  # pragma: no cover
    """Bring the desktop console app to the foreground when shown via global hotkey."""
    try:
        appkit = import_module("AppKit")
        appkit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    except Exception:
        pass


class WindowToggleController:
    """Show/hide a desktop console window and focus its search input on summon.

    Also exposed as pywebview ``js_api`` so pressing Escape in the console hides
    the window while keeping the loopback server running for instant re-open.
    """

    def __init__(
        self,
        window: HotkeyWindow,
        *,
        activate: Callable[[], None] = _activate_macos_app,
    ) -> None:
        self._window = window
        self._activate = activate
        self._visible = True

    def toggle(self) -> None:
        """Hide when visible; otherwise show, foreground, and focus the search field."""
        if self._visible:
            self.hide_window()
            return
        self._window.show()
        self._activate()
        self._window.run_js("window.__bmFocusSearch && window.__bmFocusSearch()")
        self._visible = True

    def hide_window(self) -> None:
        """Hide the window without stopping the console server."""
        self._window.hide()
        self._visible = False


def attach_hide_signal(state: WindowStateChannel, controller: WindowToggleController) -> None:
    """Hide the window on ``pywebviewStateUpdate`` messages without triggering ``evaluate_js``.

    pywebview's normal JS API bridge unconditionally calls ``window.evaluate_js(...)``
    to resolve return promises, which logs an ``EvalError`` under the console's strict
    CSP. Updating ``window.state`` returns immediately without evaluating JavaScript.
    """

    def _on_state_change(_event_type: Any, key: str, _value: Any) -> None:
        if key == HIDE_STATE_KEY:
            controller.hide_window()

    state += _on_state_change


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_EVENT_HANDLER_PROC = ctypes.CFUNCTYPE(
    ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)


def _load_carbon() -> Any:  # pragma: no cover
    path = ctypes.util.find_library("Carbon")
    if not path:
        raise HotkeyConflictError("macOS Carbon framework could not be located.")
    lib = ctypes.CDLL(path)
    lib.GetApplicationEventTarget.restype = ctypes.c_void_p
    lib.GetApplicationEventTarget.argtypes = []
    lib.InstallEventHandler.restype = ctypes.c_int32
    lib.InstallEventHandler.argtypes = [
        ctypes.c_void_p,
        _EVENT_HANDLER_PROC,
        ctypes.c_uint32,
        ctypes.POINTER(_EventTypeSpec),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.RegisterEventHotKey.restype = ctypes.c_int32
    lib.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        _EventHotKeyID,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.UnregisterEventHotKey.restype = ctypes.c_int32
    lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
    lib.RemoveEventHandler.restype = ctypes.c_int32
    lib.RemoveEventHandler.argtypes = [ctypes.c_void_p]
    return lib


class MacHotkeyRegistration:
    """Handle to a registered Carbon global hotkey; releases resources on exit."""

    def __init__(
        self,
        *,
        spec: HotkeySpec,
        carbon_lib: Any,
        hotkey_ref: ctypes.c_void_p,
        handler_ref: ctypes.c_void_p,
        callback_ref: Any,
    ) -> None:
        self.spec = spec
        self._carbon = carbon_lib
        self._hotkey_ref: ctypes.c_void_p | None = hotkey_ref
        self._handler_ref: ctypes.c_void_p | None = handler_ref
        # Keep the ctypes callback wrapper alive for the lifetime of the registration.
        self._callback_ref = callback_ref

    def unregister(self) -> None:
        """Release the global hotkey and Carbon event handler (idempotent)."""
        if self._hotkey_ref is not None:
            self._carbon.UnregisterEventHotKey(self._hotkey_ref)
            self._hotkey_ref = None
        if self._handler_ref is not None:
            self._carbon.RemoveEventHandler(self._handler_ref)
            self._handler_ref = None
        self._callback_ref = None

    def __enter__(self) -> MacHotkeyRegistration:
        return self

    def __exit__(self, *exc: object) -> None:
        self.unregister()


def register_macos_hotkey(
    spec: HotkeySpec,
    callback: Callable[[], None],
    *,
    carbon_lib: Any | None = None,
) -> MacHotkeyRegistration:
    """Register a global macOS hotkey and invoke ``callback`` on each press.

    Raises ``HotkeyConflictError`` when macOS refuses the shortcut (for example,
    another app or Spotlight already owns it), releasing any partial registration.
    """
    carbon = carbon_lib if carbon_lib is not None else _load_carbon()
    target = carbon.GetApplicationEventTarget()
    event_spec = _EventTypeSpec(_K_EVENT_CLASS_KEYBOARD, _K_EVENT_HOTKEY_PRESSED)

    def _on_event(_next_handler: Any, _event: Any, _user_data: Any) -> int:  # pragma: no cover
        try:
            callback()
        except Exception:
            pass
        return 0

    handler_cb = _EVENT_HANDLER_PROC(_on_event)
    handler_ref = ctypes.c_void_p()
    install_status = carbon.InstallEventHandler(
        target,
        handler_cb,
        1,
        ctypes.byref(event_spec),
        None,
        ctypes.byref(handler_ref),
    )
    if install_status != 0:
        raise HotkeyConflictError(
            f"Could not install macOS hotkey handler for '{spec.canonical}' "
            f"(OSStatus {install_status})."
        )

    hotkey_id = _EventHotKeyID(_HOTKEY_SIGNATURE, 1)
    hotkey_ref = ctypes.c_void_p()
    reg_status = carbon.RegisterEventHotKey(
        spec.key_code,
        spec.modifiers,
        hotkey_id,
        target,
        0,
        ctypes.byref(hotkey_ref),
    )
    if reg_status != 0:
        carbon.RemoveEventHandler(handler_ref)
        reason = (
            "already in use by another app or system shortcut"
            if reg_status == EVENT_HOTKEY_EXISTS_ERR
            else f"OSStatus {reg_status}"
        )
        raise HotkeyConflictError(
            f"Could not register hotkey '{spec.canonical}': {reason}. "
            "Try another shortcut such as --hotkey option+shift+space."
        )

    return MacHotkeyRegistration(
        spec=spec,
        carbon_lib=carbon,
        hotkey_ref=hotkey_ref,
        handler_ref=handler_ref,
        callback_ref=handler_cb,
    )
