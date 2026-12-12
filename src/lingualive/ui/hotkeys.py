"""Windows global hotkeys using RegisterHotKey; tray remains fallback on conflicts."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000


def parse_shortcut(text: str) -> tuple[int, int] | None:
    parts = [part.strip().lower() for part in text.split("+") if part.strip()]
    if len(parts) < 2:
        return None
    key = parts[-1]
    modifiers = 0
    if "ctrl" in parts or "control" in parts:
        modifiers |= MOD_CONTROL
    if "alt" in parts:
        modifiers |= MOD_ALT
    if len(key) == 1 and key.isalnum():
        return modifiers, ord(key.upper())
    return None


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self.callbacks: dict[int, Callable[[], None]] = {}
        self.failed: list[str] = []

    def register(self, shortcut: str, callback: Callable[[], None]) -> bool:
        if sys.platform != "win32":
            return False
        parsed = parse_shortcut(shortcut)
        if parsed is None:
            self.failed.append(shortcut)
            return False
        modifiers, vk = parsed
        hotkey_id = len(self.callbacks) + 1
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, hotkey_id, modifiers | MOD_NOREPEAT, vk):
            self.failed.append(shortcut)
            return False
        self.callbacks[hotkey_id] = callback
        return True

    def unregister_all(self) -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        for hotkey_id in self.callbacks:
            user32.UnregisterHotKey(None, hotkey_id)
        self.callbacks.clear()

    def nativeEventFilter(self, event_type, message):
        try:
            event_name = (
                event_type
                if isinstance(event_type, str)
                else bytes(event_type).decode("ascii", "ignore")
            )
        except Exception:
            event_name = str(event_type)
        if sys.platform == "win32" and event_name == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                callback = self.callbacks.get(int(msg.wParam))
                if callback:
                    callback()
                    return True, 0
        return False, 0
