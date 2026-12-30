"""Mathematical automatic 8-bone skeletal skinning for arbitrary static 3D animal GLBs.

Converts any high-detail static glTF 2.0 ``.glb`` (e.g. 20,000-triangle PBR CC0
sculpted animals from Mint / Poly / Tripo) into a smoothly articulated
``SkinnedMesh`` ``.glb`` with 8 anatomical bones:

    ar_hips -> ar_spine -> ar_head
                        -> ar_leftFront  (left wing / flipper / front leg)
                        -> ar_rightFront (right wing / flipper / front leg)
            -> ar_leftBack  (left hind leg / webbed foot)
            -> ar_rightBack (right hind leg / webbed foot)
            -> ar_tail      (rear tail)

Zero species-specific ``if/elif`` geometry hacks: posture (biped upright bird/penguin
vs quadruped animal) and joint anchors are inferred directly from the mesh's 3D
bounding geometry, and vertex weights use smooth normalized Gaussian RBF falloff
so every sculpted mesh bends organically with zero seam tearing while keeping
100% of its original PBR textures and triangle detail intact.
"""

from __future__ import annotations

import json
import logging
import struct
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

_COMPONENT_DTYPES: dict[int, np.dtype[Any]] = {
    5120: np.dtype("<i1"),
    5121: np.dtype("<u1"),
    5122: np.dtype("<i2"),
    5123: np.dtype("<u2"),
    5125: np.dtype("<u4"),
    5126: np.dtype("<f4"),
}
_TYPE_COUNTS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


