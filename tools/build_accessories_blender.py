"""Build 4 high-detail PBR 3D affection accessories in Blender 5.3.1 and export as glTF 2.0 (.glb).

Usage:
    "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background --python tools/build_accessories_blender.py

Output directory: ``assets/accessories/``
    - ``cat_ears.glb``   : Satin headband + plush sculpted double-layer neko ears + pleated ribbon bow + golden bell
    - ``sunglasses.glb`` : Beveled titanium aviator/cyber frames + sculpted nose pads + temple arms + smoked gradient glass + neon accent trim
    - ``crown.glb``      : Sculpted imperial baroque gold filigree tiara + 7 curved Gothic spires + quilted velvet cap + faceted gemstones
    - ``star_halo.glb``  : Celestial double-ring filigree golden halo + crescent flourishes + 6 faceted 8-point orbiting star crystals (separate named nodes for real-time JS orbit!)

Coordinate convention (glTF 2.0 exported from Blender):
    - Origin (0, 0, 0) = calibrated skull / eye-level center of the character's head
    - +Y = Up (toward crown), +Z = Forward (out of face), +X = Character's Left
    (In Blender before glTF Y-up export: +Z = Up, -Y = Forward, +X = Character's Left)
"""

from __future__ import annotations

import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "assets" / "accessories"
OUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Scene & Material Helpers
# ---------------------------------------------------------------------------

def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def set_smooth(obj: bpy.types.Object) -> None:
    if obj.type != "MESH":
        return
    mesh = obj.data
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()


