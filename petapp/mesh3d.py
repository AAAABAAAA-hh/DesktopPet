"""True 3D volumetric skinned glTF 2.0 (.glb) character builder from a single image.

Replaces flat 2.5D cutout cards with a genuine watertight 3D sculpted mesh:
1. Optional local GPU/CPU neural monocular depth estimation via Depth-Anything-V2
   ONNX (``CUDAExecutionProvider`` -> ``DmlExecutionProvider`` -> ``CPUExecutionProvider``),
   fused with an analytical spherical distance-transform inflation field so every
   imported photo/illustration becomes a full-volume 3D figurine (~26% depth ratio)
   even completely offline.
2. Closed watertight front + rounded back + stitched rim geometry with smooth
   area-weighted vertex normals (zero paper-thin edges or hollow back faces).
3. Intelligent back-side texture synthesis in a dual-panel UV atlas: detects the
   face region and paints natural hair-color gradients over the back of the head
   so spinning or turning 360 degrees never shows a creepy mirrored face on the back.
4. Embedded standard glTF 2.0 humanoid skeleton & smooth skinning weights
   (``hips``, ``spine``, ``head``, ``leftUpperArm``, ``rightUpperArm``,
   ``leftUpperLeg``, ``rightUpperLeg``) directly driven by ``pet3d.js`` ``loadGLB()``.
"""

from __future__ import annotations

import io
import json
import logging
import os
import struct
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image
from PyQt6.QtGui import QImage

from . import net, vision
from .image_utils import qimage_to_rgba_numpy

log = logging.getLogger(__name__)

MODELS_DIR = Path.home() / ".deskling" / "models"
DEPTH_MODEL_FILENAME = "depth_anything_v2_vits.onnx"
DEPTH_MODEL_URLS: tuple[str, ...] = (
    "https://huggingface.co/kanwei/Env_GPU/resolve/main/depth_anything_v2_vits.onnx",
    "https://hf-mirror.com/kanwei/Env_GPU/resolve/main/depth_anything_v2_vits.onnx",
)

_DEPTH_SESSION: Any = None


def depth_onnx_available() -> bool:
    if os.environ.get("DESKLING_DISABLE_DEPTH_AI", "").strip().lower() in {"1", "true", "yes"}:
        return False
    try:
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def ensure_depth_model(*, allow_download: bool = True) -> Path | None:
    """Return local path to Depth-Anything-V2-Small ONNX weights, downloading once if needed."""

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    path = MODELS_DIR / DEPTH_MODEL_FILENAME
    if path.is_file() and path.stat().st_size > 10_000_000:
        return path
    if not allow_download:
        return None
    for url in DEPTH_MODEL_URLS:
        try:
            log.info("正在下载本地 AI 深度建模模型 %s ...", DEPTH_MODEL_FILENAME)
            return net.download_file(
                url,
                path,
                timeout=90.0,
                max_bytes=160 * 1024 * 1024,
            )
        except Exception as exc:
            log.debug("下载 Depth-Anything-V2 失败 (%s): %s", url, exc)
    return None


def _get_depth_session(*, allow_download: bool = True) -> Any | None:
    global _DEPTH_SESSION
    if _DEPTH_SESSION is not None:
        return _DEPTH_SESSION
    if not depth_onnx_available():
        return None
    model_path = ensure_depth_model(allow_download=allow_download)
    if model_path is None:
        return None
    try:
        import onnxruntime as ort

        avail = set(ort.get_available_providers())
        providers = [
            p
            for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider")
            if p in avail
        ] or ["CPUExecutionProvider"]
        session = ort.InferenceSession(str(model_path), providers=providers)
        log.info("Depth-Anything-V2 3D 深度引擎已加载，后端: %s", session.get_providers())
        _DEPTH_SESSION = session
        return session
    except Exception as exc:
        log.warning("加载 Depth-Anything-V2 ONNX 失败，使用几何体积重建：%s", exc)
        return None


