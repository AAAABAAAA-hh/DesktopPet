"""Tiny WAV sound player.

QtMultimedia is not present in every PyQt6 installation, so Deskling uses
Windows' built-in winsound module.  All bundled clips are deliberately quiet;
users can replace them with their own recordings.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tts import ZERO_LIPSYNC, AudioLipSyncTrack, LocalTTSEngine, analyze_wav_lipsync, sanitize_tts_text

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
        self._manifest_cache: dict[tuple[Path, int], dict[str, Path]] = {}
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

    @staticmethod
    def _norm_manifest_key(text: str) -> str:
        cleaned = sanitize_tts_text(text)
        return re.sub(r"[\s，。！？、,.!?;；：:♪✨~～…—\-（）()]+", "", cleaned).lower()

    def _lookup_manifest_clip(self, character: "CharacterConfig", text: str) -> Path | None:
        manifest_path = character.folder / "voice" / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            cache_key = (manifest_path.resolve(), int(manifest_path.stat().st_mtime_ns))
        except OSError:
            return None
        mapping = self._manifest_cache.get(cache_key)
        if mapping is None:
            mapping = {}
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                voice_dir = manifest_path.parent.resolve()
                if isinstance(raw, dict):
                    for line_text, rel_name in raw.items():
                        if not isinstance(line_text, str) or not isinstance(rel_name, str):
                            continue
                        cand = (voice_dir / rel_name).resolve()
                        if cand.is_file() and cand.is_relative_to(voice_dir):
                            nk = self._norm_manifest_key(line_text)
                            if nk:
                                mapping[nk] = cand
            except Exception as exc:
                log.debug("语音清单读取跳过 (%s): %s", manifest_path, exc)
            if len(self._manifest_cache) > 32:
                self._manifest_cache.clear()
            self._manifest_cache[cache_key] = mapping
        return mapping.get(self._norm_manifest_key(text)) or self._lookup_manifest_fallback(mapping, text)

    def _lookup_manifest_fallback(self, mapping: dict[str, Path], text: str) -> Path | None:
        """Match manifest even when dynamic suffix like '（25 分钟）' is appended."""
        stripped = re.sub(r"[（(][^）)]{1,24}[）)]\s*$", "", str(text or "")).strip()
        if stripped and stripped != text:
            hit = mapping.get(self._norm_manifest_key(stripped))
            if hit is not None:
                return hit
        nk = self._norm_manifest_key(stripped or text)
        if len(nk) >= 6:
            for key, path in mapping.items():
                if len(key) >= 6 and (nk.startswith(key) or key.startswith(nk)):
                    return path
        return None

    def _rotate_pool(self, slug: str, kind: str, pool: list[Path]) -> list[Path]:
        cursor_key = (slug, kind)
        idx = self._voice_cursor.get(cursor_key, 0) % len(pool)
        self._voice_cursor[cursor_key] = idx + 1
        return pool[idx:] + pool[:idx]

    def _pick_voice_candidates(self, character: "CharacterConfig", kind: str) -> list[Path]:
        folder = character.folder / "voice"
        if not folder.exists():
            return []

        norm_kind = re.sub(r"[^a-z0-9_-]", "", str(kind or "").strip().lower())

        def _collect_prefix(prefix: str) -> list[Path]:
            items: list[Path] = []
            exact = folder / f"{prefix}.wav"
            if exact.is_file():
                items.append(exact)
            for extra in sorted(folder.glob(f"{prefix}_*.wav")):
                if extra.is_file() and not extra.name.lower().startswith("ref_"):
                    items.append(extra)
            return items

        # 1. Exact action/emotion match (e.g. sing.wav, baozi.wav, drag.wav, eat.wav, study.wav)
        if norm_kind and norm_kind != "poke":
            direct_pool = _collect_prefix(norm_kind)
            if direct_pool:
                return self._rotate_pool(character.slug, norm_kind, direct_pool)

        # 2. Semantic fallback groups
        if norm_kind in {"angry", "rage"}:
            grp = _collect_prefix("angry")
            if grp:
                return self._rotate_pool(character.slug, "angry", grp)
        elif norm_kind in {"eat", "feed"}:
            grp = _collect_prefix("eat") or _collect_prefix("happy")
            if grp:
                return self._rotate_pool(character.slug, "eat", grp)
        elif norm_kind in {"pat", "head_top", "belly"}:
            grp = _collect_prefix("pat") + _collect_prefix("happy")
            if grp:
                return self._rotate_pool(character.slug, "pat", grp)
        elif norm_kind == "sleep":
            grp = _collect_prefix("sleep")
            if grp:
                return self._rotate_pool(character.slug, "sleep", grp)
        elif norm_kind in {"happy", "study", "sing", "idol_dance", "greet", "baozi", "dance", "wave", "jump", "shy", "bow"}:
            grp = _collect_prefix("happy")
            if grp:
                return self._rotate_pool(character.slug, "happy", grp)

        # 3. Generic character voice pool (always excluding ref_*.wav reference audio!)
        pool = sorted(
            p for p in folder.glob("voice_*.wav")
            if p.is_file() and not p.name.lower().startswith("ref_")
        )
        if not pool:
            pool = sorted(
                p for p in folder.glob("*.wav")
                if p.is_file() and not p.name.lower().startswith("ref_")
            )
        if not pool:
            return []
        return self._rotate_pool(character.slug, norm_kind or "poke", pool)

    def voice(self, character: "CharacterConfig", kind: str = "poke", *, text: str = "") -> bool:
        """Play the exact manifest clip for ``text`` when present, otherwise rotate by ``kind``."""

        if not self.enabled:
            return False
        now = time.monotonic()
        if now - self._last_voice < 0.45:
            return False
        candidates: list[Path] = []
        if text:
            exact = self._lookup_manifest_clip(character, text)
            if exact is not None:
                candidates.append(exact)
        for path in self._pick_voice_candidates(character, kind):
            if path not in candidates:
                candidates.append(path)
        for path in candidates:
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

    def has_manifest_clip(self, character: "CharacterConfig", text: str) -> bool:
        """Return True if ``character`` ships a studio voice clip matching ``text``."""
        return bool(text) and self._lookup_manifest_clip(character, text) is not None

    def speak_tts(self, character: "CharacterConfig", text: str, *, force: bool = False) -> bool:
        """Synthesize and play ``text`` in the character's exclusive voice with real-time lip-sync."""

        if not self.enabled or self._tts is None:
            return False
        if not force and not self.tts_enabled:
            return False
        slug = character.slug

        # Animal companions (e.g. Moli the cat) should NEVER speak human TTS during normal interactions!
        if not force and getattr(character, "category", "human") == "animal":
            exact_clip = self._lookup_manifest_clip(character, text)
            if exact_clip is not None and self._play(exact_clip, f"voice:{exact_clip}", 0.0):
                now = time.monotonic()
                track = self._load_track(exact_clip)
                hold = max(0.45, min(12.0, track.duration)) if track is not None else 1.2
                self._last_voice = now
                self._voice_hold_until = now + hold
                self._active_track = track
                self._active_track_started = now
                self._active_track_slug = slug
                return True
            return False

        # Zero-latency path: when the character ships an exact pre-cloned studio clip for this line
        if self.tts_voice == "auto":
            exact_clip = self._lookup_manifest_clip(character, text)
            if exact_clip is not None and self._play(exact_clip, f"voice:{exact_clip}", 0.0):
                now = time.monotonic()
                track = self._load_track(exact_clip)
                hold = max(0.45, min(12.0, track.duration)) if track is not None else 1.2
                self._last_voice = now
                self._voice_hold_until = now + hold
                self._active_track = track
                self._active_track_started = now
                self._active_track_slug = slug
                return True
            # If this character ships a studio manifest voice pack with a dedicated clone backend
            # and we are not in forced AI-chat TTS mode, fall back to its situational studio WAVs
            # rather than jarring generic Edge TTS!
            vp = getattr(character, "voice_profile", None) or {}
            if (
                not force
                and isinstance(vp, dict)
                and vp.get("clone_backend")
                and (character.folder / "voice" / "manifest.json").is_file()
            ):
                return False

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
            voice_profile=getattr(character, "voice_profile", None),
            character_folder=getattr(character, "folder", None),
            on_ready=_on_ready,
        )
