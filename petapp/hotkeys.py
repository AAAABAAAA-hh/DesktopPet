"""Windows system-wide hotkeys (Boss Key & Quick Chat) via ``RegisterHotKey``.

Runs purely through standard Win32 ``user32.RegisterHotKey`` + a Qt native event
filter (no keyboard hook, no keylogging).  Silently becomes a no-op on non-Windows
or headless test platforms.
"""

from __future__ import annotations

import ctypes
import logging
from typing import Any, Callable

from PyQt6.QtCore import QAbstractNativeEventFilter, QCoreApplication
from PyQt6.QtGui import QGuiApplication

from . import win32

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

HOTKEY_BOSS_ID = 0x444B
HOTKEY_CHAT_ID = 0x444C

#: Virtual-key codes: 'H' (Hide/Show Boss Key) and 'K' (Quick Chat)
VK_H = 0x48
VK_K = 0x4B


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey: Callable[[int], None]) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, eventType: Any, message: Any) -> tuple[bool, Any]:  # noqa: N802, N803
        if not win32.IS_WINDOWS:
            return False, 0
        try:
            if bytes(eventType) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._on_hotkey(int(msg.wParam))
                return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkeyManager:
    """Register and dispatch Deskling's system-wide shortcuts cleanly."""

    def __init__(
        self,
        *,
        on_boss_key: Callable[[], None],
        on_quick_chat: Callable[[], None],
    ) -> None:
        self._on_boss_key = on_boss_key
        self._on_quick_chat = on_quick_chat
        self._filter: _WinHotkeyFilter | None = None
        self._registered_ids: set[int] = set()
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    @property
    def registered_ids(self) -> set[int]:
        return set(self._registered_ids)

    def _is_headless(self) -> bool:
        platform = (QGuiApplication.platformName() or "").lower()
        return platform in {"offscreen", "minimal", "minimalegl"}

    def start(self) -> bool:
        if self._active:
            return True
        if not win32.IS_WINDOWS or self._is_headless():
            return False
        app = QCoreApplication.instance()
        if app is None:
            return False
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
            for hid, vk in ((HOTKEY_BOSS_ID, VK_H), (HOTKEY_CHAT_ID, VK_K)):
                if user32.RegisterHotKey(None, hid, mods, vk):
                    self._registered_ids.add(hid)
                else:
                    log.debug("注册全局快捷键失败 (id=0x%X, vk=0x%X)", hid, vk)
            if not self._registered_ids:
                return False
            self._filter = _WinHotkeyFilter(self._dispatch)
            app.installNativeEventFilter(self._filter)
            self._active = True
            return True
        except Exception as exc:
            log.debug("全局快捷键初始化失败: %s", exc)
            self.stop()
            return False

    def stop(self) -> None:
        app = QCoreApplication.instance()
        if self._filter is not None and app is not None:
            try:
                app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
        self._filter = None
        if win32.IS_WINDOWS and self._registered_ids:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                for hid in list(self._registered_ids):
                    user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._registered_ids.clear()
        self._active = False

    def _dispatch(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_BOSS_ID:
            self._on_boss_key()
        elif hotkey_id == HOTKEY_CHAT_ID:
            self._on_quick_chat()
