"""Privacy-safe anonymous keyboard typing cadence detector.

Strictly measures ONLY anonymous typing rhythm (press count / pulses per second)
so the desktop pet can tap along enthusiastically while the user codes or writes.
It NEVER records, logs, stores, or transmits which keys were pressed.
"""

from __future__ import annotations

import ctypes
import math
import time
from collections import deque
from typing import Callable

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from . import win32

# Broad alphanumeric + space/enter/backspace VK codes sampled purely as an anonymous boolean pulse.
_TYPING_VKS: tuple[int, ...] = (
    0x08,  # Backspace
    0x0D,  # Enter
    0x20,  # Space
    *range(0x30, 0x3A),  # 0-9
    *range(0x41, 0x5B),  # A-Z
    0xBA,
    0xBC,
    0xBE,
    0xBF,
)


class TypingCadenceTracker:
    """Pure-math rhythm tracker turning anonymous key-press pulses into smooth cadence ``[0..1]``."""

    def __init__(self, *, window_seconds: float = 2.4, idle_release_seconds: float = 1.25) -> None:
        self.window_seconds = max(0.8, float(window_seconds))
        self.idle_release_seconds = max(0.4, float(idle_release_seconds))
        self._stamps: deque[float] = deque()
        self.active = False
        self.cadence = 0.0
        self.pulse = 0.0
        self._last_tap = -999.0

    def reset(self) -> None:
        self._stamps.clear()
        self.active = False
        self.cadence = 0.0
        self.pulse = 0.0
        self._last_tap = -999.0

    def feed(self, new_presses: int, dt: float, *, now: float | None = None) -> tuple[bool, float, float]:
        """Update cadence with ``new_presses`` anonymous key edges over ``dt`` seconds."""

        t = time.monotonic() if now is None else float(now)
        dt = max(0.005, min(0.25, float(dt)))
        presses = max(0, min(8, int(new_presses)))
        if presses > 0:
            for _ in range(presses):
                self._stamps.append(t)
            self._last_tap = t
            self.pulse = min(1.0, self.pulse + 0.52 * min(2, presses))

        cutoff = t - self.window_seconds
        while self._stamps and self._stamps[0] < cutoff:
            self._stamps.popleft()

        rate_hz = len(self._stamps) / self.window_seconds
        self.active = (t - self._last_tap) <= self.idle_release_seconds and len(self._stamps) >= 2
        target_cadence = min(1.0, rate_hz / 6.5) if self.active else 0.0
        alpha = 1.0 - math.exp(-10.0 * dt)
        self.cadence += (target_cadence - self.cadence) * alpha
        self.pulse *= math.exp(-12.0 * dt)
        if self.pulse < 0.01:
            self.pulse = 0.0
        return self.active, self.cadence, self.pulse


class SystemTypingMonitor(QObject):
    """Lightweight Qt poller emitting anonymous typing rhythm for pet accompaniment."""

    burst_typing = pyqtSignal()

    def __init__(
        self,
        *,
        probe: Callable[[], int] | None = None,
        interval_ms: int = 75,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._probe = probe
        self._tracker = TypingCadenceTracker()
        self._timer = QTimer(self)
        self._timer.setInterval(max(45, int(interval_ms)))
        self._timer.timeout.connect(self._poll)
        self._running = False
        self._last_t = time.monotonic()
        self._last_burst = 0.0
        self._sustained_fast = 0.0
        self._user32 = getattr(ctypes, "windll", None)
        self._user32 = getattr(self._user32, "user32", None) if (win32.IS_WINDOWS and self._user32) else None

    @property
    def state(self) -> tuple[bool, float, float]:
        return self._tracker.active, self._tracker.cadence, self._tracker.pulse

    def start(self) -> None:
        if self._running or (self._user32 is None and self._probe is None):
            return
        self._running = True
        self._last_t = time.monotonic()
        self._tracker.reset()
        # Flush any historical AsyncKeyState LSB flags once on startup
        if self._probe is None:
            self._sample_anonymous_edges()
        self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self._tracker.reset()
        self._sustained_fast = 0.0

    def _sample_anonymous_edges(self) -> int:
        if self._user32 is None:
            return 0
        count = 0
        try:
            get_state = self._user32.GetAsyncKeyState
            for vk in _TYPING_VKS:
                # Bit 0 (0x0001): key transitioned down since previous call; key identity is discarded immediately.
                if int(get_state(vk)) & 0x0001:
                    count += 1
        except Exception:
            return 0
        return count

    def _poll(self) -> None:
        if not self._running:
            return
        now = time.monotonic()
        dt = max(0.01, min(0.25, now - self._last_t))
        self._last_t = now
        presses = int(self._probe()) if self._probe is not None else self._sample_anonymous_edges()
        active, cadence, _pulse = self._tracker.feed(presses, dt, now=now)
        if active and cadence >= 0.55:
            self._sustained_fast += dt
            if self._sustained_fast >= 8.0 and now - self._last_burst >= 180.0:
                self._last_burst = now
                self._sustained_fast = 0.0
                self.burst_typing.emit()
        else:
            self._sustained_fast = max(0.0, self._sustained_fast - dt * 1.5)
