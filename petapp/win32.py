"""Small, dependency-free Windows integration helpers.

Only window styles and foreground-process information are touched here.
No information leaves the computer.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .window import PetWindow

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _sh_query_notification_state = getattr(_shell32, "SHQueryUserNotificationState", None)
    if _sh_query_notification_state is not None:
        _sh_query_notification_state.argtypes = [ctypes.POINTER(ctypes.c_int)]
        _sh_query_notification_state.restype = ctypes.c_long

    # QUERY_USER_NOTIFICATION_STATE values indicating fullscreen / busy presentation
    _QUNS_BUSY = 2
    _QUNS_RUNNING_D3D_FULL_SCREEN = 3
    _QUNS_PRESENTATION_MODE = 4

    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_BORDER = 0x00800000
    WS_DLGFRAME = 0x00400000
    WS_THICKFRAME = 0x00040000
    WS_EX_DLGMODALFRAME = 0x00000001
    WS_EX_WINDOWEDGE = 0x00000100
    WS_EX_CLIENTEDGE = 0x00000200
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_NOACTIVATE = 0x08000000
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    HWND_TOPMOST = wintypes.HWND(-1)

    DWMWA_NCRENDERING_POLICY = 2
    DWMNCRP_DISABLED = 1
    DWMWA_TRANSITIONS_FORCEDISABLED = 3
    DWMWA_WINDOW_CORNER_PREFERENCE = 33
    DWMWA_BORDER_COLOR = 34
    DWMWA_SYSTEMBACKDROP_TYPE = 38
    DWMWCP_DONOTROUND = 1
    DWMSBT_NONE = 1
    DWMWA_COLOR_NONE = 0xFFFFFFFE

    _dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    try:
        _get_long = _user32.GetWindowLongPtrW
        _set_long = _user32.SetWindowLongPtrW
        _get_long.restype = ctypes.c_ssize_t
        _get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _set_long.restype = ctypes.c_ssize_t
        _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    except AttributeError:  # 32-bit Python still has the short forms
        _get_long = _user32.GetWindowLongW
        _set_long = _user32.SetWindowLongW
        _get_long.restype = ctypes.c_long
        _get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _set_long.restype = ctypes.c_long
        _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short

    # Complete 64-bit-safe signatures for window enumeration & perching APIs
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.EnumChildWindows.argtypes = [wintypes.HWND, _WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumChildWindows.restype = wintypes.BOOL

    _get_dpi_for_window = getattr(_user32, "GetDpiForWindow", None)
    if _get_dpi_for_window is not None:
        _get_dpi_for_window.argtypes = [wintypes.HWND]
        _get_dpi_for_window.restype = wintypes.UINT

    MONITOR_DEFAULTTONEAREST = 2

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _hwnd_value(hwnd: int) -> int:
    try:
        return int(hwnd)
    except (TypeError, ValueError):
        return 0


def style_pet_window(hwnd: int, no_activate: bool = True) -> None:
    """Hide from Alt+Tab and (optionally) stop clicks from stealing focus."""

    if not IS_WINDOWS or not hwnd:
        return
    try:
        style = _get_long(wintypes.HWND(hwnd), GWL_EXSTYLE)
        style |= WS_EX_TOOLWINDOW
        style &= ~WS_EX_APPWINDOW
        if no_activate:
            style |= WS_EX_NOACTIVATE
        _set_long(wintypes.HWND(hwnd), GWL_EXSTYLE, style)
    except Exception as exc:
        log.debug("style_pet_window failed: %s", exc)
        return
    strip_window_frame(hwnd)
    place_topmost(hwnd, activate=False)


def _strip_win32_borders(handle: Any) -> None:
    """Clear any Win32 border/edge style bits on a layered pet or WebEngine child HWND."""
    try:
        style = _get_long(handle, GWL_STYLE)
        clean_style = style & ~(WS_BORDER | WS_DLGFRAME | WS_THICKFRAME)
        changed = False
        if clean_style != style:
            _set_long(handle, GWL_STYLE, clean_style)
            changed = True
        ex_style = _get_long(handle, GWL_EXSTYLE)
        clean_ex = ex_style & ~(WS_EX_DLGMODALFRAME | WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE)
        if clean_ex != ex_style:
            _set_long(handle, GWL_EXSTYLE, clean_ex)
            changed = True
        if changed:
            _user32.SetWindowPos(
                handle,
                wintypes.HWND(0),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
    except Exception:
        pass


def strip_window_frame(hwnd: int) -> bool:
    """Remove every piece of OS window decoration around a transparent pet."""

    if not IS_WINDOWS or not hwnd:
        return False
    handle = wintypes.HWND(hwnd)
    _strip_win32_borders(handle)
    applied = False
    attributes = (
        (DWMWA_NCRENDERING_POLICY, DWMNCRP_DISABLED),
        (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND),
        (DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE),
        (DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE),
        (DWMWA_TRANSITIONS_FORCEDISABLED, 1),
    )
    for attribute, value in attributes:
        try:
            data = ctypes.c_int(value)
            result = _dwmapi.DwmSetWindowAttribute(
                handle, wintypes.DWORD(attribute), ctypes.byref(data), ctypes.sizeof(data)
            )
        except Exception:  # pragma: no cover - depends on the OS build
            log.debug("DwmSetWindowAttribute(%s) failed", attribute, exc_info=True)
            continue
        if result == 0:
            applied = True
        else:
            log.debug("DwmSetWindowAttribute(%s) -> 0x%08X", attribute, result & 0xFFFFFFFF)
    # Also strip any border flags from embedded Chromium/QtWebEngine child HWNDs.
    try:
        def _on_child(child_hwnd: int, _lparam: int) -> bool:
            _strip_win32_borders(wintypes.HWND(child_hwnd))
            return True

        _user32.EnumChildWindows(handle, _WNDENUMPROC(_on_child), 0)
    except Exception:
        pass
    return applied


def set_click_through(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT, preserving all other window styles."""

    if not IS_WINDOWS or not hwnd:
        return False
    try:
        hwnd_value = wintypes.HWND(hwnd)
        style = _get_long(hwnd_value, GWL_EXSTYLE)
        if enabled:
            new_style = style | WS_EX_TRANSPARENT
        else:
            new_style = style & ~WS_EX_TRANSPARENT
        if new_style == style:
            return True
        _set_long(hwnd_value, GWL_EXSTYLE, new_style)
        return True
    except Exception as exc:
        log.debug("set_click_through failed: %s", exc)
        return False


