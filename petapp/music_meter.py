"""Zero-dependency Windows WASAPI system audio peak & rhythm detector.

Reads only the master render endpoint's scalar peak output level via Windows Core
Audio ``IAudioMeterInformation::GetPeakValue`` (read-only, no microphone access,
no audio recording).  When sustained music playback is detected, pets groove and
bob naturally to the beat.
"""

from __future__ import annotations

import ctypes
import logging
import math
import time
import uuid
from typing import Callable

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from . import win32

log = logging.getLogger(__name__)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        for idx, b in enumerate(u.bytes[8:]):
            g.Data4[idx] = b
        return g


_CLSID_MM_DEVICE_ENUMERATOR = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMM_DEVICE_ENUMERATOR = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAUDIO_METER_INFO = _GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")


def _com_release(ptr: ctypes.c_void_p) -> None:
    if not ptr or not ptr.value:
        return
    try:
        vtbl = ctypes.cast(
            ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p)).contents,
            ctypes.POINTER(ctypes.c_void_p),
        )
        release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
        release_fn(ptr)
    except Exception:
        pass
    ptr.value = None


class _WasapiPeakReader:
    """Thin COM wrapper around Windows ``IAudioMeterInformation::GetPeakValue``."""

    def __init__(self) -> None:
        self._enum_ptr = ctypes.c_void_p()
        self._dev_ptr = ctypes.c_void_p()
        self._meter_ptr = ctypes.c_void_p()
        self._get_peak_fn: Callable[[ctypes.c_void_p, object], int] | None = None
        self._failed_until = 0.0
        windll = getattr(ctypes, "windll", None) if win32.IS_WINDOWS else None
        self._ole32 = getattr(windll, "ole32", None) if windll is not None else None
        if self._ole32 is not None:
            try:
                self._ole32.CoCreateInstance.argtypes = [
                    ctypes.POINTER(_GUID),
                    ctypes.c_void_p,
                    ctypes.c_uint32,
                    ctypes.POINTER(_GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                self._ole32.CoCreateInstance.restype = ctypes.c_long
            except Exception:
                self._ole32 = None

    def _acquire(self) -> bool:
        if self._ole32 is None:
            return False
        now = time.monotonic()
        if now < self._failed_until:
            return False
        self.close()
        try:
            self._ole32.CoInitializeEx(None, 2)
        except Exception:
            pass
        try:
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MM_DEVICE_ENUMERATOR),
                None,
                23,  # CLSCTX_ALL
                ctypes.byref(_IID_IMM_DEVICE_ENUMERATOR),
                ctypes.byref(self._enum_ptr),
            )
            if hr != 0 or not self._enum_ptr.value:
                self._failed_until = now + 10.0
                return False
            evtbl = ctypes.cast(
                ctypes.cast(self._enum_ptr, ctypes.POINTER(ctypes.c_void_p)).contents,
                ctypes.POINTER(ctypes.c_void_p),
            )
            get_def = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
            )(evtbl[4])
            hr2 = get_def(self._enum_ptr, 0, 1, ctypes.byref(self._dev_ptr))
            if hr2 != 0 or not self._dev_ptr.value:
                self.close()
                self._failed_until = now + 8.0
                return False
            dvtbl = ctypes.cast(
                ctypes.cast(self._dev_ptr, ctypes.POINTER(ctypes.c_void_p)).contents,
                ctypes.POINTER(ctypes.c_void_p),
            )
            activate = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(dvtbl[3])
            hr3 = activate(
                self._dev_ptr,
                ctypes.byref(_IID_IAUDIO_METER_INFO),
                23,
                None,
                ctypes.byref(self._meter_ptr),
            )
            if hr3 != 0 or not self._meter_ptr.value:
                self.close()
                self._failed_until = now + 8.0
                return False
            mvtbl = ctypes.cast(
                ctypes.cast(self._meter_ptr, ctypes.POINTER(ctypes.c_void_p)).contents,
                ctypes.POINTER(ctypes.c_void_p),
            )
            self._get_peak_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float),
            )(mvtbl[3])
            return True
        except Exception as exc:
            log.debug("WASAPI 音频电平初始化失败: %s", exc)
            self.close()
            self._failed_until = now + 10.0
            return False

    def read_peak(self) -> float:
        if self._get_peak_fn is None or not self._meter_ptr.value:
            if not self._acquire():
                return 0.0
        assert self._get_peak_fn is not None
        peak = ctypes.c_float(0.0)
        try:
            hr = self._get_peak_fn(self._meter_ptr, ctypes.byref(peak))
            if hr != 0:
                self.close()
                return 0.0
            return max(0.0, min(1.0, float(peak.value)))
        except Exception:
            self.close()
            return 0.0

    def close(self) -> None:
        self._get_peak_fn = None
        _com_release(self._meter_ptr)
        _com_release(self._dev_ptr)
        _com_release(self._enum_ptr)


