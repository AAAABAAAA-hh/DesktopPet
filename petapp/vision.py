"""Local vision helpers for real-photo AI background removal.

rembg + onnxruntime are now the primary cutout path.  The light ``silueta``
model is downloaded once by rembg itself (pooch) when the environment has
network; after that every import is fully local.  OpenCV remains the
face-detection and GrabCut fallback.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QBuffer, QIODevice, QRect
from PyQt6.QtGui import QImage

from .image_utils import qimage_to_rgba_numpy, rgba_numpy_to_qimage

log = logging.getLogger(__name__)

#: Lightweight model used by default.  silueta keeps more facial detail than
#: u2netp on real portraits while remaining a small (44 MB) local model.
DEFAULT_REMBG_MODEL = "silueta"
_REMBG_SESSION_CACHE: dict[str, Any] = {}


@lru_cache(maxsize=1)
def rembg_available() -> bool:
    if os.environ.get("DESKLING_DISABLE_REMBG", "").strip() in {"1", "true", "yes"}:
        return False
    try:
        return (
            importlib.util.find_spec("rembg") is not None
            and importlib.util.find_spec("PIL") is not None
        )
    except Exception:
        return False


def _rembg_model_name() -> str:
    name = os.environ.get("DESKLING_REMBG_MODEL", "").strip()
    return name or DEFAULT_REMBG_MODEL


def _model_candidates() -> list[Path]:
    name = _rembg_model_name()
    home = Path.home()
    candidates = [
        home / ".rembg" / "models" / name / f"{name}.onnx",
        home / ".rembg" / "models" / "u2netp" / "u2netp.onnx",
        home / ".rembg" / "models" / "silueta" / "silueta.onnx",
        home / ".u2net" / "u2net.onnx",
    ]
    override = os.environ.get("REMBG_MODEL", "").strip()
    if override:
        candidates.insert(0, Path(override))
    return candidates


def rembg_model_path() -> Path | None:
    """Local model path, if it has already been downloaded."""

    for path in _model_candidates():
        if path.is_file():
            return path
    return None


def rembg_ready() -> bool:
    """True when the package is present and a model file is cached."""

    return rembg_available() and rembg_model_path() is not None


@lru_cache(maxsize=1)
def opencv_available() -> bool:
    if os.environ.get("DESKLING_DISABLE_OPENCV", "").strip() in {"1", "true", "yes"}:
        return False
    try:
        return (
            importlib.util.find_spec("cv2") is not None
            and importlib.util.find_spec("numpy") is not None
        )
    except Exception:
        return False


def _rembg_session() -> Any | None:
    """Create and cache the rembg session (never permanently caching None failures)."""

    model_name = _rembg_model_name()
    cached = _REMBG_SESSION_CACHE.get(model_name)
    if cached is not None:
        return cached
    if not rembg_available():
        return None
    try:
        from rembg import new_session

        session = new_session(model_name)
        if session is not None:
            _REMBG_SESSION_CACHE[model_name] = session
        return session
    except Exception as exc:
        log.warning("rembg 会话创建失败：%s", exc)
        return None


def _qimage_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _qimage_from_pil(image: Any) -> QImage:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    raw = rgba.tobytes("raw", "RGBA")
    return QImage(
        raw,
        width,
        height,
        width * 4,
        QImage.Format.Format_RGBA8888,
    ).copy()


def remove_background(image: QImage) -> QImage | None:
    """Run local rembg/silueta on a QImage, returning a clean alpha cutout.

    The lightweight model is downloaded automatically on the first call.
    Returns ``None`` only when rembg is unavailable or genuinely fails; the
    caller should then fall back to OpenCV GrabCut, not to a paper sticker.
    """

    if not rembg_available() or image.isNull():
        return None
    try:
        from PIL import Image
        from rembg import remove

        session = _rembg_session()
        if session is None:
            return None
        source = Image.open(io.BytesIO(_qimage_bytes(image)))
        output = remove(source, session=session)
        if output is None:
            return None
        cutout = _qimage_from_pil(output)
        if cutout.isNull():
            return None
        return cutout
    except Exception as exc:  # model missing / ONNX runtime error, …
        log.warning("rembg 抠图失败：%s", exc)
        return None


def grabcut_foreground(image: QImage) -> QImage | None:
    """OpenCV GrabCut fallback for complex real-photo backgrounds.

    Used only when rembg/u2net is unavailable.  The foreground rectangle is
    inset slightly from the border so door frames/walls are treated as
    background; the original RGB pixels are kept and only alpha is replaced.
    """

    if not opencv_available() or image.isNull():
        return None
    try:
        import cv2
        import numpy as np

        work = image
        longest = max(work.width(), work.height())
        if longest > 1100:
            scale = 1100.0 / longest
            work = work.scaled(
                max(16, round(work.width() * scale)),
                max(16, round(work.height() * scale)),
            )
        array = qimage_to_rgba_numpy(work)
        height, width = array.shape[:2]
        rgb = cv2.cvtColor(array[:, :, :3], cv2.COLOR_RGB2BGR)
        mask = np.zeros((height, width), dtype=np.uint8)
        bgd = np.zeros((1, 65), dtype=np.float64)
        fgd = np.zeros((1, 65), dtype=np.float64)
        margin_x = max(2, int(width * 0.04))
        margin_y = max(2, int(height * 0.04))
        rect = (margin_x, margin_y, max(4, width - margin_x * 2), max(4, height - margin_y * 2))
        cv2.grabCut(rgb, mask, rect, bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        keep = np.where(
            (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0
        ).astype(np.uint8)
        coverage = float(np.count_nonzero(keep)) / float(width * height)
        if coverage < 0.04 or coverage > 0.985:
            return None
        # Feather the cutout edge slightly while keeping the original colour.
        blurred = cv2.GaussianBlur(keep, (3, 3), 0)
        array[:, :, 3] = np.asarray(blurred, dtype=np.uint8)
        return rgba_numpy_to_qimage(array)
    except Exception as exc:
        log.debug("OpenCV GrabCut 抠图失败：%s", exc)
        return None


def _qimage_rgb_array(image: QImage) -> Any:
    import numpy as np

    return np.ascontiguousarray(qimage_to_rgba_numpy(image)[:, :, :3])


def detect_face_box(image: QImage, head_bbox: QRect | None = None) -> QRect | None:
    """Locate a face with OpenCV's Haar cascade, in image pixel coordinates."""

    if not opencv_available() or image.isNull():
        return None
    try:
        import cv2

        cv2_data = getattr(cv2, "data", None)
        haarcascades = getattr(cv2_data, "haarcascades", "")
        if not haarcascades:
            return None
        rgb = _qimage_rgb_array(image)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        cascade_path = os.path.join(
            haarcascades, "haarcascade_frontalface_default.xml"
        )
        cascade = cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            return None
        min_side = max(24, min(gray.shape[0], gray.shape[1]) // 12)
        faces = cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(min_side, min_side),
        )
        if len(faces) == 0:
            return None
        candidates = [QRect(int(x), int(y), int(w), int(h)) for x, y, w, h in faces]
        if head_bbox is not None and not head_bbox.isEmpty():
            in_head = [
                face
                for face in candidates
                if head_bbox.intersects(face)
                or head_bbox.contains(face.center())
            ]
            if in_head:
                candidates = in_head
        # Pick the largest detected face (closest subject).
        return max(candidates, key=lambda rect: rect.width() * rect.height())
    except Exception as exc:
        log.debug("OpenCV 人脸检测失败：%s", exc)
        return None


