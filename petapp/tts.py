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
import json
import logging
import math
import queue
import re
import threading
import time
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .voice_dsp import VoiceProfile, process_wav_file_inplace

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
    ("auto", "✨ 按角色自动匹配专属音色（推荐）"),
    ("zh-CN-XiaoyiNeural", "🎀 元气少女 · 晓伊（甜美活泼）"),
    ("zh-CN-XiaoxiaoNeural", "🌸 温柔清甜 · 晓晓（自然亲切）"),
    ("zh-TW-HsiaoChenNeural", "🎐 清甜柔音 · 晓臻（二次元温柔）"),
    ("zh-CN-liaoning-XiaobeiNeural", "🍡 俏皮萌音 · 晓北（古灵精怪）"),
    ("zh-CN-YunxiNeural", "⚡ 阳光少年 · 云希（生动幽默）"),
    ("zh-CN-YunjianNeural", "🎙️ 沉稳男声 · 云健（磁性大气）"),
)

_VALID_VOICE_IDS: frozenset[str] = frozenset(
    {vid for vid, _ in NEURAL_VOICE_PRESETS} | {"zh-CN-XiaobeiNeural"}
)

_EDGE_VOICE_ALIASES: dict[str, str] = {
    "zh-CN-XiaobeiNeural": "zh-CN-liaoning-XiaobeiNeural",
}

#: Curated per-character voice & vocal-timbre casting for bundled original characters.
_CHARACTER_VOICE_PROFILES: dict[str, VoiceProfile] = {
    "xingmo": VoiceProfile(voice="zh-CN-XiaoyiNeural", pitch="+8Hz", rate_offset=1, formant_shift=1.06, brightness=0.20, warmth=0.06),
    "yume_3d": VoiceProfile(voice="zh-TW-HsiaoYuNeural", pitch="+6Hz", formant_shift=1.07, brightness=0.20),
    "moli": VoiceProfile(voice="zh-CN-XiaoyiNeural", pitch="+6Hz", formant_shift=1.05, brightness=0.14),
    "xiaoman": VoiceProfile(voice="zh-CN-XiaoyiNeural", pitch="+4Hz", formant_shift=1.04, brightness=0.16),
    "linlin": VoiceProfile(voice="zh-CN-XiaoxiaoNeural", pitch="+2Hz", formant_shift=1.02, brightness=0.10, warmth=0.12),
    "laowang": VoiceProfile(voice="zh-CN-YunxiNeural", pitch="+0Hz", formant_shift=1.00, warmth=0.08),
    "azhai": VoiceProfile(voice="zh-CN-YunjianNeural", pitch="-3Hz", formant_shift=0.95, warmth=0.18),
    "vroid_sakura": VoiceProfile(voice="zh-CN-XiaoyiNeural", pitch="+8Hz", formant_shift=1.08, brightness=0.22),
    "vroid_sora": VoiceProfile(voice="zh-CN-YunxiNeural", pitch="+4Hz", formant_shift=1.03),
}

#: Legacy ``(voice_id, pitch_str)`` mapping kept for backward-compatibility callers & tests.
_CHARACTER_VOICE_CAST: dict[str, tuple[str, str]] = {
    slug: (prof.voice, prof.pitch) for slug, prof in _CHARACTER_VOICE_PROFILES.items()
}


def resolve_voice_profile(
    slug: str,
    preferred: str = "auto",
    character_profile: VoiceProfile | None = None,
) -> VoiceProfile:
    """Resolve the effective :class:`VoiceProfile` for ``slug`` given user preference."""

    pref = str(preferred or "auto").strip()
    if pref != "auto" and pref in _VALID_VOICE_IDS:
        return VoiceProfile(voice=pref, pitch="+0Hz")

    key = str(slug or "").strip()
    base = (
        _CHARACTER_VOICE_PROFILES.get(key)
        or _CHARACTER_VOICE_PROFILES.get(key.lower())
    )
    if base is None:
        pool = (
            VoiceProfile(voice="zh-CN-XiaoyiNeural", pitch="+3Hz", formant_shift=1.03, brightness=0.12),
            VoiceProfile(voice="zh-CN-XiaoxiaoNeural", pitch="+1Hz", formant_shift=1.00, brightness=0.08),
            VoiceProfile(voice="zh-TW-HsiaoChenNeural", pitch="+2Hz", formant_shift=1.02, brightness=0.10),
        )
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        base = pool[digest[0] % len(pool)]

    if character_profile is None:
        return base

    return VoiceProfile(
        voice=character_profile.voice or base.voice,
        pitch=character_profile.pitch if (character_profile.voice or character_profile.pitch != "+0Hz") else base.pitch,
        rate_offset=character_profile.rate_offset if character_profile.rate_offset != 0 else base.rate_offset,
        formant_shift=character_profile.formant_shift if abs(character_profile.formant_shift - 1.0) >= 0.005 else base.formant_shift,
        brightness=character_profile.brightness if abs(character_profile.brightness) >= 0.01 else base.brightness,
        warmth=character_profile.warmth if abs(character_profile.warmth) >= 0.01 else base.warmth,
        ref_audio=character_profile.ref_audio or base.ref_audio,
        ref_text=character_profile.ref_text or base.ref_text,
        clone_url=character_profile.clone_url or base.clone_url,
        clone_backend=character_profile.clone_backend or base.clone_backend,
    )