def place_topmost(hwnd: int, activate: bool = False) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    flags = SWP_NOSIZE | SWP_NOMOVE
    if not activate:
        flags |= SWP_NOACTIVATE
    try:
        _user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0, flags)
    except Exception as exc:
        log.debug("place_topmost failed: %s", exc)


def escape_pressed() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(_user32.GetAsyncKeyState(0x1B) & 0x8000)
    except Exception:
        return False


def foreground_info() -> tuple[str, str]:
    """Return (executable basename, window title) of the active window."""

    if not IS_WINDOWS:
        return ("", "")
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return ("", "")
    try:
        title_length = _user32.GetWindowTextLengthW(hwnd)
        title_buffer = ctypes.create_unicode_buffer(max(1, title_length + 1))
        _user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        title = title_buffer.value.strip()

        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = ""
        if pid.value:
            handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if handle:
                try:
                    size = wintypes.DWORD(1024)
                    buffer = ctypes.create_unicode_buffer(size.value)
                    if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                        exe = Path(buffer.value).name.lower()
                finally:
                    _kernel32.CloseHandle(handle)
        return (exe, title)
    except Exception as exc:
        log.debug("foreground_info failed: %s", exc)
        return ("", "")


def set_app_user_model_id(app_id: str = "Deskling.DesktopPet") -> None:
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def pet_window_handle(window: "PetWindow") -> int:
    """Safely retrieve the native HWND for a Qt widget."""

    try:
        return _hwnd_value(int(window.winId()))
    except Exception:
        return 0


def window_dpi_scale(hwnd: int) -> float:
    """Return the DPI scale factor (e.g. 1.0, 1.25, 1.5, 2.0) of a Win32 window."""

    if not IS_WINDOWS or not hwnd or _get_dpi_for_window is None:
        return 1.0
    try:
        dpi = int(_get_dpi_for_window(wintypes.HWND(hwnd)))
        if dpi >= 96:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def monitor_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return the physical pixel rectangle of the monitor hosting ``hwnd``."""

    if not IS_WINDOWS or not hwnd:
        return None
    try:
        hmon = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return None


_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_SKIP_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "ApplicationFrameWindow",
}


def _dwm_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        handle = wintypes.HWND(hwnd)
        cloaked = ctypes.c_int(0)
        _dwmapi.DwmGetWindowAttribute(
            handle,
            wintypes.DWORD(_DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        if cloaked.value != 0:
            return None
        rect = wintypes.RECT()
        res = _dwmapi.DwmGetWindowAttribute(
            handle,
            wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res != 0:
            if not _user32.GetWindowRect(handle, ctypes.byref(rect)):
                return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) in physical pixels if window is visible and not minimized."""

    if not IS_WINDOWS or not hwnd:
        return None
    try:
        h = wintypes.HWND(hwnd)
        if not _user32.IsWindow(h) or not _user32.IsWindowVisible(h) or _user32.IsIconic(h):
            return None
        return _dwm_rect(hwnd)
    except Exception:
        return None