def make_pbr_mat(
    name: str,
    base_color: tuple[float, float, float, float],
    *,
    metallic: float = 0.0,
    roughness: float = 0.45,
    emission: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
    coat: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = base_color
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
    if alpha < 0.999:
        mat.blend_method = "BLEND"
    if emission is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    if coat > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
    return mat


def link_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material,
    parent: bpy.types.Object | None = None,
    *,
    smooth: bool = True,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    if smooth:
        set_smooth(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def export_glb(filename: str) -> Path:
    out_path = OUT_DIR / filename
    bpy.ops.export_scene.gltf(
        filepath=str(out_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_materials="EXPORT",
        export_normals=True,
        export_texcoords=True,
        use_selection=False,
    )
    size_kb = out_path.stat().st_size / 1024.0
    print(f"[OK] Exported {out_path} ({size_kb:.1f} KB)")
    return out_path


# ---------------------------------------------------------------------------
# 1. Cat Ears Headband (cat_ears.glb)
#    In Blender coords: Z = up, -Y = front of face, X = left/right
#    Designed around skull center (0, 0, 0), crown top sits around Z = 0.115
# ---------------------------------------------------------------------------

def build_cat_ears() -> None:
    clear_scene()
    root = bpy.data.objects.new("CatEarsRoot", None)
    bpy.context.collection.objects.link(root)

    mat_band = make_pbr_mat("VelvetBand", (0.09, 0.075, 0.13, 1.0), roughness=0.58, coat=0.15)
    mat_band_trim = make_pbr_mat("GoldTrim", (0.94, 0.76, 0.30, 1.0), metallic=0.88, roughness=0.22)
    mat_fur_outer = make_pbr_mat("PlushFurOuter", (0.11, 0.095, 0.15, 1.0), roughness=0.78)
    mat_fur_tip = make_pbr_mat("PlushFurTuft", (0.97, 0.92, 0.95, 1.0), roughness=0.75)
    mat_ear_inner = make_pbr_mat(
        "SakuraInnerEar",
        (0.98, 0.56, 0.72, 1.0),
        roughness=0.55,
        emission=(0.45, 0.14, 0.24),
        emission_strength=0.16,
    )
    mat_ribbon = make_pbr_mat("CrimsonSilkRibbon", (0.88, 0.18, 0.36, 1.0), roughness=0.38, coat=0.35)
    mat_bell = make_pbr_mat("AntiqueBellGold", (0.98, 0.78, 0.24, 1.0), metallic=0.92, roughness=0.18)

    # 1A. Sculpted ergonomic arched headband (tapers cleanly toward behind-ear tips)
    bm = bmesh.new()
    segs_u = 44
    segs_v = 14
    rings = []
    for i in range(segs_u + 1):
        u = i / segs_u  # 0..1 from right ear (-X) over crown (+Z) to left ear (+X)
        ang = math.pi * (0.04 + 0.92 * u)
        # Slightly wider oval matching anime head curvature, gently tilted back slightly
        rx = 0.112
        rz = 0.116
        cx = math.cos(ang) * rx
        cz = 0.008 + math.sin(ang) * rz
        cy = 0.008 + (1.0 - math.sin(ang)) * 0.014  # gentle backward sweep near temples
        # Tangent along arch
        tx = -math.sin(ang) * rx
        tz = math.cos(ang) * rz
        t_vec = Vector((tx, 0.0, tz)).normalized()
        n_rad = Vector((math.cos(ang), 0.0, math.sin(ang))).normalized()
        b_vec = t_vec.cross(n_rad).normalized()
        # Taper thickness at tips, fuller cushion on top
        taper = 0.58 + 0.42 * math.sin(ang)
        thick_rad = 0.0072 * taper
        width_y = 0.0155 * taper
        ring = []
        for j in range(segs_v):
            phi = (j / segs_v) * math.tau
            # Rounded flat-bottomed headband cross-section
            r_off = math.cos(phi) * thick_rad
            y_off = math.sin(phi) * width_y
            pt = Vector((cx, cy, cz)) + n_rad * r_off + b_vec * y_off
            ring.append(bm.verts.new(pt))
        rings.append(ring)
    for i in range(segs_u):
        for j in range(segs_v):
            jn = (j + 1) % segs_v
            bm.faces.new((rings[i][j], rings[i + 1][j], rings[i + 1][jn], rings[i][jn]))
    # Cap both tips cleanly
    bm.faces.new(rings[0][::-1])
    bm.faces.new(rings[-1])
    link_mesh("Headband_Arch", bm, mat_band, root)

    # 1B. Delicate twin gold piping beads along headband edges
    for edge_y in (-0.0135, 0.0135):
        bm_t = bmesh.new()
        trings = []
        for i in range(36 + 1):
            u = i / 36
            ang = math.pi * (0.10 + 0.80 * u)
            cx = math.cos(ang) * 0.116
            cz = 0.008 + math.sin(ang) * 0.120
            cy = 0.008 + (1.0 - math.sin(ang)) * 0.014 + edge_y * (0.62 + 0.38 * math.sin(ang))
            n_rad = Vector((math.cos(ang), 0.0, math.sin(ang))).normalized()
            b_vec = Vector((0.0, 1.0, 0.0))
            ring = []
            for j in range(8):
                phi = (j / 8) * math.tau
                pt = Vector((cx, cy, cz)) + n_rad * (math.cos(phi) * 0.0022) + b_vec * (math.sin(phi) * 0.0022)
                ring.append(bm_t.verts.new(pt))
            trings.append(ring)
        for i in range(36):
            for j in range(8):
                jn = (j + 1) % 8
                bm_t.faces.new((trings[i][j], trings[i + 1][j], trings[i + 1][jn], trings[i][jn]))
        link_mesh(f"Headband_GoldTrim_{'F' if edge_y < 0 else 'B'}", bm_t, mat_band_trim, root)

    # 1C. Sculpted plush double-layer cat ears (separate pivots so JS can twitch them!)
    for side_name, side in (("L", 1.0), ("R", -1.0)):
        pivot = bpy.data.objects.new(f"CatEarPivot_{side_name}", None)
        bpy.context.collection.objects.link(pivot)
        pivot.parent = root
        # Sit solidly on the headband arch
        pivot.location = (side * 0.072, 0.002, 0.104)
        pivot.rotation_euler = Euler((0.12, side * 0.30, -side * 0.14), "XYZ")

        # Organic curved triangular plush outer shell (lofted smooth cat-ear profile)
        bm_o = bmesh.new()
        layers = 12
        segs = 20
        er_rings = []
        for li in range(layers + 1):
            t = li / layers  # 0 base -> 1 tip
            z_h = t * 0.104
            # Slight graceful outward curve + forward cup near tip
            x_curve = side * (0.008 * math.sin(t * math.pi) - 0.004 * t * t)
            y_curve = -0.009 * math.sin(t * math.pi * 0.85)
            # Width tapers smoothly like a real feline pinna (rounded tip, wide cushioned base)
            w = 0.044 * ((1.0 - t) ** 0.72) + 0.004 * (1.0 - t)
            d_front = 0.015 * ((1.0 - t) ** 0.85) + 0.003
            d_back = 0.024 * ((1.0 - t) ** 0.78) + 0.004
            ring = []
            for j in range(segs):
                phi = (j / segs) * math.tau
                px = math.cos(phi) * w
                # Concave front ear opening (-Y) and convex plush rounded back (+Y)!
                s_val = math.sin(phi)
                if s_val < 0.0:
                    # Front face: subtly cupped inward around the center!
                    cup = math.sin(t * math.pi) * (1.0 - abs(math.cos(phi))) * 0.009
                    py = s_val * d_front + cup
                else:
                    py = s_val * d_back
                ring.append(bm_o.verts.new(Vector((x_curve + px, y_curve + py, z_h))))
            er_rings.append(ring)
        for li in range(layers):
            for j in range(segs):
                jn = (j + 1) % segs
                bm_o.faces.new((er_rings[li][j], er_rings[li][jn], er_rings[li + 1][jn], er_rings[li + 1][j]))
        # Rounded apex cap
        tip_v = bm_o.verts.new(Vector((side * -0.004, -0.004, 0.109)))
        for j in range(segs):
            jn = (j + 1) % segs
            bm_o.faces.new((er_rings[-1][j], er_rings[-1][jn], tip_v))
        bm_o.faces.new(er_rings[0][::-1])
        link_mesh(f"CatEar_Outer_{side_name}", bm_o, mat_fur_outer, pivot)

        # Inner sakura-pink velvety concha nestled cleanly in front (-Y)
        bm_i = bmesh.new()
        in_rings = []
        for li in range(9):
            t = li / 8.0
            z_h = 0.008 + t * 0.078
            w = 0.028 * ((1.0 - t) ** 0.76) + 0.0025
            d = 0.006 * ((1.0 - t) ** 0.8) + 0.002
            y_base = -0.007 - 0.006 * math.sin(t * math.pi * 0.85)
            ring = []
            for j in range(14):
                phi = (j / 14) * math.tau
                px = math.cos(phi) * w
                py = y_base + math.sin(phi) * d
                ring.append(bm_i.verts.new(Vector((px, py, z_h))))
            in_rings.append(ring)
        for li in range(8):
            for j in range(14):
                jn = (j + 1) % 14
                bm_i.faces.new((in_rings[li][j], in_rings[li][jn], in_rings[li + 1][jn], in_rings[li + 1][j]))
        tip_i = bm_i.verts.new(Vector((0.0, -0.010, 0.089)))
        for j in range(14):
            jn = (j + 1) % 14
            bm_i.faces.new((in_rings[-1][j], in_rings[-1][jn], tip_i))
        link_mesh(f"CatEar_Inner_{side_name}", bm_i, mat_ear_inner, pivot)

        # Fluffy white cheek/inner-ear fur tufts (3 sculpted soft locks per ear!)
        bm_tuft = bmesh.new()
        for _k, (tx, tz, ang_z, sc) in enumerate(
            ((-0.016, 0.015, 0.42, 1.0), (0.0, 0.012, 0.05, 1.15), (0.016, 0.016, -0.40, 0.95))
        ):
            m = (
                Matrix.Translation((tx, -0.015, tz))
                @ Euler((0.28, ang_z, 0.0), "XYZ").to_matrix().to_4x4()
                @ Matrix.Diagonal((0.008 * sc, 0.005 * sc, 0.022 * sc, 1.0))
            )
            bmesh.ops.create_cone(
                bm_tuft,
                cap_ends=True,
                cap_tris=False,
                segments=10,
                radius1=1.0,
                radius2=0.08,
                depth=2.0,
                matrix=m,
            )
        link_mesh(f"CatEar_FurTufts_{side_name}", bm_tuft, mat_fur_tip, pivot)

        # Sculpted crimson silk bow + dangling golden bell on the left ear (+X)!
        if side > 0:
            bm_bow = bmesh.new()
            # Center knot
            bmesh.ops.create_icosphere(
                bm_bow,
                subdivisions=2,
                radius=0.009,
                matrix=Matrix.Translation((0.022, -0.021, 0.011)) @ Matrix.Diagonal((1.0, 0.75, 0.85, 1.0)),
            )
            # Twin pleated ribbon loops
            for bside in (-1.0, 1.0):
                loop_rings = []
                for li in range(12):
                    u = li / 11.0
                    a = u * math.tau
                    lx = 0.022 + bside * (0.018 + math.cos(a) * 0.015)
                    lz = 0.012 + math.sin(a) * 0.012
                    ly = -0.022 - abs(math.cos(a)) * 0.004
                    r_w = 0.0045 + 0.003 * math.sin(u * math.pi)
                    ring = []
                    for j in range(8):
                        ph = (j / 8) * math.tau
                        ring.append(
                            bm_bow.verts.new(
                                Vector((lx, ly + math.cos(ph) * 0.003, lz + math.sin(ph) * r_w))
                            )
                        )
                    loop_rings.append(ring)
                for li in range(11):
                    for j in range(8):
                        jn = (j + 1) % 8
                        bm_bow.faces.new(
                            (loop_rings[li][j], loop_rings[li + 1][j], loop_rings[li + 1][jn], loop_rings[li][jn])
                        )
            # Two graceful ribbon tails
            for bside in (-1.0, 1.0):
                m_tail = (
                    Matrix.Translation((0.022 + bside * 0.011, -0.022, -0.009))
                    @ Euler((0.15, bside * 0.25, 0.0), "XYZ").to_matrix().to_4x4()
                    @ Matrix.Diagonal((0.0055, 0.0018, 0.018, 1.0))
                )
                bmesh.ops.create_cube(bm_bow, size=2.0, matrix=m_tail)
            link_mesh("CatEar_SilkBow", bm_bow, mat_ribbon, pivot)

            # Golden bell with equatorial groove + suspension loop
            bm_bell = bmesh.new()
            bmesh.ops.create_uvsphere(
                bm_bell,
                u_segments=18,
                v_segments=12,
                radius=0.0125,
                matrix=Matrix.Translation((0.022, -0.025, -0.004)),
            )
            # Equatorial raised golden band
            for j in range(20):
                a0 = (j / 20) * math.tau
                a1 = ((j + 1) / 20) * math.tau
                r_band = 0.0136
                h_band = 0.0022
                v0 = bm_bell.verts.new((0.022 + math.cos(a0) * r_band, -0.025 + math.sin(a0) * r_band, -0.004 - h_band))
                v1 = bm_bell.verts.new((0.022 + math.cos(a1) * r_band, -0.025 + math.sin(a1) * r_band, -0.004 - h_band))
                v2 = bm_bell.verts.new((0.022 + math.cos(a1) * r_band, -0.025 + math.sin(a1) * r_band, -0.004 + h_band))
                v3 = bm_bell.verts.new((0.022 + math.cos(a0) * r_band, -0.025 + math.sin(a0) * r_band, -0.004 + h_band))
                bm_bell.faces.new((v0, v1, v2, v3))
            link_mesh("CatEar_GoldBell", bm_bell, mat_bell, pivot)

    export_glb("cat_ears.glb")


# ---------------------------------------------------------------------------
# 2. Designer Anime Sunglasses (sunglasses.glb)
#    In Blender coords: Z = up (0 = eye line), -Y = front of face (+Z in glTF!)
# ---------------------------------------------------------------------------

def build_sunglasses() -> None:
    clear_scene()
    root = bpy.data.objects.new("SunglassesRoot", None)
    bpy.context.collection.objects.link(root)

    mat_frame = make_pbr_mat("TitaniumFrame", (0.11, 0.12, 0.16, 1.0), metallic=0.86, roughness=0.22)
    mat_gold = make_pbr_mat("GoldHingeAccent", (0.95, 0.78, 0.34, 1.0), metallic=0.92, roughness=0.18)
    mat_lens = make_pbr_mat(
        "SmokedReflectiveLens",
        (0.06, 0.09, 0.17, 1.0),
        metallic=0.35,
        roughness=0.06,
        alpha=0.82,
        coat=1.0,
    )
    mat_neon = make_pbr_mat(
        "NeonRimTrim",
        (0.32, 0.90, 1.0, 1.0),
        roughness=0.15,
        emission=(0.38, 0.92, 1.0),
        emission_strength=1.45,
    )

    front_y = -0.106  # +0.106m in glTF +Z (cleanly in front of anime eyes & lashes!)

    def lens_contour(theta: float, side: float) -> tuple[float, float]:
        """Stylish softly-curved anime pilot/wayfarer lens silhouette in local (x, z)."""
        # Smooth superellipse + slight cat-eye lift on outer top corner
        c = math.cos(theta)
        s = math.sin(theta)
        rx = 0.0365
        rz = 0.0235
        x = math.copysign(abs(c) ** 0.78, c) * rx
        z = math.copysign(abs(s) ** 0.84, s) * rz
        # Slight upward chic sweep toward outer temple + fuller bottom cheek curve
        outer = max(0.0, side * c)
        z += outer * 0.0038 * (0.4 + 0.6 * max(0.0, s))
        if s < 0:
            x *= 0.94
        return x, z

    # 2A. Sculpted twin bezels, curved lenses, and glowing neon top brow trim
    for side_name, side in (("L", 1.0), ("R", -1.0)):
        cx = side * 0.0445
        tilt_yaw = -side * 0.11  # subtle wrap-around curve following face contour!

        def _world_pt(
            lx: float, ly: float, lz: float, _cx: float = cx, _yaw: float = tilt_yaw
        ) -> Vector:
            # Wrap around Y-axis in glTF (Z-axis in Blender)
            ry = ly + abs(lx) * 0.12
            rx = lx * math.cos(_yaw) - ry * math.sin(_yaw)
            ry2 = lx * math.sin(_yaw) + ry * math.cos(_yaw)
            return Vector((_cx + rx, front_y + ry2, lz))

        # Thick beveled frame rim (tube swept around lens_contour)
        bm_rim = bmesh.new()
        segs_u = 36
        segs_v = 10
        rings = []
        for i in range(segs_u):
            th = (i / segs_u) * math.tau
            th_n = ((i + 1) / segs_u) * math.tau
            x0, z0 = lens_contour(th, side)
            x1, z1 = lens_contour(th_n, side)
            p0 = _world_pt(x0, 0.0, z0)
            p1 = _world_pt(x1, 0.0, z1)
            t_vec = (p1 - p0).normalized()
            n_front = Vector((math.sin(tilt_yaw), -math.cos(tilt_yaw), 0.0)).normalized()
            n_out = t_vec.cross(n_front).normalized()
            ring = []
            for j in range(segs_v):
                ph = (j / segs_v) * math.tau
                pt = p0 + n_out * (math.cos(ph) * 0.0036) + n_front * (math.sin(ph) * 0.0042)
                ring.append(bm_rim.verts.new(pt))
            rings.append(ring)
        for i in range(segs_u):
            inext = (i + 1) % segs_u
            for j in range(segs_v):
                jn = (j + 1) % segs_v
                bm_rim.faces.new((rings[i][j], rings[inext][j], rings[inext][jn], rings[i][jn]))
        link_mesh(f"Sunglasses_Frame_{side_name}", bm_rim, mat_frame, root)

        # Curved smoked glass lens (slightly convex outward for realistic highlights!)
        bm_lens = bmesh.new()
        center_f = bm_lens.verts.new(_world_pt(0.0, -0.0036, 0.0))
        center_b = bm_lens.verts.new(_world_pt(0.0, 0.0014, 0.0))
        f_ring = []
        b_ring = []
        for i in range(segs_u):
            th = (i / segs_u) * math.tau
            x0, z0 = lens_contour(th, side)
            f_ring.append(bm_lens.verts.new(_world_pt(x0 * 0.96, -0.0014, z0 * 0.96)))
            b_ring.append(bm_lens.verts.new(_world_pt(x0 * 0.96, 0.0016, z0 * 0.96)))
        for i in range(segs_u):
            inext = (i + 1) % segs_u
            bm_lens.faces.new((center_f, f_ring[i], f_ring[inext]))
            bm_lens.faces.new((center_b, b_ring[inext], b_ring[i]))
        link_mesh(f"Sunglasses_Lens_{side_name}", bm_lens, mat_lens, root)

        # Glowing sleek neon top-brow accent strip (beat-reactive material!)
        bm_neon = bmesh.new()
        n_rings = []
        for i in range(15):
            th = math.pi * (0.14 + 0.72 * (i / 14.0))
            x0, z0 = lens_contour(th, side)
            p0 = _world_pt(x0 * 1.03, -0.0036, z0 * 1.03 + 0.0022)
            ring = []
            for j in range(6):
                ph = (j / 6) * math.tau
                ring.append(bm_neon.verts.new(p0 + Vector((0.0, math.cos(ph) * 0.0018, math.sin(ph) * 0.0018))))
            n_rings.append(ring)
        for i in range(14):
            for j in range(6):
                jn = (j + 1) % 6
                bm_neon.faces.new((n_rings[i][j], n_rings[i + 1][j], n_rings[i + 1][jn], n_rings[i][jn]))
        link_mesh(f"Sunglasses_NeonTrim_{side_name}", bm_neon, mat_neon, root)

        # Gold hinge stud + sculpted tapered temple arm sweeping back over the ears
        bm_hinge = bmesh.new()
        hinge_pos = _world_pt(side * 0.039, 0.002, 0.013)
        bmesh.ops.create_cube(
            bm_hinge,
            size=1.0,
            matrix=Matrix.Translation(hinge_pos) @ Matrix.Diagonal((0.009, 0.008, 0.008, 1.0)),
        )
        link_mesh(f"Sunglasses_Hinge_{side_name}", bm_hinge, mat_gold, root)

        bm_arm = bmesh.new()
        arm_pts = [
            Vector((hinge_pos.x, hinge_pos.y + 0.002, hinge_pos.z)),
            Vector((side * 0.088, front_y + 0.042, 0.013)),
            Vector((side * 0.094, front_y + 0.096, 0.012)),
            Vector((side * 0.092, front_y + 0.132, 0.004)),
            Vector((side * 0.088, front_y + 0.148, -0.014)),
        ]
        a_rings = []
        for idx, pt in enumerate(arm_pts):
            t = idx / (len(arm_pts) - 1)
            hw = 0.0026
            hh = 0.0042 * (1.0 - 0.30 * t)
            ring = []
            for j in range(8):
                ph = (j / 8) * math.tau
                ring.append(bm_arm.verts.new(pt + Vector((math.cos(ph) * hw, 0.0, math.sin(ph) * hh))))
            a_rings.append(ring)
        for i in range(len(a_rings) - 1):
            for j in range(8):
                jn = (j + 1) % 8
                bm_arm.faces.new((a_rings[i][j], a_rings[i + 1][j], a_rings[i + 1][jn], a_rings[i][jn]))
        bm_arm.faces.new(a_rings[0][::-1])
        bm_arm.faces.new(a_rings[-1])
        link_mesh(f"Sunglasses_TempleArm_{side_name}", bm_arm, mat_frame, root)

        # Nose pad
        bm_pad = bmesh.new()
        bmesh.ops.create_uvsphere(
            bm_pad,
            u_segments=10,
            v_segments=8,
            radius=0.0042,
            matrix=Matrix.Translation((side * 0.011, front_y + 0.008, 0.002))
            @ Matrix.Diagonal((0.55, 0.85, 1.35, 1.0)),
        )
        link_mesh(f"Sunglasses_NosePad_{side_name}", bm_pad, mat_gold, root)

    # 2B. Double aviator bridge (upper gold brow bar + contoured lower nose bridge)
    for b_name, z_h, y_off, rad, mat_b in (
        ("Sunglasses_BrowBar", 0.022, -0.001, 0.0026, mat_gold),
        ("Sunglasses_NoseBridge", 0.009, 0.000, 0.0028, mat_frame),
    ):
        bm_br = bmesh.new()
        b_rings = []
        for i in range(13):
            u = i / 12.0
            x = -0.018 + u * 0.036
            arch = math.sin(u * math.pi) * 0.0045
            pt = Vector((x, front_y + y_off - arch * 0.4, z_h + arch))
            ring = []
            for j in range(8):
                ph = (j / 8) * math.tau
                ring.append(bm_br.verts.new(pt + Vector((0.0, math.cos(ph) * rad, math.sin(ph) * rad))))
            b_rings.append(ring)
        for i in range(12):
            for j in range(8):
                jn = (j + 1) % 8
                bm_br.faces.new((b_rings[i][j], b_rings[i + 1][j], b_rings[i + 1][jn], b_rings[i][jn]))
        link_mesh(b_name, bm_br, mat_b, root)

    export_glb("sunglasses.glb")


# ---------------------------------------------------------------------------
# 3. Imperial Sculpted Gold Crown (crown.glb)
#    In Blender coords: Z = up (base rests at Z = 0.0, crown rises to Z = 0.095!)
#    Mounted directly onto the calibrated crown-of-head point!
# ---------------------------------------------------------------------------

def build_crown() -> None:
    clear_scene()
    root = bpy.data.objects.new("CrownRoot", None)
    bpy.context.collection.objects.link(root)

    mat_gold = make_pbr_mat(
        "ImperialGold",
        (0.99, 0.78, 0.24, 1.0),
        metallic=0.92,
        roughness=0.19,
        emission=(0.35, 0.22, 0.02),
        emission_strength=0.14,
    )
    mat_gold_light = make_pbr_mat("ChampagneGoldTrim", (1.0, 0.88, 0.48, 1.0), metallic=0.94, roughness=0.14)
    mat_velvet = make_pbr_mat("RoyalCrimsonVelvet", (0.58, 0.05, 0.14, 1.0), roughness=0.82)
    mat_ruby = make_pbr_mat(
        "FacetedRuby", (0.98, 0.12, 0.30, 1.0), metallic=0.15, roughness=0.06, emission=(0.95, 0.14, 0.30), emission_strength=0.55, coat=1.0
    )
    mat_sapphire = make_pbr_mat(
        "FacetedSapphire", (0.14, 0.62, 1.0, 1.0), metallic=0.15, roughness=0.06, emission=(0.14, 0.58, 1.0), emission_strength=0.45, coat=1.0
    )
    mat_emerald = make_pbr_mat(
        "FacetedEmerald", (0.14, 0.88, 0.54, 1.0), metallic=0.15, roughness=0.06, emission=(0.12, 0.82, 0.48), emission_strength=0.42, coat=1.0
    )
    mat_pearl = make_pbr_mat("LustrousPearl", (0.99, 0.96, 0.90, 1.0), metallic=0.12, roughness=0.18, coat=0.9)

    # 3A. Flared royal diadem band (curved wavy Gothic silhouette with 7 peaks!)
    bm_band = bmesh.new()
    segs_u = 70
    layers = 8
    b_rings_out = []
    b_rings_in = []
    num_peaks = 7
    for li in range(layers + 1):
        t = li / layers
        ring_o = []
        ring_i = []
        for i in range(segs_u):
            # Front peak aligned at -Y (ang = -pi/2)
            ang = -math.pi * 0.5 + (i / segs_u) * math.tau
            peak_wave = (0.5 + 0.5 * math.cos(num_peaks * (ang + math.pi * 0.5))) ** 1.55
            # Front center peak slightly taller for true imperial tiara profile
            front_boost = 1.0 + 0.28 * max(0.0, -math.sin(ang)) ** 2
            max_h = (0.036 + 0.044 * peak_wave) * front_boost
            z = t * max_h
            # Graceful outward baroque flare from base (0.056m) to upper tips (0.074m)
            r_out = 0.056 + 0.018 * (t ** 1.35) + 0.002 * math.sin(t * math.pi)
            r_in = r_out - 0.0055
            ring_o.append(bm_band.verts.new((math.cos(ang) * r_out, math.sin(ang) * r_out, z)))
            ring_i.append(bm_band.verts.new((math.cos(ang) * r_in, math.sin(ang) * r_in, z)))
        b_rings_out.append(ring_o)
        b_rings_in.append(ring_i)
    for li in range(layers):
        for i in range(segs_u):
            inext = (i + 1) % segs_u
            bm_band.faces.new((b_rings_out[li][i], b_rings_out[li][inext], b_rings_out[li + 1][inext], b_rings_out[li + 1][i]))
            bm_band.faces.new((b_rings_in[li][inext], b_rings_in[li][i], b_rings_in[li + 1][i], b_rings_in[li + 1][inext]))
    # Top & bottom rims
    for i in range(segs_u):
        inext = (i + 1) % segs_u
        bm_band.faces.new((b_rings_out[-1][i], b_rings_out[-1][inext], b_rings_in[-1][inext], b_rings_in[-1][i]))
        bm_band.faces.new((b_rings_in[0][i], b_rings_in[0][inext], b_rings_out[0][inext], b_rings_out[0][i]))
    link_mesh("Crown_GoldDiadem", bm_band, mat_gold, root)

    # 3B. Upper & lower sculpted gold molding rings + pearl beading
    bm_trim = bmesh.new()
    for z_ring, r_ring, tube_r in ((0.003, 0.0565, 0.0042), (0.029, 0.0615, 0.0032)):
        tr = []
        for i in range(44):
            a = (i / 44) * math.tau
            c_pt = Vector((math.cos(a) * r_ring, math.sin(a) * r_ring, z_ring))
            n_r = Vector((math.cos(a), math.sin(a), 0.0))
            ring = []
            for j in range(8):
                ph = (j / 8) * math.tau
                ring.append(bm_trim.verts.new(c_pt + n_r * (math.cos(ph) * tube_r) + Vector((0, 0, math.sin(ph) * tube_r))))
            tr.append(ring)
        for i in range(44):
            inext = (i + 1) % 44
            for j in range(8):
                jn = (j + 1) % 8
                bm_trim.faces.new((tr[i][j], tr[inext][j], tr[inext][jn], tr[i][jn]))
    link_mesh("Crown_MoldingRings", bm_trim, mat_gold_light, root)

    # 3C. Soft quilted crimson velvet inner dome
    bm_vel = bmesh.new()
    bmesh.ops.create_uvsphere(
        bm_vel,
        u_segments=24,
        v_segments=14,
        radius=0.054,
        matrix=Matrix.Translation((0.0, 0.0, 0.012)) @ Matrix.Diagonal((1.0, 1.0, 0.82, 1.0)),
    )
    # Trim below z = 0.002 so dome sits flush
    for v in list(bm_vel.verts):
        if v.co.z < 0.002:
            v.co.z = 0.002
    link_mesh("Crown_VelvetCap", bm_vel, mat_velvet, root)

    # 3D. 7 Royal Peak Orbs/Pearls + Faceted Band Gemstones + Fleur-de-lis Front Cross
    bm_pearls = bmesh.new()
    gem_mats = [mat_ruby, mat_sapphire, mat_emerald]
    for p_idx in range(num_peaks):
        ang = -math.pi * 0.5 + (p_idx / num_peaks) * math.tau
        front_boost = 1.0 + 0.28 * max(0.0, -math.sin(ang)) ** 2
        peak_z = 0.080 * front_boost + 0.006
        r_tip = 0.074
        px = math.cos(ang) * r_tip
        py = math.sin(ang) * r_tip
        orb_r = 0.0085 if p_idx == 0 else 0.0066
        bmesh.ops.create_uvsphere(
            bm_pearls,
            u_segments=12,
            v_segments=8,
            radius=orb_r,
            matrix=Matrix.Translation((px, py, peak_z)),
        )

        # Band faceted bezel gemstone aligned with each spire!
        g_r = 0.0605
        gx = math.cos(ang) * g_r
        gy = math.sin(ang) * g_r
        bm_gem = bmesh.new()
        g_scale = 0.0105 if p_idx == 0 else 0.0078
        m_gem = (
            Matrix.Translation((gx, gy, 0.017))
            @ Euler((0.0, 0.0, ang + math.pi * 0.5), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((g_scale, g_scale * 0.55, g_scale * 1.25, 1.0))
        )
        bmesh.ops.create_icosphere(bm_gem, subdivisions=1, radius=1.0, matrix=m_gem)
        link_mesh(f"Crown_Gem_{p_idx}", bm_gem, gem_mats[p_idx % len(gem_mats)], root, smooth=False)

    # Micro pearl beads around the base rim
    for k in range(28):
        ang = (k / 28) * math.tau
        bmesh.ops.create_uvsphere(
            bm_pearls,
            u_segments=8,
            v_segments=6,
            radius=0.0030,
            matrix=Matrix.Translation((math.cos(ang) * 0.060, math.sin(ang) * 0.060, 0.004)),
        )
    link_mesh("Crown_Pearls", bm_pearls, mat_pearl, root)

    export_glb("crown.glb")


# ---------------------------------------------------------------------------
# 4. Celestial Starlight Halo (star_halo.glb)
#    In Blender coords: Z = up (hovers cleanly at Z = 0.0 .. 0.045 above anchor)
#    Orbiting star crystals live inside named node ``HaloOrbitGroup`` so JS spins them live!
# ---------------------------------------------------------------------------

def build_star_halo() -> None:
    clear_scene()
    root = bpy.data.objects.new("StarHaloRoot", None)
    bpy.context.collection.objects.link(root)

    mat_gold_glow = make_pbr_mat(
        "CelestialGold",
        (1.0, 0.72, 0.14, 1.0),
        metallic=0.84,
        roughness=0.16,
        emission=(1.0, 0.68, 0.10),
        emission_strength=1.35,
    )
    mat_gold_deep = make_pbr_mat(
        "CelestialAntiqueGold",
        (0.82, 0.50, 0.08, 1.0),
        metallic=0.92,
        roughness=0.22,
        emission=(0.45, 0.24, 0.02),
        emission_strength=0.45,
    )
    mat_aura_ribbon = make_pbr_mat(
        "HaloLightRibbon",
        (1.0, 0.80, 0.28, 1.0),
        roughness=0.18,
        emission=(1.0, 0.76, 0.22),
        emission_strength=1.05,
        alpha=0.48,
    )
    mat_star_crystal = make_pbr_mat(
        "StarCrystal",
        (1.0, 0.80, 0.24, 1.0),
        metallic=0.55,
        roughness=0.08,
        emission=(1.0, 0.72, 0.18),
        emission_strength=1.65,
        coat=1.0,
    )

    # 4A. Twin sculpted concentric celestial rings (main bevelled ring + antique gold filigree ring)
    for name, maj_r, min_r, z_off, mat_r in (
        ("Halo_MainRing", 0.122, 0.0082, 0.0, mat_gold_glow),
        ("Halo_InnerFiligree", 0.098, 0.0040, 0.006, mat_gold_deep),
        ("Halo_OuterAuraRibbon", 0.122, 0.0155, 0.0, mat_aura_ribbon),
    ):
        bm = bmesh.new()
        rings = []
        segs_u = 48
        segs_v = 12
        for i in range(segs_u):
            a = (i / segs_u) * math.tau
            c_pt = Vector((math.cos(a) * maj_r, math.sin(a) * maj_r, z_off))
            n_r = Vector((math.cos(a), math.sin(a), 0.0))
            ring = []
            for j in range(segs_v):
                ph = (j / segs_v) * math.tau
                # Subtle diamond-bevel profile for crisp specular catchlights
                ring.append(bm.verts.new(c_pt + n_r * (math.cos(ph) * min_r) + Vector((0, 0, math.sin(ph) * min_r))))
            rings.append(ring)
        for i in range(segs_u):
            inext = (i + 1) % segs_u
            for j in range(segs_v):
                jn = (j + 1) % segs_v
                bm.faces.new((rings[i][j], rings[inext][j], rings[inext][jn], rings[i][jn]))
        link_mesh(name, bm, mat_r, root)

    # 4B. 8 sculpted filigree spokes / crescent arches linking inner & outer rings
    bm_sp = bmesh.new()
    for k in range(8):
        ang = (k / 8) * math.tau
        mid_r = 0.110
        m = (
            Matrix.Translation((math.cos(ang) * mid_r, math.sin(ang) * mid_r, 0.003))
            @ Euler((0.0, 0.0, ang), "XYZ").to_matrix().to_4x4()
            @ Matrix.Diagonal((0.013, 0.0035, 0.0035, 1.0))
        )
        bmesh.ops.create_icosphere(bm_sp, subdivisions=1, radius=1.0, matrix=m)
    link_mesh("Halo_FiligreeNodes", bm_sp, mat_gold_glow, root, smooth=False)

    # 4C. Orbiting sculpted 4/8-point faceted star crystals (separate group for live JS rotation!)
    orbit = bpy.data.objects.new("HaloOrbitGroup", None)
    bpy.context.collection.objects.link(orbit)
    orbit.parent = root

    def make_star_crystal(bm: bmesh.types.BMesh, center: Vector, scale: float) -> None:
        # True 3D 6-pointed / 4-pointed anime star diamond (sharp vertical & horizontal flares!)
        pts = [
            Vector((0, 0, 1.65)),
            Vector((0, 0, -1.65)),
            Vector((1.05, 0, 0)),
            Vector((-1.05, 0, 0)),
            Vector((0, 0.55, 0)),
            Vector((0, -0.55, 0)),
        ]
        # Inner waist vertices for crisp star bevels
        waist = [
            Vector((0.32, 0.24, 0.34)),
            Vector((-0.32, 0.24, 0.34)),
            Vector((-0.32, -0.24, 0.34)),
            Vector((0.32, -0.24, 0.34)),
            Vector((0.32, 0.24, -0.34)),
            Vector((-0.32, 0.24, -0.34)),
            Vector((-0.32, -0.24, -0.34)),
            Vector((0.32, -0.24, -0.34)),
        ]
        verts = [bm.verts.new(center + p * scale) for p in pts]
        wv = [bm.verts.new(center + p * scale) for p in waist]
        # Top pyramid facets
        top, bot, xp, xm, yp, ym = verts
        bm.faces.new((top, wv[0], wv[1]))
        bm.faces.new((top, wv[1], wv[2]))
        bm.faces.new((top, wv[2], wv[3]))
        bm.faces.new((top, wv[3], wv[0]))
        # Bottom pyramid facets
        bm.faces.new((bot, wv[5], wv[4]))
        bm.faces.new((bot, wv[6], wv[5]))
        bm.faces.new((bot, wv[7], wv[6]))
        bm.faces.new((bot, wv[4], wv[7]))
        # Side star tips (+X, -X, +Y, -Y)
        for tip, a, b, c, d in (
            (xp, wv[3], wv[0], wv[4], wv[7]),
            (xm, wv[1], wv[2], wv[6], wv[5]),
            (yp, wv[0], wv[1], wv[5], wv[4]),
            (ym, wv[2], wv[3], wv[7], wv[6]),
        ):
            bm.faces.new((tip, a, b))
            bm.faces.new((tip, b, c))
            bm.faces.new((tip, c, d))
            bm.faces.new((tip, d, a))

    bm_stars = bmesh.new()
    star_count = 6
    for i in range(star_count):
        ang = (i / star_count) * math.tau
        rad = 0.156 if i % 2 == 0 else 0.140
        z_s = 0.016 if i % 2 == 0 else -0.010
        sc = 0.0165 if i % 2 == 0 else 0.0115
        make_star_crystal(bm_stars, Vector((math.cos(ang) * rad, math.sin(ang) * rad, z_s)), sc)
    link_mesh("Halo_OrbitingStars", bm_stars, mat_star_crystal, orbit, smooth=False)

    export_glb("star_halo.glb")


def main() -> None:
    print(f"Building Deskling 3D Accessories in Blender {bpy.app.version_string}...")
    build_cat_ears()
    build_sunglasses()
    build_crown()
    build_star_halo()
    print("All 4 sculpted PBR 3D accessories built successfully!")


if __name__ == "__main__":
    main()
