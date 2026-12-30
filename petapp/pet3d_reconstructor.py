"""Data-driven high-detail 3D animal (.glb) reconstructor (zero species if/elif!).

Replaces primitive ellipsoid stacking with a clean two-stage pipeline:
1. Semantic lookup via ``animal_catalog.resolve_animal_model()`` across bundled
   Quaternius 40-bone animated CC0 templates (Shiba / Husky / Fox) and 946
   artist-sculpted 20,000-triangle PBR CC0 animal models (King Penguin, Scarlet
   Macaw, Giant Panda, Red Panda, Brown Bear, Polar Bear, Rabbit, Tabby Cat,
   Corgi, Golden Retriever, Hamster, Owl, Duck, Capybara, Koala, ...).
2. Automatic skeletal rigging via ``auto_rigger.auto_rig_glb()`` (8-bone smooth
   Gaussian-weighted glTF 2.0 ``SkinnedMesh``) for static PBR models, or direct
   photo-driven material recoloring for natively animated 40-bone templates.
"""

from __future__ import annotations

import json
import logging
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PyQt6.QtGui import QImage

from . import animal_catalog, auto_rigger, paths
from .image_utils import qimage_to_rgba_numpy

log = logging.getLogger(__name__)

TEMPLATES_DIR = paths.ASSETS_DIR / "templates"


@dataclass(frozen=True)
class QuadrupedPalette:
    """Extracted animal coat palette & markings from an animal photo."""

    primary_rgb: tuple[int, int, int]
    stripe_rgb: tuple[int, int, int]
    belly_rgb: tuple[int, int, int]
    eye_rgb: tuple[int, int, int]
    nose_rgb: tuple[int, int, int]
    ear_inner_rgb: tuple[int, int, int]
    has_stripes: bool
    species: str
    secondary_rgb: tuple[int, int, int] = (232, 226, 216)
    breed_variant: str = ""


def _lift_pleasant_fur(rgb: tuple[int, int, int], *, min_luma: float = 115.0) -> tuple[int, int, int]:
    """Ensure extracted coat tones stay studio-lit rather than muddy charcoal."""

    luma = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    if luma >= min_luma:
        return rgb
    scale = min(2.4, min_luma / max(24.0, luma))
    return (
        min(238, int(round(rgb[0] * scale + 12))),
        min(234, int(round(rgb[1] * scale + 10))),
        min(228, int(round(rgb[2] * scale + 8))),
    )


