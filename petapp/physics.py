"""Multi-monitor geometry, mixed-DPI coordinate mapping, and window perching."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtGui import QGuiApplication, QScreen

from . import win32


def screen_rect_for_point(point: QPoint, fallback_point: QPoint | None = None) -> QRect:
    """Return available geometry of the screen containing ``point`` (multi-monitor aware)."""

    screen = QGuiApplication.screenAt(point)
    if screen is None and fallback_point is not None:
        screen = QGuiApplication.screenAt(fallback_point)
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else QRect(0, 0, 1200, 800)


def _match_screen_for_monitor(
    mon_rect: tuple[int, int, int, int],
    win_dpr: float,
) -> QScreen | None:
    """Find the Qt ``QScreen`` corresponding to a Win32 physical monitor rectangle."""

    ml, mt, mr, mb = mon_rect
    mw = max(1, mr - ml)
    mh = max(1, mb - mt)
    screens = QGuiApplication.screens()
    if not screens:
        return None

    best_screen: QScreen | None = None
    best_score = float("inf")
    for scr in screens:
        dpr = max(1.0, float(scr.devicePixelRatio()))
        geom = scr.geometry()
        est_w = geom.width() * dpr
        est_h = geom.height() * dpr
        score = abs(est_w - mw) + abs(est_h - mh) + abs(dpr - win_dpr) * 200.0
        # Prefer primary monitor when origin is (0, 0)
        if ml == 0 and mt == 0 and geom.left() == 0 and geom.top() == 0:
            score -= 50.0
        if score < best_score:
            best_score = score
            best_screen = scr
    return best_screen


def physical_rect_to_logical(
    hwnd: int,
    phys_rect: tuple[int, int, int, int],
    fallback_dpr: float = 1.0,
) -> tuple[float, float, float, float, QRect]:
    """Convert a Win32 physical window rect to Qt logical coordinates on mixed-DPI displays.

    Returns ``(left, top, right, bottom, screen_available_rect)`` in Qt logical pixels.
    """

    pl, pt, pr, pb = phys_rect
    win_dpr = win32.window_dpi_scale(hwnd)
    if win_dpr <= 0.0:
        win_dpr = max(1.0, float(fallback_dpr))

    mon_rect = win32.monitor_rect(hwnd)
    if mon_rect is not None:
        screen = _match_screen_for_monitor(mon_rect, win_dpr)
        if screen is not None:
            dpr = max(1.0, float(screen.devicePixelRatio()))
            geom = screen.geometry()
            ml, mt, _mr, _mb = mon_rect
            wl = geom.left() + (pl - ml) / dpr
            wt = geom.top() + (pt - mt) / dpr
            wr = geom.left() + (pr - ml) / dpr
            wb = geom.top() + (pb - mt) / dpr
            return wl, wt, wr, wb, screen.availableGeometry()

    dpr = max(1.0, win_dpr if win_dpr > 0 else float(fallback_dpr))
    wl, wt, wr, wb = pl / dpr, pt / dpr, pr / dpr, pb / dpr
    scr_rect = screen_rect_for_point(QPoint(round((wl + wr) / 2.0), round(wt)))
    return wl, wt, wr, wb, scr_rect


def find_window_perch(
    feet_x: float,
    prev_feet_y: float,
    curr_feet_y: float,
    *,
    exclude_hwnds: set[int],
    fallback_dpr: float = 1.0,
    tolerance: float = 28.0,
) -> tuple[int, float, float] | None:
    """Find a visible top-level app window edge under the pet's feet (mixed-DPI aware)."""

    for hwnd, pl, pt, pr, pb in win32.visible_window_perches(exclude_hwnds):
        wl, wt, wr, _wb, screen_rect = physical_rect_to_logical(
            hwnd, (pl, pt, pr, pb), fallback_dpr=fallback_dpr
        )
        if wt <= screen_rect.top() + 36:
            continue
        if not (wl + 24 <= feet_x <= wr - 24):
            continue
        crossed = prev_feet_y <= wt + 10 and curr_feet_y >= wt - 6
        near = abs(curr_feet_y - wt) <= tolerance
        if crossed or near:
            return (hwnd, wl, wt)
    return None
