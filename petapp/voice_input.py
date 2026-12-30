"""Opt-in screen capture for multimodal vision chat and zero-dependency Windows mic ASR.

Privacy guarantees:
- Screen capture ONLY runs when the user explicitly clicks "👁️ 看一眼屏幕".
- Microphone recording ONLY runs while the user actively toggles voice input.
- No audio or screenshot is ever persisted to disk or captured in the background.
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import logging
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QGuiApplication, QPixmap

from . import net, win32

if TYPE_CHECKING:
    from .config import Settings

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHANNELS = 1
BITS_PER_SAMPLE = 16
MAX_RECORD_SECONDS = 15.0


def encode_pixmap_jpeg_data_uri(pixmap: QPixmap, *, max_side: int = 1024, quality: int = 80) -> str:
    """Resize ``pixmap`` within ``max_side`` and encode as a compact JPEG data URI."""

    if pixmap.isNull():
        return ""
    scaled = pixmap
    if max(pixmap.width(), pixmap.height()) > max_side:
        scaled = pixmap.scaled(
            max_side,
            max_side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    ok = scaled.save(buf, "JPEG", max(40, min(95, int(quality))))
    buf.close()
    if not ok:
        return ""
    b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def capture_screen_snapshot(*, max_side: int = 1024) -> tuple[str, QPixmap | None]:
    """Capture the primary screen on explicit user click and return ``(data_uri, preview_pixmap)``."""

    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return "", None
    pix = screen.grabWindow(0)
    if pix.isNull():
        return "", None
    uri = encode_pixmap_jpeg_data_uri(pix, max_side=max_side)
    if not uri:
        return "", None
    return uri, pix


def pcm_to_wav_bytes(pcm: bytes, *, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> bytes:
    """Wrap raw signed 16-bit PCM bytes into a standard RIFF WAV byte buffer."""

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


if win32.IS_WINDOWS:

    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", ctypes.c_ushort),
            ("nChannels", ctypes.c_ushort),
            ("nSamplesPerSec", ctypes.c_uint32),
            ("nAvgBytesPerSec", ctypes.c_uint32),
            ("nBlockAlign", ctypes.c_ushort),
            ("wBitsPerSample", ctypes.c_ushort),
            ("cbSize", ctypes.c_ushort),
        ]

    class _WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", ctypes.c_uint32),
            ("dwBytesRecorded", ctypes.c_uint32),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", ctypes.c_uint32),
            ("dwLoops", ctypes.c_uint32),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_size_t),
        ]


class MicRecorder:
    """Zero-dependency Windows WinMM microphone recorder capturing 16kHz 16-bit mono WAV."""

    def __init__(self, *, max_seconds: float = MAX_RECORD_SECONDS) -> None:
        self.max_seconds = max(1.0, min(30.0, float(max_seconds)))
        self._recording = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._chunks: list[bytes] = []
        self._error: str = ""

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def last_error(self) -> str:
        return self._error

    def start(self) -> bool:
        if self._recording:
            return True
        if not win32.IS_WINDOWS:
            self._error = "当前系统不支持内置 WinMM 麦克风录音。"
            return False
        self._chunks = []
        self._error = ""
        self._stop_event.clear()
        self._recording = True
        self._thread = threading.Thread(target=self._record_loop, name="deskling-mic", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> bytes:
        if not self._recording:
            return b""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._recording = False
        self._thread = None
        pcm = b"".join(self._chunks)
        self._chunks = []
        if len(pcm) < 640:
            return b""
        return pcm_to_wav_bytes(pcm)

    def _record_loop(self) -> None:
        try:
            winmm = ctypes.WinDLL("winmm", use_last_error=True)
            hwi = ctypes.c_void_p()
            wfx = _WAVEFORMATEX()
            wfx.wFormatTag = 1  # WAVE_FORMAT_PCM
            wfx.nChannels = CHANNELS
            wfx.nSamplesPerSec = SAMPLE_RATE
            wfx.wBitsPerSample = BITS_PER_SAMPLE
            wfx.nBlockAlign = CHANNELS * (BITS_PER_SAMPLE // 8)
            wfx.nAvgBytesPerSec = SAMPLE_RATE * wfx.nBlockAlign
            wfx.cbSize = 0

            rc = winmm.waveInOpen(
                ctypes.byref(hwi),
                0xFFFFFFFF,  # WAVE_MAPPER
                ctypes.byref(wfx),
                0,
                0,
                0,
            )
            if rc != 0 or not hwi.value:
                self._error = "未检测到可用麦克风，或系统麦克风权限未开启。"
                self._recording = False
                return

            chunk_bytes = int(SAMPLE_RATE * 2 * 0.25)  # 250ms blocks
            num_bufs = 4
            raw_bufs = [ctypes.create_string_buffer(chunk_bytes) for _ in range(num_bufs)]
            headers: list[_WAVEHDR] = []
            for rb in raw_bufs:
                hdr = _WAVEHDR()
                hdr.lpData = ctypes.cast(rb, ctypes.c_void_p)
                hdr.dwBufferLength = chunk_bytes
                winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                headers.append(hdr)

            winmm.waveInStart(hwi)
            start_t = time.monotonic()
            whdr_done = 0x00000001
            try:
                while not self._stop_event.is_set() and (time.monotonic() - start_t) < self.max_seconds:
                    progressed = False
                    for idx, hdr in enumerate(headers):
                        if hdr.dwFlags & whdr_done:
                            if hdr.dwBytesRecorded > 0:
                                self._chunks.append(raw_bufs[idx].raw[: hdr.dwBytesRecorded])
                            hdr.dwBytesRecorded = 0
                            hdr.dwFlags &= ~whdr_done
                            winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                            progressed = True
                    if not progressed:
                        time.sleep(0.03)
            finally:
                winmm.waveInStop(hwi)
                winmm.waveInReset(hwi)
                for idx, hdr in enumerate(headers):
                    if hdr.dwBytesRecorded > 0:
                        self._chunks.append(raw_bufs[idx].raw[: hdr.dwBytesRecorded])
                    winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInClose(hwi)
        except Exception as exc:
            log.debug("麦克风录音失败: %s", exc)
            self._error = f"录音失败：{exc}"
        finally:
            self._recording = False


def _try_local_faster_whisper(wav_bytes: bytes) -> str | None:
    """Optional offline ASR when the user has installed ``faster-whisper``."""

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except Exception:
        return None
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            fh.write(wav_bytes)
            tmp_path = Path(fh.name)
        model = WhisperModel("tiny", device="auto", compute_type="int8")
        segments, _info = model.transcribe(str(tmp_path), language="zh")
        text = "".join(seg.text for seg in segments).strip()
        return text or None
    except Exception as exc:
        log.debug("本地 faster-whisper 转写跳过: %s", exc)
        return None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _resolve_asr_endpoint(settings: "Settings") -> tuple[str, str, str, bool]:
    """Resolve ``(endpoint_url, api_key, model_name, is_local)`` for OpenAI-compatible ASR."""

    base = str(settings.chat_api_base or "").strip().rstrip("/")
    api_key = str(settings.chat_api_key or "").strip()
    is_local = base.lower().startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))
    if not base:
        return "", "", "", False

    # SiliconFlow provides free SenseVoiceSmall ASR on the same API key
    if "siliconflow" in base.lower():
        model = "FunAudioLLM/SenseVoiceSmall"
    else:
        model = "whisper-1"

    endpoint = base if base.endswith("/audio/transcriptions") else f"{base}/audio/transcriptions"
    return endpoint, api_key, model, is_local


def transcribe_wav_bytes(wav_bytes: bytes, settings: "Settings", *, timeout: float = 20.0) -> tuple[bool, str]:
    """Convert recorded 16kHz PCM WAV bytes into Chinese/English text."""

    if not wav_bytes or len(wav_bytes) <= 44:
        return False, "没有录到声音，请靠近麦克风重试。"

    # 1. Optional local offline faster-whisper
    local_text = _try_local_faster_whisper(wav_bytes)
    if local_text:
        return True, local_text

    # 2. OpenAI-compatible /audio/transcriptions (e.g. SiliconFlow free SenseVoiceSmall)
    endpoint, api_key, model, is_local = _resolve_asr_endpoint(settings)
    if not endpoint or (not api_key and not is_local):
        return (
            False,
            "未配置语音识别后端：请在「偏好设置 → AI 接口」填写硅基流动免费 Key（自动启用免费 SenseVoiceSmall 语音识别），或安装本地 faster-whisper。",
        )

    boundary = f"----DesklingAudio{uuid.uuid4().hex}"
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(b'Content-Disposition: form-data; name="model"\r\n\r\n')
    body.extend(model.encode("utf-8"))
    body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(b'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n')
    body.extend(b"Content-Type: audio/wav\r\n\r\n")
    body.extend(wav_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("ascii"))

    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": net.USER_AGENT,
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        net.validate_url(endpoint, allow_localhost_http=is_local),
        data=bytes(body),
        headers=headers,
        method="POST",
    )
    try:
        with net.open_url(req, timeout=timeout, allow_localhost_http=is_local) as resp:
            raw = resp.read(net.DEFAULT_MAX_JSON_BYTES).decode("utf-8", errors="replace")
            data: Any = json.loads(raw)
            text = str(data.get("text") or "").strip() if isinstance(data, dict) else ""
            if text:
                return True, text
            return False, "语音识别结果为空，请再说清晰一点。"
    except urllib.error.HTTPError as exc:
        detail = exc.read(256).decode("utf-8", errors="replace")[:140]
        return False, f"语音识别接口返回 HTTP {exc.code}：{detail}"
    except Exception as exc:
        return False, f"语音识别失败：{str(exc)[:100]}"