def resolve_neural_voice(slug: str, preferred: str = "auto") -> tuple[str, str]:
    """Return ``(voice_id, pitch_str)`` for ``slug`` given user preference."""

    prof = resolve_voice_profile(slug, preferred)
    return prof.voice or "zh-CN-XiaoyiNeural", prof.pitch or "+0Hz"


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
    timeout: float = 5.5,
) -> bool:
    """Synthesize natural human neural speech via Microsoft Edge TTS and decode to PCM WAV."""

    try:
        import edge_tts  # type: ignore[import-untyped]
        import miniaudio  # type: ignore[import-untyped]
    except Exception:
        return False

    rate_str = _rate_to_edge_percent(rate)
    actual_voice = _EDGE_VOICE_ALIASES.get(voice, voice)

    async def _fetch_mp3() -> bytes:
        comm = edge_tts.Communicate(text, voice=actual_voice, rate=rate_str, pitch=pitch)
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


_GRADIO_REF_UPLOAD_CACHE: dict[tuple[str, str, int], str] = {}
_DEFAULT_GPT_SOVITS_SPACE = "https://lj1995-gpt-sovits-proplus.hf.space"


def _save_normalized_wav_bytes(raw_wav: bytes, dest_wav: Path, *, target_sr: int = 24000) -> bool:
    """Decode WAV bytes, resample cleanly to ``target_sr`` mono 16-bit PCM, trim silence & save."""

    if len(raw_wav) < 128:
        return False
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_raw = dest_wav.with_suffix(".raw.wav")
    try:
        tmp_raw.write_bytes(raw_wav)
        with wave.open(str(tmp_raw), "rb") as wf:
            if wf.getcomptype() != "NONE":
                return False
            sr = int(wf.getframerate())
            nch = int(wf.getnchannels())
            sw = int(wf.getsampwidth())
            frames = wf.readframes(wf.getnframes())
        pcm = _decode_pcm_mono(frames, sw, nch)
        if pcm.size < 200 or sr <= 0:
            return False
        if sr != target_sr:
            new_len = max(1, int(round(pcm.size * target_sr / float(sr))))
            x_old = np.linspace(0.0, 1.0, pcm.size, dtype=np.float64)
            x_new = np.linspace(0.0, 1.0, new_len, dtype=np.float64)
            pcm = np.interp(x_new, x_old, pcm).astype(np.float32)
            sr = target_sr
        loud = np.flatnonzero(np.abs(pcm) > 0.008)
        if loud.size > 0:
            pad = int(sr * 0.05)
            pcm = pcm[max(0, int(loud[0]) - pad) : min(pcm.size, int(loud[-1]) + pad)]
        peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
        if peak > 1e-4:
            pcm = pcm * np.float32(min(2.2, 0.78 / peak))
        out_i16 = np.clip(pcm * 32767.0, -32767.0, 32767.0).astype(np.int16)
        tmp_out = dest_wav.with_suffix(".tmp.wav")
        with wave.open(str(tmp_out), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(out_i16.tobytes())
        tmp_out.replace(dest_wav)
        return True
    except Exception as exc:
        log.debug("克隆语音 WAV 归一化失败: %s", exc)
        return False
    finally:
        tmp_raw.unlink(missing_ok=True)


def _synthesize_gpt_sovits_gradio_wav(
    text: str,
    dest_wav: Path,
    *,
    ref_wav: Path,
    ref_text: str,
    space_base: str = _DEFAULT_GPT_SOVITS_SPACE,
    speed: float = 1.0,
    timeout: float = 16.0,
) -> bool:
    """Zero-shot character voice cloning via a Gradio GPT-SoVITS v2 Pro Plus Space."""

    if not ref_wav.is_file():
        return False
    base = str(space_base or _DEFAULT_GPT_SOVITS_SPACE).rstrip("/")
    if not base.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        return False
    try:
        cache_key = (base, str(ref_wav.resolve()), int(ref_wav.stat().st_mtime_ns))
        server_ref = _GRADIO_REF_UPLOAD_CACHE.get(cache_key)
        if not server_ref:
            boundary = f"----DesklingVoice{uuid.uuid4().hex}"
            body = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="files"; filename="{ref_wav.name}"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode("utf-8") + ref_wav.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")
            up_req = urllib.request.Request(
                f"{base}/gradio_api/upload",
                data=body,
                headers={
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "User-Agent": "Deskling/4.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(up_req, timeout=min(10.0, timeout)) as resp:
                uploaded = json.loads(resp.read().decode("utf-8"))
            if not (isinstance(uploaded, list) and uploaded):
                return False
            server_ref = str(uploaded[0])
            _GRADIO_REF_UPLOAD_CACHE[cache_key] = server_ref

        payload = {
            "data": [
                {"path": server_ref, "meta": {"_type": "gradio.FileData"}},
                ref_text or "",
                "中文",
                text,
                "中文",
                "凑四句一切",
                15,
                1.0,
                0.9,
                not bool(ref_text),
                max(0.75, min(1.35, float(speed))),
                False,
                None,
            ]
        }
        call_req = urllib.request.Request(
            f"{base}/gradio_api/call/get_tts_wav",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "Deskling/4.0"},
            method="POST",
        )
        with urllib.request.urlopen(call_req, timeout=min(10.0, timeout)) as resp:
            job = json.loads(resp.read().decode("utf-8"))
        event_id = str(job.get("event_id") or "").strip()
        if not event_id:
            return False

        sse_req = urllib.request.Request(
            f"{base}/gradio_api/call/get_tts_wav/{event_id}",
            headers={"User-Agent": "Deskling/4.0"},
        )
        audio_url = ""
        last_event = ""
        with urllib.request.urlopen(sse_req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line.startswith("event:"):
                    last_event = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
                    if last_event == "error":
                        return False
                    if last_event == "complete":
                        parsed = json.loads(data_str)
                        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                            audio_url = str(parsed[0].get("url") or "")
                            if not audio_url and parsed[0].get("path"):
                                audio_url = f"{base}/gradio_api/file={parsed[0]['path']}"
                        break
        if not audio_url:
            return False

        dl_req = urllib.request.Request(audio_url, headers={"User-Agent": "Deskling/4.0"})
        with urllib.request.urlopen(dl_req, timeout=min(12.0, timeout)) as resp:
            wav_bytes = resp.read()
        return _save_normalized_wav_bytes(wav_bytes, dest_wav)
    except Exception as exc:
        log.debug("GPT-SoVITS 零样本音色克隆回退: %s", exc)
        return False


def _synthesize_gpt_sovits_local_wav(
    text: str,
    dest_wav: Path,
    *,
    ref_wav: Path,
    ref_text: str,
    api_url: str = "http://127.0.0.1:9880/tts",
    speed: float = 1.0,
    timeout: float = 12.0,
) -> bool:
    """Synthesize via a user-hosted local GPT-SoVITS v2 API server (``api_v2.py``)."""

    if not ref_wav.is_file():
        return False
    url = str(api_url or "http://127.0.0.1:9880/tts").strip()
    if not url.startswith(("http://127.0.0.1", "http://localhost")):
        return False
    try:
        payload = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": str(ref_wav.resolve()),
            "prompt_text": ref_text or "",
            "prompt_lang": "zh",
            "speed_factor": max(0.75, min(1.35, float(speed))),
            "media_type": "wav",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "Deskling/4.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            wav_bytes = resp.read()
        return _save_normalized_wav_bytes(wav_bytes, dest_wav)
    except Exception as exc:
        log.debug("本机 GPT-SoVITS 服务回退: %s", exc)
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


class EdgeTTSCircuitBreaker:
    """Fast-fail offline guard preventing repeated network timeouts on Edge-TTS.

    After ``failure_threshold`` consecutive failures (e.g. offline laptop or
    blocked WebSocket), Edge-TTS is bypassed for ``cooldown_seconds`` so local
    SAPI5 speaks instantaneously without waiting for network timeouts.
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 2,
        cooldown_seconds: float = 240.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(5.0, float(cooldown_seconds))
        self._clock = clock or time.monotonic
        self._consecutive_failures = 0
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._open_until

    def allow_attempt(self) -> bool:
        return not self.is_open

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._open_until = 0.0

    def record_failure(self) -> bool:
        """Record a failed attempt; return True if this failure tripped the breaker."""

        self._consecutive_failures += 1
        if self._consecutive_failures >= self.failure_threshold:
            self._open_until = self._clock() + self.cooldown_seconds
            return True
        return False

    def reset(self) -> None:
        self._consecutive_failures = 0
        self._open_until = 0.0


class LocalTTSEngine:
    """Asynchronous neural-first TTS synthesizer with bounded on-disk WAV cache."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_files: int = 96,
        synthesizer: Callable[[str, Path, int], bool] | None = None,
        edge_breaker: EdgeTTSCircuitBreaker | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_files = max(8, int(max_files))
        self._synthesizer = synthesizer
        self._edge_breaker = edge_breaker or EdgeTTSCircuitBreaker()
        self._clone_breaker = EdgeTTSCircuitBreaker(failure_threshold=2, cooldown_seconds=180.0)
        self._queue: queue.Queue[
            tuple[
                int,
                str,
                str,
                int,
                str,
                VoiceProfile | None,
                Path | None,
                Callable[[Path, AudioLipSyncTrack | None], None],
            ]
            | None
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

    def cache_path(
        self,
        text: str,
        slug: str,
        rate: int,
        voice_pref: str = "auto",
        voice_profile: VoiceProfile | None = None,
    ) -> Path:
        prof = resolve_voice_profile(slug, voice_pref, voice_profile)
        backend = "neural" if (self._synthesizer is None and self.neural_available) else "local"
        key = f"{backend}|v3|{prof.cache_signature()}|{rate}|{text}".encode("utf-8")
        digest = hashlib.sha256(key).hexdigest()[:24]
        return self.cache_dir / f"tts_{digest}.wav"

    def speak_async(
        self,
        text: str,
        *,
        slug: str,
        rate: int = 1,
        voice_pref: str = "auto",
        voice_profile: VoiceProfile | None = None,
        character_folder: Path | None = None,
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
        self._queue.put((gen, cleaned, slug, eff_rate, voice_pref, voice_profile, character_folder, on_ready))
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
                gen, text, slug, rate, voice_pref, voice_profile, char_folder, on_ready = item
                with self._lock:
                    if gen != self._gen or self._closed:
                        continue
                prof = resolve_voice_profile(slug, voice_pref, voice_profile)
                wav_path = self.cache_path(text, slug, rate, voice_pref, voice_profile)
                ok = wav_path.is_file() and wav_path.stat().st_size > 44
                if not ok:
                    if self._synthesizer is not None:
                        ok = bool(self._synthesizer(text, wav_path, rate))
                    else:
                        # Priority 1: Zero-shot character voice clone (when character supplies ref_audio)
                        if (
                            prof.ref_audio
                            and prof.clone_backend
                            and char_folder is not None
                            and self._clone_breaker.allow_attempt()
                        ):
                            ref_path = (char_folder / prof.ref_audio).resolve()
                            if ref_path.is_file() and ref_path.is_relative_to(char_folder.resolve()):
                                speed_f = max(0.8, min(1.25, 1.0 + (rate + prof.rate_offset) * 0.04))
                                if prof.clone_backend == "gpt_sovits_local":
                                    ok = _synthesize_gpt_sovits_local_wav(
                                        text,
                                        wav_path,
                                        ref_wav=ref_path,
                                        ref_text=prof.ref_text,
                                        api_url=prof.clone_url or "http://127.0.0.1:9880/tts",
                                        speed=speed_f,
                                    )
                                elif prof.clone_backend == "gpt_sovits_gradio":
                                    ok = _synthesize_gpt_sovits_gradio_wav(
                                        text,
                                        wav_path,
                                        ref_wav=ref_path,
                                        ref_text=prof.ref_text,
                                        space_base=prof.clone_url or _DEFAULT_GPT_SOVITS_SPACE,
                                        speed=speed_f,
                                    )
                                if ok:
                                    self._clone_breaker.record_success()
                                elif self._clone_breaker.record_failure():
                                    log.info("专属音色克隆服务暂不可用，自动切换角色定制神经声线")

                        # Priority 2: Edge Neural TTS + per-character spectral formant/timbre shaping
                        if not ok and self.neural_available and self._edge_breaker.allow_attempt():
                            eff_rate = max(-5, min(5, rate + prof.rate_offset))
                            ok = _synthesize_edge_neural_wav(
                                text,
                                wav_path,
                                voice=prof.voice or "zh-CN-XiaoyiNeural",
                                rate=eff_rate,
                                pitch=prof.pitch or "+0Hz",
                            )
                            if ok:
                                self._edge_breaker.record_success()
                                if prof.needs_dsp:
                                    process_wav_file_inplace(wav_path, prof)
                            elif self._edge_breaker.record_failure():
                                log.info(
                                    "Edge 真人语音连续连接失败，%d 秒内自动直走离线本机语音避免卡顿",
                                    int(self._edge_breaker.cooldown_seconds),
                                )
                        # Priority 3: Offline Windows SAPI5 + per-character timbre shaping
                        if not ok and com_inited:
                            fallback_path = wav_path.with_name(f"sapi_{wav_path.name}")
                            ok = fallback_path.is_file() and fallback_path.stat().st_size > 44
                            if not ok:
                                ok = _synthesize_sapi_wav(text, fallback_path, rate=rate)
                                if ok and prof.needs_dsp:
                                    process_wav_file_inplace(fallback_path, prof)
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
