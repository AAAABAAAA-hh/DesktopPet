"""Optional industrial-grade Blender headless rigging & mesh optimization engine.

Automatically discovers an installed Blender executable on the user's PC (Steam
library ``steamapps/common/Blender``, official ``Blender Foundation`` folder,
``PATH``, or ``DESKLING_BLENDER_PATH``) and runs ``blender --background --python``
to perform:

1. Mesh cleanup (merge duplicate vertices, recalculate outward normals, smooth
   shading, normalize ground pivot & ``+Z`` forward facing).
2. Industrial 8-bone Armature creation + Blender's native Biharmonic Heat-Map
   Automatic Weights (``bpy.ops.object.parent_set(type='ARMATURE_AUTO')``), with
   clean fallback to Envelope Weights for non-manifold web meshes.
3. Clean glTF 2.0 ``.glb`` export preserving 100% of original PBR textures and
   compatible with Deskling's Three.js ``_updateAutoRiggedGLB`` controller.

When Blender is not installed on a machine, callers transparently fall back to
Deskling's built-in zero-dependency NumPy ``auto_rigger.py`` so portability is
never broken.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_CACHED_BLENDER_PATH: Path | None = None
_CACHED_BLENDER_CHECKED = False


def _steam_library_roots() -> list[Path]:
    """Return candidate Steam library folders by inspecting registry & libraryfolders.vdf."""

    roots: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).lower()
        if key not in seen and p.is_dir():
            seen.add(key)
            roots.append(p)

    # 1. Windows Registry HKCU\Software\Valve\Steam
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam_path, _ = winreg.QueryValueEx(key, "SteamPath")
                if steam_path:
                    _add(Path(str(steam_path)))
        except OSError:
            pass

    # 2. Common Steam install paths
    for cand in (
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
        Path(r"D:\Steam"),
        Path(r"D:\SteamLibrary"),
        Path(r"E:\Steam"),
        Path(r"E:\SteamLibrary"),
    ):
        _add(cand)

    # 3. Parse steamapps/libraryfolders.vdf inside discovered Steam roots
    extra: list[Path] = []
    for root in list(roots):
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if not vdf.is_file():
            continue
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                raw = match.group(1).replace("\\\\", "\\")
                extra.append(Path(raw))
        except OSError:
            continue
    for p in extra:
        _add(p)
    return roots


def find_blender_executable(*, refresh: bool = False) -> Path | None:
    """Locate ``blender.exe`` (or ``blender``) if installed on this machine."""

    global _CACHED_BLENDER_PATH, _CACHED_BLENDER_CHECKED
    if _CACHED_BLENDER_CHECKED and not refresh:
        return _CACHED_BLENDER_PATH

    candidates: list[Path] = []

    env_path = os.environ.get("DESKLING_BLENDER_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))

    on_path = shutil.which("blender")
    if on_path:
        candidates.append(Path(on_path))

    exe_name = "blender.exe" if sys.platform == "win32" else "blender"

    # Official Windows Blender Foundation directories (newest version first)
    if sys.platform == "win32":
        for base in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Blender Foundation",
        ):
            if base.is_dir():
                subdirs = sorted(base.glob("Blender*"), reverse=True)
                for sub in subdirs:
                    candidates.append(sub / exe_name)

        # Steam Blender (AppID 365670)
        for lib in _steam_library_roots():
            candidates.append(lib / "steamapps" / "common" / "Blender" / exe_name)
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Blender.app/Contents/MacOS/Blender"))
    else:
        for linux_cand in (
            Path("/usr/bin/blender"),
            Path("/usr/local/bin/blender"),
            Path("/snap/bin/blender"),
        ):
            candidates.append(linux_cand)

    found: Path | None = None
    for cand in candidates:
        try:
            if cand.is_file():
                found = cand.resolve()
                break
        except OSError:
            continue

    _CACHED_BLENDER_PATH = found
    _CACHED_BLENDER_CHECKED = True
    return found


def get_blender_version(blender_exe: Path | None = None) -> str | None:
    """Return a short Blender version string (e.g. ``'Blender 4.3.2'``) or ``None``."""

    exe = blender_exe or find_blender_executable()
    if exe is None or not exe.is_file():
        return None
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=flags,
            check=False,
        )
        first_line = (proc.stdout or "").strip().splitlines()[0] if proc.stdout else ""
        return first_line.strip() or None
    except Exception:
        return None


# Embedded Blender Python (bpy) worker script for industrial 8-bone heat-map rigging + mesh cleanup
_BLENDER_AUTORIG_SCRIPT = r'''
import json
import math
import sys
import bpy
from mathutils import Vector

argv = sys.argv
args = argv[argv.index("--") + 1:] if "--" in argv else []
if len(args) < 3:
    raise SystemExit("Usage: -- <in_glb> <out_glb> <force_biped:-1|0|1>")

in_glb, out_glb, biped_arg = args[0], args[1], int(args[2])

# 1. Start from an empty scene
bpy.ops.wm.read_factory_settings(use_empty=True)

# 2. Import GLB
bpy.ops.import_scene.gltf(filepath=in_glb)

mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if not mesh_objs:
    raise SystemExit("No mesh objects found in input GLB")

# Keep existing native animated rigs untouched
existing_armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
if existing_armatures and len(bpy.data.actions) > 0:
    bpy.ops.export_scene.gltf(
        filepath=out_glb,
        export_format="GLB",
        export_animations=True,
        export_skins=True,
    )
    print("DESKLING_BLENDER_RESULT:" + json.dumps({"rigged": "native", "bones": len(existing_armatures[0].data.bones)}))
    raise SystemExit(0)

# 3. Join meshes if multiple, apply transforms, clean topology & smooth shading
bpy.ops.object.select_all(action="DESELECT")
for obj in mesh_objs:
    obj.select_set(True)
bpy.context.view_layer.objects.active = mesh_objs[0]
if len(mesh_objs) > 1:
    bpy.ops.object.join()
mesh_obj = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

# Light non-destructive cleanup: smooth shading & outward normals
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
try:
    bpy.ops.mesh.remove_doubles(threshold=1e-5)
except Exception:
    pass
try:
    bpy.ops.mesh.normals_make_consistent(inside=False)
except Exception:
    pass
bpy.ops.object.mode_set(mode="OBJECT")
try:
    bpy.ops.object.shade_smooth()
except Exception:
    pass

# 4. Inspect world bounding box (Blender is Z-up; glTF export converts Y-up automatically!)
# Note: In Blender after glTF import, +Y is glTF -Z, -Y is glTF +Z (front!), +Z is glTF +Y (up!), +X is glTF +X!
coords = [mesh_obj.matrix_world @ v.co for v in mesh_obj.data.vertices]
xs = [c.x for c in coords]
ys = [c.y for c in coords]
zs = [c.z for c in coords]
min_x, max_x = min(xs), max(xs)
min_y, max_y = min(ys), max(ys)
min_z, max_z = min(zs), max(zs)

sx = max(0.05, max_x - min_x)
sy = max(0.05, max_y - min_y)  # depth in Blender (maps to glTF Z)
sz = max(0.05, max_z - min_z)  # height in Blender (maps to glTF Y)
cx = 0.5 * (min_x + max_x)
cy = 0.5 * (min_y + max_y)

# Center X/Y and seat feet cleanly on Z=0
mesh_obj.location.x -= cx
mesh_obj.location.y -= cy
mesh_obj.location.z -= min_z
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

# Recompute normalized bounds (cx=0, cy=0, min_z=0, max_z=sz)
coords = [mesh_obj.matrix_world @ v.co for v in mesh_obj.data.vertices]
# Detect front facing sign along Blender Y (-Y maps to glTF +Z front!)
neg_y_zs = sorted(c.z for c in coords if c.y < -sy * 0.18)
pos_y_zs = sorted(c.z for c in coords if c.y > sy * 0.18)
fwd_bl_y = -1.0  # -Y in Blender == +Z in glTF (facing camera)
if len(neg_y_zs) >= 16 and len(pos_y_zs) >= 16:
    front_top = neg_y_zs[int(len(neg_y_zs) * 0.92)]
    back_top = pos_y_zs[int(len(pos_y_zs) * 0.92)]
    if back_top > front_top + 0.03 * sz:
        # Rotate 180 deg around Z so the head faces Blender -Y (glTF +Z)
        mesh_obj.rotation_euler.z = math.pi
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

is_biped = bool(biped_arg == 1) if biped_arg in (0, 1) else (sz > max(sx, sy) * 1.16)

# 5. Build 8 anatomical bones in Blender Z-up space (front = -Y, up = +Z)
arm_data = bpy.data.armatures.new("DesklingAutoRigArmature")
arm_obj = bpy.data.objects.new("DesklingAutoRigArmature", arm_data)
bpy.context.scene.collection.objects.link(arm_obj)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")

eb = arm_data.edit_bones

def add_bone(name, head_pt, tail_pt, parent_name=None):
    b = eb.new(name)
    b.head = Vector(head_pt)
    t = Vector(tail_pt)
    if (t - b.head).length < 0.02:
        t = b.head + Vector((0.0, 0.0, 0.08))
    b.tail = t
    if parent_name:
        b.parent = eb[parent_name]
    return b

if is_biped:
    add_bone("ar_hips", (0.0, 0.0, sz * 0.34), (0.0, 0.0, sz * 0.52))
    add_bone("ar_spine", (0.0, 0.0, sz * 0.52), (0.0, fwd_bl_y * sy * 0.05, sz * 0.74), "ar_hips")
    add_bone("ar_head", (0.0, fwd_bl_y * sy * 0.06, sz * 0.75), (0.0, fwd_bl_y * sy * 0.14, sz * 0.95), "ar_spine")
    add_bone("ar_leftFront", (sx * 0.34, 0.0, sz * 0.58), (sx * 0.48, 0.0, sz * 0.34), "ar_spine")
    add_bone("ar_rightFront", (-sx * 0.34, 0.0, sz * 0.58), (-sx * 0.48, 0.0, sz * 0.34), "ar_spine")
    add_bone("ar_leftBack", (sx * 0.16, fwd_bl_y * sy * 0.04, sz * 0.18), (sx * 0.18, fwd_bl_y * sy * 0.12, sz * 0.02), "ar_hips")
    add_bone("ar_rightBack", (-sx * 0.16, fwd_bl_y * sy * 0.04, sz * 0.18), (-sx * 0.18, fwd_bl_y * sy * 0.12, sz * 0.02), "ar_hips")
    add_bone("ar_tail", (0.0, -fwd_bl_y * sy * 0.24, sz * 0.26), (0.0, -fwd_bl_y * sy * 0.48, sz * 0.12), "ar_hips")
else:
    add_bone("ar_hips", (0.0, -fwd_bl_y * sy * 0.06, sz * 0.46), (0.0, fwd_bl_y * sy * 0.14, sz * 0.52))
    add_bone("ar_spine", (0.0, fwd_bl_y * sy * 0.14, sz * 0.52), (0.0, fwd_bl_y * sy * 0.30, sz * 0.68), "ar_hips")
    add_bone("ar_head", (0.0, fwd_bl_y * sy * 0.30, sz * 0.70), (0.0, fwd_bl_y * sy * 0.46, sz * 0.88), "ar_spine")
    add_bone("ar_leftFront", (sx * 0.22, fwd_bl_y * sy * 0.22, sz * 0.36), (sx * 0.22, fwd_bl_y * sy * 0.24, sz * 0.04), "ar_spine")
    add_bone("ar_rightFront", (-sx * 0.22, fwd_bl_y * sy * 0.22, sz * 0.36), (-sx * 0.22, fwd_bl_y * sy * 0.24, sz * 0.04), "ar_spine")
    add_bone("ar_leftBack", (sx * 0.22, -fwd_bl_y * sy * 0.24, sz * 0.36), (sx * 0.22, -fwd_bl_y * sy * 0.24, sz * 0.04), "ar_hips")
    add_bone("ar_rightBack", (-sx * 0.22, -fwd_bl_y * sy * 0.24, sz * 0.36), (-sx * 0.22, -fwd_bl_y * sy * 0.24, sz * 0.04), "ar_hips")
    add_bone("ar_tail", (0.0, -fwd_bl_y * sy * 0.34, sz * 0.44), (0.0, -fwd_bl_y * sy * 0.52, sz * 0.52), "ar_hips")

bpy.ops.object.mode_set(mode="OBJECT")

# 6. Bind mesh to Armature using Blender's Biharmonic Heat-Map Automatic Weights!
bpy.ops.object.select_all(action="DESELECT")
mesh_obj.select_set(True)
arm_obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj

rig_method = "blender_heatmap_8bone"
try:
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    # Verify non-zero weights actually got assigned (heat solver can skip open/non-manifold meshes)
    has_weights = any(len(v.groups) > 0 for v in mesh_obj.data.vertices[:min(256, len(mesh_obj.data.vertices))])
    if not has_weights:
        raise RuntimeError("Heat-map produced empty weights; falling back to envelope")
except Exception:
    rig_method = "blender_envelope_8bone"
    bpy.ops.object.parent_set(type="ARMATURE_ENVELOPE")

# Add Deskling marker empties so Three.js recognizes our 8-bone auto-rig immediately
root_marker = bpy.data.objects.new("deskling_autorig_root", None)
bpy.context.scene.collection.objects.link(root_marker)
arm_obj.parent = root_marker
if is_biped:
    biped_marker = bpy.data.objects.new("deskling_autorig_biped", None)
    bpy.context.scene.collection.objects.link(biped_marker)
    biped_marker.parent = root_marker

# 7. Export clean glTF 2.0 .glb preserving PBR textures & skinning
bpy.ops.export_scene.gltf(
    filepath=out_glb,
    export_format="GLB",
    export_skins=True,
    export_all_influences=False,
    export_materials="EXPORT",
    export_yup=True,
)

result = {
    "rigged": rig_method,
    "bones": len(arm_obj.data.bones),
    "is_biped": is_biped,
    "vertices": len(mesh_obj.data.vertices),
}
print("DESKLING_BLENDER_RESULT:" + json.dumps(result))
'''


def rig_and_optimize_glb_with_blender(
    in_glb_path: Path,
    out_glb_path: Path,
    *,
    force_biped: bool | None = None,
    blender_exe: Path | None = None,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Run headless Blender to clean, smooth, and heat-map-rig any ``.glb`` model."""

    exe = blender_exe or find_blender_executable()
    if exe is None or not exe.is_file():
        raise FileNotFoundError("未检测到本机 Blender 可执行文件。")

    src = Path(in_glb_path).resolve()
    dst = Path(out_glb_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = dst.with_suffix(".blender.tmp.glb")

    biped_flag = "-1" if force_biped is None else ("1" if force_biped else "0")

    with tempfile.TemporaryDirectory(prefix="deskling_bpy_") as tmpdir:
        script_path = Path(tmpdir) / "deskling_autorig.py"
        script_path.write_text(_BLENDER_AUTORIG_SCRIPT, encoding="utf-8")

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            proc = subprocess.run(
                [
                    str(exe),
                    "--background",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(script_path),
                    "--",
                    str(src),
                    str(tmp_out),
                    biped_flag,
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=flags,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            tmp_out.unlink(missing_ok=True)
            raise RuntimeError("Blender 后台绑骨超时（>90s）。") from exc

        if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.read_bytes()[:4] != b"glTF":
            tmp_out.unlink(missing_ok=True)
            err_tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-500:]
            raise RuntimeError(f"Blender 后台建模/绑骨失败 (code={proc.returncode}): {err_tail}")

        tmp_out.replace(dst)

    meta: dict[str, Any] = {"rigged": "blender_heatmap_8bone", "bones": 8, "bytes": dst.stat().st_size}
    for line in (proc.stdout or "").splitlines():
        if line.startswith("DESKLING_BLENDER_RESULT:"):
            import json

            try:
                parsed = json.loads(line.split("DESKLING_BLENDER_RESULT:", 1)[1])
                if isinstance(parsed, dict):
                    meta.update(parsed)
                    meta["bytes"] = dst.stat().st_size
            except Exception:
                pass
            break
    return meta
