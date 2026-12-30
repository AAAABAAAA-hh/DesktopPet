"""Dedicated regression tests for original character **星沫 (`xingmo`)**."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from petapp.config import load_characters
from petapp.paths import CHARACTERS_DIR

XINGMO_DIR = CHARACTERS_DIR / "xingmo"


def _read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF"
    assert version == 2
    assert total_len <= len(data)
    chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
    assert chunk_type == 0x4E4F534A  # "JSON"
    return json.loads(data[20 : 20 + chunk_len].decode("utf-8"))


def test_xingmo_registered_independently_without_deepseek_references() -> None:
    chars = load_characters(CHARACTERS_DIR)
    slugs = [c.slug for c in chars]
    assert "xingmo" in slugs and chars[0].slug == "xingmo"
    assert "yume_3d" in slugs
    assert "moli" in slugs
    assert "deepseek_whale_chibi" not in slugs

    xingmo = next(c for c in chars if c.slug == "xingmo")
    raw_text = (XINGMO_DIR / "config.json").read_text(encoding="utf-8")
    raw_cfg = json.loads(raw_text)
    assert raw_cfg.get("name") == "星沫"
    assert raw_cfg.get("render_mode") == "vrm3d"
    assert xingmo.category == "human"
    assert "deepseek" not in raw_text.lower()
    assert "大肥鱼" not in raw_text

    outfit_ids = {o["id"] for o in raw_cfg.get("outfits", [])}
    assert {"default", "midnight_star", "strawberry_milk", "mint_home"}.issubset(outfit_ids)

    acc_ids = {a["id"] for a in raw_cfg.get("exclusive_accessories", [])}
    assert {"star_beret", "cloud_halo"}.issubset(acc_ids)


def test_xingmo_assets_animations_and_accessories_present() -> None:
    for rel in (
        "model.vrm",
        "avatar.png",
        "body.png",
        "config.json",
        "accessories/star_beret.glb",
        "accessories/cloud_halo.glb",
    ):
        p = XINGMO_DIR / rel
        assert p.is_file() and p.stat().st_size > 100, f"Missing or empty asset: {p}"

    anim_dir = XINGMO_DIR / "animations"
    for name in (
        "idle.vrma",
        "star_cheer.vrma",
        "tail_fluff.vrma",
        "cloud_daydream.vrma",
        "pout_cute.vrma",
        "star_magic.vrma",
    ):
        p = anim_dir / name
        assert p.is_file() and p.stat().st_size > 500, f"Missing or empty animation: {p}"


def test_xingmo_vrm_rig_expressions_and_meshes() -> None:
    gltf = _read_glb_json(XINGMO_DIR / "model.vrm")
    exts = gltf.get("extensions", {})
    assert "VRM" in exts or "VRMC_vrm" in exts, "Missing VRM extension"

    vrm0 = exts["VRM"]
    human_bones = {b["bone"] for b in vrm0["humanoid"]["humanBones"]}
    assert len(human_bones) >= 46
    for req_bone in ("hips", "head", "leftEye", "rightEye", "leftHand", "rightHand"):
        assert req_bone in human_bones, f"Missing VRM0 bone: {req_bone}"

    blend_names = {g["presetName"] for g in vrm0["blendShapeMaster"]["blendShapeGroups"]}
    for expr in ("blink", "joy", "a", "i", "u", "e", "o"):
        assert expr in blend_names, f"Missing VRM0 blendshape: {expr}"

    all_names = {m.get("name", "") for m in gltf.get("meshes", [])} | {n.get("name", "") for n in gltf.get("nodes", [])}
    for req_name in (
        "Xingmo_FluffyTail",
        "Xingmo_TwinBuns",
        "Xingmo_StarClip",
        "Xingmo_Hoodie",
        "Xingmo_MiniSkirt",
        "Xingmo_Sneakers",
        "J_Tail_0",
        "J_Tail_5",
    ):
        assert any(req_name in nm for nm in all_names), f"Missing mesh/node: {req_name}"
    assert not any("DS_WhaleTail" in nm for nm in all_names), "Legacy whale tail must be removed"