def estimate_depth_map(
    rgb: np.ndarray,
    alpha_mask: np.ndarray,
    *,
    allow_download: bool = True,
) -> tuple[np.ndarray | None, str]:
    """Run Depth-Anything-V2 ONNX on ``rgb`` and return normalized depth in ``[0, 1]``."""

    session = _get_depth_session(allow_download=allow_download)
    if session is None:
        return None, "geometric"
    try:
        h, w = rgb.shape[:2]
        inp_meta = session.get_inputs()[0]
        inp_shape = inp_meta.shape
        target_h = int(inp_shape[2]) if len(inp_shape) >= 4 and isinstance(inp_shape[2], int) and inp_shape[2] > 0 else 518
        target_w = int(inp_shape[3]) if len(inp_shape) >= 4 and isinstance(inp_shape[3], int) and inp_shape[3] > 0 else 518

        # Composite subject onto neutral light gray so background noise doesn't skew depth
        a_f = (alpha_mask.astype(np.float32) / 255.0)[:, :, None]
        comp = np.clip(rgb.astype(np.float32) * a_f + 236.0 * (1.0 - a_f), 0.0, 255.0).astype(np.uint8)
        resized = cv2.resize(comp, (target_w, target_h), interpolation=cv2.INTER_CUBIC).astype(np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        norm = (resized - mean) / std
        tensor = np.transpose(norm, (2, 0, 1))[None, :, :, :].astype(np.float32)

        raw_out = session.run(None, {inp_meta.name: tensor})[0]
        depth_2d = np.squeeze(raw_out).astype(np.float32)
        if depth_2d.ndim != 2:
            return None, "geometric"
        depth_full = cv2.resize(depth_2d, (w, h), interpolation=cv2.INTER_CUBIC)

        fg = alpha_mask > 128
        if int(np.count_nonzero(fg)) < 32:
            return None, "geometric"
        fg_vals = depth_full[fg]
        lo = float(np.percentile(fg_vals, 3))
        hi = float(np.percentile(fg_vals, 97))
        span = max(1e-5, hi - lo)
        depth_norm = np.clip((depth_full - lo) / span, 0.0, 1.0).astype(np.float32)
        depth_norm = cv2.GaussianBlur(depth_norm, (0, 0), sigmaX=1.2)
        backend = session.get_providers()[0] if session.get_providers() else "ONNX"
        return depth_norm, f"depth_anything_v2:{backend}"
    except Exception as exc:
        log.warning("Depth-Anything-V2 推理失败，回退至几何体积重建：%s", exc)
        return None, "geometric"


def _tight_crop_rgba(rgba: np.ndarray, pad_ratio: float = 0.04) -> np.ndarray:
    """Crop tightly around the non-transparent character with a small safety margin."""

    alpha = rgba[:, :, 3]
    ys, xs = np.nonzero(alpha > 20)
    if xs.size == 0 or ys.size == 0:
        return rgba
    h, w = alpha.shape
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    pad_x = max(4, int(round((x1 - x0) * pad_ratio)))
    pad_y = max(4, int(round((y1 - y0) * pad_ratio)))
    x0 = max(0, x0 - pad_x)
    y0 = max(0, y0 - pad_y)
    x1 = min(w, x1 + pad_x)
    y1 = min(h, y1 + pad_y)
    return rgba[y0:y1, x0:x1].copy()


def _inpaint_bleed_rgb(rgba: np.ndarray) -> np.ndarray:
    """Bleed foreground edge colors slightly outward so bilinear UV sampling never shows black fringes."""

    rgb = rgba[:, :, :3].copy()
    mask = (rgba[:, :, 3] <= 32).astype(np.uint8) * 255
    if int(np.count_nonzero(mask)) == 0 or int(np.count_nonzero(mask == 0)) == 0:
        return rgb
    # Fast morphological dilation bleed (2 iterations) avoids slow Telea on large images
    fg = (rgba[:, :, 3] > 32).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    out = rgb.copy()
    known = fg.copy()
    for _ in range(4):
        dilated = cv2.dilate(out, kernel)
        new_known = cv2.dilate(known, kernel)
        fill = (new_known > 0) & (known == 0)
        out[fill] = dilated[fill]
        known = new_known
    return out


def _synthesize_back_texture(front_rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Create a plausible back-of-character texture without a mirrored face on the back of the head.

    Preserves outfit/silhouette palette while replacing the facial region on the
    back panel with natural shaded hair tones sampled from the character's crown.
    """

    h, w = front_rgb.shape[:2]
    # Gentle edge-preserving softening for natural back-side fabric shading
    back = cv2.bilateralFilter(front_rgb, 9, 42, 42).astype(np.float32)
    # Subtle rear ambient dimming so back looks naturally lit
    back *= 0.94

    fg = alpha > 80
    # Sample dominant hair color from crown band (top 4%~20% of foreground)
    ys, xs = np.nonzero(fg)
    if ys.size > 64:
        y_min, y_max = int(ys.min()), int(ys.max())
        x_min, x_max = int(xs.min()), int(xs.max())
        body_h = max(16, y_max - y_min)
        body_w = max(16, x_max - x_min)

        crown_mask = fg & (np.arange(h)[:, None] >= y_min + int(body_h * 0.03)) & (
            np.arange(h)[:, None] <= y_min + int(body_h * 0.17)
        )
        if int(np.count_nonzero(crown_mask)) >= 16:
            hair_rgb = np.median(front_rgb[crown_mask], axis=0).astype(np.float32)
        else:
            hair_rgb = np.array([72.0, 58.0, 82.0], dtype=np.float32)

        # Locate face ellipse (use vision landmarks if available, else anatomical head center)
        cx_px = (x_min + x_max) * 0.5
        cy_px = y_min + body_h * 0.22
        rx_px = body_w * 0.28
        ry_px = body_h * 0.14
        try:
            q_tmp = Image.fromarray(np.dstack([front_rgb, alpha]), mode="RGBA")
            buf = io.BytesIO()
            q_tmp.save(buf, format="PNG")
            qimg = QImage.fromData(buf.getvalue())
            rig = vision.detect_face_landmarks(qimg)
            if isinstance(rig, dict):
                le = rig.get("left_eye")
                re = rig.get("right_eye")
                if isinstance(le, list) and isinstance(re, list) and len(le) >= 2 and len(re) >= 2:
                    eye_cx = (float(le[0]) + float(re[0])) * 0.5 * w
                    eye_cy = (float(le[1]) + float(re[1])) * 0.5 * h
                    eye_sep = max(w * 0.08, abs(float(re[0]) - float(le[0])) * w)
                    cx_px = eye_cx
                    cy_px = eye_cy + eye_sep * 0.15
                    rx_px = max(rx_px * 0.7, eye_sep * 1.35)
                    ry_px = max(ry_px * 0.7, eye_sep * 1.45)
        except Exception:
            pass

        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        ell = ((xx - cx_px) / max(8.0, rx_px)) ** 2 + ((yy - cy_px) / max(8.0, ry_px)) ** 2
        blend = np.clip(1.0 - np.clip((ell - 0.52) / 0.58, 0.0, 1.0), 0.0, 1.0)
        blend = blend * fg.astype(np.float32)

        # Vertical anime hair strand modulation + crown-to-nape gradient
        strand = 0.90 + 0.10 * np.sin(xx * (2.0 * np.pi / max(6.0, w * 0.022)))
        grad_y = 1.04 - 0.16 * np.clip((yy - (cy_px - ry_px)) / max(10.0, 2.2 * ry_px), 0.0, 1.0)
        hair_layer = np.clip(
            hair_rgb[None, None, :] * (strand * grad_y)[:, :, None],
            0.0,
            255.0,
        )
        back = back * (1.0 - blend[:, :, None]) + hair_layer * blend[:, :, None]

    return np.clip(back, 0.0, 255.0).astype(np.uint8)


def _encode_atlas_png(front_rgb: np.ndarray, back_rgb: np.ndarray) -> bytes:
    """Pack front (left half) and back (right half) RGB panels into a compact PNG."""

    atlas = np.concatenate([front_rgb, back_rgb], axis=1)
    im = Image.fromarray(atlas, mode="RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _compute_volumetric_heights(
    rgb: np.ndarray,
    alpha: np.ndarray,
    ai_depth: np.ndarray | None,
    *,
    grid_h: int,
    grid_w: int,
    world_h: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute foreground occupancy mask + sculpted front/back Z fields on the mesh grid."""

    alpha_g = cv2.resize(alpha, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
    mask_u8 = (alpha_g > 96).astype(np.uint8)

    # Keep main connected component(s) cleanly and close tiny pinholes
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask_u8 = np.asarray(cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, k_close), dtype=np.uint8)
    if int(np.count_nonzero(mask_u8)) < 16:
        mask_u8 = np.ones((grid_h, grid_w), dtype=np.uint8)

    # Euclidean distance transform -> rounded figurine inflation dome
    dist = cv2.distanceTransform(mask_u8, cv2.DIST_L2, 5).astype(np.float32)
    max_d = max(1.0, float(dist.max()))
    norm_d = np.clip(dist / max_d, 0.0, 1.0)
    # Spherical dome profile: steeply rounds out from silhouette edges (no flat cardboard!)
    dome = np.power(norm_d, 0.52).astype(np.float32)
    dome = cv2.GaussianBlur(dome, (0, 0), sigmaX=1.15) * mask_u8.astype(np.float32)

    # Subtle shading micro-relief from luminance for crisp hair/cloth folds
    rgb_g = cv2.resize(rgb, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
    luma = cv2.cvtColor(rgb_g, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    luma_detail = cv2.GaussianBlur(luma, (0, 0), sigmaX=1.5) - cv2.GaussianBlur(luma, (0, 0), sigmaX=5.0)
    luma_detail = np.clip(luma_detail * 0.35, -0.08, 0.08)

    # Anatomical fullness prior: head & chest slightly rounder so character reads as 3D figurine
    y_norm = np.linspace(0.0, 1.0, grid_h, dtype=np.float32)[:, None]  # 0=top, 1=bottom
    head_boost = 1.0 + 0.22 * np.exp(-((y_norm - 0.20) / 0.14) ** 2)
    torso_boost = 1.0 + 0.10 * np.exp(-((y_norm - 0.50) / 0.20) ** 2)
    anat = (head_boost * torso_boost).astype(np.float32)

    # Half-thickness scale: ~15.5% of height front + ~12.5% back => ~28% total 3D volume
    half_thick = world_h * 0.155
    edge_pad = world_h * 0.004

    if ai_depth is not None:
        d_g = np.asarray(cv2.resize(ai_depth, (grid_w, grid_h), interpolation=cv2.INTER_AREA), dtype=np.float32)
        d_g = np.asarray(cv2.GaussianBlur(d_g, (0, 0), sigmaX=1.0), dtype=np.float32)
        z_front = edge_pad + half_thick * anat * (0.52 * dome + 0.48 * d_g * (0.22 + 0.78 * dome))
        z_back = -(edge_pad + half_thick * 0.84 * anat * (0.68 * dome + 0.22 * (1.0 - d_g) * dome))
    else:
        z_front = edge_pad + half_thick * anat * np.clip(dome + luma_detail * dome, 0.0, 1.25)
        z_back = -(edge_pad + half_thick * 0.84 * anat * dome)

    z_front = (z_front * mask_u8.astype(np.float32)).astype(np.float32)
    z_back = (z_back * mask_u8.astype(np.float32)).astype(np.float32)
    return mask_u8 > 0, z_front, z_back


def _compute_skinning_weights(
    positions: np.ndarray,
    world_w: float,
    world_h: float,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], np.ndarray]:
    """Build 7-bone humanoid skeleton and smooth per-vertex skinning weights.

    Joint index table (matches ``pet3d.js`` ``_discoverGLBBones`` regexes):
      0: hips
      1: spine
      2: head
      3: leftUpperArm   (+X side of character)
      4: rightUpperArm  (-X side of character)
      5: leftUpperLeg   (+X side of character)
      6: rightUpperLeg  (-X side of character)
    """

    # World-space bind positions for the 7 bones
    w_hips = np.array([0.0, 0.48 * world_h, 0.0], dtype=np.float32)
    w_spine = np.array([0.0, 0.62 * world_h, 0.0], dtype=np.float32)
    w_head = np.array([0.0, 0.76 * world_h, 0.0], dtype=np.float32)
    w_larm = np.array([+0.20 * world_w, 0.70 * world_h, 0.0], dtype=np.float32)
    w_rarm = np.array([-0.20 * world_w, 0.70 * world_h, 0.0], dtype=np.float32)
    w_lleg = np.array([+0.11 * world_w, 0.44 * world_h, 0.0], dtype=np.float32)
    w_rleg = np.array([-0.11 * world_w, 0.44 * world_h, 0.0], dtype=np.float32)

    world_joints = [w_hips, w_spine, w_head, w_larm, w_rarm, w_lleg, w_rleg]
    # Node definitions (node indices offset by +2 because node 0=root, node 1=mesh)
    bone_defs: list[dict[str, Any]] = [
        {"name": "hips", "translation": w_hips.tolist(), "children": [3, 7, 8]},
        {"name": "spine", "translation": (w_spine - w_hips).tolist(), "children": [4, 5, 6]},
        {"name": "head", "translation": (w_head - w_spine).tolist()},
        {"name": "leftUpperArm", "translation": (w_larm - w_spine).tolist()},
        {"name": "rightUpperArm", "translation": (w_rarm - w_spine).tolist()},
        {"name": "leftUpperLeg", "translation": (w_lleg - w_hips).tolist()},
        {"name": "rightUpperLeg", "translation": (w_rleg - w_hips).tolist()},
    ]

    # glTF inverseBindMatrices: column-major 4x4 translation(-world_pos)
    ibm = np.zeros((7, 16), dtype=np.float32)
    for j, pos in enumerate(world_joints):
        m = np.eye(4, dtype=np.float32)
        m[0, 3] = -pos[0]
        m[1, 3] = -pos[1]
        m[2, 3] = -pos[2]
        ibm[j] = m.T.reshape(16)  # column-major flatten

    # Smooth anatomical skinning weights for every vertex
    x = positions[:, 0]
    y = positions[:, 1]
    yn = np.clip(y / max(1e-4, world_h), 0.0, 1.0)
    xn = x / max(1e-4, world_w * 0.5)  # roughly [-1, 1]

    def _sig(val: np.ndarray, center: float, sharpness: float) -> np.ndarray:
        return 1.0 / (1.0 + np.exp(-np.clip((val - center) * sharpness, -20.0, 20.0)))

    w0 = np.zeros((positions.shape[0], 7), dtype=np.float32)
    # Head influence above y=0.73*H
    w_hd = _sig(yn, 0.74, 24.0)
    # Upper-body band (arms live in y in [0.45, 0.76], |xn| > 0.34)
    arm_y = _sig(yn, 0.44, 18.0) * (1.0 - _sig(yn, 0.76, 20.0))
    w_la = arm_y * _sig(xn, 0.36, 12.0)
    w_ra = arm_y * _sig(-xn, 0.36, 12.0)
    # Lower-body legs below y=0.45*H
    leg_y = 1.0 - _sig(yn, 0.44, 20.0)
    w_ll = leg_y * _sig(xn, 0.06, 14.0)
    w_rl = leg_y * _sig(-xn, 0.06, 14.0)
    # Core spine & hips take the remaining weight smoothly
    used = np.clip(w_hd + w_la + w_ra + w_ll + w_rl, 0.0, 0.98)
    rem = 1.0 - used
    spine_frac = _sig(yn, 0.56, 16.0)
    w_sp = rem * spine_frac
    w_hp = rem * (1.0 - spine_frac)

    w0[:, 0] = w_hp
    w0[:, 1] = w_sp
    w0[:, 2] = w_hd
    w0[:, 3] = w_la
    w0[:, 4] = w_ra
    w0[:, 5] = w_ll
    w0[:, 6] = w_rl

    # Pick top-4 joints per vertex and normalize strictly to sum == 1.0
    order = np.argsort(-w0, axis=1)[:, :4]
    top_w = np.take_along_axis(w0, order, axis=1).astype(np.float32)
    sums = np.sum(top_w, axis=1, keepdims=True)
    bad = sums[:, 0] <= 1e-6
    top_w[bad] = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    sums[bad] = 1.0
    top_w /= sums

    joints_u16 = order.astype(np.uint16)
    return joints_u16, top_w, bone_defs, ibm


def _compute_smooth_normals(positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Compute area-weighted smooth vertex normals normalized to unit length."""

    tris = indices.reshape(-1, 3)
    v0 = positions[tris[:, 0]]
    v1 = positions[tris[:, 1]]
    v2 = positions[tris[:, 2]]
    face_n = np.cross(v1 - v0, v2 - v0)

    normals = np.zeros_like(positions, dtype=np.float32)
    np.add.at(normals, tris[:, 0], face_n)
    np.add.at(normals, tris[:, 1], face_n)
    np.add.at(normals, tris[:, 2], face_n)

    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    valid = lens[:, 0] > 1e-8
    normals[valid] /= lens[valid]
    normals[~valid] = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    return normals


def _pack_skinned_glb(
    positions: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    joints_u16: np.ndarray,
    weights_f32: np.ndarray,
    indices_u32: np.ndarray,
    atlas_png: bytes,
    bone_defs: list[dict[str, Any]],
    inverse_bind_matrices: np.ndarray,
) -> bytes:
    """Encode geometry, PBR texture, and humanoid skin into a spec-compliant glTF 2.0 .glb."""

    pos_b = np.ascontiguousarray(positions, dtype="<f4").tobytes()
    nrm_b = np.ascontiguousarray(normals, dtype="<f4").tobytes()
    uv_b = np.ascontiguousarray(uvs, dtype="<f4").tobytes()
    jnt_b = np.ascontiguousarray(joints_u16, dtype="<u2").tobytes()
    wgt_b = np.ascontiguousarray(weights_f32, dtype="<f4").tobytes()
    idx_b = np.ascontiguousarray(indices_u32, dtype="<u4").tobytes()
    ibm_b = np.ascontiguousarray(inverse_bind_matrices, dtype="<f4").tobytes()
    img_b = bytes(atlas_png)

    bin_chunks = bytearray()
    buffer_views: list[dict[str, Any]] = []

    def _append_bv(raw: bytes, target: int | None = None) -> int:
        while len(bin_chunks) % 4 != 0:
            bin_chunks.append(0)
        offset = len(bin_chunks)
        bin_chunks.extend(raw)
        bv: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(raw)}
        if target is not None:
            bv["target"] = target
        idx = len(buffer_views)
        buffer_views.append(bv)
        return idx

    bv_pos = _append_bv(pos_b, 34962)
    bv_nrm = _append_bv(nrm_b, 34962)
    bv_uv = _append_bv(uv_b, 34962)
    bv_jnt = _append_bv(jnt_b, 34962)
    bv_wgt = _append_bv(wgt_b, 34962)
    bv_idx = _append_bv(idx_b, 34963)
    bv_ibm = _append_bv(ibm_b, None)
    bv_img = _append_bv(img_b, None)

    while len(bin_chunks) % 4 != 0:
        bin_chunks.append(0)

    v_count = int(positions.shape[0])
    i_count = int(indices_u32.shape[0])
    pos_min = [float(x) for x in positions.min(axis=0)]
    pos_max = [float(x) for x in positions.max(axis=0)]

    nodes: list[dict[str, Any]] = [
        {"name": "deskling_root", "children": [1, 2]},
        {"name": "deskling_body_mesh", "mesh": 0, "skin": 0},
        *bone_defs,
    ]
    joint_node_indices = list(range(2, 2 + len(bone_defs)))

    gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "Deskling True3D Mesh Builder v4.0"},
        "scene": 0,
        "scenes": [{"name": "Scene", "nodes": [0]}],
        "nodes": nodes,
        "skins": [
            {
                "name": "DesklingHumanoidSkin",
                "inverseBindMatrices": 6,
                "skeleton": 2,
                "joints": joint_node_indices,
            }
        ],
        "meshes": [
            {
                "name": "DesklingVolumetricCharacter",
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": 0,
                            "NORMAL": 1,
                            "TEXCOORD_0": 2,
                            "JOINTS_0": 3,
                            "WEIGHTS_0": 4,
                        },
                        "indices": 5,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": "DesklingFigurineMat",
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0.04,
                    "roughnessFactor": 0.68,
                },
                "doubleSided": False,
            }
        ],
        "textures": [{"sampler": 0, "source": 0}],
        "samplers": [
            {
                "magFilter": 9729,
                "minFilter": 9987,
                "wrapS": 33071,
                "wrapT": 33071,
            }
        ],
        "images": [{"bufferView": bv_img, "mimeType": "image/png"}],
        "accessors": [
            {
                "bufferView": bv_pos,
                "componentType": 5126,
                "count": v_count,
                "type": "VEC3",
                "min": pos_min,
                "max": pos_max,
            },
            {"bufferView": bv_nrm, "componentType": 5126, "count": v_count, "type": "VEC3"},
            {"bufferView": bv_uv, "componentType": 5126, "count": v_count, "type": "VEC2"},
            {"bufferView": bv_jnt, "componentType": 5123, "count": v_count, "type": "VEC4"},
            {"bufferView": bv_wgt, "componentType": 5126, "count": v_count, "type": "VEC4"},
            {"bufferView": bv_idx, "componentType": 5125, "count": i_count, "type": "SCALAR"},
            {
                "bufferView": bv_ibm,
                "componentType": 5126,
                "count": len(bone_defs),
                "type": "MAT4",
            },
        ],
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_chunks)}],
    }

    json_bytes = json.dumps(gltf, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunks)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    json_hdr = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_hdr = struct.pack("<II", len(bin_chunks), 0x004E4942)
    return header + json_hdr + json_bytes + bin_hdr + bytes(bin_chunks)


def build_volumetric_glb_from_image(
    source_image: QImage | Path,
    out_glb_path: Path,
    *,
    target_height: float = 1.48,
    grid_max_dim: int = 92,
    allow_depth_download: bool = True,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Reconstruct a true 3D watertight skinned ``.glb`` figurine from a cutout RGBA image.

    Returns metadata dict with ``vertices``, ``triangles``, ``depth_backend``,
    and ``depth_ratio``.
    """

    if isinstance(source_image, Path):
        qimg = QImage(str(source_image))
    else:
        qimg = source_image
    if qimg.isNull():
        raise ValueError("无法读取用于 3D 建模的图片。")

    if progress_cb:
        progress_cb("正在分析角色前景轮廓与 3D 深度信息…")

    rgba = _tight_crop_rgba(qimage_to_rgba_numpy(qimg))
    orig_h, orig_w = rgba.shape[:2]
    aspect = float(orig_w) / max(1.0, float(orig_h))

    # Resize texture to crisp, GPU-friendly panel size (max 512x768)
    tex_h = min(768, max(256, orig_h))
    tex_w = max(128, min(512, int(round(tex_h * aspect))))
    tex_rgba = cv2.resize(rgba, (tex_w, tex_h), interpolation=cv2.INTER_AREA)
    front_rgb = _inpaint_bleed_rgb(tex_rgba)
    alpha = tex_rgba[:, :, 3]

    if progress_cb:
        progress_cb("正在运行 AI 深度估计与 3D 体积雕刻…")
    ai_depth, depth_backend = estimate_depth_map(
        front_rgb,
        alpha,
        allow_download=allow_depth_download,
    )

    if progress_cb:
        progress_cb("正在合成背面纹理与 360° 封闭立体网格…")
    back_rgb = _synthesize_back_texture(front_rgb, alpha)
    atlas_png = _encode_atlas_png(front_rgb, back_rgb)

    # Determine sculpting grid resolution while preserving aspect ratio
    if tex_h >= tex_w:
        grid_h = max(36, int(grid_max_dim))
        grid_w = max(24, int(round(grid_h * aspect)))
    else:
        grid_w = max(36, int(grid_max_dim))
        grid_h = max(24, int(round(grid_w / max(0.2, aspect))))

    world_h = float(target_height)
    world_w = world_h * aspect

    occ, z_front, z_back = _compute_volumetric_heights(
        front_rgb,
        alpha,
        ai_depth,
        grid_h=grid_h,
        grid_w=grid_w,
        world_h=world_h,
    )

    # Build vertex tables for active foreground cells
    front_idx = np.full((grid_h, grid_w), -1, dtype=np.int32)
    back_idx = np.full((grid_h, grid_w), -1, dtype=np.int32)

    rs, cs = np.nonzero(occ)
    n_fg = int(rs.size)
    if n_fg < 4:
        raise ValueError("图片前景区域过小，无法构建 3D 模型。")

    u_grid = cs.astype(np.float32) / max(1.0, float(grid_w - 1))
    v_grid = rs.astype(np.float32) / max(1.0, float(grid_h - 1))
    x_pos = (u_grid - 0.5) * world_w
    y_pos = (1.0 - v_grid) * world_h
    zf = z_front[rs, cs]
    zb = z_back[rs, cs]

    front_pos = np.stack([x_pos, y_pos, zf], axis=1).astype(np.float32)
    back_pos = np.stack([x_pos, y_pos, zb], axis=1).astype(np.float32)

    # Dual-panel UV atlas: front in [0.002, 0.498], back in [0.502, 0.998]
    front_uv = np.stack([0.002 + u_grid * 0.496, v_grid], axis=1).astype(np.float32)
    back_uv = np.stack([0.502 + u_grid * 0.496, v_grid], axis=1).astype(np.float32)

    positions = np.concatenate([front_pos, back_pos], axis=0)
    uvs = np.concatenate([front_uv, back_uv], axis=0)

    front_idx[rs, cs] = np.arange(n_fg, dtype=np.int32)
    back_idx[rs, cs] = np.arange(n_fg, 2 * n_fg, dtype=np.int32)

    # Vectorized quad triangulation for front (+Z CCW) and back (-Z CCW)
    cell_ok = occ[:-1, :-1] & occ[1:, :-1] & occ[:-1, 1:] & occ[1:, 1:]
    qr, qc = np.nonzero(cell_ok)

    f00 = front_idx[qr, qc]
    f10 = front_idx[qr + 1, qc]
    f01 = front_idx[qr, qc + 1]
    f11 = front_idx[qr + 1, qc + 1]

    b00 = back_idx[qr, qc]
    b10 = back_idx[qr + 1, qc]
    b01 = back_idx[qr, qc + 1]
    b11 = back_idx[qr + 1, qc + 1]

    tri_chunks: list[np.ndarray] = [
        np.stack([f00, f10, f11], axis=1),
        np.stack([f00, f11, f01], axis=1),
        np.stack([b00, b11, b10], axis=1),
        np.stack([b00, b01, b11], axis=1),
    ]

    # Stitch outer silhouette rim between front & back shells for watertight 3D manifold
    # A cell edge is on the boundary iff it belongs to a valid quad on one side only.
    rim_tris: list[tuple[int, int, int]] = []
    # Top edge of quad (r, c): from (r, c+1) -> (r, c) looking outward +Y
    top_edge = cell_ok.copy()
    top_edge[1:, :] &= ~cell_ok[:-1, :]
    tr, tc = np.nonzero(top_edge)
    for r, c in zip(tr.tolist(), tc.tolist(), strict=True):
        fa, fb = int(front_idx[r, c + 1]), int(front_idx[r, c])
        ba, bb = int(back_idx[r, c + 1]), int(back_idx[r, c])
        rim_tris.append((fa, ba, bb))
        rim_tris.append((fa, bb, fb))

    # Bottom edge of quad (r, c): from (r+1, c) -> (r+1, c+1) looking outward -Y
    bot_edge = cell_ok.copy()
    bot_edge[:-1, :] &= ~cell_ok[1:, :]
    br, bc = np.nonzero(bot_edge)
    for r, c in zip(br.tolist(), bc.tolist(), strict=True):
        fa, fb = int(front_idx[r + 1, c]), int(front_idx[r + 1, c + 1])
        ba, bb = int(back_idx[r + 1, c]), int(back_idx[r + 1, c + 1])
        rim_tris.append((fa, ba, bb))
        rim_tris.append((fa, bb, fb))

    # Left edge of quad (r, c): from (r, c) -> (r+1, c) looking outward -X
    left_edge = cell_ok.copy()
    left_edge[:, 1:] &= ~cell_ok[:, :-1]
    lr, lc = np.nonzero(left_edge)
    for r, c in zip(lr.tolist(), lc.tolist(), strict=True):
        fa, fb = int(front_idx[r, c]), int(front_idx[r + 1, c])
        ba, bb = int(back_idx[r, c]), int(back_idx[r + 1, c])
        rim_tris.append((fa, ba, bb))
        rim_tris.append((fa, bb, fb))

    # Right edge of quad (r, c): from (r+1, c+1) -> (r, c+1) looking outward +X
    right_edge = cell_ok.copy()
    right_edge[:, :-1] &= ~cell_ok[:, 1:]
    rr, rc = np.nonzero(right_edge)
    for r, c in zip(rr.tolist(), rc.tolist(), strict=True):
        fa, fb = int(front_idx[r + 1, c + 1]), int(front_idx[r, c + 1])
        ba, bb = int(back_idx[r + 1, c + 1]), int(back_idx[r, c + 1])
        rim_tris.append((fa, ba, bb))
        rim_tris.append((fa, bb, fb))

    if rim_tris:
        tri_chunks.append(np.asarray(rim_tris, dtype=np.int32))

    indices_u32 = np.concatenate(tri_chunks, axis=0).reshape(-1).astype(np.uint32)
    if indices_u32.size < 12:
        raise ValueError("未能生成有效的 3D 三角网格，请换一张更清晰的角色图片。")

    if progress_cb:
        progress_cb("正在生成 3D 法线与人形骨骼蒙皮并导出 .glb…")
    normals = _compute_smooth_normals(positions, indices_u32)
    joints_u16, weights_f32, bone_defs, ibm = _compute_skinning_weights(positions, world_w, world_h)
    glb_bytes = _pack_skinned_glb(
        positions,
        normals,
        uvs,
        joints_u16,
        weights_f32,
        indices_u32,
        atlas_png,
        bone_defs,
        ibm,
    )

    out_glb_path = Path(out_glb_path)
    out_glb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_glb_path.with_suffix(".glb.tmp")
    tmp.write_bytes(glb_bytes)
    tmp.replace(out_glb_path)

    z_span = float(positions[:, 2].max() - positions[:, 2].min())
    return {
        "vertices": int(positions.shape[0]),
        "triangles": int(indices_u32.size // 3),
        "depth_backend": depth_backend,
        "depth_ratio": round(z_span / max(1e-4, world_h), 3),
        "bytes": len(glb_bytes),
    }
