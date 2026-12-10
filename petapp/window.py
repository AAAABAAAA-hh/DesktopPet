"""The transparent, always-on-top desktop pet window."""

from __future__ import annotations

import logging
import math
import random
import time
from pathlib import Path
from typing import Any, Iterable

from PyQt6.QtCore import QFileInfo, QPoint, QPointF, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PyQt6.QtWidgets import QApplication, QFileIconProvider, QWidget

from . import win32
from .assets import CharacterAssets, CommonAssets
from .audio import SoundPlayer
from .config import (
    MAX_SCALE,
    MIN_SCALE,
    Catalog,
    CharacterConfig,
    FoodItem,
    Settings,
    WardrobeItem,
)
from .engine import ROAM_SPEED, AutonomousEngine, WanderDecision
from .model import Activity, Expression, PetModel
from .motion import BounceHop, ClickCombo, HopSample, TapBounce
from .overlays import (
    BUBBLE_FADE,
    BUBBLE_HOLD,
    MAX_PARTICLES,
    Bubble,
    OverlayPainter,
    Particle,
)
from .physics import find_window_perch, physical_rect_to_logical, screen_rect_for_point
from .renderer import (
    PetRenderer,
    Qt2DRenderer,
    Web3DRenderer,
    compute_3d_viewport_padding,
    create_renderer,
)
from .rig import RagdollRig, RigPose
from .web3d_view import Web3DPetView

log = logging.getLogger(__name__)

FOOT_GAP = 2.0

# Anger is grouped into bands; crossing into a new one deserves a comment.
ANGER_BANDS = 4.0

__all__ = [
    "BUBBLE_FADE",
    "BUBBLE_HOLD",
    "Bubble",
    "MAX_PARTICLES",
    "MAX_SCALE",
    "MIN_SCALE",
    "Particle",
    "PetWindow",
]