def visible_window_perches(exclude_hwnds: set[int] | None = None) -> list[tuple[int, int, int, int, int]]:
    """Enumerate visible top-level app windows in Z-order (topmost first).

    Returns a list of ``(hwnd, left, top, right, bottom)`` in physical pixels,
    suitable for Desktop-Mate-style window top-edge perching.
    """

    if not IS_WINDOWS:
        return []
    exclude = exclude_hwnds or set()
    results: list[tuple[int, int, int, int, int]] = []

    def _callback(hwnd_raw: int, _lparam: int) -> bool:
        try:
            hwnd = int(hwnd_raw)
            if not hwnd or hwnd in exclude:
                return True
            h = wintypes.HWND(hwnd)
            if not _user32.IsWindowVisible(h) or _user32.IsIconic(h):
                return True
            ex_style = _get_long(h, GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True
            cls_buf = ctypes.create_unicode_buffer(128)
            _user32.GetClassNameW(h, cls_buf, 128)
            if cls_buf.value in _SKIP_CLASSES:
                return True
            if _user32.GetWindowTextLengthW(h) <= 0:
                return True
            rect = _dwm_rect(hwnd)
            if rect is None:
                return True
            left, top, right, bottom = rect
            if (right - left) < 220 or (bottom - top) < 120:
                return True
            results.append((hwnd, left, top, right, bottom))
        except Exception:
            log.debug("visible_window_perches callback skipped a window", exc_info=True)
        return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_callback), 0)
    except Exception as exc:
        log.debug("visible_window_perches failed: %s", exc)
    return results


def is_fullscreen_rect(
    win_rect: tuple[int, int, int, int] | None,
    mon_rect: tuple[int, int, int, int] | None,
    *,
    tolerance: int = 8,
) -> bool:
    """Return True if ``win_rect`` covers ``mon_rect`` (borderless or exclusive fullscreen)."""

    if win_rect is None or mon_rect is None:
        return False
    wl, wt, wr, wb = win_rect
    ml, mt, mr, mb = mon_rect
    if (wr - wl) < 320 or (wb - wt) < 200 or (mr - ml) < 320 or (mb - mt) < 200:
        return False
    tol = max(0, int(tolerance))
    return (
        wl <= ml + tol
        and wt <= mt + tol
        and wr >= mr - tol
        and wb >= mb - tol
    )


def is_fullscreen_app_active(exclude_hwnds: set[int] | None = None) -> bool:
    """Detect whether a fullscreen game, video, or presentation currently occupies the screen."""

    if not IS_WINDOWS:
        return False
    exclude = exclude_hwnds or set()
    try:
        hwnd = int(_user32.GetForegroundWindow() or 0)
        if hwnd and hwnd in exclude:
            return False

        # 1. Windows Shell notification state catches D3D exclusive games & presentations.
        if _sh_query_notification_state is not None:
            qstate = ctypes.c_int(0)
            if _sh_query_notification_state(ctypes.byref(qstate)) == 0:
                if qstate.value in (_QUNS_BUSY, _QUNS_RUNNING_D3D_FULL_SCREEN, _QUNS_PRESENTATION_MODE):
                    if hwnd:
                        cls_buf = ctypes.create_unicode_buffer(128)
                        _user32.GetClassNameW(wintypes.HWND(hwnd), cls_buf, 128)
                        if cls_buf.value not in _SKIP_CLASSES:
                            return True
                    else:
                        return True

        # 2. Borderless fullscreen video/games covering the full monitor bounds.
        if not hwnd:
            return False
        h = wintypes.HWND(hwnd)
        if not _user32.IsWindowVisible(h) or _user32.IsIconic(h):
            return False
        cls_buf = ctypes.create_unicode_buffer(128)
        _user32.GetClassNameW(h, cls_buf, 128)
        if cls_buf.value in _SKIP_CLASSES:
            return False
        rect = _dwm_rect(hwnd)
        mon = monitor_rect(hwnd)
        return is_fullscreen_rect(rect, mon)
    except Exception:
        log.debug("is_fullscreen_app_active check failed", exc_info=True)
        return False
