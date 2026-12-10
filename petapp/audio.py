"""Tiny WAV sound player.

QtMultimedia is not present in every PyQt6 installation, so Deskling uses
Windows' built-in winsound module.  All bundled clips are deliberately quiet;
users can replace them with their own recordings.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tts import ZERO_LIPSYNC, AudioLipSyncTrack, LocalTTSEngine, analyze_wav_lipsync

if TYPE_CHECKING:
    from .config import CharacterConfig

log = logging.getLogger(__name__)

winsound: Any
try:
    import winsound as _winsound

    winsound = _winsound
except Exception:  # pragma: no cover - non-Windows fallback
    winsound = None


class SoundPlayer:
    def __init__(
        self,
        sounds_dir: Path,
        enabled: bool = True,
        *,
        tts_cache_dir: Path | None = None,
        tts_enabled: bool = False,
        tts_rate: int = 1,
        tts_voice: str = "auto",
    ) -> None:
        self.sounds_dir = Path(sounds_dir)
        self.enabled = enabled
        self.tts_enabled = bool(tts_enabled)
        self.tts_rate = max(-4, min(4, int(tts_rate)))
        self.tts_voice = str(tts_voice or "auto").strip() or "auto"
        self._last_played: dict[str, float] = {}
        self._last_voice = 0.0
        self._voice_hold_until = 0.0
        self._voice_cursor: dict[tuple[str, str], int] = {}
        self._track_cache: dict[tuple[Path, int], AudioLipSyncTrack | None] = {}
        self._active_track: AudioLipSyncTrack | None = None
        self._active_track_started = 0.0
        self._active_track_slug = ""
        self._tts: LocalTTSEngine | None = (
            LocalTTSEngine(tts_cache_dir) if tts_cache_dir is not None else None
        )

    @property
    def tts_available(self) -> bool:
        return self._tts is not None and self._tts.available

    @property
    def tts_neural_available(self) -> bool:
        return self._tts is not None and self._tts.neural_available

    def is_voice_playing(self) -> bool:
        """True while Deskling itself is actively playing a voice/TTS clip."""

        return time.monotonic() < self._voice_hold_until

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if not enabled:
            self.stop()

    def set_tts_enabled(self, enabled: bool) -> None:
        self.tts_enabled = bool(enabled)
        if not self.tts_enabled and self._tts is not None:
            self._tts.cancel_pending()

    def set_tts_rate(self, rate: int) -> None:
        self.tts_rate = max(-4, min(4, int(rate)))

    def set_tts_voice(self, voice: str) -> None:
        self.tts_voice = str(voice or "auto").strip() or "auto"

    def stop(self) -> None:
        self._voice_hold_until = 0.0
        self._active_track = None
        self._active_track_slug = ""
        if self._tts is not None:
            self._tts.cancel_pending()
        if winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass

    def shutdown(self) -> None:
        self.stop()
        if self._tts is not None:
            self._tts.shutdown()

    def _load_track(self, path: Path) -> AudioLipSyncTrack | None:
        try:
            key = (path.resolve(), int(path.stat().st_mtime_ns))
        except OSError:
            return None
        if key not in self._track_cache:
            if len(self._track_cache) > 96:
                self._track_cache.clear()
            self._track_cache[key] = analyze_wav_lipsync(path)
        return self._track_cache[key]

    def current_lipsync(
        self,
        slug: str,
        now: float | None = None,
    ) -> tuple[float, float, float, float, float]:
        """Return live ``(energy, aa, ih, ou, ee)`` for ``slug`` if a voice/TTS clip is playing."""

        track = self._active_track
        if track is None or (slug and self._active_track_slug != slug):
            return ZERO_LIPSYNC
        t = (time.monotonic() if now is None else now) - self._active_track_started
        if t < 0.0 or t >= track.duration:
            self._active_track = None
            return ZERO_LIPSYNC
        return track.sample(t)

    def _play(self, path: Path, key: str, min_interval: float = 0.06) -> bool:
        if not self.enabled or winsound is None or not path.exists():
            return False
        now = time.monotonic()
        if now - self._last_played.get(key, 0.0) < min_interval:
            return False
        self._last_played[key] = now
        try:
            winsound.PlaySound(
                str(path),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
            return True
        except Exception as exc:  # pragma: no cover - system dependent
            log.debug("sound failed (%s): %s", path.name, exc)
            return False

    def sfx(self, name: str, min_interval: float = 0.06, *, respect_voice: bool = True) -> bool:
        """Play a shared effect (pop / pat / eat / rage), without cutting off an active voice."""

        if respect_voice and time.monotonic() < self._voice_hold_until:
            return False
        stem = Path(name).stem
        return self._play(self.sounds_dir / f"{stem}.wav", f"sfx:{stem}", min_interval)

    def _pick_voice_candidates(self, character: "CharacterConfig", kind: str) -> list[Path]:
        folder = character.folder / "voice"
        if not folder.exists():
            return []
        if kind in {"angry", "rage"}:
            direct = [folder / "angry.wav"]
        elif kind in {"happy", "pat", "eat"}:
            direct = [folder / "happy.wav"]
        elif kind == "sleep":
            direct = [folder / "sleep.wav"]
        else:
            direct = []

        direct_existing = [p for p in direct if p.is_file()]
        if direct_existing:
            return direct_existing

        pool = sorted(p for p in folder.glob("voice_*.wav") if p.is_file())
        if not pool:
            pool = sorted(p for p in folder.glob("*.wav") if p.is_file())
        if not pool:
            return []

        cursor_key = (character.slug, kind)
        idx = self._voice_cursor.get(cursor_key, 0) % len(pool)
        self._voice_cursor[cursor_key] = idx + 1
        return pool[idx:] + pool[:idx]

    def voice(self, character: "CharacterConfig", kind: str = "poke") -> bool:
        """Play one of the character's voice clips, rotating through voice_*.wav."""

        if not self.enabled:
            return False
        now = time.monotonic()
        if now - self._last_voice < 0.45:
            return False
        for path in self._pick_voice_candidates(character, kind):
            if self._play(path, f"voice:{path}", 0.0):
                self._last_voice = now
                track = self._load_track(path)
                hold = max(0.35, min(6.0, track.duration)) if track is not None else 0.35
                self._voice_hold_until = now + hold
                self._active_track = track
                self._active_track_started = now
                self._active_track_slug = character.slug
                return True
        return False

    def speak_tts(self, character: "CharacterConfig", text: str, *, force: bool = False) -> bool:
        """Synthesize and play ``text`` offline via Windows SAPI5 with real-time lip-sync."""

        if not self.enabled or self._tts is None:
            return False
        if not force and not self.tts_enabled:
            return False
        slug = character.slug

        def _on_ready(wav_path: Path, track: AudioLipSyncTrack | None) -> None:
            if not self.enabled or (not force and not self.tts_enabled):
                return
            if self._play(wav_path, f"tts:{wav_path.name}", 0.0):
                now = time.monotonic()
                hold = max(0.45, min(12.0, track.duration)) if track is not None else 1.2
                self._last_voice = now
                self._voice_hold_until = now + hold
                self._active_track = track
                self._active_track_started = now
                self._active_track_slug = slug

        return self._tts.speak_async(
            text,
            slug=slug,
            rate=self.tts_rate,
            voice_pref=self.tts_voice,
            on_ready=_on_ready,
        )
