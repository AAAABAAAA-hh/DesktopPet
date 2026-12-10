"""Neural human-grade TTS (Edge-TTS) with offline SAPI5 fallback and 30 Hz lip-sync.

Primary backend: Microsoft Edge Neural TTS (``edge-tts`` + ``miniaudio`` PCM decode),
providing natural anime/human Chinese & English voices completely free with no API key
and automatic per-character voice casting.

Automatic fallback: Windows built-in SAPI5 (``win32com.client``) whenever offline or
when ``edge-tts`` is not installed.

Every played WAV clip (neural TTS, SAPI fallback, or character ``voice/*.wav``) is
analyzed into a 30 Hz RMS + formant-band viseme track ``(energy, aa, ih, ou, ee)``
for millisecond-accurate 3D VRM and 2.5D lip-sync.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import queue
import re
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0000fe0f"
    "]+",
    flags=re.UNICODE,
)
_SPACE_RE = re.compile(r"\s+")

#: Zero-energy lip-sync tuple: (energy, aa, ih, ou, ee).
ZERO_LIPSYNC: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)

#: User-selectable neural voice presets shown in Settings.
NEURAL_VOICE_PRESETS: tuple[tuple[str, str], ...] = (
    ("auto", "✨ 按角色自动匹配真人声线（推荐）"),
    ("zh-CN-XiaoyiNeural", "🎀 元气少女 · 晓伊（甜美活泼）"),
    ("zh-CN-XiaoxiaoNeural", "🌸 温柔清甜 · 晓晓（自然亲切）"),
    ("zh-CN-XiaobeiNeural", "🍡 俏皮萌音 · 晓北（古灵精怪）"),
    ("zh-CN-YunxiNeural", "⚡ 阳光少年 · 云希（生动幽默）"),
    ("zh-CN-YunjianNeural", "🎙️ 沉稳男声 · 云健（磁性大气）"),
)

_VALID_VOICE_IDS: frozenset[str] = frozenset(vid for vid, _ in NEURAL_VOICE_PRESETS)

#: Curated per-character voice & pitch casting for bundled classmates.
_CHARACTER_VOICE_CAST: dict[str, tuple[str, str]] = {
    "xiaoman": ("zh-CN-XiaoyiNeural", "+3Hz"),
    "linlin": ("zh-CN-XiaoxiaoNeural", "+2Hz"),
    "elaina": ("zh-CN-XiaoxiaoNeural", "+0Hz"),
    "laowang": ("zh-CN-YunxiNeural", "+0Hz"),
    "azhai": ("zh-CN-YunxiNeural", "-2Hz"),
    "vroid_sakura": ("zh-CN-XiaoyiNeural", "+4Hz"),
    "vroid_sora": ("zh-CN-YunxiNeural", "+2Hz"),
    "yume_3d": ("zh-CN-XiaoyiNeural", "+2Hz"),
    "青岚": ("zh-CN-XiaoxiaoNeural", "+1Hz"),
    "暗影汐布": ("zh-CN-XiaoxiaoNeural", "-1Hz"),
}


def resolve_neural_voice(slug: str, preferred: str = "auto") -> tuple[str, str]:
    """Return ``(voice_id, pitch_str)`` for ``slug`` given user preference."""

    pref = str(preferred or "auto").strip()
    if pref != "auto" and pref in _VALID_VOICE_IDS:
        return pref, "+0Hz"
    key = str(slug or "").strip()
    if key in _CHARACTER_VOICE_CAST:
        return _CHARACTER_VOICE_CAST[key]
    if key.lower() in _CHARACTER_VOICE_CAST:
        return _CHARACTER_VOICE_CAST[key.lower()]
    # Deterministic pleasant female voice for imported custom characters
    pool = (
        ("zh-CN-XiaoyiNeural", "+2Hz"),
        ("zh-CN-XiaoxiaoNeural", "+1Hz"),
    )
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return pool[digest[0] % len(pool)]


def sanitize_tts_text(text: str, max_chars: int = 120) -> str:
    """Clean bubble text for natural spoken synthesis (strip emojis & noisy symbols)."""

    cleaned = _EMOJI_RE.sub("", str(text or ""))
    cleaned = cleaned.replace("～", "。").replace("~", " ").replace("…", "，")
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


@dataclass(frozen=True)
class AudioLipSyncTrack:
    """Precomputed 30 Hz amplitude & vowel viseme envelope for a WAV clip."""

    fps: float
    duration: float
    #: Each frame is (energy, aa, ih, ou, ee) normalized to [0.0, 1.0].
    frames: tuple[tuple[float, float, float, float, float], ...]

    def sample(self, elapsed_seconds: float) -> tuple[float, float, float, float, float]:
        """Return smoothly interpolated ``(energy, aa, ih, ou, ee)`` at ``elapsed_seconds``."""

        if not self.frames or elapsed_seconds < 0.0 or elapsed_seconds >= self.duration:
            return ZERO_LIPSYNC
        pos = elapsed_seconds * self.fps
        idx = int(pos)
        if idx >= len(self.frames):
            return ZERO_LIPSYNC
        if idx + 1 >= len(self.frames):
            return self.frames[idx]
        frac = pos - idx
        a = self.frames[idx]
        b = self.frames[idx + 1]
        return (
            a[0] + (b[0] - a[0]) * frac,
            a[1] + (b[1] - a[1]) * frac,
            a[2] + (b[2] - a[2]) * frac,
            a[3] + (b[3] - a[3]) * frac,
            a[4] + (b[4] - a[4]) * frac,
        )


def _decode_pcm_mono(raw: bytes, sampwidth: int, nchannels: int) -> np.ndarray:
    """Decode uncompressed PCM WAV bytes to float32 mono array in [-1.0, 1.0]."""

    if not raw or sampwidth not in (1, 2, 4) or nchannels <= 0:
        return np.zeros(0, dtype=np.float32)
    if sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    if nchannels > 1:
        usable = (len(samples) // nchannels) * nchannels
        if usable <= 0:
            return np.zeros(0, dtype=np.float32)
        samples = samples[:usable].reshape(-1, nchannels).mean(axis=1)
    return samples


def analyze_wav_lipsync(wav_path: Path, fps: float = 30.0) -> AudioLipSyncTrack | None:
    """Compute a lightweight 30 Hz energy + formant-band viseme track from a PCM WAV file."""

    try:
        with wave.open(str(wav_path), "rb") as wf:
            if wf.getcomptype() != "NONE":
                return None
            rate = int(wf.getframerate())
            nchannels = int(wf.getnchannels())
            sampwidth = int(wf.getsampwidth())
            nframes = int(wf.getnframes())
            if rate <= 0 or nframes <= 0:
                return None
            max_frames = min(nframes, rate * 20)
            raw = wf.readframes(max_frames)
    except Exception as exc:
        log.debug("WAV 口型分析跳过 (%s): %s", wav_path.name, exc)
        return None

    samples = _decode_pcm_mono(raw, sampwidth, nchannels)
    if samples.size == 0:
        return None

    fps = max(10.0, min(60.0, float(fps)))
    hop = max(64, int(round(rate / fps)))
    duration = float(samples.size) / float(rate)
    num_bins = max(1, int(math.ceil(samples.size / hop)))

    rms_values = np.zeros(num_bins, dtype=np.float32)
    low_ratios = np.zeros(num_bins, dtype=np.float32)
    mid_ratios = np.zeros(num_bins, dtype=np.float32)
    high_ratios = np.zeros(num_bins, dtype=np.float32)

    window_cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    for i in range(num_bins):
        start = i * hop
        chunk = samples[start : start + hop]
        n = chunk.size
        if n < 16:
            continue
        rms = float(np.sqrt(np.mean(chunk * chunk)))
        rms_values[i] = rms
        if rms < 0.008:
            continue

        cached = window_cache.get(n)
        if cached is None:
            win = np.hanning(n).astype(np.float32)
            freqs = np.fft.rfftfreq(n, d=1.0 / float(rate))
            window_cache[n] = (win, freqs)
        else:
            win, freqs = cached

        spec = np.abs(np.fft.rfft(chunk * win))
        low_e = float(spec[(freqs >= 140.0) & (freqs < 650.0)].sum())
        mid_e = float(spec[(freqs >= 650.0) & (freqs < 1750.0)].sum())
        high_e = float(spec[(freqs >= 1750.0) & (freqs <= 4600.0)].sum())
        total = low_e + mid_e + high_e + 1e-6
        low_ratios[i] = low_e / total
        mid_ratios[i] = mid_e / total
        high_ratios[i] = high_e / total

    peak_rms = float(np.percentile(rms_values, 95)) if rms_values.size > 4 else float(rms_values.max())
    norm_ref = max(0.06, peak_rms)

    frames: list[tuple[float, float, float, float, float]] = []
    prev_e = 0.0
    for i in range(num_bins):
        raw_e = float(rms_values[i]) / norm_ref
        if raw_e < 0.08:
            energy = 0.0
        else:
            energy = min(1.0, math.sqrt(min(1.0, (raw_e - 0.06) / 0.94)))
        energy = prev_e * 0.25 + energy * 0.75
        prev_e = energy

        if energy <= 0.03:
            frames.append(ZERO_LIPSYNC)
            continue

        lo = float(low_ratios[i])
        mi = float(mid_ratios[i])
        hi = float(high_ratios[i])

        aa = min(1.0, energy * (0.35 + mi * 1.15))
        ou = min(1.0, energy * max(0.0, lo - 0.22) * 1.15)
        ee = min(1.0, energy * max(0.0, hi - 0.18) * 1.20)
        ih = min(1.0, energy * min(mi, hi) * 1.10)
        frames.append(
            (
                round(energy, 4),
                round(aa, 4),
                round(ih, 4),
                round(ou, 4),
                round(ee, 4),
            )
        )

    return AudioLipSyncTrack(fps=float(rate) / float(hop), duration=duration, frames=tuple(frames))


def edge_neural_available() -> bool:
    """True when ``edge_tts`` and ``miniaudio`` are installed for human-grade neural TTS."""

    try:
        import edge_tts  # type: ignore[import-untyped]  # noqa: F401
        import miniaudio  # type: ignore[import-untyped]  # noqa: F401

        return True
    except Exception:
        return False


def sapi_available() -> bool:
    """True when Windows SAPI5 COM automation is importable."""

    try:
        import pythoncom  # type: ignore[import-untyped]  # noqa: F401
        import win32com.client  # type: ignore[import-untyped]  # noqa: F401

        return True
    except Exception:
        return False


def _character_rate_bias(slug: str) -> int:
    """Subtle deterministic speaking-speed personality offset (-1, 0, or +1)."""

    if not slug:
        return 0
    digest = hashlib.sha256(slug.encode("utf-8")).digest()
    return (digest[0] % 3) - 1


def _rate_to_edge_percent(rate: int) -> str:
    pct = max(-35, min(40, int(rate) * 6))
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


def _synthesize_edge_neural_wav(
    text: str,
    dest_wav: Path,
    *,
    voice: str = "zh-CN-XiaoyiNeural",
    rate: int = 1,
    pitch: str = "+0Hz",
    timeout: float = 8.0,
) -> bool:
    """Synthesize natural human neural speech via Microsoft Edge TTS and decode to PCM WAV."""

    try:
        import edge_tts  # type: ignore[import-untyped]
        import miniaudio  # type: ignore[import-untyped]
    except Exception:
        return False

    rate_str = _rate_to_edge_percent(rate)

    async def _fetch_mp3() -> bytes:
        comm = edge_tts.Communicate(text, voice=voice, rate=rate_str, pitch=pitch)
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)

    try:
        mp3_bytes = asyncio.run(asyncio.wait_for(_fetch_mp3(), timeout=timeout))
        if len(mp3_bytes) < 128:
            return False
        decoded = miniaudio.decode(
            mp3_bytes,
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=24000,
        )
        pcm = np.asarray(decoded.samples, dtype=np.int16)
        if pcm.size < 200:
            return False
        # Trim excessive leading/trailing silence for snappy desktop responses
        abs_pcm = np.abs(pcm)
        loud = np.flatnonzero(abs_pcm > 180)
        if loud.size > 0:
            pad = 960  # 40ms soft margin
            start = max(0, int(loud[0]) - pad)
            end = min(pcm.size, int(loud[-1]) + pad)
            pcm = pcm[start:end]
        # Soft peak normalization (~78% full scale so voice is warm and never clips)
        peak = int(np.max(np.abs(pcm))) if pcm.size else 0
        if peak > 0:
            gain = min(1.8, (32767.0 * 0.78) / float(peak))
            pcm = np.clip(pcm.astype(np.float32) * gain, -32767.0, 32767.0).astype(np.int16)

        dest_wav.parent.mkdir(parents=True, exist_ok=True)
        tmp_wav = dest_wav.with_suffix(".tmp.wav")
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm.tobytes())
        tmp_wav.replace(dest_wav)
        return True
    except Exception as exc:
        log.debug("Edge Neural 语音合成回退 (%s): %s", voice, exc)
        return False


def _synthesize_sapi_wav(text: str, dest_wav: Path, *, rate: int = 1, prefer_zh: bool = True) -> bool:
    """Offline fallback: synthesize ``text`` to PCM WAV via Windows SAPI5."""

    try:
        import win32com.client  # type: ignore[import-untyped]

        voice = win32com.client.Dispatch("SAPI.SpVoice")
        if prefer_zh:
            tokens = voice.GetVoices()
            for idx in range(tokens.Count):
                token = tokens.Item(idx)
                desc = str(token.GetDescription() or "").lower()
                if any(tag in desc for tag in ("chinese", "zh", "huihui", "yaoyao", "kangkang", "xiaoxiao")):
                    voice.Voice = token
                    break
        voice.Rate = max(-6, min(6, int(rate)))
        voice.Volume = 90

        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        tmp_wav = dest_wav.with_suffix(".tmp.wav")
        dest_wav.parent.mkdir(parents=True, exist_ok=True)
        stream.Open(str(tmp_wav), 3, False)
        try:
            voice.AudioOutputStream = stream
            voice.Speak(text)
        finally:
            stream.Close()

        if tmp_wav.is_file() and tmp_wav.stat().st_size > 44:
            tmp_wav.replace(dest_wav)
            return True
        tmp_wav.unlink(missing_ok=True)
        return False
    except Exception as exc:
        log.debug("Windows SAPI 语音合成失败: %s", exc)
        return False


class LocalTTSEngine:
    """Asynchronous neural-first TTS synthesizer with bounded on-disk WAV cache."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_files: int = 96,
        synthesizer: Callable[[str, Path, int], bool] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_files = max(8, int(max_files))
        self._synthesizer = synthesizer
        self._queue: queue.Queue[
            tuple[int, str, str, int, str, Callable[[Path, AudioLipSyncTrack | None], None]] | None
        ] = queue.Queue()
        self._gen = 0
        self._lock = threading.Lock()
        self._closed = False
        self._worker: threading.Thread | None = None
        self._edge_cached: bool | None = None
        self._sapi_cached: bool | None = None

    @property
    def neural_available(self) -> bool:
        if self._edge_cached is None:
            self._edge_cached = edge_neural_available()
        return self._edge_cached

    @property
    def available(self) -> bool:
        if self._synthesizer is not None:
            return True
        if self.neural_available:
            return True
        if self._sapi_cached is None:
            self._sapi_cached = sapi_available()
        return self._sapi_cached

    def cache_path(self, text: str, slug: str, rate: int, voice_pref: str = "auto") -> Path:
        voice_id, pitch = resolve_neural_voice(slug, voice_pref)
        backend = "neural" if (self._synthesizer is None and self.neural_available) else "local"
        key = f"{backend}|v2|{voice_id}|{pitch}|{rate}|{text}".encode("utf-8")
        digest = hashlib.sha256(key).hexdigest()[:24]
        return self.cache_dir / f"tts_{digest}.wav"

    def speak_async(
        self,
        text: str,
        *,
        slug: str,
        rate: int = 1,
        voice_pref: str = "auto",
        on_ready: Callable[[Path, AudioLipSyncTrack | None], None],
    ) -> bool:
        """Queue text for synthesis; invokes ``on_ready(wav_path, track)`` when ready."""

        cleaned = sanitize_tts_text(text)
        if not cleaned or self._closed or not self.available:
            return False

        eff_rate = max(-5, min(5, int(rate) + _character_rate_bias(slug)))
        with self._lock:
            self._gen += 1
            gen = self._gen
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run_loop,
                    name="deskling-tts-worker",
                    daemon=True,
                )
                self._worker.start()

        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put((gen, cleaned, slug, eff_rate, voice_pref, on_ready))
        return True

    def cancel_pending(self) -> None:
        with self._lock:
            self._gen += 1
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def shutdown(self) -> None:
        self._closed = True
        self.cancel_pending()
        self._queue.put(None)
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=1.5)

    def _evict_cache(self) -> None:
        try:
            files = sorted(
                (p for p in self.cache_dir.glob("tts_*.wav") if p.is_file()),
                key=lambda p: p.stat().st_mtime_ns,
            )
            excess = len(files) - self.max_files
            for path in files[: max(0, excess)]:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    def _run_loop(self) -> None:
        com_inited = False
        if self._synthesizer is None and sapi_available():
            try:
                import pythoncom  # type: ignore[import-untyped]

                pythoncom.CoInitialize()
                com_inited = True
            except Exception:
                com_inited = False

        try:
            while not self._closed:
                item = self._queue.get()
                if item is None:
                    break
                gen, text, slug, rate, voice_pref, on_ready = item
                with self._lock:
                    if gen != self._gen or self._closed:
                        continue
                wav_path = self.cache_path(text, slug, rate, voice_pref)
                ok = wav_path.is_file() and wav_path.stat().st_size > 44
                if not ok:
                    if self._synthesizer is not None:
                        ok = bool(self._synthesizer(text, wav_path, rate))
                    else:
                        voice_id, pitch = resolve_neural_voice(slug, voice_pref)
                        if self.neural_available:
                            ok = _synthesize_edge_neural_wav(
                                text, wav_path, voice=voice_id, rate=rate, pitch=pitch
                            )
                        if not ok and com_inited:
                            # Seamless offline fallback when network is unavailable
                            fallback_path = wav_path.with_name(f"sapi_{wav_path.name}")
                            ok = fallback_path.is_file() and fallback_path.stat().st_size > 44
                            if not ok:
                                ok = _synthesize_sapi_wav(text, fallback_path, rate=rate)
                            if ok:
                                wav_path = fallback_path
                    if ok:
                        self._evict_cache()
                if not ok or not wav_path.is_file():
                    continue
                track = analyze_wav_lipsync(wav_path)
                with self._lock:
                    if gen != self._gen or self._closed:
                        continue
                try:
                    on_ready(wav_path, track)
                except Exception:
                    log.debug("TTS 回调执行失败", exc_info=True)
        finally:
            if com_inited:
                try:
                    import pythoncom  # type: ignore[import-untyped]

                    pythoncom.CoUninitialize()
                except Exception:
                    pass
