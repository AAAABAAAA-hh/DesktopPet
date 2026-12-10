"""Local AI anime recreation (offline ONNX) and direct .vrm packaging.

1. Runs AnimeGANv3 (ONNX) locally via onnxruntime to transform real photos into
   cel-shaded anime artwork (Shinkai / Hayao styles), downloading the ONNX
   weights once from GitHub Releases with timeout, size checks, and safe cleanup.
2. Supports direct ``.vrm`` 3D anime model packaging with bounded, streaming
   glTF/VRM thumbnail extraction.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import struct
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtGui import QColor, QImage, QPainter, QRadialGradient

from . import net
from .image_utils import qimage_to_rgba_numpy, rgba_numpy_to_qimage

log = logging.getLogger(__name__)

MODELS_DIR = Path.home() / ".deskling" / "models"

#: (filename, download_url, expected_sha256_or_none)
ANIMEGAN_MODELS: dict[str, tuple[str, str, str | None]] = {
    "shinkai": (
        "AnimeGANv3_Shinkai_37.onnx",
        "https://github.com/TachibanaYoshino/AnimeGANv3/releases/download/v1.1.0/AnimeGANv3_Shinkai_37.onnx",
        None,
    ),
    "hayao": (
        "AnimeGANv3_Hayao_36.onnx",
        "https://github.com/TachibanaYoshino/AnimeGANv3/releases/download/v1.1.0/AnimeGANv3_Hayao_36.onnx",
        None,
    ),
}

_MAX_GLTF_JSON_BYTES = 16 * 1024 * 1024
_MAX_THUMBNAIL_BYTES = 20 * 1024 * 1024
_ANIMEGAN_SESSION_CACHE: dict[str, Any] = {}


def animegan_available() -> bool:
    if os.environ.get("DESKLING_DISABLE_ANIMEGAN", "").strip().lower() in {"1", "true", "yes"}:
        return False
    try:
        import cv2  # noqa: F401
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def ensure_animegan_model(style: str = "shinkai") -> Path | None:
    """Return local path to the AnimeGANv3 ONNX weights, downloading once if needed."""

    filename, url, sha256 = ANIMEGAN_MODELS.get(style, ANIMEGAN_MODELS["shinkai"])
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    path = MODELS_DIR / filename
    if path.is_file() and path.stat().st_size > 1_000_000:
        return path
    try:
        log.info("正在下载本地二次元重绘模型 %s ...", filename)
        return net.download_file(
            url,
            path,
            timeout=120.0,
            max_bytes=100 * 1024 * 1024,
            expected_sha256=sha256,
        )
    except Exception as exc:
        log.warning("下载 AnimeGANv3 模型失败 (%s): %s", filename, exc)
        return None


def _animegan_session(style: str = "shinkai") -> Any | None:
    """Lazily load and cache an AnimeGANv3 ONNX session (never caches None failures)."""

    cached = _ANIMEGAN_SESSION_CACHE.get(style)
    if cached is not None:
        return cached
    if not animegan_available():
        return None
    model_path = ensure_animegan_model(style)
    if model_path is None:
        return None
    try:
        import onnxruntime as ort

        avail = set(ort.get_available_providers())
        providers: list[str] = []
        for preferred in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"):
            if preferred in avail:
                providers.append(preferred)
        if not providers:
            providers = ["CPUExecutionProvider"]
        session = ort.InferenceSession(str(model_path), providers=providers)
        log.info("AnimeGANv3 (%s) 已加载，执行后端: %s", style, session.get_providers())
        _ANIMEGAN_SESSION_CACHE[style] = session
        return session
    except Exception as exc:
        log.warning("加载 AnimeGANv3 会话失败: %s", exc)
        return None


def stylize_anime(image: QImage, *, style: str = "shinkai", blend: float = 1.0) -> QImage:
    """Recreate an image in cel-shaded Japanese anime style using local AnimeGANv3."""

    if image.isNull():
        return image
    arr = qimage_to_rgba_numpy(image)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]
    orig_h, orig_w = rgb.shape[:2]

    styled_rgb: np.ndarray | None = None
    session = _animegan_session(style)
    if session is not None:
        try:
            import cv2

            max_side = 768
            scale = min(1.0, max_side / max(orig_w, orig_h))
            w = max(64, int(round(orig_w * scale / 8.0)) * 8)
            h = max(64, int(round(orig_h * scale / 8.0)) * 8)
            resized = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)

            if int(alpha.min()) < 250:
                a_small = (
                    cv2.resize(alpha, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                )
                a_small = a_small[:, :, None]
                work_rgb = (
                    resized.astype(np.float32) * a_small + 250.0 * (1.0 - a_small)
                ).astype(np.uint8)
            else:
                work_rgb = resized

            inp = work_rgb.astype(np.float32) / 127.5 - 1.0
            inp = np.expand_dims(inp, axis=0)
            input_name = session.get_inputs()[0].name
            out = session.run(None, {input_name: inp})[0][0]
            out = np.clip((out + 1.0) * 127.5, 0.0, 255.0).astype(np.uint8)
            if out.shape[:2] != (orig_h, orig_w):
                out = cv2.resize(out, (orig_w, orig_h), interpolation=cv2.INTER_CUBIC)
            styled_rgb = out
        except Exception as exc:
            log.warning("AnimeGANv3 推理失败，回退至本地卡通化滤镜: %s", exc)

    if styled_rgb is None:
        styled_rgb = _fallback_cel_stylize(rgb)

    b = float(np.clip(blend, 0.0, 1.0))
    mixed = np.clip(
        styled_rgb.astype(np.float32) * b + rgb.astype(np.float32) * (1.0 - b),
        0.0,
        255.0,
    ).astype(np.uint8)

    result = np.dstack([mixed, alpha])
    return rgba_numpy_to_qimage(result)


def _fallback_cel_stylize(rgb: np.ndarray) -> np.ndarray:
    """Fast local OpenCV bilateral cel-shading fallback when ONNX is unavailable."""

    try:
        import cv2

        smooth = rgb.copy()
        for _ in range(3):
            smooth = cv2.bilateralFilter(smooth, 7, 45, 45)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        edges = cv2.adaptiveThreshold(
            cv2.medianBlur(gray, 5),
            255,
            cv2.ADAPTIVE_THRESH_MEAN_C,
            cv2.THRESH_BINARY,
            9,
            6,
        )
        edge_f = np.where(edges > 128, 1.0, 0.72).astype(np.float32)[:, :, None]
        out = np.clip(smooth.astype(np.float32) * edge_f, 0, 255).astype(np.uint8)
        return out
    except Exception:
        return rgb


def make_vrm_placeholder_png(target_path: Path, accent: str = "#8B5CF6", label: str = "3D") -> None:
    """Create a clean 720x1080 fallback preview PNG for VRM character cards."""

    img = QImage(720, 1080, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QRadialGradient(360, 480, 320)
    base = QColor(accent)
    grad.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), 220))
    grad.setColorAt(1.0, QColor(42, 30, 66, 235))
    painter.setBrush(grad)
    painter.setPen(QColor(255, 255, 255, 190))
    painter.drawRoundedRect(140, 220, 440, 620, 72, 72)
    f = painter.font()
    f.setPointSize(72)
    f.setBold(True)
    painter.setFont(f)
    painter.setPen(QColor(255, 255, 255))
    painter.drawText(140, 220, 440, 620, 0x0084, f"{label}\nVRM")
    painter.end()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(target_path), "PNG")


def extract_vrm_thumbnail(vrm_path: Path, out_png: Path) -> bool:
    """Extract the embedded preview thumbnail image from a VRM 0.x / 1.0 file.

    Validates chunk lengths and seeks directly to the thumbnail buffer view so
    the entire multi-megabyte binary chunk is never read into memory.
    """

    try:
        path = Path(vrm_path)
        file_size = path.stat().st_size
        if file_size < 28:
            return False

        with path.open("rb") as fh:
            header = fh.read(12)
            if len(header) < 12 or header[:4] != b"glTF":
                return False
            json_hdr = fh.read(8)
            if len(json_hdr) < 8:
                return False
            json_len, json_type = struct.unpack("<II", json_hdr)
            if json_type != 0x4E4F534A or json_len == 0 or json_len > _MAX_GLTF_JSON_BYTES:
                return False
            if 20 + json_len > file_size:
                return False
            gltf = json.loads(fh.read(json_len).decode("utf-8"))

            bin_header = fh.read(8)
            if len(bin_header) < 8:
                return False
            bin_len, bin_type = struct.unpack("<II", bin_header)
            if bin_type != 0x004E4942:  # 'BIN\0'
                return False
            bin_start = fh.tell()
            available_bin = min(bin_len, max(0, file_size - bin_start))

            ext = gltf.get("extensions", {})
            img_index: int | None = None
            if "VRM" in ext:
                tex_idx = ext["VRM"].get("meta", {}).get("texture")
                textures = gltf.get("textures", [])
                if isinstance(tex_idx, int) and 0 <= tex_idx < len(textures):
                    src = textures[tex_idx].get("source")
                    if isinstance(src, int):
                        img_index = src
            elif "VRMC_vrm" in ext:
                t_idx = ext["VRMC_vrm"].get("meta", {}).get("thumbnailImage")
                if isinstance(t_idx, int):
                    img_index = t_idx

            images = gltf.get("images", [])
            if img_index is None or not (0 <= img_index < len(images)):
                return False
            img_def = images[img_index]
            bv_idx = img_def.get("bufferView")
            bvs = gltf.get("bufferViews", [])
            if not isinstance(bv_idx, int) or not (0 <= bv_idx < len(bvs)):
                return False
            bv = bvs[bv_idx]
            offset = int(bv.get("byteOffset", 0))
            length = int(bv.get("byteLength", 0))
            if offset < 0 or length <= 0 or length > _MAX_THUMBNAIL_BYTES or offset + length > available_bin:
                return False

            fh.seek(bin_start + offset)
            raw = fh.read(length)
            if len(raw) != length:
                return False

        qimg = QImage.fromData(raw)
        if qimg.isNull():
            return False
        out_png.parent.mkdir(parents=True, exist_ok=True)
        return bool(qimg.save(str(out_png), "PNG"))
    except Exception as exc:
        log.debug("提取 VRM 缩略图失败 (%s): %s", vrm_path, exc)
        return False


def package_vrm_character(
    vrm_source: Path | str,
    characters_dir: Path | str,
    *,
    name: str,
    slug: str,
    subtitle: str = "3D VRM 二次元角色",
    scale: float = 0.68,
    accent: str = "#8B5CF6",
) -> Path:
    """Package a user-provided .vrm file into a ready-to-spawn character folder."""

    src = Path(vrm_source)
    dest = Path(characters_dir) / slug
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest / "model.vrm")
    if extract_vrm_thumbnail(dest / "model.vrm", dest / "avatar.png"):
        shutil.copy2(dest / "avatar.png", dest / "body.png")
    else:
        make_vrm_placeholder_png(dest / "body.png", accent=accent, label=name[:2] or "3D")
        make_vrm_placeholder_png(dest / "avatar.png", accent=accent, label=name[:2] or "3D")
    config = {
        "name": name,
        "subtitle": subtitle,
        "accent": accent,
        "scale": scale,
        "order": 10.0,
        "temper": 1.0,
        "render_mode": "vrm3d",
        "canvas": [360, 540],
        "head_rect": [0.18, 0.05, 0.64, 0.34],
        "body_rect": [0.16, 0.38, 0.68, 0.60],
        "mouth": [0.5, 0.25],
        "avatar": "avatar.png",
        "layers": {"body": "body.png", "walk": "body.png", "dangle": "body.png"},
        "expressions": {"normal": "body.png"},
    }
    (dest / "config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return dest