def _read_accessor_f32(gltf: dict[str, Any], bin_data: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    comp_dt = _COMPONENT_DTYPES[acc["componentType"]]
    n_comp = _TYPE_COUNTS[acc["type"]]
    count = int(acc["count"])
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    elem_bytes = comp_dt.itemsize * n_comp
    stride = int(bv.get("byteStride") or elem_bytes)

    if stride == elem_bytes:
        arr = np.frombuffer(bin_data, dtype=comp_dt, count=count * n_comp, offset=offset)
        return arr.reshape(count, n_comp).astype(np.float32)

    out = np.empty((count, n_comp), dtype=np.float32)
    for i in range(count):
        pos = offset + i * stride
        out[i] = np.frombuffer(bin_data, dtype=comp_dt, count=n_comp, offset=pos)
    return out


def _detect_forward_sign(verts: np.ndarray, bmin: np.ndarray, bmax: np.ndarray) -> float:
    """Detect whether the animal's head/front faces +Z (+1.0) or -Z (-1.0).

    Compares the average height of the front-third (+Z) vs rear-third (-Z)
    bounding slice: on almost all standing/sitting animals, the head raises the
    top silhouette on the front side.
    """

    span_z = max(1e-4, float(bmax[2] - bmin[2]))
    cz = 0.5 * float(bmin[2] + bmax[2])
    front_mask = verts[:, 2] > cz + span_z * 0.18
    back_mask = verts[:, 2] < cz - span_z * 0.18
    if int(np.count_nonzero(front_mask)) < 16 or int(np.count_nonzero(back_mask)) < 16:
        return 1.0
    front_top = float(np.percentile(verts[front_mask, 1], 92))
    back_top = float(np.percentile(verts[back_mask, 1], 92))
    return 1.0 if front_top >= back_top - 0.02 * float(bmax[1] - bmin[1]) else -1.0


def _build_joint_anchors(
    bmin: np.ndarray,
    bmax: np.ndarray,
    *,
    is_biped: bool,
    fwd: float,
) -> tuple[list[tuple[str, int, np.ndarray]], np.ndarray]:
    """Compute 8 anatomical joint world positions and Gaussian influence radii."""

    cx = 0.5 * float(bmin[0] + bmax[0])
    cz = 0.5 * float(bmin[2] + bmax[2])
    sx = max(0.05, float(bmax[0] - bmin[0]))
    sy = max(0.05, float(bmax[1] - bmin[1]))
    sz = max(0.05, float(bmax[2] - bmin[2]))
    y0 = float(bmin[1])

    if is_biped:
        # Upright birds / penguins: wings on sides, webbed feet at bottom, head on top
        hips = np.array([cx, y0 + sy * 0.34, cz], dtype=np.float32)
        spine = np.array([cx, y0 + sy * 0.54, cz], dtype=np.float32)
        head = np.array([cx, y0 + sy * 0.78, cz + fwd * sz * 0.08], dtype=np.float32)
        l_front = np.array([cx + sx * 0.38, y0 + sy * 0.52, cz], dtype=np.float32)
        r_front = np.array([cx - sx * 0.38, y0 + sy * 0.52, cz], dtype=np.float32)
        l_back = np.array([cx + sx * 0.18, y0 + sy * 0.10, cz + fwd * sz * 0.06], dtype=np.float32)
        r_back = np.array([cx - sx * 0.18, y0 + sy * 0.10, cz + fwd * sz * 0.06], dtype=np.float32)
        tail = np.array([cx, y0 + sy * 0.24, cz - fwd * sz * 0.38], dtype=np.float32)
        sigmas = np.array(
            [
                [sx * 0.38, sy * 0.26, sz * 0.36],  # hips
                [sx * 0.36, sy * 0.24, sz * 0.34],  # spine
                [sx * 0.36, sy * 0.22, sz * 0.36],  # head
                [sx * 0.22, sy * 0.24, sz * 0.28],  # left wing/flipper
                [sx * 0.22, sy * 0.24, sz * 0.28],  # right wing/flipper
                [sx * 0.20, sy * 0.14, sz * 0.26],  # left foot
                [sx * 0.20, sy * 0.14, sz * 0.26],  # right foot
                [sx * 0.26, sy * 0.20, sz * 0.26],  # tail
            ],
            dtype=np.float32,
        )
    else:
        # Quadruped animals (cat, panda, rabbit, bear, corgi, red panda, capybara, ...)
        hips = np.array([cx, y0 + sy * 0.44, cz - fwd * sz * 0.04], dtype=np.float32)
        spine = np.array([cx, y0 + sy * 0.54, cz + fwd * sz * 0.14], dtype=np.float32)
        head = np.array([cx, y0 + sy * 0.74, cz + fwd * sz * 0.34], dtype=np.float32)
        l_front = np.array([cx + sx * 0.24, y0 + sy * 0.24, cz + fwd * sz * 0.22], dtype=np.float32)
        r_front = np.array([cx - sx * 0.24, y0 + sy * 0.24, cz + fwd * sz * 0.22], dtype=np.float32)
        l_back = np.array([cx + sx * 0.24, y0 + sy * 0.24, cz - fwd * sz * 0.24], dtype=np.float32)
        r_back = np.array([cx - sx * 0.24, y0 + sy * 0.24, cz - fwd * sz * 0.24], dtype=np.float32)
        tail = np.array([cx, y0 + sy * 0.44, cz - fwd * sz * 0.44], dtype=np.float32)
        sigmas = np.array(
            [
                [sx * 0.42, sy * 0.28, sz * 0.30],  # hips
                [sx * 0.40, sy * 0.28, sz * 0.28],  # spine
                [sx * 0.38, sy * 0.26, sz * 0.26],  # head
                [sx * 0.24, sy * 0.24, sz * 0.22],  # front-left leg
                [sx * 0.24, sy * 0.24, sz * 0.22],  # front-right leg
                [sx * 0.24, sy * 0.24, sz * 0.22],  # back-left leg
                [sx * 0.24, sy * 0.24, sz * 0.22],  # back-right leg
                [sx * 0.26, sy * 0.26, sz * 0.22],  # tail
            ],
            dtype=np.float32,
        )

    # (name, parent_index_in_joint_list, world_pos)
    joints = [
        ("ar_hips", -1, hips),
        ("ar_spine", 0, spine),
        ("ar_head", 1, head),
        ("ar_leftFront", 1, l_front),
        ("ar_rightFront", 1, r_front),
        ("ar_leftBack", 0, l_back),
        ("ar_rightBack", 0, r_back),
        ("ar_tail", 0, tail),
    ]
    return joints, np.maximum(sigmas, 1e-3)


def _compute_skin_weights(
    verts: np.ndarray,
    joint_positions: np.ndarray,
    sigmas: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute smooth normalized top-4 bone indices & weights for every vertex."""

    # (N, 1, 3) - (1, J, 3) -> (N, J, 3)
    diff = (verts[:, None, :] - joint_positions[None, :, :]) / sigmas[None, :, :]
    dist2 = np.sum(diff * diff, axis=2)  # (N, J)
    raw_w = np.exp(-0.5 * np.minimum(dist2, 40.0)) + 1e-5

    # Keep top-4 influences per vertex and normalize to exact sum = 1.0
    top4 = np.argpartition(raw_w, -4, axis=1)[:, -4:]
    top4_w = np.take_along_axis(raw_w, top4, axis=1)
    order = np.argsort(-top4_w, axis=1)
    joints_u16 = np.take_along_axis(top4, order, axis=1).astype("<u2")
    weights_f32 = np.take_along_axis(top4_w, order, axis=1).astype("<f4")
    weights_f32 /= np.maximum(1e-7, weights_f32.sum(axis=1, keepdims=True))
    return joints_u16, weights_f32


def auto_rig_glb(
    in_glb_path: Path,
    out_glb_path: Path,
    *,
    force_biped: bool | None = None,
    prefer_blender: bool = False,
) -> dict[str, Any]:
    """Inject an 8-bone smooth skeletal skin into any static glTF 2.0 ``.glb``.

    If ``prefer_blender=True`` and a local Blender installation is found, tries
    Blender's industrial Biharmonic Heat-Map auto-skinning + mesh cleanup first,
    transparently falling back to the built-in zero-dependency NumPy RBF skinner
    if Blender is not installed or fails.

    If the input GLB already has native skeletal ``skins`` and ``animations``
    (e.g. Quaternius CC0 40-bone animated templates), copies it cleanly without
    overwriting its artist-authored rig.
    """

    if prefer_blender:
        try:
            from . import blender_engine

            if blender_engine.find_blender_executable() is not None:
                return blender_engine.rig_and_optimize_glb_with_blender(
                    in_glb_path,
                    out_glb_path,
                    force_biped=force_biped,
                )
        except Exception:
            log.warning("本机 Blender 自动蒙皮失败，已无缝回退内置零依赖蒙皮引擎。", exc_info=True)

    raw = Path(in_glb_path).read_bytes()
    if len(raw) < 28 or raw[:4] != b"glTF":
        raise ValueError(f"无效的 GLB 模型文件：{in_glb_path}")
    json_len, json_type = struct.unpack("<II", raw[12:20])
    if json_type != 0x4E4F534A:
        raise ValueError("GLB JSON 头损坏。")
    gltf: dict[str, Any] = json.loads(raw[20 : 20 + json_len].decode("utf-8"))

    # Preserve already-rigged animated GLBs untouched
    if gltf.get("skins") and gltf.get("animations"):
        out_glb_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_glb_path.with_suffix(".glb.tmp")
        tmp.write_bytes(raw)
        tmp.replace(out_glb_path)
        return {"rigged": "native", "bones": len(gltf["skins"][0].get("joints", [])), "bytes": len(raw)}

    bin_header_off = 20 + json_len
    if bin_header_off + 8 > len(raw):
        raise ValueError("GLB 缺少 BIN 数据块。")
    bin_len, bin_type = struct.unpack("<II", raw[bin_header_off : bin_header_off + 8])
    if bin_type != 0x004E4942:
        raise ValueError("GLB BIN 块格式无效。")
    bin_data = bytearray(raw[bin_header_off + 8 : bin_header_off + 8 + bin_len])

    meshes = gltf.get("meshes") or []
    if not meshes:
        raise ValueError("GLB 中没有可绑骨的网格。")

    # Gather all vertex positions to compute global bounds and facing direction
    all_verts_list: list[np.ndarray] = []
    prim_verts_cache: dict[tuple[int, int], np.ndarray] = {}
    for mi, mesh in enumerate(meshes):
        for pi, prim in enumerate(mesh.get("primitives") or []):
            attrs = prim.get("attributes") or {}
            if "POSITION" not in attrs:
                continue
            v = _read_accessor_f32(gltf, bytes(bin_data), int(attrs["POSITION"]))
            prim_verts_cache[(mi, pi)] = v
            all_verts_list.append(v)

    if not all_verts_list:
        raise ValueError("GLB 网格缺少顶点位置数据。")

    all_verts = np.concatenate(all_verts_list, axis=0)
    bmin = all_verts.min(axis=0)
    bmax = all_verts.max(axis=0)
    sx, sy, sz = float(bmax[0] - bmin[0]), float(bmax[1] - bmin[1]), float(bmax[2] - bmin[2])

    is_biped = bool(force_biped) if force_biped is not None else (sy > max(sx, sz) * 1.16)
    fwd = _detect_forward_sign(all_verts, bmin, bmax)

    joints_spec, sigmas = _build_joint_anchors(bmin, bmax, is_biped=is_biped, fwd=fwd)
    joint_world = np.stack([jp for _, _, jp in joints_spec], axis=0)

    buffer_views: list[dict[str, Any]] = gltf.setdefault("bufferViews", [])
    accessors: list[dict[str, Any]] = gltf.setdefault("accessors", [])

    def _append_bytes(payload: bytes, target: int | None = None) -> int:
        while len(bin_data) % 4 != 0:
            bin_data.append(0)
        off = len(bin_data)
        bin_data.extend(payload)
        bv: dict[str, Any] = {"buffer": 0, "byteOffset": off, "byteLength": len(payload)}
        if target is not None:
            bv["target"] = target
        idx = len(buffer_views)
        buffer_views.append(bv)
        return idx

    def _add_accessor(arr: np.ndarray, comp_type: int, acc_type: str, target: int | None) -> int:
        bv_idx = _append_bytes(np.ascontiguousarray(arr).tobytes(), target)
        acc: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": comp_type,
            "count": int(arr.shape[0]),
            "type": acc_type,
        }
        idx = len(accessors)
        accessors.append(acc)
        return idx

    # Inject JOINTS_0 & WEIGHTS_0 onto every mesh primitive
    for (mi, pi), v in prim_verts_cache.items():
        j_u16, w_f32 = _compute_skin_weights(v, joint_world, sigmas)
        acc_j = _add_accessor(j_u16, 5123, "VEC4", 34962)
        acc_w = _add_accessor(w_f32, 5126, "VEC4", 34962)
        prim = meshes[mi]["primitives"][pi]
        prim["attributes"]["JOINTS_0"] = acc_j
        prim["attributes"]["WEIGHTS_0"] = acc_w

    # Build inverseBindMatrices (column-major 4x4 translation(-joint_world))
    ibms = np.zeros((len(joints_spec), 16), dtype="<f4")
    for ji, (_, _, wp) in enumerate(joints_spec):
        m = np.eye(4, dtype=np.float32)
        m[0, 3] = -float(wp[0])
        m[1, 3] = -float(wp[1])
        m[2, 3] = -float(wp[2])
        ibms[ji] = m.T.reshape(16)  # glTF MAT4 is column-major
    acc_ibm = _add_accessor(ibms, 5126, "MAT4", None)

    while len(bin_data) % 4 != 0:
        bin_data.append(0)

    # Create skeletal bone nodes with local translations relative to parent bone
    nodes: list[dict[str, Any]] = gltf.setdefault("nodes", [])
    bone_node_indices: list[int] = []
    for name, parent_ji, wp in joints_spec:
        if parent_ji < 0:
            local_t = wp
        else:
            local_t = wp - joint_world[parent_ji]
        nd: dict[str, Any] = {
            "name": name,
            "translation": [round(float(local_t[0]), 6), round(float(local_t[1]), 6), round(float(local_t[2]), 6)],
        }
        node_idx = len(nodes)
        nodes.append(nd)
        bone_node_indices.append(node_idx)

    for ji, (_name, parent_ji, _wp) in enumerate(joints_spec):
        if parent_ji >= 0:
            p_node = nodes[bone_node_indices[parent_ji]]
            p_node.setdefault("children", []).append(bone_node_indices[ji])

    skins: list[dict[str, Any]] = gltf.setdefault("skins", [])
    skin_idx = len(skins)
    skins.append(
        {
            "name": "DesklingAutoRigSkin",
            "inverseBindMatrices": acc_ibm,
            "skeleton": bone_node_indices[0],
            "joints": bone_node_indices,
        }
    )

    # Attach skin to every mesh node and group everything under a clean root
    scene_idx = int(gltf.get("scene", 0))
    scenes = gltf.setdefault("scenes", [{"nodes": []}])
    orig_roots = list(scenes[scene_idx].get("nodes") or [])

    for nd in nodes:
        if "mesh" in nd and "skin" not in nd:
            nd["skin"] = skin_idx
            # Clear local TRS on skinned mesh node if identity-equivalent or keep clean
            # (glTF 2.0 ignores skinned node transform when skin is bound)

    marker_children = list(orig_roots) + [bone_node_indices[0]]
    if is_biped:
        biped_idx = len(nodes)
        nodes.append({"name": "deskling_autorig_biped"})
        marker_children.append(biped_idx)
    if fwd < 0:
        flip_idx = len(nodes)
        nodes.append({"name": "deskling_autorig_flip_z"})
        marker_children.append(flip_idx)

    root_node: dict[str, Any] = {
        "name": "deskling_autorig_root",
        "children": marker_children,
    }
    if fwd < 0:
        # Rotate 180 deg around Y so the animal faces +Z (toward the camera) cleanly!
        root_node["rotation"] = [0.0, 1.0, 0.0, 0.0]
    root_idx = len(nodes)
    nodes.append(root_node)
    scenes[scene_idx]["nodes"] = [root_idx]

    gltf["buffers"][0]["byteLength"] = len(bin_data)
    new_json = json.dumps(gltf, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    while len(new_json) % 4 != 0:
        new_json += b" "

    total_len = 12 + 8 + len(new_json) + 8 + len(bin_data)
    out_glb = (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(new_json), 0x4E4F534A)
        + new_json
        + struct.pack("<II", len(bin_data), 0x004E4942)
        + bytes(bin_data)
    )
    out_glb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_glb_path.with_suffix(".glb.tmp")
    tmp.write_bytes(out_glb)
    tmp.replace(out_glb_path)

    return {
        "rigged": "auto_8bone_skin",
        "bones": len(bone_node_indices),
        "is_biped": is_biped,
        "vertices": int(all_verts.shape[0]),
        "bytes": len(out_glb),
    }