class MusicRhythmDetector:
    """Pure-math detector distinguishing sustained music from brief system beeps."""

    def __init__(
        self,
        *,
        threshold: float = 0.032,
        engage_seconds: float = 1.6,
        release_seconds: float = 2.2,
    ) -> None:
        self.threshold = float(threshold)
        self.engage_seconds = max(0.3, float(engage_seconds))
        self.release_seconds = max(0.4, float(release_seconds))
        self.active = False
        self.energy = 0.0
        self.beat = 0.0
        self._avg = 0.0
        self._above_time = 0.0
        self._silent_time = 0.0
        self._beat_cooldown = 0.0

    def reset(self) -> None:
        self.active = False
        self.energy = 0.0
        self.beat = 0.0
        self._avg = 0.0
        self._above_time = 0.0
        self._silent_time = 0.0
        self._beat_cooldown = 0.0

    def feed(self, peak: float, dt: float, *, suppress: bool = False) -> tuple[bool, float, float]:
        """Update detector with one output peak sample ``[0..1]`` over ``dt`` seconds."""

        dt = max(0.005, min(0.25, float(dt)))
        val = 0.0 if suppress else max(0.0, min(1.0, float(peak)))

        if val >= self.threshold:
            self._above_time = min(self.engage_seconds + 2.0, self._above_time + dt)
            self._silent_time = 0.0
            if not self.active and self._above_time >= self.engage_seconds:
                self.active = True
        else:
            self._silent_time += dt
            if not self.active:
                self._above_time = max(0.0, self._above_time - dt * 1.5)
            elif self._silent_time >= self.release_seconds:
                self.active = False
                self._above_time = 0.0

        # Smooth musical energy & onset beat pulse
        self._avg = self._avg * 0.88 + val * 0.12
        target_e = min(1.0, math.sqrt(val * 1.65)) if self.active else 0.0
        alpha = 1.0 - math.exp(-12.0 * dt)
        self.energy += (target_e - self.energy) * alpha

        self._beat_cooldown = max(0.0, self._beat_cooldown - dt)
        if self.active and self._beat_cooldown <= 0.0 and val > max(self.threshold * 1.6, self._avg * 1.22 + 0.025):
            self.beat = min(1.0, 0.55 + (val - self._avg) * 2.2)
            self._beat_cooldown = 0.26
        else:
            self.beat *= math.exp(-8.5 * dt)
            if self.beat < 0.01:
                self.beat = 0.0

        return self.active, self.energy, self.beat


class SystemMusicMonitor(QObject):
    """Lightweight Qt timer polling Windows WASAPI render peak level."""

    music_started = pyqtSignal()
    music_stopped = pyqtSignal()

    def __init__(
        self,
        *,
        is_self_playing: Callable[[], bool] | None = None,
        interval_ms: int = 60,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_self_playing = is_self_playing
        self._reader = _WasapiPeakReader()
        self._detector = MusicRhythmDetector()
        self._timer = QTimer(self)
        self._timer.setInterval(max(35, int(interval_ms)))
        self._timer.timeout.connect(self._poll)
        self._running = False
        self._last_t = time.monotonic()

    @property
    def active(self) -> bool:
        return self._detector.active

    @property
    def state(self) -> tuple[bool, float, float]:
        return self._detector.active, self._detector.energy, self._detector.beat

    def start(self) -> None:
        if self._running or not win32.IS_WINDOWS:
            return
        self._running = True
        self._last_t = time.monotonic()
        self._timer.start()

    def stop(self) -> None:
        was_active = self._detector.active
        self._running = False
        self._timer.stop()
        self._detector.reset()
        self._reader.close()
        if was_active:
            self.music_stopped.emit()

    def _poll(self) -> None:
        if not self._running:
            return
        now = time.monotonic()
        dt = max(0.01, min(0.25, now - self._last_t))
        self._last_t = now
        suppress = bool(self._is_self_playing and self._is_self_playing())
        peak = 0.0 if suppress else self._reader.read_peak()
        was_active = self._detector.active
        now_active, _e, _b = self._detector.feed(peak, dt, suppress=suppress)
        if now_active and not was_active:
            self.music_started.emit()
        elif was_active and not now_active:
            self.music_stopped.emit()