def face_centred_box(
    head_bbox: QRect,
    face_bbox: QRect | None,
    image_size: tuple[int, int],
    *,
    margin: float = 0.55,
) -> QRect:
    """Return a square avatar crop centred on the face (or a safe fallback).

    The crop is clamped to the image; the fallback uses the upper-middle part
    of the head silhouette so a photo without a detected face still avoids the
    top-left background/door-frame corner.
    """

    width, height = image_size
    if face_bbox is not None and not face_bbox.isEmpty():
        cx = face_bbox.center().x()
        cy: float = float(face_bbox.center().y())
        side: float = float(max(face_bbox.width(), face_bbox.height())) * (1.0 + margin)
    else:
        if head_bbox.isEmpty():
            head_bbox = QRect(0, 0, width, height)
        cx = head_bbox.center().x()
        # A head bbox starts at the hair/hat; the face is normally in the
        # lower-middle.  Bias down so the fallback does not frame the forehead
        # or the door/wall behind the hair.
        cy = float(head_bbox.top()) + head_bbox.height() * 0.66
        side = float(min(head_bbox.width(), head_bbox.height())) * 0.68
    side_i = max(24, int(round(min(side, float(min(width, height))))))
    left = int(round(cx - side_i / 2))
    top = int(round(cy - side_i / 2))
    left = max(0, min(width - side_i, left))
    top = max(0, min(height - side_i, top))
    return QRect(left, top, side_i, side_i)