def analyze_pet_photo(
    image: QImage,
    *,
    species_hint: str = "auto",
    breed_variant: str = "",
) -> QuadrupedPalette:
    """Extract primary coat, accent, belly, and eye colors from an animal photo."""

    rgba = qimage_to_rgba_numpy(image)
    alpha = rgba[:, :, 3]
    rgb = rgba[:, :, :3]
    fg = alpha > 100
    if int(np.count_nonzero(fg)) < 64 or int(alpha.min()) > 240:
        h_a, w_a = alpha.shape
        fg = np.zeros(alpha.shape, dtype=bool)
        fg[int(h_a * 0.16) : int(h_a * 0.88), int(w_a * 0.22) : int(w_a * 0.78)] = True

    ys, xs = np.nonzero(fg)
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    bh = max(32, y1 - y0)
    bw = max(32, x1 - x0)

    pts = rgb[fg].reshape(-1, 3).astype(np.float32)
    if pts.shape[0] > 2400:
        pts = pts[:: max(1, pts.shape[0] // 2400)]

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 16, 1.0)
    k = min(4, max(1, pts.shape[0] // 30))
    _c, _labels, centers = cv2.kmeans(pts, k, np.empty(0, dtype=np.int32), criteria, 2, cv2.KMEANS_PP_CENTERS)
    lumas = 0.299 * centers[:, 0] + 0.587 * centers[:, 1] + 0.114 * centers[:, 2]
    order = np.argsort(lumas)

    mid_idx = int(order[min(len(order) - 1, max(0, len(order) // 2))])
    p_arr = np.clip(centers[mid_idx], 32, 244).astype(int)
    d_arr = np.clip(centers[order[0]], 20, 210).astype(int)
    b_arr = np.clip(centers[order[-1]], 55, 252).astype(int)

    primary_raw = (int(p_arr[0]), int(p_arr[1]), int(p_arr[2]))
    primary = _lift_pleasant_fur(primary_raw, min_luma=126.0)
    darkest = (int(d_arr[0]), int(d_arr[1]), int(d_arr[2]))
    brightest = (int(b_arr[0]), int(b_arr[1]), int(b_arr[2]))

    sats = centers.max(axis=1) - centers.min(axis=1)
    dists = np.linalg.norm(centers - np.array(primary_raw, dtype=np.float32), axis=1)
    sec_scores = sats * 0.75 + dists * 0.55
    sec_scores[mid_idx] = -1.0
    sec_idx = int(np.argmax(sec_scores)) if k >= 2 else mid_idx
    s_arr = np.clip(centers[sec_idx], 28, 250).astype(int)
    secondary = _lift_pleasant_fur((int(s_arr[0]), int(s_arr[1]), int(s_arr[2])), min_luma=95.0)

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    stripe_energy = float(np.std(lap[fg])) if int(np.count_nonzero(fg)) > 32 else 0.0
    luma_spread = float(lumas[order[-1]] - lumas[order[0]]) if k >= 2 else 0.0
    has_stripes = stripe_energy > 14.0 and luma_spread > 40.0

    head_sub = rgb[y0 + int(bh * 0.12) : y0 + int(bh * 0.42), x0 + int(bw * 0.20) : x0 + int(bw * 0.80)]
    eye_rgb: tuple[int, int, int] = (128, 198, 118) if species_hint != "dog" else (64, 46, 36)
    if head_sub.size > 60:
        hp = head_sub.reshape(-1, 3).astype(np.float32)
        sat = hp.max(axis=1) - hp.min(axis=1)
        greenish = (hp[:, 1] > hp[:, 0] + 8) & (hp[:, 1] > hp[:, 2] + 6) & (sat > 22)
        amber = (hp[:, 0] > 140) & (hp[:, 1] > 95) & (hp[:, 2] < 85) & (sat > 42)
        if int(np.count_nonzero(greenish)) >= 10:
            med = np.median(hp[greenish], axis=0)
            eye_rgb = (min(220, int(med[0] * 1.1)), min(240, int(med[1] * 1.25)), min(210, int(med[2] * 1.1)))
        elif int(np.count_nonzero(amber)) >= 10:
            med = np.median(hp[amber], axis=0)
            eye_rgb = (min(245, int(med[0] * 1.15)), min(215, int(med[1] * 1.15)), int(med[2]))

    known_species = {"cat", "dog", "fox", "penguin", "rabbit", "panda", "bear", "bird", "animal"}
    if species_hint in known_species:
        species = species_hint
    else:
        warm_dog = primary[0] > primary[2] + 45 and primary[0] >= 145 and brightest[0] > 205 and bw >= bh * 0.88
        species = "dog" if warm_dog else "cat"

    nose_rgb = (242, 146, 152) if species in {"cat", "rabbit"} else (42, 34, 34)
    ear_inner_rgb = (248, 186, 196) if species in {"cat", "rabbit"} else (228, 178, 162)
    belly_rgb = (
        min(252, max(232, brightest[0])),
        min(248, max(226, brightest[1])),
        min(244, max(216, brightest[2])),
    )
    stripe_rgb = (
        max(42, min(darkest[0] + 22, int(primary[0] * 0.56))),
        max(36, min(darkest[1] + 18, int(primary[1] * 0.54))),
        max(30, min(darkest[2] + 14, int(primary[2] * 0.50))),
    )

    return QuadrupedPalette(
        primary_rgb=primary,
        stripe_rgb=stripe_rgb,
        belly_rgb=belly_rgb,
        eye_rgb=eye_rgb,
        nose_rgb=nose_rgb,
        ear_inner_rgb=ear_inner_rgb,
        has_stripes=has_stripes,
        species=species,
        secondary_rgb=secondary,
        breed_variant=breed_variant,
    )


def _srgb_factor(rgb_t: tuple[int, int, int]) -> list[float]:
    return [round((c / 255.0) ** 2.2, 4) for c in rgb_t] + [1.0]


def _recolor_artist_animal_glb(template_path: Path, palette: QuadrupedPalette, out_glb_path: Path) -> dict[str, Any]:
    """Recolor a natively animated Quaternius CC0 animal template (40 bones, 12 clips)."""

    raw = template_path.read_bytes()
    if len(raw) < 28 or raw[:4] != b"glTF":
        raise ValueError("动物 3D 素体模板文件无效。")
    json_len, json_type = struct.unpack("<II", raw[12:20])
    if json_type != 0x4E4F534A:
        raise ValueError("动物 3D 素体 JSON 块无效。")
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    bin_rest = raw[20 + json_len :]

    for mat in gltf.get("materials", []):
        name = str(mat.get("name") or "").lower()
        pbr = mat.setdefault("pbrMetallicRoughness", {})
        if name in {"main", "material.001"}:
            pbr["baseColorFactor"] = _srgb_factor(palette.primary_rgb)
            pbr["roughnessFactor"] = 0.78
        elif name == "material":
            pbr["baseColorFactor"] = _srgb_factor(palette.stripe_rgb)
            pbr["roughnessFactor"] = 0.80
        elif name in {"main_light", "grey", "material.003"}:
            pbr["baseColorFactor"] = _srgb_factor(palette.belly_rgb)
            pbr["roughnessFactor"] = 0.82
        elif name in {"black", "material.006"}:
            pbr["baseColorFactor"] = _srgb_factor(palette.nose_rgb)
        elif name in {"eyes_pupil", "eyes"}:
            pbr["baseColorFactor"] = _srgb_factor(palette.eye_rgb)

    new_json = json.dumps(gltf, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    while len(new_json) % 4 != 0:
        new_json += b" "

    total_len = 12 + 8 + len(new_json) + len(bin_rest)
    out_bytes = (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(new_json), 0x4E4F534A)
        + new_json
        + bin_rest
    )
    out_glb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_glb_path.with_suffix(".glb.tmp")
    tmp.write_bytes(out_bytes)
    tmp.replace(out_glb_path)
    return {
        "mode": "reconstruct_pet3d",
        "template": template_path.name,
        "species": palette.species,
        "subtype": palette.breed_variant or template_path.stem,
        "has_stripes": palette.has_stripes,
        "primary_rgb": list(palette.primary_rgb),
        "eye_rgb": list(palette.eye_rgb),
        "bytes": len(out_bytes),
    }


def infer_species_hint(*texts: str) -> str:
    """Infer an animal kind from character name or source filename when explicit."""

    from . import subject_classifier

    kind = subject_classifier.infer_kind_from_text(*texts)
    return kind if kind is not None else "auto"


def detect_subject_kind(
    source_path: str | Path | None = None,
    image: QImage | None = None,
) -> str:
    """Classify an imported photo as ``'human'`` or a supported 3D animal species."""

    from . import subject_classifier

    return subject_classifier.classify_subject(image, source_path=source_path).kind


def reconstruct_quadruped_glb(
    source_image: QImage | Path,
    out_glb_path: Path,
    *,
    species_hint: str = "auto",
    breed_variant: str = "",
    semantic_label: str = "",
    allow_download: bool = True,
    use_blender_rig: bool = False,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build a high-detail rigged 3D animal ``.glb`` via data-driven catalog + auto-skinning."""

    qimg = QImage(str(source_image)) if isinstance(source_image, Path) else source_image
    if qimg.isNull():
        raise ValueError("无法读取用于 3D 萌宠建模的图片。")

    if progress_cb:
        progress_cb("正在分析动物语义类别与毛色特征…")
    palette = analyze_pet_photo(qimg, species_hint=species_hint, breed_variant=breed_variant)
    out = Path(out_glb_path)

    query_label = semantic_label.strip() or breed_variant.strip() or palette.species
    if progress_cb:
        progress_cb(f"正在从 1,100+ 高精 CC0 3D 动物库中匹配「{query_label}」…")
    resolved = animal_catalog.resolve_animal_model(
        query_label,
        kind=palette.species,
        breed_variant=breed_variant,
        allow_download=allow_download,
    )
    if resolved is None:
        raise ValueError("未找到可用的 3D 动物模型资产，请检查 assets/templates/ 目录。")

    if resolved.is_native_animated:
        if progress_cb:
            progress_cb(f"正在基于 40 骨动画素体 {resolved.path.name} 定制毛色与瞳色…")
        return _recolor_artist_animal_glb(resolved.path, palette, out)

    if progress_cb:
        engine_hint = "本机 Blender 热图蒙皮" if use_blender_rig else "内置自动骨骼蒙皮"
        progress_cb(f"正在为 20,000 面高精 3D 模型「{resolved.name}」执行{engine_hint}…")
    rig_info = auto_rigger.auto_rig_glb(
        resolved.path,
        out,
        force_biped=resolved.is_biped,
        prefer_blender=use_blender_rig,
    )
    return {
        "mode": "reconstruct_pet3d",
        "template": resolved.slug,
        "model_name": resolved.name,
        "species": palette.species,
        "subtype": breed_variant or resolved.slug,
        "source": resolved.source,
        "rig": rig_info.get("rigged", "auto_8bone_skin"),
        "bones": rig_info.get("bones", 8),
        "vertices": rig_info.get("vertices", 0),
        "primary_rgb": list(palette.primary_rgb),
        "eye_rgb": list(palette.eye_rgb),
        "bytes": rig_info.get("bytes", out.stat().st_size),
    }