class PetWindow(QWidget):
    """One independently living desktop classmate."""

    activated = pyqtSignal(object)
    closed = pyqtSignal(object)
    rage_requested = pyqtSignal(object, str)
    stats_changed = pyqtSignal(object)

    def __init__(
        self,
        manager: Any,
        config: CharacterConfig,
        catalog: Catalog,
        assets: CharacterAssets,
        common: CommonAssets,
        settings: Settings,
        *,
        position: QPoint | None = None,
        hint: bool = False,
        drop_in: bool = True,
        scale: float | None = None,
        keep_y: bool = False,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.manager = manager
        self.config = config
        self.catalog = catalog
        self.assets = assets
        self.common = common
        self.settings = settings
        self.audio: SoundPlayer | None = getattr(manager, "audio", None)
        self.model = PetModel(config, random.Random())
        self._rng = random.Random()
        self._autonomy = AutonomousEngine(self._rng)
        self._rig = RagdollRig(
            config.order + config.scale,
            profile=config.motion,
            canvas=config.canvas,
        )
        self._rig_pose: RigPose = self._rig.pose
        self._rig_active_until = 0.0
        self._overlays = OverlayPainter()

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setWindowTitle(f"{config.name} · 桌面宠物")
        self.setWindowIcon(common.icon)
        self.setToolTip(
            f"{config.name} · {config.subtitle}\n"
            "左键拖动 / 戳脸 · 滚轮摸头 · 右键菜单\n"
            "可以把文件拖到它脸上投喂"
        )

        self._scale = float(config.scale if scale is None else scale)
        self._scale = max(MIN_SCALE, min(MAX_SCALE, self._scale))
        self._bust_mode = bool(config.bust_mode)
        self._cw, self._ch = config.canvas
        self._pet_w = max(1, round(self._cw * self._scale))
        self._pet_h = max(1, round(self._ch * self._scale))
        self._side = 26
        self._top_space = 124
        self._bottom_space = 5
        self._view_pad: tuple[int, int, int] = (0, 0, 0)
        self._paint_w = self._pet_w + self._side * 2
        self._paint_h = self._pet_h + self._top_space + self._bottom_space
        self.setFixedSize(self._paint_w, self._paint_h)

        now = time.monotonic()
        self._last_tick = now
        self._mode = Activity.IDLE.value
        self._mode_started = now
        self._x = 0.0
        self._y = 0.0
        self._vx = 0.0
        self._vy = 0.0
        self._direction = self._rng.choice((-1, 1))
        self._facing = self._direction
        self._walk_speed = ROAM_SPEED
        self._walk_until = now
        self._hop = BounceHop()
        self._hop_cycle_started = now
        self._hop_start_x = 0.0
        self._hop_distance = 0.0
        self._hop_y = 0.0
        self._hop_scale_x = 1.0
        self._hop_scale_y = 1.0
        self._next_decision = now + self._autonomy.next_delay()
        self._sit_until = 0.0
        self._idle_tilt_angle = 0.0
        self._idle_tilt_until = 0.0
        self._next_chatter = now + self._rng.uniform(28.0, 50.0)
        self._next_hunger = now + self._rng.uniform(12.0, 25.0)
        self._next_blink = now + self._rng.uniform(
            config.motion.blink_interval_min, config.motion.blink_interval_max
        )
        self._blink_until = 0.0
        motion = config.motion
        self._tap_bounce = TapBounce(
            duration=motion.tap_duration,
            width=motion.tap_width,
            height=motion.tap_height,
        )
        self._head_inertia = 0.0
        self._head_inertia_v = 0.0
        self._resting_sit = False
        self._click_combo = ClickCombo(
            threshold=motion.combo_threshold,
            window=motion.combo_window,
            cooldown=motion.combo_cooldown,
        )
        self._combo_mark_born = 0.0
        self._combo_mark_until = 0.0
        self._combo_angry_until = 0.0
        self._pat_cooldown = 0.0
        self._pat_count = 0
        self._eat_started = now
        self._eat_end = now
        self._food_pixmap: QPixmap | None = None
        self._food_item: FoodItem | None = None
        self._crumbing_done = False
        self._study_started = 0.0
        self._study_end = 0.0
        self._study_total = 0.0
        self._study_is_pomodoro = False
        self._study_mid_cheered = False
        self._last_pomodoro_sec = -1
        self._music_active = False
        self._music_energy = 0.0
        self._music_beat = 0.0
        self._next_music_note = 0.0
        self._shake_last_x = 0.0
        self._shake_last_dir = 0
        self._shake_flips = 0
        self._shake_window_start = 0.0
        self._dizzy_cooldown = 0.0
        self._sleep_started = 0.0
        self._next_zzz = 0.0
        self._rage_started = 0.0
        self._rage_end = 0.0
        self._rage_emit_at: float | None = None
        self._rage_emit_line = ""
        self._rage_pending_at: float | None = None
        self._climb_side = 0
        self._climb_started = 0.0
        self._climb_until = 0.0
        self._next_climb_allowed = now + 8.0
        self._landed_from_drag = False
        self._fall_bounces = 0
        self._greet_due: float | None = now + (1.3 if drop_in else 0.6)
        self._hint_due: float | None = None
        self._hint_enabled = bool(hint)
        self._greeted = False
        self._interacted = False
        self._bubble: Bubble | None = None
        self._particles: list[Particle] = []
        self._drop_hover = False
        self._pressed = False
        self._press_global = QPointF()
        self._press_local = QPointF()
        self._drag_offset = QPointF()
        self._dragging = False
        self._drag_samples: list[tuple[float, QPointF]] = []
        self._pointer_vx = 0.0
        self._pointer_vy = 0.0
        self._last_pointer_pos = QPointF()
        self._last_pointer_time = now
        self._woke_on_press = False
        self._menu_open = False
        self._hover = False
        self._hwnd = 0
        self._perch_hwnd = 0
        self._perch_offset_x = 0.0
        self._pass_through = False
        self._native_configured = False
        self._closing_silently = False
        self._last_bubble_line = ""
        self._anger_band = int(self.model.anger // (100.0 / ANGER_BANDS))
        self._sweat_alpha = 0.0
        self._sweat_target = 0.0
        self._sweat_visible = False
        self._pat_glow: float = 0.0
        self._interaction_zone: str = ""
        self._interaction_pulse: float = 0.0
        self._interaction_side: int = 1
        self._had_qt_overlay = False
        self._last_cursor_shape: Qt.CursorShape | None = None

        self._renderer: PetRenderer = create_renderer(
            config.folder, self, self._side, self._top_space, self._pet_w, self._pet_h
        )
        if self._renderer.web3d_view is not None:
            self._renderer.web3d_view.render_failed.connect(self._fallback_to_2d_renderer)
        self._apply_layout_metrics()

        self._accessories: tuple[str, ...] = (
            self._normalise_accessories(config.starting_accessories[::1])
            if config.has_costumes
            else ()
        )

        # Resolve target monitor BEFORE clamping so secondary-monitor positions
        # are never pulled back onto the primary display.
        if position is None:
            screen = QGuiApplication.primaryScreen()
            available = screen.availableGeometry() if screen else QRect(0, 0, 1200, 800)
            x = available.right() - self._paint_w + self._side - round(self._pet_w * 0.05) - 8
            y = available.bottom() - FOOT_GAP - (self._top_space + self._pet_h)
        else:
            x = position.x()
            y = position.y()
        self._x = float(x)
        self._y = float(y)
        self.move(round(self._x), round(self._y))
        self._snap_x()
        target_rect = self._current_screen_rect()
        ground = self._ground_window_y()
        if drop_in:
            self._y = ground - 155.0
            self._vy = 0.0
            self._set_mode(Activity.FALL.value)
        elif keep_y and position is not None:
            self._y = max(float(target_rect.top() - 70), min(ground, float(y)))
            self._set_mode(Activity.IDLE.value)
        else:
            self._y = ground
            self._set_mode(Activity.IDLE.value)
        self.move(round(self._x), round(self._y))

        self._ticker = QTimer(self)
        self._ticker.setInterval(33)
        self._ticker.timeout.connect(self._tick)
        self._click_timer = QTimer(self)
        self._click_timer.setInterval(42)
        self._click_timer.timeout.connect(self._poll_click_through)
        self._started = False

    # ------------------------------------------------------------------
    # basic properties
    # ------------------------------------------------------------------
    @property
    def _web3d(self) -> Web3DPetView | None:
        return self._renderer.web3d_view

    @_web3d.setter
    def _web3d(self, view: Web3DPetView | None) -> None:
        if view is None:
            self._renderer = Qt2DRenderer()
        else:
            self._renderer = Web3DRenderer(view)

    @property
    def display_name(self) -> str:
        return self.config.name

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def sleeping(self) -> bool:
        return self._mode == Activity.SLEEP.value

    @property
    def busy(self) -> bool:
        return self._mode in {Activity.DRAG.value, Activity.FALL.value, Activity.RAGE.value}

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def accessories(self) -> tuple[str, ...]:
        return self._accessories

    @property
    def rig_pose(self) -> RigPose:
        return self._rig_pose

    def composed_head(self, expression: str = "normal") -> QPixmap:
        return self.assets.compose_head(expression, self._accessories)

    def window_center(self) -> QPoint:
        return QPoint(self.x() + self.width() // 2, self.y() + self.height() // 2)

    def head_center_global(self) -> QPoint:
        hx, hy, hw, hh = self.config.head_rect
        x = self.x() + self._side + hx * self._pet_w + hw * self._pet_w / 2
        y = self.y() + self._top_space + hy * self._pet_h + hh * self._pet_h * 0.54
        return QPoint(round(x), round(y))

    def status_summary(self) -> str:
        return f"{self.config.name} · {self.model.stat_line()}"

    def is_visible(self) -> bool:
        return self.isVisible()

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        if not self._started:
            self._started = True
        self._last_tick = time.monotonic()
        self._ticker.start()
        self._click_timer.start()
        self._renderer.set_paused(False)
        QTimer.singleShot(0, self._configure_native_window)
        if self._greet_due is None and not self._greeted:
            self._greet_due = time.monotonic() + 0.7
        self.raise_()

    def hideEvent(self, event) -> None:  # noqa: N802, ANN001
        self._ticker.stop()
        self._click_timer.stop()
        self._renderer.set_paused(True)
        super().hideEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._ticker.stop()
        self._click_timer.stop()
        if self._hwnd and win32.IS_WINDOWS:
            win32.set_click_through(self._hwnd, False)
        super().closeEvent(event)
        if not self._closing_silently:
            self.closed.emit(self)

    def dispose(self) -> None:
        self._closing_silently = True
        self._renderer.dispose()
        self._ticker.stop()
        self._click_timer.stop()
        self.hide()
        self.close()
        self.deleteLater()

    def _configure_native_window(self) -> None:
        if self._native_configured:
            return
        self._native_configured = True
        if not win32.IS_WINDOWS:
            return
        try:
            self._hwnd = win32.pet_window_handle(self)
            if self._hwnd:
                win32.style_pet_window(self._hwnd)
                self._poll_click_through(initial=True)
        except Exception as exc:
            log.debug("native setup failed: %s", exc)

    # ------------------------------------------------------------------
    # geometry helpers
    # ------------------------------------------------------------------
    def _current_screen_rect(self) -> QRect:
        base_x = round(self._x)
        base_y = round(self._y)
        center = QPoint(base_x + self._paint_w // 2, base_y + self._top_space + self._pet_h // 2)
        feet = QPoint(base_x + self._paint_w // 2, base_y + self._top_space + self._pet_h - 30)
        return screen_rect_for_point(center, fallback_point=feet)

    def _ground_window_y(self) -> float:
        return float(self._current_screen_rect().bottom() - FOOT_GAP - (self._top_space + self._pet_h))

    def _perch_enabled(self) -> bool:
        if not win32.IS_WINDOWS:
            return False
        platform = (QGuiApplication.platformName() or "").lower()
        return platform not in {"offscreen", "minimal", "minimalegl"}

    def _pet_own_hwnds(self) -> set[int]:
        hwnds: set[int] = set()
        if self._hwnd:
            hwnds.add(self._hwnd)
        for win in getattr(self.manager, "windows", ()):
            h = getattr(win, "_hwnd", 0)
            if h:
                hwnds.add(h)
        return hwnds

    def _find_window_perch(
        self,
        feet_x: float,
        prev_feet_y: float,
        curr_feet_y: float,
        *,
        tolerance: float = 28.0,
    ) -> tuple[int, float, float] | None:
        """Check if the pet's feet can land on any visible app window's top edge."""
        if not self._perch_enabled():
            return None
        return find_window_perch(
            feet_x,
            prev_feet_y,
            curr_feet_y,
            exclude_hwnds=self._pet_own_hwnds(),
            fallback_dpr=max(1.0, float(self.devicePixelRatioF())),
            tolerance=tolerance,
        )

    def _sync_perch_position(self) -> bool:
        """Keep the pet seated cleanly on its perched app window. Returns False if lost."""
        if not self._perch_hwnd:
            return False
        rect = win32.window_rect(self._perch_hwnd)
        if rect is None:
            self._perch_hwnd = 0
            return False
        wl, wt, wr, _wb, screen_rect = physical_rect_to_logical(
            self._perch_hwnd,
            rect,
            fallback_dpr=max(1.0, float(self.devicePixelRatioF())),
        )
        if wt <= screen_rect.top() + 20 or wt >= screen_rect.bottom() - 20:
            self._perch_hwnd = 0
            return False
        clamped_offset = max(28.0, min(wr - wl - 28.0, self._perch_offset_x))
        feet_x = wl + clamped_offset
        self._x = feet_x - self._side - self._pet_w / 2.0
        # Slight 14px overlap so seated legs hang naturally over the window's title bar.
        self._y = wt - (self._top_space + self._pet_h) + 14.0
        nx, ny = round(self._x), round(self._y)
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)
        return True

    def _body_edges(self, x: float | None = None) -> tuple[float, float]:
        x = self._x if x is None else x
        left = x + self._side + self._pet_w * 0.075
        right = x + self._side + self._pet_w * 0.925
        return left, right

    def _snap_x(self) -> None:
        rect = self._current_screen_rect()
        left_edge, right_edge = self._body_edges(self._x)
        if left_edge < rect.left():
            self._x += rect.left() - left_edge
        elif right_edge > rect.right():
            self._x -= right_edge - rect.right()

    def _clamp_drag_position(self, x: float, y: float) -> tuple[float, float]:
        center = QPoint(round(x) + self._paint_w // 2, round(y) + self._top_space + self._pet_h // 2)
        rect = screen_rect_for_point(center)
        min_x = rect.left() - self._side - self._pet_w * 0.45
        max_x = rect.right() - self._side - self._pet_w * 0.55
        min_y = rect.top() - self._top_space + 54
        max_y = rect.bottom() - self._top_space - max(40.0, self._pet_h * 0.45)
        return (max(min_x, min(max_x, x)), max(min_y, min(max_y, y)))

    def _at_floor(self, tolerance: float = 2.5) -> bool:
        return abs(self._y - self._ground_window_y()) <= tolerance

    def _set_grounded(self) -> None:
        self._y = self._ground_window_y()
        self._vy = 0.0
        self._vx = 0.0
        nx, ny = round(self._x), round(self._y)
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)

    def _fallback_to_2d_renderer(self, reason: str = "") -> None:
        """Recover cleanly to 2D QPainter if WebGL / QtWebEngine fails at runtime."""

        if not self._renderer.is_3d:
            return
        log.warning("3D 渲染运行时回退 2D (%s): %s", self.config.slug, reason)
        feet_x = self._x + self._side + self._pet_w / 2.0
        old_renderer = self._renderer
        self._renderer = Qt2DRenderer()
        old_renderer.dispose()
        self._apply_layout_metrics()
        self._x = feet_x - self._pet_w / 2.0 - self._side
        self._snap_x()
        if not self._perch_hwnd and self._mode not in {
            Activity.DRAG.value,
            Activity.FALL.value,
            Activity.CLIMB.value,
        }:
            self._y = self._ground_window_y()
        self.move(round(self._x), round(self._y))
        self.update()

    def _apply_layout_metrics(self) -> None:
        """Size the window & renderer view, adding unclipped transparent headroom in 3D mode."""

        self._pet_w = max(1, round(self._cw * self._scale))
        self._pet_h = max(1, round(self._ch * self._scale))
        if self._renderer.is_3d:
            pad_x, pad_top, pad_bottom = compute_3d_viewport_padding(self._pet_w, self._pet_h)
            self._side = pad_x
            self._top_space = max(124, pad_top)
            self._bottom_space = pad_bottom
            self._view_pad = (pad_x, pad_top, pad_bottom)
        else:
            self._side = 26
            self._top_space = 124
            self._bottom_space = 5
            self._view_pad = (0, 0, 0)
        self._paint_w = self._pet_w + self._side * 2
        self._paint_h = self._pet_h + self._top_space + self._bottom_space
        self.setFixedSize(self._paint_w, self._paint_h)
        if self._renderer.is_3d:
            pad_x, pad_top, pad_bottom = self._view_pad
            vx = self._side - pad_x
            vy = self._top_space - pad_top
            vw = self._pet_w + pad_x * 2
            vh = self._pet_h + pad_top + pad_bottom
            self._renderer.set_geometry(vx, vy, vw, vh)
            self._renderer.set_viewport_padding(
                pad_x / self._pet_w,
                pad_top / self._pet_h,
                pad_x / self._pet_w,
                pad_bottom / self._pet_h,
            )
        else:
            self._renderer.set_geometry(self._side, self._top_space, self._pet_w, self._pet_h)

    def set_scale(self, scale: float) -> None:
        """Resize the whole pet, keeping its feet on the same spot (or perched window)."""

        scale = max(MIN_SCALE, min(MAX_SCALE, float(scale)))
        if abs(scale - self._scale) < 0.001:
            return
        feet_x = self._x + self._side + self._pet_w / 2
        self._scale = scale
        self._overlays.invalidate()
        self._apply_layout_metrics()
        if self._perch_hwnd:
            if not self._sync_perch_position():
                self._x = feet_x - self._pet_w / 2 - self._side
                self._snap_x()
                self._y = self._ground_window_y()
                self.move(round(self._x), round(self._y))
        else:
            self._x = feet_x - self._pet_w / 2 - self._side
            self._snap_x()
            if self._mode not in {
                Activity.DRAG.value,
                Activity.FALL.value,
                Activity.CLIMB.value,
            }:
                self._y = self._ground_window_y()
            self.move(round(self._x), round(self._y))
        self.update()

    # ------------------------------------------------------------------
    # modes
    # ------------------------------------------------------------------
    def _set_mode(self, mode: str, *, keep_position: bool = True) -> None:
        if mode == self._mode:
            return
        now = time.monotonic()
        old = self._mode
        self._mode = mode
        if mode in {Activity.DRAG.value, Activity.WALK.value}:
            self._perch_hwnd = 0
        self._mode_started = now
        self.model.set_activity(mode)
        ticker = getattr(self, "_ticker", None)
        if ticker is not None:
            ticker.setInterval(16 if mode == Activity.WALK.value else 33)
        if mode == Activity.IDLE.value:
            self._direction = self._rng.choice((-1, 1))
            self._facing = self._direction
            self._next_decision = now + self._autonomy.next_delay()
            self._sit_until = 0.0
            self._reset_hop()
        elif mode == Activity.WALK.value:
            roam_steps = self._rng.randint(2, 3)
            self._walk_until = now + self._hop.total_time * roam_steps
            self._walk_speed = ROAM_SPEED
            self._sit_until = 0.0
            self._begin_hop(now)
        elif mode == Activity.SIT.value:
            self._sit_until = now + self._rng.uniform(10.0, 20.0)
            self._walk_speed = 0.0
            if not self._perch_hwnd:
                self._snap_x()
                self._set_grounded()
        elif mode == Activity.DRAG.value:
            self._start_sweat()
        elif mode == Activity.FALL.value:
            self._fall_bounces = 0
        elif mode == Activity.SLEEP.value:
            self._sleep_started = now
            self._next_zzz = now + 0.35
            if not self._perch_hwnd:
                self._snap_x()
                self._set_grounded()
        elif mode == Activity.EAT.value:
            self._eat_started = now
        elif mode == Activity.STUDY.value:
            if self._study_end <= now:
                self._study_started = now
                self._study_total = 30.0
                self._study_end = now + 30.0
                self._study_is_pomodoro = False
                self._study_mid_cheered = False
        elif mode == Activity.RAGE.value:
            self._rage_started = now
        if mode != Activity.IDLE.value:
            self._idle_tilt_until = 0.0
            self._idle_tilt_angle = 0.0
        if mode not in {
            Activity.DRAG.value,
            Activity.FALL.value,
            Activity.CLIMB.value,
        }:
            self._fade_sweat()
        if mode != Activity.WALK.value:
            self._reset_hop()
        if old == Activity.SLEEP.value and mode != Activity.SLEEP.value:
            self.model.wake()
        self._notify_stats()
        self.update()

    def _start_walk(self, direction: int | None = None, duration: float | None = None) -> None:
        if self._bust_mode:
            return
        self._direction = direction if direction in (-1, 1) else self._rng.choice((-1, 1))
        now = time.monotonic()
        self._set_mode(Activity.WALK.value)
        if duration is not None:
            self._walk_until = now + max(1.0, float(duration))

    def _start_sit(self, duration: float | None = None) -> None:
        now = time.monotonic()
        self._set_mode(Activity.SIT.value)
        if duration is not None:
            self._sit_until = now + max(5.0, float(duration))

    def _reset_hop(self) -> None:
        self._hop_y = 0.0
        self._hop_scale_x = 1.0
        self._hop_scale_y = 1.0
        self._hop_distance = 0.0
        self._resting_sit = False
        self._hop_cycle_started = time.monotonic()

    def _begin_hop(self, now: float) -> None:
        """Start one charge -> airborne -> land cycle, clamped to screen edges."""

        self._hop_start_x = self._x
        self._hop_cycle_started = now
        self._hop_y = 0.0
        self._hop_scale_x = 1.0
        self._hop_scale_y = 1.0
        self._resting_sit = False
        rect = self._current_screen_rect()
        left_edge, right_edge = self._body_edges()
        if self._direction >= 0:
            available = rect.right() - right_edge
        else:
            available = left_edge - rect.left()
        if available < 4.0:
            self._direction *= -1
            self._facing = 1 if self._direction > 0 else -1
            if self._direction > 0:
                available = rect.right() - right_edge
            else:
                available = left_edge - rect.left()
        self._facing = 1 if self._direction > 0 else -1
        distance = min(self._hop.distance, max(0.0, available))
        self._hop_distance = distance if self._direction > 0 else -distance

    def _smooth_walk_step(self, now: float, dt: float) -> None:
        """Continuous horizontal stroll for 3D / 2.5D characters."""
        self._resting_sit = False
        self._hop_y = 0.0
        self._hop_scale_x = 1.0
        self._hop_scale_y = 1.0

        rect = self._current_screen_rect()
        left_edge, right_edge = self._body_edges()
        if self._direction > 0 and right_edge >= rect.right() - 4.0:
            self._direction = -1
        elif self._direction < 0 and left_edge <= rect.left() + 4.0:
            self._direction = 1
        self._facing = 1 if self._direction > 0 else -1

        remaining = max(0.0, self._walk_until - now)
        ease_out = min(1.0, remaining / 0.45) if remaining < 0.45 else 1.0
        scale_factor = max(0.65, min(1.6, (self._pet_h / 216.0) ** 0.5))
        target_vx = self._direction * 68.0 * scale_factor * ease_out
        blend = min(1.0, dt * 8.0)
        self._vx += (target_vx - self._vx) * blend
        self._x += self._vx * dt

        left_edge, right_edge = self._body_edges()
        if left_edge < rect.left():
            self._x += rect.left() - left_edge
            self._direction = 1
            self._facing = 1
            self._vx = abs(self._vx) * 0.5
        elif right_edge > rect.right():
            self._x -= right_edge - rect.right()
            self._direction = -1
            self._facing = -1
            self._vx = -abs(self._vx) * 0.5

        self._y = self._ground_window_y()
        nx, ny = round(self._x), round(self._y)
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)

        if now >= self._walk_until:
            self._vx = 0.0
            self._set_mode(Activity.IDLE.value)
            self._next_decision = now + self._rng.uniform(5.0, 10.0)
        if not self._renderer.is_3d or self._has_qt_overlay(now):
            self.update()

    def _hop_step(self, now: float, dt: float) -> None:
        if self._renderer.is_3d:
            self._smooth_walk_step(now, dt)
            return
        sample: HopSample = self._hop.sample(now - self._hop_cycle_started)
        self._resting_sit = sample.phase == "rest"
        ratio = (
            sample.x_offset / self._hop.distance
            if self._hop.distance > 0.0
            else 0.0
        )
        self._x = self._hop_start_x + self._hop_distance * ratio
        self._hop_y = sample.y_offset
        self._hop_scale_x = sample.scale_x
        self._hop_scale_y = sample.scale_y
        rect = self._current_screen_rect()
        left_edge, right_edge = self._body_edges()
        if left_edge < rect.left():
            self._x += rect.left() - left_edge
        elif right_edge > rect.right():
            self._x -= right_edge - rect.right()
        self._y = self._ground_window_y()
        self.move(round(self._x), round(self._y))
        if sample.completed:
            self._x = self._hop_start_x + self._hop_distance
            self.move(round(self._x), round(self._y))
            if now >= self._walk_until:
                self._set_mode(Activity.IDLE.value)
                self._next_decision = now + self._rng.uniform(5.0, 10.0)
            else:
                self._begin_hop(now)
        self.update()

    def _apply_idle_doodle(self, decision: WanderDecision) -> None:
        """Stand still and perform one tiny readable action."""

        now = time.monotonic()
        if self._mode != Activity.IDLE.value:
            self._set_mode(Activity.IDLE.value)
        self._next_decision = now + max(1.0, decision.duration)
        if decision.doodle == "blink":
            self._blink_until = now + self.config.motion.blink_duration
            self._next_blink = now + self._rng.uniform(
                self.config.motion.blink_interval_min,
                self.config.motion.blink_interval_max,
            )
        elif decision.doodle == "tilt":
            self._idle_tilt_angle = self._rng.choice((-8.0, -6.0, 6.0, 8.0))
            self._idle_tilt_until = now + self._rng.uniform(1.3, 2.1)
        elif decision.doodle == "sigh":
            self.say(
                self._rng.choice(["唉……", "今天也一般般。", "发会儿呆。", "桌面真安静。"]),
                priority=0,
                duration=2.8,
            )
        else:
            self._spawn_sparkles(1)
            self.model.pulse(Expression.HAPPY.value, 1.0)

    def _perform_idle_decision(self, now: float) -> None:
        if self._mode != Activity.IDLE.value:
            return
        if not self._at_floor(4.0):
            self._next_decision = now + self._autonomy.next_delay()
            return
        if self._bubble and now < self._bubble.expires - 1.0:
            self._next_decision = now + 1.2
            return
        decision = self._autonomy.decide(now, can_walk=not self._bust_mode)
        if decision.is_walk:
            self._start_walk(decision.direction)
        elif decision.is_sit:
            self._start_sit(decision.duration)
        else:
            self._apply_idle_doodle(decision)

    def _interrupt_autonomy(self) -> None:
        """User input always wins over wandering / resting / doodling."""

        now = time.monotonic()
        self._idle_tilt_until = 0.0
        self._idle_tilt_angle = 0.0
        if self._mode in {
            Activity.WALK.value,
            Activity.SIT.value,
            Activity.CLIMB.value,
        }:
            self._set_mode(Activity.IDLE.value)
        self._next_decision = now + self._autonomy.next_delay()

    def _start_climb(self, side: int) -> None:
        if self._bust_mode or not self._at_floor(5.0):
            return
        rect = self._current_screen_rect()
        self._climb_side = side
        if side > 0:
            self._x = rect.right() - self._side - self._pet_w * 0.925
        else:
            self._x = rect.left() - self._side - self._pet_w * 0.075
        self._climb_started = time.monotonic()
        self._climb_until = self._climb_started + 2.0
        self._set_mode(Activity.CLIMB.value)
        self.say(
            self._rng.choice(["看我飞檐走壁！", "这墙，我爬定了。", "别拦我，我要上墙。"]),
            priority=0,
            duration=2.0,
        )
        self._next_climb_allowed = time.monotonic() + 18.0

    # ------------------------------------------------------------------
    # renderer state sync
    # ------------------------------------------------------------------
    def _sync_web3d_renderer(self, now: float, dt: float) -> None:
        """Stream live pose, expression, and mouse look-at coordinates to the 3D view."""
        if not self._renderer.is_3d:
            return
        cursor = QCursor.pos()
        head = self.head_center_global()
        dx_px = float(cursor.x() - head.x())
        dy_px = float(cursor.y() - head.y())
        dist_px = math.hypot(dx_px, dy_px)
        # Soft distance falloff: relax gaze gently when user works far away on the monitor
        far_atten = 1.0 if dist_px <= 520.0 else max(0.32, 1.0 - (dist_px - 520.0) / 1400.0)
        look_x = max(-1.0, min(1.0, dx_px / 440.0)) * far_atten
        look_y = max(-1.0, min(1.0, -dy_px / 380.0)) * far_atten

        if self._pat_glow > 0.0:
            self._pat_glow = max(0.0, self._pat_glow - dt * 1.4)
        if self._interaction_pulse > 0.0:
            self._interaction_pulse = max(0.0, self._interaction_pulse - dt * 1.15)
            if self._interaction_pulse <= 0.0:
                self._interaction_zone = ""

        blinking = now < self._blink_until
        expr = self.model.face(blinking)
        if expr == Expression.BLINK.value:
            expr = Expression.NORMAL.value
        if self._mode == Activity.DRAG.value:
            expr = "drag"
        elif self._mode == Activity.RAGE.value:
            expr = "rage"
        elif self._mode == Activity.EAT.value:
            expr = "eat"
        elif not self.model.awake():
            expr = "sleep"

        tap_sx, tap_sy = self._tap_bounce.scales(now)
        vx = self._pointer_vx if self._mode == Activity.DRAG.value else self._vx
        food_url = ""
        food_id = ""
        eat_progress = 0.0
        food_spicy = False
        if self._mode == Activity.EAT.value and self._food_item is not None:
            food_id = str(self._food_item.id or "")
            eat_progress = max(
                0.0,
                min(1.0, (now - self._eat_started) / max(0.1, self._eat_end - self._eat_started)),
            )
            food_spicy = bool(self._food_item.anger > 0)
            food_url = self._renderer.asset_url(self._food_item.file)

        speaking = bool(self._bubble is not None and now < self._bubble.hold_until)
        speak_seed = (sum(ord(ch) for ch in self._bubble.text) & 0xFFFF) if (speaking and self._bubble is not None) else 0
        voice_e, voice_aa, voice_ih, voice_ou, voice_ee = (0.0, 0.0, 0.0, 0.0, 0.0)
        if self.audio is not None:
            try:
                voice_e, voice_aa, voice_ih, voice_ou, voice_ee = self.audio.current_lipsync(
                    self.config.slug, now
                )
            except Exception:
                voice_e = voice_aa = voice_ih = voice_ou = voice_ee = 0.0

        self._track_head_mouse_shake(now, look_x, look_y)
        if self._music_active and self._music_energy > 0.12 and self._mode in {
            Activity.IDLE.value,
            Activity.SIT.value,
        } and now >= self._next_music_note:
            self._spawn_music_note()
            self._next_music_note = now + self._rng.uniform(1.1, 1.9)

        self._renderer.push_state(
            {
                "mode": "sleep" if not self.model.awake() else self._mode,
                "expression": expr,
                "lookX": round(look_x, 3),
                "lookY": round(look_y, 3),
                "vx": round(float(vx), 1),
                "vy": round(float(self._vy), 1),
                "direction": int(self._facing),
                "tapScaleX": round(float(tap_sx), 4),
                "tapScaleY": round(float(tap_sy), 4),
                "patIntensity": round(float(self._pat_glow), 3),
                "landSquash": round(float(self._rig_pose.squash), 4),
                "foodUrl": food_url,
                "foodId": food_id,
                "eatProgress": round(float(eat_progress), 3),
                "foodSpicy": food_spicy,
                "speaking": speaking,
                "speakSeed": speak_seed,
                "voiceEnergy": round(float(voice_e), 3),
                "voiceAa": round(float(voice_aa), 3),
                "voiceIh": round(float(voice_ih), 3),
                "voiceOu": round(float(voice_ou), 3),
                "voiceEe": round(float(voice_ee), 3),
                "musicActive": bool(self._music_active),
                "musicEnergy": round(float(self._music_energy), 3),
                "musicBeat": round(float(self._music_beat), 3),
                "perched": bool(self._perch_hwnd),
                "petHeight": int(self._pet_h),
                "interactionZone": self._interaction_zone,
                "interactionPulse": round(float(self._interaction_pulse), 3),
                "interactionSide": int(self._interaction_side),
            }
        )

    # ------------------------------------------------------------------
    # public actions used by menus / tray
    # ------------------------------------------------------------------
    def activate(self) -> None:
        self.raise_()
        self.activated.emit(self)

    def greet(self, include_hint: bool = False) -> None:
        if self._greeted:
            return
        self._greeted = True
        self._hint_enabled = include_hint
        self.say(
            self.config.pick_line("greet"),
            priority=1,
            voice_kind="happy",
            duration=4.2,
        )
        if include_hint:
            self._hint_due = time.monotonic() + 5.6

    def perform_action(self, action_name: str, duration: float = 2.8) -> None:
        """Play a full-body 3D performance animation (wave/dance/stretch/jump/shy/bow)."""
        labels = {
            "wave": "嗨！看到我挥手了吗～",
            "dance": "转个圈跳支舞给你看！♪",
            "stretch": "呼啊——伸个大懒腰好舒服～",
            "jump": "耶！起飞啦！",
            "shy": "唔……别一直盯着我看啦。",
            "bow": "谢谢你的陪伴，请多指教！",
        }
        self._interrupt_autonomy()
        if self._mode in {Activity.SLEEP.value, Activity.SIT.value}:
            self._set_mode(Activity.IDLE.value)
        self._renderer.trigger_action(action_name, duration)
        self._tap_bounce.trigger(time.monotonic(), 0.7)
        if action_name in {"dance", "jump", "wave"}:
            self._spawn_sparkles(4)
        elif action_name in {"shy", "bow"}:
            self._spawn_hearts(3)
        line = labels.get(action_name)
        if line:
            self.say(line, priority=1, voice_kind="happy")
        self.update()

    def pat(self, *, force: bool = False, quiet: bool = False) -> None:
        now = time.monotonic()
        if not force and now < self._pat_cooldown:
            return
        if self._mode == Activity.RAGE.value:
            return
        self._interrupt_autonomy()
        self._pat_cooldown = now + 0.22
        self._pat_count += 1
        self._pat_glow = 1.0
        self.model.pat()
        if self._mode == Activity.SLEEP.value:
            self._spawn_zzz(1)
            if not quiet and self._pat_count % 6 == 0:
                self.say(self.config.pick_line("sleep"), priority=0, duration=2.6)
            self.update()
            return
        self._spawn_hearts(3 if self._pat_count % 4 else 5)
        if self._pat_count % 2 == 1:
            recorder = getattr(self.manager, "record_companion_interaction", None)
            if callable(recorder):
                recorder(self, "pat", xp=3)
        if force or self._bubble is None or self._pat_count % 3 == 1:
            self.say(self.config.pick_line("pat"), priority=1, voice_kind="happy")
        self._play_sfx("pat")
        self._notify_stats()
        self.update()

    def _trigger_zone_feedback(self, zone: str, side: int = 1) -> None:
        self._interaction_zone = zone
        self._interaction_pulse = 1.0
        self._interaction_side = 1 if side >= 0 else -1

    def poke(self, *, zone: str = "", side: int = 1) -> None:
        if self._mode == Activity.RAGE.value:
            return
        if self._mode == Activity.SLEEP.value:
            self.wake_up(by_user=True)
            return
        self._interacted = True
        self._interrupt_autonomy()
        now = time.monotonic()
        if zone:
            self._trigger_zone_feedback(zone, side)
        combo = self._register_click(now)
        anger_before = self.model.anger
        ready = self.model.poke()
        if not combo:
            self._play_voice("poke")
            self._play_sfx("pop")
        self._spawn_sparkles(2)
        line = self._note_anger_rise(anger_before)
        if not combo:
            pool = zone if (zone == "cheek" and "cheek" in self.config.lines) else "poke"
            self.say(line or self.config.pick_line(pool), priority=2, voice=False)
        if ready:
            self._rage_pending_at = time.monotonic() + 0.55
        self._notify_stats()
        self.update()

    def poke_belly(self, side: int = 1) -> None:
        """Ticklish belly-poke reaction with giggle motion & happy/surprised feedback."""
        if self._mode == Activity.RAGE.value:
            return
        if self._mode == Activity.SLEEP.value:
            self.wake_up(by_user=True)
            return
        self._interacted = True
        self._interrupt_autonomy()
        self._trigger_zone_feedback("belly", side)
        self.model.pulse(Expression.HAPPY.value, 1.1)
        self._spawn_sparkles(2)
        self._spawn_hearts(1)
        self._play_sfx("pop")
        if not self._register_click():
            self.say(self.config.pick_line("belly"), priority=1, voice_kind="happy")
        self._notify_stats()
        self.update()

    def pat_head_top(self, side: int = 1) -> None:
        """Gentle crown-of-head pat triggered by clicking the very top of the head."""
        if self._mode == Activity.RAGE.value:
            return
        if self._mode == Activity.SLEEP.value:
            self.pat(force=True)
            return
        self._interacted = True
        self._trigger_zone_feedback("head_top", side)
        self._tap_bounce.trigger(time.monotonic(), strength=0.45)
        self.pat(force=True)
        if self._bubble is None or self._pat_count % 2 == 1:
            self.say(self.config.pick_line("head_top"), priority=1, voice_kind="happy")

    def _register_click(self, now: float | None = None) -> bool:
        """Bounce the sprite and return True when this click made a combo."""

        now = time.monotonic() if now is None else now
        self._tap_bounce.trigger(now, strength=0.8)
        if self._click_combo.tap(now):
            self._trigger_combo(now)
            return True
        return False

    def _trigger_combo(self, now: float) -> None:
        """Rapid-click reaction: jumping 💢, angry face and a rage line."""

        self._combo_mark_born = now
        self._combo_mark_until = now + self.config.motion.combo_mark_seconds
        self._combo_angry_until = now + self.config.motion.combo_angry_seconds
        self.model.pulse(Expression.ANGRY.value, self.config.motion.combo_angry_seconds)
        self._rig.kick(0.9)
        self._rig_active_until = now + 0.8
        self.say(
            self.config.pick_line("rage"),
            priority=3,
            duration=2.6,
            voice_kind="angry",
        )
        self._play_sfx("rage")
        self.update()

    def _note_anger_rise(self, before: float) -> str:
        """Return a bubble line when the anger just crossed into a new band."""

        after = self.model.anger
        band = int(min(100.0, after) // (100.0 / ANGER_BANDS))
        if after <= before + 0.4 or band <= self._anger_band:
            return ""
        self._anger_band = band
        return self.config.pick_line("anger")

    def feed_item(self, food: FoodItem) -> None:
        if self._mode == Activity.RAGE.value:
            self.say("正在气头上，不吃！", priority=2)
            return
        if self._mode == Activity.SLEEP.value:
            self.wake_up(by_user=False, silent=True)
        self._interrupt_autonomy()
        self._cancel_study()
        anger_before = self.model.anger
        outcome = self.model.feed(food)
        self._food_pixmap = self.common.pixmap(food.file)
        self._food_item = food
        self._food_start_eat()
        if food.anger > 0:
            self._tap_bounce.trigger(time.monotonic(), strength=0.85)
            line = self._note_anger_rise(anger_before) or "嘶——辣辣辣！这是化学武器吧！"
            self.say(line, priority=2, voice_kind="angry")
        else:
            self.say(self.config.pick_line("feed"), priority=1, voice_kind="happy")
        recorder = getattr(self.manager, "record_companion_interaction", None)
        if callable(recorder):
            recorder(self, "feed", xp=6)
        self._play_sfx("eat")
        self._notify_stats()
        _ = outcome

    def feed_external(self, path: Path) -> None:
        try:
            info = path.stat()
        except OSError as exc:
            self.say(f"打不开这个文件（{exc.__class__.__name__}）。", priority=2)
            return
        if self._mode == Activity.RAGE.value:
            self.say("气都气饱了，拿开！", priority=2)
            return
        if self._mode == Activity.SLEEP.value:
            self.wake_up(by_user=False, silent=True)
        self._interrupt_autonomy()
        name = path.name or str(path)
        short_name = name if len(name) <= 22 else name[:19] + "…"
        if path.is_dir():
            self._tap_bounce.trigger(time.monotonic(), strength=0.6)
            self.say("文件夹太大了，一口吞不下。", priority=2)
            return
        if info.st_size > 8 * 1024 * 1024:
            self.say(self.config.pick_line("too_big"), priority=2)
            return
        suffix = path.suffix.lower()
        if suffix in {".exe", ".dll", ".msi", ".sys", ".bin", ".iso"} or name.startswith("."):
            reject_chance = 0.8
        else:
            reject_chance = 0.28
        if self.model.hunger > 72:
            reject_chance -= 0.12
        accepted = self._rng.random() > reject_chance
        if not accepted:
            self.model.reject_food()
            self._tap_bounce.trigger(time.monotonic(), strength=0.8)
            self._spawn_crumbs(6, dirty=True)
            self.say(f"呸！「{short_name}」这东西能吃吗？", priority=2, voice_kind="angry")
            self._play_sfx("pop")
            self._notify_stats()
            self.update()
            return

        self._cancel_study()
        self.model.eat_external()
        icon = QFileIconProvider().icon(QFileInfo(str(path)))
        pm = icon.pixmap(QSize(160, 160))
        if pm.isNull() and self.catalog.foods:
            pm = self.common.pixmap(next(iter(self.catalog.foods.values())).file)
        self._food_pixmap = pm
        self._food_item = None
        self._food_start_eat()
        line = self.config.pick_line("file_eat")
        self.say(f"「{short_name}」……{line}", priority=1, voice_kind="happy")
        self._play_sfx("eat")
        self._notify_stats()
        self.update()

    def _food_start_eat(self) -> None:
        self._eat_started = time.monotonic()
        self._eat_end = self._eat_started + 2.25
        self._crumbing_done = False
        if not self._perch_hwnd:
            self._snap_x()
            self._set_grounded()
        self._set_mode(Activity.EAT.value)

    def sleep_now(self, *, auto: bool = False) -> None:
        if self._mode == Activity.SLEEP.value:
            return
        if self._mode in {Activity.DRAG.value, Activity.FALL.value}:
            return
        self._interrupt_autonomy()
        self._cancel_study()
        if not self._perch_hwnd:
            self._snap_x()
            self._set_grounded()
        self._set_mode(Activity.SLEEP.value)
        if not auto:
            self.say(self.config.pick_line("sleep"), priority=1, voice_kind="sleep")
        else:
            self.say(self.config.pick_line("sleep"), priority=0)
        self._play_sfx("sparkle")
        self._notify_stats()

    def wake_up(self, *, by_user: bool = False, silent: bool = False) -> None:
        if self._mode != Activity.SLEEP.value:
            return
        self.model.wake()
        self._set_mode(Activity.IDLE.value)
        self._spawn_sparkles(3)
        if not silent:
            self.say(self.config.pick_line("wake"), priority=2 if by_user else 1, voice_kind="happy")
        self._notify_stats()

    def set_face_rig(self, face_rig: dict[str, Any] | None) -> None:
        """Hot-apply calibrated 2.5D face landmarks to the active renderer."""

        self._renderer.set_face_rig(face_rig)

    def face_towards_x(self, target_global_x: float) -> None:
        """Orient the pet toward a horizontal screen coordinate (used for social encounters)."""

        center_x = self._x + self._side + self._pet_w * 0.5
        if abs(target_global_x - center_x) >= 4.0:
            self._facing = 1 if target_global_x >= center_x else -1

    def pomodoro_remaining(self, now: float | None = None) -> float:
        """Remaining seconds in the active study / Pomodoro timer, or 0 if inactive."""

        if self._mode != Activity.STUDY.value or self._study_total <= 0.0:
            return 0.0
        t = time.monotonic() if now is None else now
        return max(0.0, self._study_end - t)

    def start_pomodoro(self, minutes: float = 25.0) -> None:
        """Start a Pomodoro focus companion session with HUD countdown and confetti reward."""

        self.study_now(duration_seconds=max(5.0, float(minutes) * 60.0), pomodoro=True)

    def study_now(self, duration_seconds: float = 30.0, *, pomodoro: bool = False) -> None:
        if self._mode == Activity.RAGE.value:
            return
        if self._mode == Activity.SLEEP.value:
            self.wake_up()
        if self._mode == Activity.EAT.value:
            return
        self._interrupt_autonomy()
        if not self._perch_hwnd:
            self._snap_x()
            self._set_grounded()
        now = time.monotonic()
        self._study_started = now
        self._study_total = max(5.0, float(duration_seconds))
        self._study_end = now + self._study_total
        self._study_is_pomodoro = bool(pomodoro)
        self._study_mid_cheered = False
        self._last_pomodoro_sec = -1
        self._music_active = False
        self._music_energy = 0.0
        self._music_beat = 0.0
        self._next_music_note = 0.0
        self._shake_last_x = 0.0
        self._shake_last_dir = 0
        self._shake_flips = 0
        self._shake_window_start = 0.0
        self._dizzy_cooldown = 0.0
        self._set_mode(Activity.STUDY.value)
        if pomodoro:
            mins = max(1, int(round(self._study_total / 60.0)))
            line = self.config.pick_line("pomodoro_start", fallback="study")
            self.say(f"{line}（{mins} 分钟）", priority=1, duration=3.8, voice_kind="happy")
            self._spawn_sparkles(4)
        else:
            self.say(self.config.pick_line("study"), priority=1)
            self._spawn_sparkles(2)
        self._play_sfx("sparkle")

    def stop_studying(self) -> None:
        if self._mode != Activity.STUDY.value:
            return
        was_pomodoro = self._study_is_pomodoro
        self._study_total = 0.0
        self._study_is_pomodoro = False
        self._set_mode(Activity.IDLE.value)
        if was_pomodoro:
            self.say("本轮番茄钟先暂停啦，休息一下再继续～", priority=1)
        else:
            self.say(self.config.pick_line("study_end"), priority=1)
        self._spawn_sparkles(2)

    def _complete_study(self, now: float) -> None:
        was_pomodoro = self._study_is_pomodoro
        self._study_total = 0.0
        self._study_is_pomodoro = False
        self._study_mid_cheered = False
        self._set_mode(Activity.IDLE.value)
        if was_pomodoro:
            count = self.settings.record_pomodoro_completion()
            saver = getattr(self.manager, "save_settings", None)
            if callable(saver):
                try:
                    saver()
                except Exception:
                    pass
            self.model.anger = max(0.0, self.model.anger - 12.0)
            self.model.energy = min(100.0, self.model.energy + 6.0)
            self.model.pulse(Expression.HAPPY.value, 3.8)
            self._spawn_confetti(32)
            self._spawn_sparkles(6)
            self._play_sfx("sparkle")
            self.perform_action("jump", 2.2)
            line = self.config.pick_line("pomodoro_done", fallback="study_end")
            self.say(
                f"🎉 {line}（今日第 {count} 个番茄）",
                priority=2,
                duration=5.2,
                voice_kind="happy",
            )
            self._notify_stats()
            recorder = getattr(self.manager, "record_companion_interaction", None)
            if callable(recorder):
                recorder(self, "pomodoro", xp=18)
        else:
            self._spawn_confetti(10)
            self._spawn_sparkles(2)
            self.say(self.config.pick_line("study_end"), priority=1)

    def _cancel_study(self) -> None:
        if self._mode == Activity.STUDY.value:
            self._study_total = 0.0
            self._study_is_pomodoro = False
            self._set_mode(Activity.IDLE.value)

    def toggle_wardrobe(self, item: WardrobeItem) -> None:
        """Toggle one small accessory (head_top / face / hand), deterministically replacing same-slot items."""

        if not self.config.has_costumes or not item.is_accessory:
            return
        self._interrupt_autonomy()
        current = list(self._accessories)
        if item.id in current:
            updated = [acc_id for acc_id in current if acc_id != item.id]
        else:
            updated = [
                acc_id
                for acc_id in current
                if (existing := self.catalog.item(acc_id)) is None or existing.mount != item.mount
            ]
            updated.append(item.id)
        self._accessories = self._normalise_accessories(updated)
        if not self._perch_hwnd:
            self._set_grounded()
        self._spawn_sparkles(4)
        self._play_sfx("sparkle")
        self.say(
            self._rng.choice(["怎么样？好看吗？", "这个小挂件可以吧，不许笑。", "换装完成，原地出道。"]),
            priority=1,
        )
        self.update()

    def clear_wardrobe(self) -> None:
        self._accessories = ()
        self._spawn_sparkles(3)
        self.say("还是原来的自己最舒服。", priority=1)
        self.update()

    def _normalise_accessories(self, ids: Iterable[str]) -> tuple[str, ...]:
        """Keep one accessory per supported socket; drop legacy/outfit IDs."""

        if not self.config.has_costumes:
            return ()
        by_mount: dict[str, str] = {}
        for item_id in ids:
            item = self.catalog.item(item_id)
            if item is None or not item.is_accessory:
                continue
            by_mount[item.mount] = item.id
        return tuple(sorted(by_mount.values()))

    def force_rage(self, manual: bool = True) -> bool:
        if self._mode == Activity.SLEEP.value:
            self.wake_up(silent=True)
        self._interrupt_autonomy()
        if self._mode == Activity.RAGE.value:
            return False
        if self.model.rage_cooldown > 0:
            if manual:
                self.say("我还在消气，等会儿再惹我。", priority=1)
            return False
        return self._begin_rage_visuals()

    def react_to_activity(self, category: str) -> None:
        if self._mode in {
            Activity.SLEEP.value,
            Activity.DRAG.value,
            Activity.FALL.value,
            Activity.RAGE.value,
        }:
            return
        if category == "work":
            self.model.pulse(Expression.HAPPY.value, 2.2)
            line = self.config.pick_line("work")
            self.say(line, priority=0, voice_kind="happy")
            self._spawn_sparkles(2)
        elif category == "play":
            self.model.pulse(Expression.SMUG.value, 2.4)
            line = self.config.pick_line("play")
            self.say(line, priority=0, duration=4.2)
        self.update()

    def tidy_for_capture(self) -> None:
        """Small helper for screenshot tooling and manual smoke tests."""

        self._set_grounded()
        self._snap_x()
        self.move(round(self._x), round(self._y))
        self.update()

    # ------------------------------------------------------------------
    # speech / particles / audio
    # ------------------------------------------------------------------
    def say(
        self,
        text: str,
        *,
        priority: int = 1,
        duration: float | None = None,
        voice_kind: str = "",
        voice: bool = False,
    ) -> None:
        """Pop a comic bubble above the head."""

        text = str(text).strip()
        if not text:
            return
        now = time.monotonic()
        if self._bubble and self._bubble.priority > priority and now < self._bubble.expires:
            return
        if duration is None:
            duration = BUBBLE_HOLD
        duration = max(0.6, float(duration))
        self._bubble = Bubble(
            text=text,
            born=now,
            hold_until=now + duration,
            expires=now + duration + BUBBLE_FADE,
            priority=priority,
            voice=voice_kind,
        )
        self._last_bubble_line = text
        spoken_tts = False
        if self.audio is not None and self.settings.sound_enabled and self.settings.tts_enabled:
            try:
                spoken_tts = bool(self.audio.speak_tts(self.config, text))
            except Exception:
                log.debug("tts playback failed", exc_info=True)
        if voice_kind and not spoken_tts:
            self._play_voice(voice_kind)
        self.update()

    def _play_voice(self, kind: str) -> None:
        if self.audio is not None and self.settings.sound_enabled:
            try:
                self.audio.voice(self.config, kind)
            except Exception:
                log.debug("voice playback failed", exc_info=True)

    def _play_sfx(self, name: str) -> None:
        if self.audio is not None and self.settings.sound_enabled:
            try:
                self.audio.sfx(name)
            except Exception:
                log.debug("sfx playback failed", exc_info=True)

    def _spawn_hearts(self, count: int) -> None:
        hx, hy, hw, hh = self.config.head_rect
        cx = self._side + (hx + hw / 2) * self._pet_w
        cy = self._top_space + (hy + hh * 0.28) * self._pet_h
        for _ in range(count):
            self._add_particle(
                Particle(
                    kind="heart",
                    x=cx + self._rng.uniform(-self._pet_w * 0.22, self._pet_w * 0.22),
                    y=cy + self._rng.uniform(-10, 12),
                    vx=self._rng.uniform(-24, 24),
                    vy=self._rng.uniform(-72, -38),
                    life=self._rng.uniform(0.8, 1.3),
                    max_life=1.3,
                    size=self._rng.uniform(10, 17),
                    colour=QColor(self._rng.choice(("#F27793", "#F49BAA", "#E75C78", "#FFB1BB"))),
                )
            )

    def set_music_state(self, active: bool, energy: float, beat: float) -> None:
        """Update real-time system music rhythm state pushed from ``SystemMusicMonitor``."""

        self._music_active = bool(active)
        self._music_energy = max(0.0, min(1.0, float(energy)))
        self._music_beat = max(0.0, min(1.0, float(beat)))

    def _track_head_mouse_shake(self, now: float, look_x: float, look_y: float) -> None:
        """Detect rapid cursor back-and-forth shaking near the pet's head -> dizzy easter egg."""

        if (
            self._mode not in {Activity.IDLE.value, Activity.SIT.value}
            or now < self._dizzy_cooldown
            or abs(look_y) > 0.65
        ):
            self._shake_flips = 0
            return
        dx = look_x - self._shake_last_x
        self._shake_last_x = look_x
        if abs(dx) < 0.14:
            if now - self._shake_window_start > 1.25:
                self._shake_flips = 0
            return
        direction = 1 if dx > 0 else -1
        if self._shake_flips == 0:
            self._shake_window_start = now
            self._shake_last_dir = direction
            self._shake_flips = 1
        elif direction != self._shake_last_dir:
            self._shake_last_dir = direction
            if now - self._shake_window_start <= 1.25:
                self._shake_flips += 1
                if self._shake_flips >= 6:
                    self._shake_flips = 0
                    self.trigger_dizzy()
            else:
                self._shake_window_start = now
                self._shake_flips = 1

    def trigger_dizzy(self) -> None:
        """Playful dizzy reaction when user shakes the cursor rapidly across the pet's face."""

        now = time.monotonic()
        self._dizzy_cooldown = now + 12.0
        self._trigger_zone_feedback("dizzy", 1)
        self.model.pulse(Expression.HIT.value, 1.9)
        self._spawn_music_note(symbol="💫", count=3)
        self.say(self.config.pick_line("dizzy", fallback="poke"), priority=1, duration=3.0, voice_kind="poke")
        self._play_sfx("pop")

    def apply_chat_reply(self, reply: Any) -> None:
        """Express an AI chat reply via bubble, expression, optional action, and TTS."""

        mood = str(getattr(reply, "mood", "happy") or "happy").lower()
        expr_map = {
            "happy": Expression.HAPPY.value,
            "angry": Expression.ANGRY.value,
            "sad": Expression.SAD.value,
            "surprised": Expression.HIT.value,
            "smug": Expression.SMUG.value,
        }
        if mood in expr_map:
            self.model.pulse(expr_map[mood], 3.0)
        action = str(getattr(reply, "action", "") or "").strip().lower()
        if action in {"wave", "dance", "stretch", "jump", "shy", "bow"} and self._mode in {
            Activity.IDLE.value,
            Activity.SIT.value,
            Activity.WALK.value,
        }:
            self.perform_action(action, 2.4)
        self._spawn_hearts(2) if mood == "happy" else self._spawn_sparkles(2)
        voice_kind = "angry" if mood == "angry" else "happy"
        bubble_line = getattr(reply, "bubble_text", "") or str(getattr(reply, "text", ""))
        self.say(bubble_line, priority=2, duration=5.0, voice_kind=voice_kind)

    def celebrate_level_up(self, new_level: int, title: str, badge: str) -> None:
        """Festive celebration when companion affection levels up."""

        self.model.pulse(Expression.HAPPY.value, 4.2)
        self._spawn_confetti(36)
        self._spawn_hearts(5)
        self._play_sfx("sparkle")
        if self._mode in {Activity.IDLE.value, Activity.SIT.value, Activity.WALK.value}:
            self.perform_action("jump", 2.2)
        line = self.config.pick_line("level_up", fallback="pat")
        self.say(
            f"{badge} 亲密度升至 Lv.{new_level}「{title}」！{line}",
            priority=2,
            duration=5.5,
            voice_kind="happy",
        )

    def trigger_health_reminder(self) -> bool:
        """Gentle stretch + water break reminder when idle/available."""

        if self._mode not in {Activity.IDLE.value, Activity.SIT.value, Activity.WALK.value}:
            return False
        self.perform_action("stretch", 2.8)
        self._spawn_sparkles(4)
        self._play_sfx("sparkle")
        self.say(
            self.config.pick_line("health_break", fallback="work"),
            priority=1,
            duration=5.5,
            voice_kind="happy",
        )
        return True

    def _spawn_music_note(self, *, symbol: str = "", count: int = 1) -> None:
        hx, hy, hw, _hh = self.config.head_rect
        cx = self._side + (hx + hw * 0.5) * self._pet_w
        cy = self._top_space + max(0.0, hy) * self._pet_h
        palette = ("#FF6B8B", "#7B68EE", "#38BDF8", "#F59E0B", "#34D399")
        for _ in range(max(1, count)):
            text = symbol or self._rng.choice(("🎵", "🎶"))
            self._add_particle(
                Particle(
                    kind="note",
                    x=cx + self._rng.uniform(-self._pet_w * 0.36, self._pet_w * 0.36),
                    y=cy + self._rng.uniform(-12.0, 10.0),
                    vx=self._rng.uniform(-18.0, 18.0),
                    vy=self._rng.uniform(-44.0, -24.0),
                    life=self._rng.uniform(1.1, 1.7),
                    max_life=1.7,
                    size=self._rng.uniform(13.0, 17.0),
                    colour=QColor(self._rng.choice(palette)),
                    text=text,
                    phase=self._rng.uniform(0.0, math.tau),
                )
            )

    def _spawn_confetti(self, count: int = 28) -> None:
        """Burst festive fluttering confetti ribbons above the character."""

        hx, hy, hw, _hh = self.config.head_rect
        cx = self._side + (hx + hw * 0.5) * self._pet_w
        cy = self._top_space + max(0.0, hy) * self._pet_h
        palette = ("#FF6B8B", "#FFD166", "#56CFE1", "#80ED99", "#B388FF", "#FF9F1C")
        for _ in range(max(1, count)):
            self._add_particle(
                Particle(
                    kind="confetti",
                    x=cx + self._rng.uniform(-self._pet_w * 0.45, self._pet_w * 0.45),
                    y=cy + self._rng.uniform(-24.0, 12.0),
                    vx=self._rng.uniform(-110.0, 110.0),
                    vy=self._rng.uniform(-185.0, -75.0),
                    life=self._rng.uniform(1.4, 2.3),
                    max_life=2.3,
                    size=self._rng.uniform(7.5, 11.5),
                    colour=QColor(self._rng.choice(palette)),
                    gravity=220.0,
                    phase=self._rng.uniform(0.0, math.tau),
                )
            )

    def _spawn_sparkles(self, count: int) -> None:
        hx, hy, hw, hh = self.config.head_rect
        cx = self._side + (hx + hw / 2) * self._pet_w
        cy = self._top_space + (hy + hh * 0.35) * self._pet_h
        for _ in range(count):
            self._add_particle(
                Particle(
                    kind="sparkle",
                    x=cx + self._rng.uniform(-self._pet_w * 0.34, self._pet_w * 0.34),
                    y=cy + self._rng.uniform(-self._pet_h * 0.18, self._pet_h * 0.18),
                    vx=self._rng.uniform(-15, 15),
                    vy=self._rng.uniform(-35, -12),
                    life=self._rng.uniform(0.55, 0.95),
                    max_life=0.95,
                    size=self._rng.uniform(5, 10),
                    colour=QColor(self._rng.choice(("#FFD166", "#FFEBB0", "#FFF7DE"))),
                )
            )

    def _spawn_crumbs(self, count: int, dirty: bool = False) -> None:
        mx = self._side + self.config.mouth[0] * self._pet_w
        my = self._top_space + self.config.mouth[1] * self._pet_h
        colors = ("#D39A55", "#A56A3A", "#E4B57D") if not dirty else ("#6F8B4D", "#9EAD65", "#4B5D35")
        for _ in range(count):
            self._add_particle(
                Particle(
                    kind="crumb",
                    x=mx + self._rng.uniform(-10, 10),
                    y=my + self._rng.uniform(-4, 8),
                    vx=self._rng.uniform(-60, 60),
                    vy=self._rng.uniform(-90, -20),
                    life=self._rng.uniform(0.35, 0.7),
                    max_life=0.7,
                    size=self._rng.uniform(2.5, 5.0),
                    colour=QColor(self._rng.choice(colors)),
                    gravity=420.0,
                )
            )

    def _spawn_dust(self) -> None:
        cx = self._side + self._pet_w / 2
        cy = self._top_space + self._pet_h - 5
        for _ in range(7):
            self._add_particle(
                Particle(
                    kind="dust",
                    x=cx + self._rng.uniform(-self._pet_w * 0.3, self._pet_w * 0.3),
                    y=cy + self._rng.uniform(-3, 3),
                    vx=self._rng.uniform(-42, 42),
                    vy=self._rng.uniform(-36, -8),
                    life=self._rng.uniform(0.3, 0.55),
                    max_life=0.55,
                    size=self._rng.uniform(5, 12),
                    colour=QColor(121, 103, 92, 95),
                )
            )

    def _spawn_zzz(self, count: int = 1) -> None:
        """Float sleeping 💤 puffs just above the head."""

        hx, hy, hw, _hh = self.config.head_rect
        cx = self._side + (hx + hw * 0.88) * self._pet_w
        cy = self._top_space + (hy - 0.015) * self._pet_h
        base_size = max(14.0, self._pet_w * 0.10)
        for i in range(count):
            size = base_size * self._rng.uniform(0.86, 1.12)
            self._add_particle(
                Particle(
                    kind="zzz",
                    x=cx + i * size * 0.5,
                    y=cy - i * size * 0.35,
                    vx=self._rng.uniform(4, 11),
                    vy=self._rng.uniform(-18, -11),
                    life=self._rng.uniform(1.7, 2.5),
                    max_life=2.5,
                    size=size,
                    colour=QColor(126, 150, 205),
                    text="💤",
                    phase=self._rng.uniform(0.0, math.tau),
                )
            )

    def _add_particle(self, particle: Particle) -> None:
        self._particles.append(particle)
        if len(self._particles) > MAX_PARTICLES:
            del self._particles[: len(self._particles) - MAX_PARTICLES]

    def _start_sweat(self) -> None:
        self._sweat_visible = True
        self._sweat_target = 1.0

    def _fade_sweat(self) -> None:
        self._sweat_target = 0.0

    def _update_sweat(self, now: float, dt: float) -> None:
        if not self._sweat_visible:
            return
        follow = min(1.0, dt * (7.0 if self._sweat_target > self._sweat_alpha else 3.0))
        self._sweat_alpha += (self._sweat_target - self._sweat_alpha) * follow
        if self._sweat_target <= 0.0 and self._sweat_alpha < 0.01:
            self._sweat_alpha = 0.0
            self._sweat_visible = False

    def _has_qt_overlay(self, now: float) -> bool:
        return bool(
            self._bubble is not None
            or self._particles
            or self._sweat_alpha > 0.01
            or self._drop_hover
            or self._mode == Activity.RAGE.value
            or (self._mode == Activity.STUDY.value and self._study_total > 0.0)
            or now < self._combo_mark_until
        )

    # ------------------------------------------------------------------
    # update loop
    # ------------------------------------------------------------------
    def _tick(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        dt = now - self._last_tick
        self._last_tick = now
        if dt <= 0:
            return
        dt = min(dt, 0.08)

        self.model.tick(dt)
        self._sync_anger_band()
        # Safety net: if OS focus loss / screenshot overlay swallowed mouseReleaseEvent,
        # never leave the pet stuck permanently in drag mode with a frozen sweat drop.
        if (self._pressed or self._dragging) and not (
            QApplication.mouseButtons() & Qt.MouseButton.LeftButton
        ):
            was_dragging = self._dragging
            self._pressed = False
            self._dragging = False
            self._woke_on_press = False
            if was_dragging:
                self._release_with_physics()
            else:
                self._fade_sweat()
            self._set_cursor_shape(Qt.CursorShape.ArrowCursor)
        self._update_blink(now)
        self._update_bubble(now)
        self._update_behavior(now, dt)
        if self._renderer.is_3d:
            if self._mode == Activity.DRAG.value and now - self._last_pointer_time > 0.07:
                decay = max(0.0, 1.0 - dt * 12.0)
                self._pointer_vx *= decay
                self._pointer_vy *= decay
            if now < self._rig_active_until or abs(self._rig_pose.squash) > 0.0005:
                self._update_rig(now, dt)
        else:
            self._update_rig(now, dt)
            self._update_head_inertia(dt)
        self._update_particles(dt)
        self._update_sweat(now, dt)
        self._update_auto_life(now)
        self._sync_web3d_renderer(now, dt)

        if self._rage_pending_at is not None and now >= self._rage_pending_at:
            self._rage_pending_at = None
            self._begin_rage_visuals()
        if self._rage_emit_at is not None and now >= self._rage_emit_at:
            self._rage_emit_at = None
            self.rage_requested.emit(self, self._rage_emit_line)

        if self._greet_due is not None and now >= self._greet_due and self._mode not in {
            Activity.FALL.value,
            Activity.DRAG.value,
        }:
            self._greet_due = None
            if not self._greeted and not self._interacted:
                self.greet(self._hint_enabled)
        if self._hint_due is not None and now >= self._hint_due:
            self._hint_due = None
            if not self._bubble:
                self.say(
                    self.config.pick_line("welcome_hint"),
                    priority=0,
                    duration=5.5,
                )

        if self._renderer.is_3d:
            has_overlay = self._has_qt_overlay(now)
            only_study_hud = (
                has_overlay
                and self._mode == Activity.STUDY.value
                and self._study_total > 0.0
                and self._bubble is None
                and not self._particles
                and self._sweat_alpha <= 0.01
                and not self._drop_hover
                and now >= self._combo_mark_until
            )
            if only_study_hud:
                sec = int(math.ceil(max(0.0, self._study_end - now)))
                if sec != self._last_pomodoro_sec or not self._had_qt_overlay:
                    self._last_pomodoro_sec = sec
                    self.update()
            elif has_overlay or self._had_qt_overlay:
                self._last_pomodoro_sec = -1
                self.update()
            self._had_qt_overlay = has_overlay
        else:
            self.update()

    def _update_blink(self, now: float) -> None:
        motion = self.config.motion
        if now >= self._next_blink:
            if self.model.awake() and self.model.face(False) == Expression.NORMAL.value:
                self._blink_until = now + motion.blink_duration
            self._next_blink = now + self._rng.uniform(
                motion.blink_interval_min, motion.blink_interval_max
            )

    def _update_rig(self, now: float, dt: float) -> None:
        """Feed the current movement into the joint springs."""

        if self._mode == Activity.DRAG.value:
            if now - self._last_pointer_time > 0.07:
                decay = max(0.0, 1.0 - dt * 12.0)
                self._pointer_vx *= decay
                self._pointer_vy *= decay
            vx, vy = self._pointer_vx, self._pointer_vy
        else:
            vx, vy = self._vx, self._vy
        gait = (now - self._mode_started) * 7.2
        sleeping = self._mode == Activity.SLEEP.value
        self._rig_pose = self._rig.update(
            dt,
            vx=vx,
            vy=vy,
            mode="sleep" if sleeping else self._mode,
            now=now,
            walk_gait=gait,
            direction=self._direction,
            climb_side=self._climb_side,
            sleeping=sleeping,
        )

    def _update_head_inertia(self, dt: float) -> None:
        """Damped head lag, never more than ±6° from the body axis."""

        if self._mode == Activity.DRAG.value:
            target = -self._pointer_vx * 0.010
        elif self._mode == Activity.WALK.value:
            target = self._direction * 2.2
        elif self._mode == Activity.FALL.value:
            target = -self._vx * 0.006
        else:
            target = 0.0
        target = max(-6.0, min(6.0, target))
        accel = (target - self._head_inertia) * 70.0 - self._head_inertia_v * 11.0
        self._head_inertia_v += accel * dt
        self._head_inertia += self._head_inertia_v * dt
        if abs(self._head_inertia) > 6.0:
            self._head_inertia = max(-6.0, min(6.0, self._head_inertia))
            if (self._head_inertia > 0 and self._head_inertia_v > 0) or (
                self._head_inertia < 0 and self._head_inertia_v < 0
            ):
                self._head_inertia_v = 0.0

    def _sync_anger_band(self) -> None:
        band = int(self.model.anger // (100.0 / ANGER_BANDS))
        if band < self._anger_band:
            self._anger_band = band

    def _update_bubble(self, now: float) -> None:
        if self._bubble and now >= self._bubble.expires:
            self._bubble = None

    def _update_behavior(self, now: float, dt: float) -> None:
        mode = self._mode
        if mode in {
            Activity.IDLE.value,
            Activity.WALK.value,
            Activity.SIT.value,
            Activity.EAT.value,
            Activity.STUDY.value,
            Activity.RAGE.value,
            Activity.SLEEP.value,
        }:
            if self._perch_hwnd and mode != Activity.WALK.value:
                if self._sync_perch_position():
                    if mode == Activity.SIT.value:
                        self._sit_until = max(self._sit_until, now + 4.0)
                else:
                    self._set_mode(Activity.FALL.value)
                    return
            elif not self._at_floor(3.0):
                self._set_grounded()
            else:
                self._y = self._ground_window_y()
        if mode == Activity.IDLE.value:
            if now >= self._next_decision:
                self._perform_idle_decision(now)
        elif mode == Activity.WALK.value:
            if self._bust_mode:
                self._set_mode(Activity.IDLE.value)
            else:
                self._hop_step(now, dt)
        elif mode == Activity.SIT.value:
            if now >= self._sit_until:
                self._set_mode(Activity.IDLE.value)
                self._next_decision = now + self._autonomy.next_delay()
        elif mode == Activity.FALL.value:
            self._fall_step(now, dt)
        elif mode == Activity.CLIMB.value:
            if self._bust_mode:
                self._set_grounded()
                self._set_mode(Activity.IDLE.value)
            else:
                self._climb_step(now, dt)
        elif mode == Activity.EAT.value:
            if now >= self._eat_end:
                self._food_pixmap = None
                self._food_item = None
                self._set_mode(Activity.IDLE.value)
                self._next_decision = now + self._autonomy.next_delay()
                self._crumbing_done = False
                if self._rng.random() < 0.55:
                    self._spawn_hearts(2)
        elif mode == Activity.STUDY.value:
            if (
                self._study_is_pomodoro
                and not self._study_mid_cheered
                and self._study_total >= 60.0
                and (now - self._study_started) >= self._study_total * 0.5
            ):
                self._study_mid_cheered = True
                self.say(
                    self.config.pick_line("pomodoro_mid", fallback="study"),
                    priority=0,
                    duration=3.6,
                )
                self._spawn_sparkles(3)
            if now >= self._study_end:
                self._complete_study(now)
        elif mode == Activity.SLEEP.value:
            if now >= self._next_zzz:
                self._spawn_zzz(1)
                self._next_zzz = now + self._rng.uniform(0.75, 1.25)
            if self.model.energy >= 99.4 and now - self._sleep_started > 5.0:
                self.wake_up(by_user=False, silent=True)
                self.say(self.config.pick_line("wake"), priority=1, voice_kind="happy")
        elif mode == Activity.RAGE.value:
            if now >= self._rage_end:
                self.model.finish_rage()
                self._set_mode(Activity.IDLE.value)
                self._next_decision = now + self._autonomy.next_delay()
                self._spawn_dust()
                self.update()
        elif mode == Activity.DRAG.value:
            self._direction = 1 if self._vx >= 0 else -1
        if (
            self._mode
            not in {Activity.RAGE.value, Activity.DRAG.value, Activity.FALL.value, Activity.SLEEP.value}
            and self.model.can_rage()
            and self._rage_pending_at is None
        ):
            self._rage_pending_at = now + 0.45

    def _fall_step(self, now: float, dt: float) -> None:
        prev_feet_y = self._y + self._top_space + self._pet_h
        self._vy += 1750.0 * dt
        self._y += self._vy * dt
        self._x += self._vx * dt
        rect = self._current_screen_rect()
        left_edge, right_edge = self._body_edges()
        if left_edge < rect.left():
            self._x += rect.left() - left_edge
            self._vx = abs(self._vx) * 0.3
        elif right_edge > rect.right():
            self._x -= right_edge - rect.right()
            self._vx = -abs(self._vx) * 0.3
        self._y = max(self._y, rect.top() - 100.0)

        if self._vy > 0 and self._landed_from_drag:
            feet_x = self._x + self._side + self._pet_w / 2.0
            curr_feet_y = self._y + self._top_space + self._pet_h
            hit = self._find_window_perch(feet_x, prev_feet_y, curr_feet_y, tolerance=18.0)
            if hit is not None:
                hwnd, wl, _wt = hit
                self._perch_hwnd = hwnd
                self._perch_offset_x = feet_x - wl
                self._vx = 0.0
                self._vy = 0.0
                self._fall_bounces = 0
                self._landed_from_drag = False
                self._sync_perch_position()
                self._rig.land(220.0, bounce=False)
                self._rig_active_until = now + 0.8
                self._sit_until = now + 20.0
                self._set_mode(Activity.SIT.value)
                self._spawn_sparkles(2)
                return

        ground = self._ground_window_y()
        if self._y >= ground:
            impact = max(0.0, self._vy)
            self._y = ground
            if impact > 280.0 and self._fall_bounces < 2:
                self._rig.land(impact, bounce=True)
                self._rig_active_until = now + 0.8
                self._vy = -impact * 0.28
                self._vx *= 0.65
                self._fall_bounces += 1
                self._spawn_dust()
                self._play_sfx("pop")
            else:
                self._rig.land(impact)
                self._rig_active_until = now + 0.8
                self._vy = 0.0
                self._vx = 0.0
                self._y = ground
                self._spawn_dust()
                was_dropped = self._landed_from_drag
                self._landed_from_drag = False
                self._set_mode(Activity.IDLE.value)
                self._fade_sweat()
                self._next_decision = now + self._autonomy.next_delay()
                if was_dropped and impact > 130:
                    self.say(self.config.pick_line("drop"), priority=1, voice_kind="poke")
                    self._play_sfx("whoosh")
                elif was_dropped:
                    self._play_sfx("pat")
                self._fall_bounces = 0
        self.move(round(self._x), round(self._y))

    def _climb_step(self, now: float, dt: float) -> None:
        rect = self._current_screen_rect()
        self._y -= 52.0 * dt
        head_top = self._y + self._top_space + self.config.head_rect[1] * self._pet_h
        if head_top <= rect.top() + 28 or now >= self._climb_until:
            self._vx = 90.0 * (-self._climb_side)
            self._vy = -60.0
            self._landed_from_drag = False
            self._set_mode(Activity.FALL.value)
            self._spawn_sparkles(2)
        self.move(round(self._x), round(self._y))

    def _update_particles(self, dt: float) -> None:
        alive: list[Particle] = []
        for particle in self._particles:
            particle.life -= dt
            if particle.life <= 0:
                continue
            particle.x += particle.vx * dt
            particle.y += particle.vy * dt
            particle.vy += particle.gravity * dt
            if particle.kind == "zzz":
                elapsed = particle.max_life - particle.life
                particle.x += math.sin(elapsed * 2.6 + particle.phase) * 9.0 * dt
            elif particle.kind == "confetti":
                particle.phase += dt * 7.5
                particle.vx *= max(0.0, 1.0 - dt * 1.6)
                particle.vy = min(particle.vy, 115.0)
                particle.x += math.sin(particle.phase) * 24.0 * dt
            if particle.kind in {"heart", "sparkle", "anger", "zzz", "note"}:
                particle.vx *= 0.985
            alive.append(particle)
        self._particles = alive
        self._update_crumbs_during_eat()

    def _update_crumbs_during_eat(self) -> None:
        if self._mode != Activity.EAT.value or self._crumbing_done:
            return
        progress = (time.monotonic() - self._eat_started) / max(0.1, self._eat_end - self._eat_started)
        if progress >= 0.68:
            self._crumbing_done = True
            self._spawn_crumbs(5)

    def _update_auto_life(self, now: float) -> None:
        if self._mode == Activity.SLEEP.value:
            return
        if self.model.energy <= 12 and self._mode in {
            Activity.IDLE.value,
            Activity.WALK.value,
            Activity.SIT.value,
        }:
            self.sleep_now(auto=True)
            return
        if self.model.is_hungry() and now >= self._next_hunger and self._mode not in {
            Activity.DRAG.value,
            Activity.FALL.value,
            Activity.RAGE.value,
            Activity.EAT.value,
        }:
            self.say(self.config.pick_line("hungry"), priority=0, duration=3.8)
            self._next_hunger = now + self._rng.uniform(50, 85)
        if (
            self._mode == Activity.IDLE.value
            and now >= self._next_chatter
            and self._bubble is None
        ):
            self.say(self.config.pick_line("idle"), priority=0, duration=3.6)
            self._next_chatter = now + self._rng.uniform(30, 65)

    def _begin_rage_visuals(self) -> bool:
        if self._mode == Activity.RAGE.value:
            self._rage_pending_at = None
            return False
        if not self.model.force_rage():
            self._rage_pending_at = None
            return False
        if not self._perch_hwnd:
            self._snap_x()
            self._set_grounded()
        self._set_mode(Activity.RAGE.value)
        now = time.monotonic()
        self._rage_end = now + 2.9
        self._tap_bounce.trigger(now, strength=0.9)
        self._rig.kick(1.6)
        self._rig_active_until = now + 1.0
        self._rage_emit_line = self.config.pick_line("rage")
        self.say(self._rage_emit_line, priority=3, duration=3.2, voice_kind="angry")
        self._play_sfx("rage")
        self._rage_emit_at = now + 0.18
        self._notify_stats()
        return True

    def _notify_stats(self) -> None:
        try:
            self.stats_changed.emit(self)
        except RuntimeError:
            pass

    # ------------------------------------------------------------------
    # painting & 2D helpers
    # ------------------------------------------------------------------
    def _current_pose(self) -> str:
        if self._mode in {
            Activity.DRAG.value,
            Activity.FALL.value,
            Activity.CLIMB.value,
        }:
            return "drag"
        if self._mode == Activity.WALK.value:
            if self._resting_sit and self.config.has_dedicated_pose("sit"):
                return "sit"
            if (
                self.config.has_dedicated_pose("idle")
                and not self.config.has_dedicated_pose("walk_left")
                and not self.config.has_dedicated_pose("walk_right")
            ):
                return "idle"
            return "walk_left" if self._direction < 0 else "walk_right"
        if self._mode == Activity.SIT.value:
            return "sit"
        return "idle"

    def _current_expression(self) -> str:
        if self.config.face_static:
            return "normal"
        now = time.monotonic()
        available = self.config.expressions
        if self._mode == Activity.DRAG.value:
            if "normal" in available:
                return "normal"
            return next(iter(available), "normal")
        if now < self._combo_angry_until and "angry" in available:
            return "angry"
        blink = now < self._blink_until
        requested = self.model.face(blink=blink)
        if requested in available:
            return requested
        if requested == Expression.BLINK.value and "normal" in available:
            return "normal"
        if "normal" in available:
            return "normal"
        return next(iter(available), "normal")

    def _sprite_breath(self, now: float) -> tuple[float, float]:
        motion = self.config.motion
        if self._mode == Activity.SLEEP.value:
            wave = math.sin((now - self._mode_started) * motion.sleep_breath_speed)
            return (
                1.0 - motion.sleep_breath_width * wave,
                1.0 + motion.sleep_breath_scale * wave,
            )
        if not self.assets.has_rig and self._mode in {
            Activity.EAT.value,
            Activity.STUDY.value,
            Activity.CLIMB.value,
            Activity.RAGE.value,
        }:
            wave = math.sin(now * motion.breath_speed + self._rig.phase)
            return (
                1.0 - motion.idle_breath_width * wave,
                1.0 + motion.idle_breath_scale * wave,
            )
        return 1.0, 1.0

    def _anchor_bob(self, now: float) -> float:
        if self._mode not in {
            Activity.IDLE.value,
            Activity.WALK.value,
            Activity.SIT.value,
        }:
            return 0.0
        motion = self.config.motion
        return (
            math.sin(now * math.tau * motion.anchor_bob_hz + self._rig.phase)
            * motion.anchor_bob
        )

    def _rotation_anchor(self) -> tuple[float, float]:
        if self._mode == Activity.FALL.value:
            return self._cw * 0.5, self._ch * 0.58
        if self._mode == Activity.DRAG.value:
            return self._cw * 0.5, self._ch * 0.46
        return self._cw * 0.5, self._ch

    def _uses_pose_texture(self, pose_name: str) -> bool:
        if not self.assets.has_rig:
            return True
        if not self.config.has_dedicated_pose(pose_name):
            return False
        path = self.config.pose_path(pose_name)
        if path is None:
            return False
        if pose_name == "sit":
            return True
        legacy_role = {
            "idle": "body",
            "walk_left": "walk",
            "walk_right": "walk",
            "drag": "dangle",
        }.get(pose_name)
        if legacy_role is None:
            return True
        legacy = self.config.layer_path(legacy_role)
        return legacy is None or path.resolve() != legacy.resolve()

    def paintEvent(self, event) -> None:  # noqa: N802, ANN001
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        self._renderer.paint_2d(painter, self, now)
        self._overlays.paint_sweat_drop(painter, self, now)
        if self._mode == Activity.RAGE.value:
            self._overlays.paint_rage_mark(painter, self, now)
        else:
            self._overlays.paint_combo_mark(painter, self, now)
        self._overlays.paint_particles(painter, self._particles)
        self._overlays.paint_pomodoro_badge(painter, self, now)
        if self._drop_hover:
            self._overlays.paint_drop_hint(painter, self)
        self._overlays.paint_bubble(painter, self, now)
        painter.end()

    # ------------------------------------------------------------------
    # mouse interaction
    # ------------------------------------------------------------------
    def _set_cursor_shape(self, shape: Qt.CursorShape | None) -> None:
        if shape == self._last_cursor_shape:
            return
        self._last_cursor_shape = shape
        if shape is None:
            self.unsetCursor()
        else:
            self.setCursor(shape)

    def _head_path_hit(self, local: QPointF) -> bool:
        hx, hy, hw, hh = self.config.head_rect
        dx = (local.x() - self._side) / self._pet_w
        if self._facing < 0:
            dx = 1.0 - dx
        dy = (local.y() - self._top_space) / self._pet_h
        if not (hx - 0.01 <= dx <= hx + hw + 0.01 and hy - 0.01 <= dy <= hy + hh + 0.01):
            return False
        cx = hx + hw / 2
        cy = hy + hh / 2
        nx = (dx - cx) / (hw / 2)
        ny = (dy - cy) / (hh / 2)
        return nx * nx + ny * ny <= 1.08

    def _body_hit(self, local: QPointF) -> bool:
        bx, by, bw, bh = self.config.body_rect
        dx = (local.x() - self._side) / self._pet_w
        if self._facing < 0:
            dx = 1.0 - dx
        dy = (local.y() - self._top_space) / self._pet_h
        return bx - 0.02 <= dx <= bx + bw + 0.02 and by - 0.01 <= dy <= by + bh + 0.02

    def _classify_hit_zone(self, local: QPointF) -> tuple[str, int]:
        """Classify a local point into ``head_top`` / ``cheek`` / ``belly`` / ``body`` + side."""
        dx = (local.x() - self._side) / max(1.0, float(self._pet_w))
        if self._facing < 0:
            dx = 1.0 - dx
        dy = (local.y() - self._top_space) / max(1.0, float(self._pet_h))
        if self._head_path_hit(local):
            hx, hy, hw, hh = self.config.head_rect
            rel_y = (dy - hy) / max(0.01, hh)
            side = 1 if dx >= (hx + hw * 0.5) else -1
            if rel_y < 0.38:
                return "head_top", side
            return "cheek", side
        if self._body_hit(local):
            bx, by, bw, bh = self.config.body_rect
            rel_y = (dy - by) / max(0.01, bh)
            side = 1 if dx >= (bx + bw * 0.5) else -1
            if rel_y < 0.55:
                return "belly", side
            return "body", side
        return "", 1

    def _valid_press_point(self, local: QPointF) -> bool:
        return self._head_path_hit(local) or self._body_hit(local)

    def _interactive_local(self, local: QPointF) -> bool:
        if not self.rect().contains(local.toPoint()):
            return False
        if self._pressed or self._dragging or self._menu_open or self._drop_hover:
            return True
        return self._head_path_hit(local) or self._body_hit(local)

    def _poll_click_through(self, initial: bool = False) -> None:
        if not self.isVisible():
            return
        if not self._hwnd:
            if win32.IS_WINDOWS:
                self._hwnd = win32.pet_window_handle(self)
            if not self._hwnd:
                return
        local = QPointF(self.mapFromGlobal(QCursor.pos()))
        if self._pressed or self._dragging or self._menu_open or self._drop_hover:
            should_pass = False
        else:
            should_pass = not self._interactive_local(local)
        if should_pass != self._pass_through or initial:
            win32.set_click_through(self._hwnd, should_pass)
            self._pass_through = should_pass
        if self._dragging:
            self._set_cursor_shape(Qt.CursorShape.ClosedHandCursor)
        elif not should_pass and (self._head_path_hit(local) or self._body_hit(local)):
            self._set_cursor_shape(Qt.CursorShape.OpenHandCursor)
        else:
            self._set_cursor_shape(Qt.CursorShape.ArrowCursor)

    def enterEvent(self, event) -> None:  # noqa: N802, ANN001
        self._hover = True
        if self._mode in {Activity.WALK.value, Activity.SIT.value}:
            self._interrupt_autonomy()
        if not self._dragging:
            self._set_cursor_shape(Qt.CursorShape.OpenHandCursor)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802, ANN001
        self._hover = False
        if not self._pressed:
            self._set_cursor_shape(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if not self._valid_press_point(event.position()):
            event.ignore()
            return
        self.activate()
        self._interacted = True
        self._interrupt_autonomy()
        self._press_global = event.globalPosition()
        self._press_local = event.position()
        self._drag_offset = self._press_global - QPointF(self.x(), self.y())
        self._pressed = True
        self._dragging = False
        self._drag_samples = [(time.monotonic(), self._press_global)]
        self._pointer_vx = 0.0
        self._pointer_vy = 0.0
        self._last_pointer_pos = self._press_global
        self._last_pointer_time = time.monotonic()
        self._woke_on_press = self._mode == Activity.SLEEP.value
        self._set_click_through(False)
        if self._woke_on_press:
            self.wake_up(by_user=True)
            self._woke_on_press = True
        self._set_cursor_shape(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._pressed or not (event.buttons() & Qt.MouseButton.LeftButton):
            if not self._dragging:
                local = event.position()
                if self._head_path_hit(local) or self._body_hit(local):
                    self._set_cursor_shape(Qt.CursorShape.OpenHandCursor)
                else:
                    self._set_cursor_shape(None)
            super().mouseMoveEvent(event)
            return
        global_pos = event.globalPosition()
        if not self._dragging:
            distance = (global_pos - self._press_global).manhattanLength()
            if distance >= QApplication.startDragDistance() + 2:
                self._begin_drag()
                self._last_pointer_pos = global_pos
                self._last_pointer_time = time.monotonic()
        if self._dragging:
            now = time.monotonic()
            elapsed = now - self._last_pointer_time
            if 0.004 <= elapsed <= 0.2:
                instant_x = (global_pos.x() - self._last_pointer_pos.x()) / elapsed
                instant_y = (global_pos.y() - self._last_pointer_pos.y()) / elapsed
                self._pointer_vx = self._pointer_vx * 0.42 + instant_x * 0.58
                self._pointer_vy = self._pointer_vy * 0.42 + instant_y * 0.58
            self._last_pointer_pos = global_pos
            self._last_pointer_time = now
            new_x = global_pos.x() - self._drag_offset.x()
            new_y = global_pos.y() - self._drag_offset.y()
            new_x, new_y = self._clamp_drag_position(new_x, new_y)
            self._x, self._y = new_x, new_y
            self._vx = self._pointer_vx * 0.12
            self._vy = self._pointer_vy * 0.12
            self.move(round(self._x), round(self._y))
            self._drag_samples.append((time.monotonic(), global_pos))
            if len(self._drag_samples) > 8:
                del self._drag_samples[0]
            self._set_cursor_shape(Qt.CursorShape.ClosedHandCursor)
            if not self._renderer.is_3d or self._has_qt_overlay(now):
                self.update()
        event.accept()

    def _begin_drag(self) -> None:
        if self._mode == Activity.RAGE.value or self._mode == Activity.SLEEP.value:
            return
        self._dragging = True
        self._cancel_study()
        self._food_pixmap = None
        self._food_item = None
        self._set_mode(Activity.DRAG.value)
        self._start_sweat()
        self._set_cursor_shape(Qt.CursorShape.ClosedHandCursor)
        if self._rng.random() < 0.62:
            self.say(self.config.pick_line("drag"), priority=1, voice_kind="poke")
        self._play_sfx("whoosh")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        was_dragging = self._dragging
        woke = self._woke_on_press
        local = event.position()
        if was_dragging:
            self._release_with_physics()
        elif self._pressed:
            if not woke and self._valid_press_point(local):
                zone, side = self._classify_hit_zone(local)
                if zone == "head_top":
                    self.pat_head_top(side)
                elif zone == "cheek":
                    self.poke(zone="cheek", side=side)
                elif zone == "belly":
                    self.poke_belly(side)
                else:
                    self._interacted = True
                    self._trigger_zone_feedback("body", side)
                    self.model.pulse(Expression.HAPPY.value, 0.6)
                    self._spawn_sparkles(1)
                    if not self._register_click():
                        self.say(self.config.pick_line("body"), priority=1)
        self._pressed = False
        self._dragging = False
        self._woke_on_press = False
        self._set_click_through(False)
        self._poll_click_through()
        self._set_cursor_shape(
            Qt.CursorShape.OpenHandCursor if self._valid_press_point(local) else Qt.CursorShape.ArrowCursor
        )
        event.accept()

    def _release_with_physics(self) -> None:
        vx = 0.0
        vy = 0.0
        if len(self._drag_samples) >= 2:
            t0, p0 = self._drag_samples[-2]
            t1, p1 = self._drag_samples[-1]
            elapsed = t1 - t0
            if 0.004 <= elapsed <= 0.25:
                vx = (p1.x() - p0.x()) / elapsed
                vy = (p1.y() - p0.y()) / elapsed
        vx = max(-1500.0, min(1500.0, vx))
        vy = max(-1300.0, min(1400.0, vy))
        self._vx = vx * 0.7
        self._vy = min(700.0, max(-200.0, vy * 0.6))
        self._perch_hwnd = 0
        if abs(vx) < 420 and abs(vy) < 420:
            feet_x = self._x + self._side + self._pet_w / 2.0
            feet_y = self._y + self._top_space + self._pet_h
            hit = self._find_window_perch(feet_x, feet_y, feet_y, tolerance=34.0)
            if hit is not None:
                hwnd, wl, _wt = hit
                self._perch_hwnd = hwnd
                self._perch_offset_x = feet_x - wl
                self._vx = 0.0
                self._vy = 0.0
                self._landed_from_drag = False
                self._sync_perch_position()
                self._sit_until = time.monotonic() + 20.0
                self._set_mode(Activity.SIT.value)
                self._spawn_sparkles(2)
                self.update()
                return
        self._landed_from_drag = True
        self._set_mode(Activity.FALL.value)
        if abs(vx) + abs(vy) > 650:
            self._play_sfx("whoosh")
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Forward rapid second click to mousePressEvent so 3-click combos never drop click #2.
        if event.button() == Qt.MouseButton.LeftButton:
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        local = event.position()
        if not self._head_path_hit(local):
            event.ignore()
            return
        self.activate()
        self._interacted = True
        delta = event.angleDelta().y()
        steps = max(1, min(3, abs(delta) // 120 if delta else 1))
        for _ in range(steps):
            self.pat()
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: N802, ANN001
        self.activate()
        self._interrupt_autonomy()
        self._show_context_menu(event.globalPos())
        event.accept()

    def _show_context_menu(self, global_pos: QPoint) -> None:
        if self.manager is None:
            return
        menu = None
        try:
            menu = self.manager.build_context_menu(self)
            if menu is None:
                return
            self._menu_open = True
            self._set_click_through(False)
            menu.exec(global_pos)
        except Exception:
            log.exception("打开桌宠菜单失败")
        finally:
            self._menu_open = False
            if menu is not None:
                menu.deleteLater()

    # ------------------------------------------------------------------
    # drag & drop feeding
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if not (mime.hasUrls() or mime.hasText()):
            event.ignore()
            return
        if self._valid_press_point(event.position()):
            self._drop_hover = True
            self._menu_open = False
            self._set_click_through(False)
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802, ANN001
        inside = self._valid_press_point(event.position())
        self._drop_hover = inside
        if inside:
            event.acceptProposedAction()
        else:
            event.ignore()
        self.update()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802, ANN001
        self._drop_hover = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._drop_hover = False
        self.update()
        if not self._valid_press_point(event.position()):
            event.ignore()
            return
        mime = event.mimeData()
        path: Path | None = None
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    path = Path(url.toLocalFile())
                    break
        if path is None:
            if mime.hasText():
                snippet = mime.text().strip().replace("\n", " ")[:30]
                self.activate()
                self.say(
                    f"「{snippet}」……这串文字有点硌牙。" if snippet else "空的？你让我吃空气？",
                    priority=2,
                )
                self._spawn_sparkles(2)
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        self.activate()
        self.feed_external(path)
        event.acceptProposedAction()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _set_click_through(self, enabled: bool) -> None:
        if not self._hwnd:
            return
        if enabled == self._pass_through:
            return
        if win32.set_click_through(self._hwnd, enabled):
            self._pass_through = enabled

    def _notify_closed(self) -> None:
        self.closed.emit(self)