def _sample_skin_and_lash_colors(
    rgba: Any,
    face_box: tuple[int, int, int, int],
    left_eye: tuple[float, float, float, float],
    right_eye: tuple[float, float, float, float],
) -> tuple[list[int], list[int]]:
    """Sample realistic skin & eyelash RGB colors from the detected face region."""
    import numpy as np

    h, w = rgba.shape[:2]
    fx, fy, fw, fh = face_box
    x0 = max(0, fx + int(fw * 0.18))
    x1 = min(w, fx + int(fw * 0.82))
    y0 = max(0, fy + int(fh * 0.48))
    y1 = min(h, fy + int(fh * 0.84))
    skin_rgb = [250, 226, 212]
    if x1 > x0 and y1 > y0:
        patch = rgba[y0:y1, x0:x1]
        rgb = patch[:, :, :3].astype(np.int16)
        alpha = patch[:, :, 3]
        mask = (
            (alpha > 140)
            & (rgb[:, :, 0] >= 150)
            & (rgb[:, :, 1] >= 110)
            & (rgb[:, :, 2] >= 90)
            & (rgb[:, :, 0] >= rgb[:, :, 2] - 4)
        )
        if int(np.count_nonzero(mask)) >= 12:
            med = np.median(patch[mask][:, :3], axis=0)
            skin_rgb = [int(round(med[0])), int(round(med[1])), int(round(med[2]))]

    lash_rgb = [54, 42, 50]
    dark_samples: list[Any] = []
    for ex, ey, erx, ery in (left_eye, right_eye):
        ex0 = max(0, int(round(ex - erx)))
        ex1 = min(w, int(round(ex + erx)))
        ey0 = max(0, int(round(ey - ery)))
        ey1 = min(h, int(round(ey + ery * 0.5)))
        if ex1 > ex0 and ey1 > ey0:
            ep = rgba[ey0:ey1, ex0:ex1]
            valid = ep[ep[:, :, 3] > 140][:, :3]
            if len(valid) > 0:
                dark_samples.append(valid)
    if dark_samples:
        cat = np.concatenate(dark_samples, axis=0)
        lum = cat[:, 0] * 0.299 + cat[:, 1] * 0.587 + cat[:, 2] * 0.114
        cutoff = float(np.percentile(lum, 18))
        dark = cat[lum <= max(cutoff, 20.0)]
        if len(dark) > 0:
            med = np.median(dark, axis=0)
            # Keep lash dark and crisp so closed eyelids read naturally
            scale = min(1.0, 95.0 / max(1.0, float(med[0] * 0.3 + med[1] * 0.59 + med[2] * 0.11)))
            lash_rgb = [
                int(max(18, min(115, round(med[0] * scale)))),
                int(max(16, min(105, round(med[1] * scale)))),
                int(max(20, min(115, round(med[2] * scale)))),
            ]
    return skin_rgb, lash_rgb


def detect_face_landmarks(image: QImage) -> dict[str, Any] | None:
    """Locate normalized 2D face, eye, and cheek landmarks for 2.5D blink & blush.

    Runs OpenCV Haar cascade face+eye detection first, then falls back to an
    OpenCV skin-component + symmetric eye-band detector designed for cel-shaded
    anime portraits.  All coordinates are normalized to ``[0, 1]`` in top-left
    image space.
    """

    if not opencv_available() or image.isNull():
        return None
    try:
        import cv2
        import numpy as np

        rgba = qimage_to_rgba_numpy(image)
        img_h, img_w = rgba.shape[:2]
        if img_w < 32 or img_h < 32:
            return None

        alpha = rgba[:, :, 3]
        ys, xs = np.where(alpha > 32)
        if len(xs) < 64:
            return None
        s_x0, s_x1 = int(xs.min()), int(xs.max()) + 1
        s_y0, s_y1 = int(ys.min()), int(ys.max()) + 1
        char_w = max(1, s_x1 - s_x0)
        char_h = max(1, s_y1 - s_y0)
        phys_aspect = char_h / float(char_w)
        tallness = max(0.0, min(1.0, (phys_aspect - 1.35) / 1.10))
        head_frac = 0.56 * (1.0 - tallness) + 0.38 * tallness
        head_y1 = min(img_h, s_y0 + max(32, int(round(char_h * head_frac))))
        head_rect = QRect(s_x0, s_y0, char_w, max(16, head_y1 - s_y0))

        rgb = np.ascontiguousarray(rgba[:, :, :3])
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

        cv2_data = getattr(cv2, "data", None)
        haarcascades = getattr(cv2_data, "haarcascades", "")

        face_box: tuple[int, int, int, int] | None = None
        left_eye: tuple[float, float, float, float] | None = None
        right_eye: tuple[float, float, float, float] | None = None
        method = ""
        confidence = 0.0

        # Stage 1: OpenCV Haar cascade face + eye detection
        if haarcascades:
            for fname in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml"):
                cpath = os.path.join(haarcascades, fname)
                if not os.path.isfile(cpath):
                    continue
                cascade = cv2.CascadeClassifier(cpath)
                if cascade.empty():
                    continue
                roi = gray[s_y0:head_y1, s_x0:s_x1]
                min_s = max(20, min(roi.shape[0], roi.shape[1]) // 8)
                faces = cascade.detectMultiScale(
                    roi, scaleFactor=1.08, minNeighbors=4, minSize=(min_s, min_s)
                )
                if len(faces) > 0:
                    fx, fy, fw, fh = max(faces, key=lambda r: int(r[2]) * int(r[3]))
                    face_box = (s_x0 + int(fx), s_y0 + int(fy), int(fw), int(fh))
                    method = "opencv_haar"
                    confidence = 0.82
                    break

            if face_box is not None:
                fx, fy, fw, fh = face_box
                eye_band = gray[fy : fy + max(12, int(fh * 0.66)), fx : fx + fw]
                eye_cascade = cv2.CascadeClassifier(
                    os.path.join(haarcascades, "haarcascade_eye.xml")
                )
                if not eye_cascade.empty() and eye_band.size > 0:
                    eyes = eye_cascade.detectMultiScale(
                        eye_band,
                        scaleFactor=1.06,
                        minNeighbors=3,
                        minSize=(max(8, fw // 10), max(8, fh // 12)),
                    )
                    if len(eyes) >= 2:
                        # Choose best horizontally-aligned left/right eye pair
                        pts = sorted(
                            ((fx + x + ew * 0.5, fy + y + eh * 0.5, ew * 0.45, eh * 0.34) for x, y, ew, eh in eyes),
                            key=lambda e: e[0],
                        )
                        best_pair: tuple[tuple[float, float, float, float], tuple[float, float, float, float]] | None = None
                        best_score = -1.0
                        fcx = fx + fw * 0.5
                        for i in range(len(pts)):
                            for j in range(i + 1, len(pts)):
                                el, er = pts[i], pts[j]
                                dist = er[0] - el[0]
                                dy = abs(er[1] - el[1])
                                if 0.22 * fw <= dist <= 0.72 * fw and dy <= 0.16 * fh:
                                    mid_err = abs(((el[0] + er[0]) * 0.5) - fcx) / max(1.0, fw)
                                    score = 1.0 - mid_err - dy / max(1.0, fh)
                                    if score > best_score:
                                        best_score = score
                                        best_pair = (el, er)
                        if best_pair is not None:
                            left_eye, right_eye = best_pair
                            confidence = 0.94

        # Stage 2: OpenCV anime skin-component + symmetric eye-cluster detector
        if face_box is None:
            head_rgba = rgba[s_y0:head_y1, s_x0:s_x1]
            r_ch = head_rgba[:, :, 0].astype(np.int16)
            g_ch = head_rgba[:, :, 1].astype(np.int16)
            b_ch = head_rgba[:, :, 2].astype(np.int16)
            a_ch = head_rgba[:, :, 3]
            skin_mask = (
                (a_ch > 90)
                & (r_ch >= 168)
                & (g_ch >= 122)
                & (b_ch >= 98)
                & (r_ch >= g_ch - 6)
                & (r_ch >= b_ch)
                & ((r_ch - b_ch) <= 98)
                & ((r_ch - g_ch) <= 68)
            ).astype(np.uint8) * 255
            kernel = np.ones((3, 3), dtype=np.uint8)
            skin_mask = cv2.morphologyEx(skin_mask, cv2.MORPH_OPEN, kernel)
            skin_mask = cv2.morphologyEx(skin_mask, cv2.MORPH_CLOSE, kernel)

            num_labels, _labels, stats, centroids = cv2.connectedComponentsWithStats(skin_mask, connectivity=8)
            head_area = max(1, head_rect.width() * head_rect.height())
            best_lbl = -1
            best_rank = -1.0
            for lbl in range(1, num_labels):
                area = int(stats[lbl, cv2.CC_STAT_AREA])
                if area < head_area * 0.012:
                    continue
                bx = int(stats[lbl, cv2.CC_STAT_LEFT])
                by = int(stats[lbl, cv2.CC_STAT_TOP])
                bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
                bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cx_rel = float(centroids[lbl][0]) / max(1.0, float(char_w))
                cy_rel = float(centroids[lbl][1]) / max(1.0, float(head_y1 - s_y0))
                if not (0.20 <= cx_rel <= 0.80 and 0.14 <= cy_rel <= 0.88):
                    continue
                aspect_f = bh / max(1.0, float(bw))
                if not (0.45 <= aspect_f <= 2.2):
                    continue
                center_bonus = 1.0 - abs(cx_rel - 0.5) * 1.4
                rank = area * max(0.2, center_bonus)
                if rank > best_rank:
                    best_rank = rank
                    best_lbl = lbl

            if best_lbl > 0:
                bx = int(stats[best_lbl, cv2.CC_STAT_LEFT])
                by = int(stats[best_lbl, cv2.CC_STAT_TOP])
                bw = int(stats[best_lbl, cv2.CC_STAT_WIDTH])
                bh = int(stats[best_lbl, cv2.CC_STAT_HEIGHT])
                # Expand slightly upward so eyes tucked beneath bangs are included
                pad_up = int(round(bh * 0.16))
                fx = s_x0 + bx
                fy = max(s_y0, s_y0 + by - pad_up)
                fw = bw
                fh = min(head_y1 - fy, bh + pad_up)
                if fw >= 18 and fh >= 18:
                    face_box = (fx, fy, fw, fh)
                    method = "opencv_anime"
                    confidence = 0.72

        if face_box is None:
            return None

        fx, fy, fw, fh = face_box

        # Refine/find eyes via symmetric edge + dark-intensity correlation inside the face
        if left_eye is None or right_eye is None:
            ey0 = fy + int(round(fh * 0.24))
            ey1 = fy + int(round(fh * 0.66))
            ex0 = fx + int(round(fw * 0.08))
            ex1 = fx + int(round(fw * 0.92))
            if ey1 > ey0 + 6 and ex1 > ex0 + 10:
                patch_g = gray[ey0:ey1, ex0:ex1].astype(np.float32)
                patch_a = alpha[ey0:ey1, ex0:ex1] > 120
                gx = cv2.Sobel(patch_g, cv2.CV_32F, 1, 0, ksize=3)
                gy = cv2.Sobel(patch_g, cv2.CV_32F, 0, 1, ksize=3)
                edge = np.hypot(gx, gy)
                darkness = np.clip(225.0 - patch_g, 0.0, 225.0)
                score_map = (darkness * 0.72 + edge * 0.48) * patch_a.astype(np.float32)
                score_map = cv2.GaussianBlur(score_map, (0, 0), max(1.2, fw * 0.025))

                pw = score_map.shape[1]
                mid = pw // 2
                left_slice = score_map[:, : max(1, mid - max(2, pw // 14))]
                right_slice = score_map[:, min(pw - 1, mid + max(2, pw // 14)) :]
                if left_slice.size > 0 and right_slice.size > 0:
                    row_score = np.max(left_slice, axis=1) * np.max(right_slice, axis=1)
                    # Mild prior favoring middle eye line (around 42% down face height)
                    ph_rows = len(row_score)
                    ys_norm = np.linspace(0.0, 1.0, ph_rows, dtype=np.float32)
                    prior = np.exp(-((ys_norm - 0.44) ** 2) / 0.14)
                    best_row = int(np.argmax(row_score * prior))
                    lx_off = int(np.argmax(left_slice[best_row]))
                    rx_off = int(np.argmax(right_slice[best_row])) + min(pw - 1, mid + max(2, pw // 14))
                    lx = float(ex0 + lx_off)
                    rx = float(ex0 + rx_off)
                    ey = float(ey0 + best_row)
                    sep = rx - lx
                    if 0.24 * fw <= sep <= 0.76 * fw:
                        erx = max(4.0, min(fw * 0.16, sep * 0.27))
                        ery = max(3.0, min(fh * 0.12, erx * 0.76))
                        left_eye = (lx, ey, erx, ery)
                        right_eye = (rx, ey, erx, ery)
                        confidence = max(confidence, 0.76)

        if left_eye is None or right_eye is None:
            ey = fy + fh * 0.43
            erx = max(4.0, fw * 0.12)
            ery = max(3.0, fh * 0.085)
            left_eye = (fx + fw * 0.30, ey, erx, ery)
            right_eye = (fx + fw * 0.70, ey, erx, ery)
            confidence = min(confidence, 0.55)

        skin_rgb, lash_rgb = _sample_skin_and_lash_colors(rgba, face_box, left_eye, right_eye)
        inv_w = 1.0 / float(img_w)
        inv_h = 1.0 / float(img_h)

        # Cheeks sit slightly below and outward from each eye
        cheek_drop = max(left_eye[3] * 1.85, fh * 0.14)
        l_cheek_x = max(fx + fw * 0.06, left_eye[0] - left_eye[2] * 0.32)
        r_cheek_x = min(fx + fw * 0.94, right_eye[0] + right_eye[2] * 0.32)
        cheek_y = min(fy + fh * 0.82, ((left_eye[1] + right_eye[1]) * 0.5) + cheek_drop)
        cheek_rx = max(6.0, fw * 0.13)
        cheek_ry = max(4.0, fh * 0.068)

        # Mouth sits centered below eye midpoint; refine Y via horizontal edge/lip energy
        eye_mid_x = (left_eye[0] + right_eye[0]) * 0.5
        eye_mid_y = (left_eye[1] + right_eye[1]) * 0.5
        eye_sep = max(6.0, right_eye[0] - left_eye[0])
        mouth_x = eye_mid_x
        mouth_y = min(fy + fh * 0.84, max(cheek_y + cheek_ry * 0.45, eye_mid_y + fh * 0.28))
        mouth_rx = max(4.0, min(fw * 0.115, eye_sep * 0.24))
        mouth_ry = max(2.6, mouth_rx * 0.64)

        my0 = max(fy, int(round(eye_mid_y + max(left_eye[3] * 1.8, fh * 0.18))))
        my1 = min(img_h, min(fy + int(round(fh * 0.88)), int(round(eye_mid_y + fh * 0.44))))
        mx0 = max(fx, int(round(eye_mid_x - eye_sep * 0.28)))
        mx1 = min(img_w, int(round(eye_mid_x + eye_sep * 0.28)))
        lip_rgb = [214, 118, 128]
        if my1 > my0 + 4 and mx1 > mx0 + 4:
            m_gray = gray[my0:my1, mx0:mx1].astype(np.float32)
            m_alpha = alpha[my0:my1, mx0:mx1] > 120
            m_gy = np.abs(cv2.Sobel(m_gray, cv2.CV_32F, 0, 1, ksize=3))
            m_rgba = rgba[my0:my1, mx0:mx1]
            # Favor warm reddish/darker horizontal strokes typical of anime mouths
            redness = np.clip(m_rgba[:, :, 0].astype(np.float32) - m_rgba[:, :, 1].astype(np.float32), 0.0, 90.0)
            m_score = (m_gy * 0.65 + redness * 0.85) * m_alpha.astype(np.float32)
            row_profile = np.mean(m_score, axis=1)
            if row_profile.size > 0 and float(row_profile.max()) > 6.0:
                m_ys = np.linspace(0.0, 1.0, row_profile.size, dtype=np.float32)
                m_prior = np.exp(-((m_ys - 0.52) ** 2) / 0.18)
                best_my = int(np.argmax(row_profile * m_prior))
                mouth_y = float(my0 + best_my)
                # Blend local lip tint gently with a clean anime coral tone
                row_px = m_rgba[best_my, :, :3]
                row_ok = m_alpha[best_my]
                if np.any(row_ok):
                    med = np.median(row_px[row_ok], axis=0)
                    lip_rgb = [
                        int(round(med[0] * 0.45 + 214 * 0.55)),
                        int(round(med[1] * 0.45 + 114 * 0.55)),
                        int(round(med[2] * 0.45 + 124 * 0.55)),
                    ]

        return {
            "version": 2,
            "method": method or "opencv_anime",
            "confidence": round(float(confidence), 3),
            "face": {
                "cx": round((fx + fw * 0.5) * inv_w, 4),
                "cy": round((fy + fh * 0.5) * inv_h, 4),
                "w": round(fw * inv_w, 4),
                "h": round(fh * inv_h, 4),
            },
            "leftEye": {
                "x": round(left_eye[0] * inv_w, 4),
                "y": round(left_eye[1] * inv_h, 4),
                "rx": round(left_eye[2] * inv_w, 4),
                "ry": round(left_eye[3] * inv_h, 4),
            },
            "rightEye": {
                "x": round(right_eye[0] * inv_w, 4),
                "y": round(right_eye[1] * inv_h, 4),
                "rx": round(right_eye[2] * inv_w, 4),
                "ry": round(right_eye[3] * inv_h, 4),
            },
            "leftCheek": {
                "x": round(l_cheek_x * inv_w, 4),
                "y": round(cheek_y * inv_h, 4),
                "rx": round(cheek_rx * inv_w, 4),
                "ry": round(cheek_ry * inv_h, 4),
            },
            "rightCheek": {
                "x": round(r_cheek_x * inv_w, 4),
                "y": round(cheek_y * inv_h, 4),
                "rx": round(cheek_rx * inv_w, 4),
                "ry": round(cheek_ry * inv_h, 4),
            },
            "mouth": {
                "x": round(mouth_x * inv_w, 4),
                "y": round(mouth_y * inv_h, 4),
                "rx": round(mouth_rx * inv_w, 4),
                "ry": round(mouth_ry * inv_h, 4),
            },
            "skinColor": skin_rgb,
            "lashColor": lash_rgb,
            "lipColor": lip_rgb,
        }
    except Exception as exc:
        log.debug("OpenCV 2.5D 面部关键点检测失败：%s", exc)
        return None
