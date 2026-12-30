"""Comprehensive v4.1 regression tests:
1. Live2D (.model3.json & .zip) discovery, path-traversal protection, packaging,
   Cubism Core runtime manager, import dialog detection, and JS motion/physics math.
2. Fine-grained Head / Spine / Wind tuning sliders (Settings persistence, UI wiring,
   Window state streaming, and JS Anime25D/Live2D response).
3. Affection Lv.1~Lv.5 procedural 3D accessories & hidden actions (unlock rules, slot
   swapping, profile persistence, context menu, settings checkboxes, JS 3D geometry & poses).
4. Shared QWebEngineProfile memory cache singleton & modularized window/settings hygiene.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from petapp import live2d, packager, paths, renderer, web3d_view
from petapp.assets import CommonAssets
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.import_dialog import CharacterImportDialog
from petapp.dialogs.settings import SettingsDialog
from petapp.manager import PetManager
from petapp.profile import (
    AFFECTION_ACCESSORIES,
    AFFECTION_HIDDEN_ACTIONS,
    CompanionProfile,
    character_all_accessories,
    character_exclusive_accessories,
    character_outfits,
    rewards_unlocked_at,
    unlocked_accessories,
    unlocked_hidden_actions,
)

ROOT = Path(__file__).resolve().parents[1]


def _make_sample_live2d_folder(base: Path) -> Path:
    """Create a minimal valid Live2D Cubism 3/4 model folder for testing."""

    base.mkdir(parents=True, exist_ok=True)
    tex_dir = base / "sample.2048"
    tex_dir.mkdir(exist_ok=True)
    img = QImage(128, 128, QImage.Format.Format_RGBA8888)
    img.fill(QColor(135, 160, 240, 255))
    img.save(str(tex_dir / "texture_00.png"), "PNG")
    (base / "sample.moc3").write_bytes(b"MOC3\x04\x00\x00\x00test_moc_payload")
    (base / "sample.physics3.json").write_text(
        json.dumps({"Version": 3, "PhysicsSettings": []}),
        encoding="utf-8",
    )
    exp_dir = base / "expressions"
    exp_dir.mkdir(exist_ok=True)
    (exp_dir / "happy.exp3.json").write_text(
        json.dumps({"Type": "Live2D Expression", "Parameters": [{"Id": "ParamCheek", "Value": 1, "Blend": "Add"}]}),
        encoding="utf-8",
    )
    mot_dir = base / "motions"
    mot_dir.mkdir(exist_ok=True)
    (mot_dir / "idle.motion3.json").write_text(
        json.dumps({"Version": 3, "Meta": {"Duration": 2.0, "Loop": True}, "Curves": []}),
        encoding="utf-8",
    )
    model3 = base / "sample.model3.json"
    model3.write_text(
        json.dumps(
            {
                "Version": 3,
                "FileReferences": {
                    "Moc": "sample.moc3",
                    "Textures": ["sample.2048/texture_00.png"],
                    "Physics": "sample.physics3.json",
                    "Expressions": [{"Name": "happy", "File": "expressions/happy.exp3.json"}],
                    "Motions": {"Idle": [{"File": "motions/idle.motion3.json"}]},
                },
                "Groups": [
                    {"Target": "Parameter", "Name": "EyeBlink", "Ids": ["ParamEyeLOpen", "ParamEyeROpen"]},
                    {"Target": "Parameter", "Name": "LipSync", "Ids": ["ParamMouthOpenY"]},
                ],
                "HitAreas": [{"Id": "HitAreaHead", "Name": "Head"}],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return model3


class V41Live2DAffectionAndPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)
        cls.common = CommonAssets(cls.catalog, paths.ICON_FILE)

    # ------------------------------------------------------------------
    # 1. Live2D discovery, security, packaging (.model3.json & .zip), runtime
    # ------------------------------------------------------------------
    def test_live2d_discovery_packaging_from_model3_and_zip_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            l2d_src = root / "src_model"
            model3 = _make_sample_live2d_folder(l2d_src)

            self.assertTrue(live2d.is_live2d_source(model3))
            manifest = live2d.parse_live2d_manifest(model3)
            self.assertEqual(manifest["moc"].name, "sample.moc3")
            self.assertEqual(len(manifest["textures"]), 1)
            self.assertIn("happy", manifest["expressions"])
            self.assertIn("Idle", manifest["motions"])

            # Package directly from .model3.json via packager.package_character
            chars_dir = root / "characters"
            chars_dir.mkdir()
            cfg = packager.package_character(
                model3,
                chars_dir,
                name="小爱Live2D",
                subtitle="元气 Live2D 伙伴",
            )
            self.assertEqual(cfg.name, "小爱Live2D")
            self.assertEqual(cfg.raw.get("render_mode"), "live2d")
            self.assertTrue((cfg.folder / "body.png").is_file())
            self.assertTrue((cfg.folder / "avatar.png").is_file())
            self.assertTrue(web3d_view.character_has_3d(cfg.folder))
            discovered = live2d.discover_live2d_model(cfg.folder)
            self.assertIsNotNone(discovered)
            assert discovered is not None
            self.assertEqual(discovered.name, "sample.model3.json")

            # Import dialog detects Live2D cleanly
            dlg = CharacterImportDialog(None, model3)
            self.addCleanup(dlg.close)
            self.assertEqual(dlg._preview.text(), "L2D")

            # Package from a .zip bundle (ignores disallowed .exe files cleanly)
            zip_path = root / "bundle.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                for f in l2d_src.rglob("*"):
                    if f.is_file():
                        zf.write(f, f"nested/{f.relative_to(l2d_src).as_posix()}")
                zf.writestr("nested/malware.exe", b"MZ_NOPE")
            self.assertTrue(live2d.is_live2d_source(zip_path))
            zip_cfg = packager.package_character(zip_path, chars_dir, name="压缩包L2D")
            self.assertTrue(web3d_view.character_has_3d(zip_cfg.folder))
            self.assertFalse(any(zip_cfg.folder.rglob("*.exe")))

            # Path traversal in .model3.json is strictly blocked
            evil_dir = root / "evil"
            evil_dir.mkdir()
            (root / "secret.moc3").write_bytes(b"SECRET")
            evil_m3 = evil_dir / "evil.model3.json"
            evil_m3.write_text(
                json.dumps({"FileReferences": {"Moc": "../secret.moc3", "Textures": ["a.png"]}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                live2d.parse_live2d_manifest(evil_m3)

            # Zip-slip archive is strictly rejected
            slip_zip = root / "slip.zip"
            with zipfile.ZipFile(slip_zip, "w") as zf:
                zf.writestr("../escape.model3.json", "{}")
            with self.assertRaises(ValueError):
                live2d.package_live2d_character(slip_zip, chars_dir, name="bad", slug="bad")

    def test_live2d_cubism_core_download_validates_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest_dir = Path(tmp) / "live2d_rt"

            def fake_bad_download(_url: str, dest: Path, **_kw) -> Path:
                dest.write_bytes(b"<html>not cubism</html>")
                return dest

            with mock.patch("petapp.live2d.net.download_file", side_effect=fake_bad_download):
                with self.assertRaises(ValueError):
                    live2d.download_cubism_core(dest_dir)
            self.assertFalse((dest_dir / live2d.CUBISM_CORE_FILENAME).exists())

            def fake_ok_download(_url: str, dest: Path, **_kw) -> Path:
                dest.write_bytes(b"var Live2DCubismCore = {};" + b" " * 20000)
                return dest

            with mock.patch("petapp.live2d.net.download_file", side_effect=fake_ok_download):
                installed = live2d.download_cubism_core(dest_dir)
            self.assertTrue(installed.is_file())
            with mock.patch.object(paths, "LIVE2D_RUNTIME_DIR", dest_dir), mock.patch.object(
                paths, "BUNDLED_LIVE2D_DIR", Path(tmp) / "empty_vendor"
            ):
                self.assertEqual(live2d.find_cubism_core(), installed)

    # ------------------------------------------------------------------
    # 2. Zero-lock 3D accessories (universal + exclusive), outfits & slots
    # ------------------------------------------------------------------
    def test_unlocked_wardrobe_exclusive_accessories_outfits_and_persistence(self) -> None:
        prof = CompanionProfile()
        xingmo = next(c for c in self.characters if c.slug == "xingmo")
        yume = next(c for c in self.characters if c.slug == "yume_3d")
        moli = next(c for c in self.characters if c.slug == "moli")

        # Zero affection gating: ALL universal accessories & showcase actions unlocked immediately at Lv.1!
        self.assertEqual(len(unlocked_accessories(1)), len(AFFECTION_ACCESSORIES))
        self.assertEqual(len(unlocked_hidden_actions(1)), len(AFFECTION_HIDDEN_ACTIONS))
        self.assertEqual(rewards_unlocked_at(5), ((), ()))

        # Lv.1 Xingmo can equip universal + exclusive accessories immediately, with slot conflicts resolved
        prog_x = prof.for_character("xingmo")
        self.assertEqual(prog_x.level, 1)
        cat_x = character_all_accessories(xingmo)
        self.assertIn("star_beret", cat_x)
        self.assertIn("cloud_halo", cat_x)

        ok, _ = prog_x.set_accessory_equipped("cat_ears", True, catalog_map=cat_x)
        self.assertTrue(ok)
        ok, _ = prog_x.set_accessory_equipped("sunglasses", True, catalog_map=cat_x)
        self.assertTrue(ok)
        ok, _ = prog_x.set_accessory_equipped("star_halo", True, catalog_map=cat_x)
        self.assertTrue(ok)
        self.assertEqual(set(prog_x.active_accessories(catalog_map=cat_x)), {"cat_ears", "sunglasses", "star_halo"})

        # Exclusive star_beret replaces headwear slot (cat_ears); cloud_halo replaces aura (star_halo)
        ok, _ = prog_x.set_accessory_equipped("star_beret", True, catalog_map=cat_x)
        self.assertTrue(ok)
        ok, _ = prog_x.set_accessory_equipped("cloud_halo", True, catalog_map=cat_x)
        self.assertTrue(ok)
        self.assertEqual(
            set(prog_x.active_accessories(catalog_map=cat_x)),
            {"star_beret", "sunglasses", "cloud_halo"},
        )

        # Yume back slot (`angel_wings`) stacks cleanly alongside headwear & aura
        prog_y = prof.for_character("yume_3d")
        cat_y = character_all_accessories(yume)
        for aid in ("cyber_headphones", "angel_wings", "star_halo"):
            ok, _ = prog_y.set_accessory_equipped(aid, True, catalog_map=cat_y)
            self.assertTrue(ok)
        self.assertEqual(
            set(prog_y.active_accessories(catalog_map=cat_y)),
            {"cyber_headphones", "angel_wings", "star_halo"},
        )

        # Moli neck slot (`fish_scarf`) stacks cleanly alongside `lucky_cap`
        prog_m = prof.for_character("moli")
        cat_m = character_all_accessories(moli)
        for aid in ("lucky_cap", "fish_scarf"):
            ok, _ = prog_m.set_accessory_equipped(aid, True, catalog_map=cat_m)
            self.assertTrue(ok)
        self.assertEqual(set(prog_m.active_accessories(catalog_map=cat_m)), {"lucky_cap", "fish_scarf"})

        # Every built-in character defines 4 distinct switchable 3D outfits
        for ch in (xingmo, yume, moli):
            self.assertGreaterEqual(len(character_outfits(ch)), 4)
            self.assertGreaterEqual(len(character_exclusive_accessories(ch)), 2)

        # Persistence roundtrip preserves equipped accessories AND equipped_outfit
        prog_x.equipped_outfit = "midnight_star"
        prog_m.equipped_outfit = "tuxedo_gentleman"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "profile.json"
            prof.save(p)
            loaded = CompanionProfile.load_synced(p)
            self.assertEqual(
                set(loaded.for_character("xingmo").active_accessories(catalog_map=cat_x)),
                {"star_beret", "sunglasses", "cloud_halo"},
            )
            self.assertEqual(loaded.for_character("xingmo").equipped_outfit, "midnight_star")
            self.assertEqual(loaded.for_character("moli").equipped_outfit, "tuxedo_gentleman")

    # ------------------------------------------------------------------
    # 3. Settings motion tuning, Window sync, Context menu, Settings UI
    # ------------------------------------------------------------------
    def test_motion_tuning_sliders_context_menu_and_window_state_streaming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = base / "settings.json"
            s = Settings(
                first_run=False,
                auto_watch=False,
                head_track_gain=1.45,
                spine_sway_gain=0.75,
                wind_strength=2.1,
            )
            s.save(cfg_path)
            loaded = Settings.load(cfg_path)
            self.assertAlmostEqual(loaded.head_track_gain, 1.45, places=2)
            self.assertAlmostEqual(loaded.spine_sway_gain, 0.75, places=2)
            self.assertAlmostEqual(loaded.wind_strength, 2.1, places=2)

            mgr = PetManager(
                self.app,
                self.characters,
                self.catalog,
                loaded,
                cfg_path,
                characters_dir=paths.CHARACTERS_DIR,
                profile_path=base / "profile.json",
            )
            self.addCleanup(mgr.shutdown)
            xingmo_cfg = next(c for c in self.characters if c.slug == "xingmo")
            win = mgr.spawn(xingmo_cfg, drop_in=False)
            assert win is not None
            slug = win.config.slug

            # Even at Lv.1 (zero XP!), equipping universal & exclusive accessories works immediately!
            self.assertEqual(mgr.profile.for_character(slug).level, 1)
            ok1, _ = mgr.toggle_affection_accessory(slug, "cloud_halo", equipped=True)
            ok2, _ = mgr.toggle_affection_accessory(slug, "cat_ears", equipped=True)
            self.assertTrue(ok1 and ok2)

            # Context menu opens non-modal 3D Wardrobe & preserves showcase actions submenu
            menu = mgr.build_context_menu(win)
            self.addCleanup(menu.deleteLater)
            all_titles = [act.text() for act in menu.actions()]
            sub_titles = [act.text() for act in menu.actions() if act.menu() is not None]
            self.assertTrue(any("换装与 3D 饰品" in t for t in all_titles), all_titles)
            self.assertTrue(any("特色表演动作" in t for t in sub_titles), sub_titles)

            # PetWindow streams tuning sliders + equipped accessories to Web3D renderer
            fake_view = mock.MagicMock()
            win._renderer = renderer.Web3DRenderer(fake_view)
            win._sync_web3d_renderer(100.0, 0.03)
            pushed = fake_view.push_state.call_args[0][0]
            self.assertAlmostEqual(pushed["headTrackGain"], 1.45, places=2)
            self.assertAlmostEqual(pushed["spineSwayGain"], 0.75, places=2)
            self.assertAlmostEqual(pushed["windStrength"], 2.1, places=2)
            self.assertEqual(set(pushed["affectionAccessories"]), {"cat_ears", "cloud_halo"})

            # Switching outfit pushes outfit payload & triggers change_outfit VRMA spin!
            outfit_acts: list[str] = []
            with mock.patch.object(
                win, "perform_action", side_effect=lambda name, dur=2.5: outfit_acts.append(name)
            ):
                ok_out, out_msg = mgr.set_character_outfit(slug, "midnight_star", animate=True)
            self.assertTrue(ok_out)
            self.assertIn("午夜星河", out_msg)
            self.assertEqual(outfit_acts, ["change_outfit"])
            self.assertEqual(mgr.active_outfit(slug).id, "midnight_star")
            fake_view.set_outfit.assert_called()

            # Showcase action triggers confetti & signature line
            win.perform_action("starlight_encore")
            self.assertTrue(any(p.kind == "confetti" for p in win._particles))
            assert win._bubble is not None
            self.assertIn("星光", win._bubble.text)

            # Level-up celebration celebrates milestone without outdated unlock gate wording
            win.celebrate_level_up(4, "贴心挚友", "💖")
            assert win._bubble is not None
            self.assertIn("Lv.4", win._bubble.text)
            self.assertNotIn("解锁3D头饰", win._bubble.text)

            # SettingsDialog shows outfit combo, exclusive accessories, and ALL universal checkboxes unlocked!
            dlg = SettingsDialog(mgr)
            self.addCleanup(dlg.close)
            self.assertEqual(dlg._motion_tuning.head_slider.value(), 145)
            self.assertTrue(dlg._affection_card.outfit_combo.isEnabled())
            self.assertGreaterEqual(dlg._affection_card.outfit_combo.count(), 4)
            self.assertIn("cloud_halo", dlg._affection_card.exclusive_checks)
            self.assertTrue(dlg._affection_card.exclusive_checks["cloud_halo"].isChecked())
            self.assertTrue(dlg._affection_card.accessory_checks["cat_ears"].isEnabled())
            self.assertTrue(dlg._affection_card.accessory_checks["star_halo"].isEnabled())
            dlg._on_reset_motion_tuning()
            self.assertAlmostEqual(mgr.settings.head_track_gain, 1.0, places=2)
            self.assertAlmostEqual(mgr.settings.spine_sway_gain, 1.0, places=2)
            self.assertAlmostEqual(mgr.settings.wind_strength, 1.0, places=2)

            # Equipping accessories automatically triggers bespoke slot dress-up animations!
            mgr.toggle_affection_accessory(slug, "crown", equipped=False)
            mgr.toggle_affection_accessory(slug, "sunglasses", equipped=False)
            mgr.toggle_affection_accessory(slug, "star_halo", equipped=False)
            triggered: list[tuple[str, float]] = []
            with mock.patch.object(
                win, "perform_action", side_effect=lambda name, dur=2.6: triggered.append((name, dur))
            ):
                mgr.toggle_affection_accessory(slug, "crown", equipped=True)
                mgr.toggle_affection_accessory(slug, "sunglasses", equipped=True)
                mgr.toggle_affection_accessory(slug, "star_halo", equipped=True)
            self.assertEqual([t[0] for t in triggered], ["equip_headwear", "equip_eyewear", "equip_aura"])

    # ------------------------------------------------------------------
    # 4. Shared QWebEngineProfile cache pool (multi-pet memory optimization)
    # ------------------------------------------------------------------
    def test_shared_webengine_profile_is_singleton_with_bounded_memory_cache(self) -> None:
        class _FakeCacheType:
            MemoryHttpCache = "MEM_CACHE"

        class _FakeCookiePolicy:
            NoPersistentCookies = "NO_COOKIES"

        created: list[object] = []

        class _FakeProfile:
            HttpCacheType = _FakeCacheType
            PersistentCookiesPolicy = _FakeCookiePolicy

            def __init__(self, _parent=None) -> None:
                self.cache_type = None
                self.cache_size = 0
                self.cookies = None
                self.spell = True
                self.destroyed = mock.MagicMock()
                created.append(self)

            def setHttpCacheType(self, t) -> None:  # noqa: N802
                self.cache_type = t

            def setHttpCacheMaximumSize(self, sz: int) -> None:  # noqa: N802
                self.cache_size = sz

            def setPersistentCookiesPolicy(self, p) -> None:  # noqa: N802
                self.cookies = p

            def setSpellCheckEnabled(self, v: bool) -> None:  # noqa: N802
                self.spell = v

        fake_mod = mock.MagicMock()
        fake_mod.QWebEngineProfile = _FakeProfile
        old_singleton = web3d_view._SHARED_WEBENGINE_PROFILE
        web3d_view._SHARED_WEBENGINE_PROFILE = None
        try:
            with mock.patch.dict("sys.modules", {"PyQt6.QtWebEngineCore": fake_mod}):
                p1 = web3d_view.get_shared_webengine_profile()
                p2 = web3d_view.get_shared_webengine_profile()
            self.assertIs(p1, p2)
            self.assertEqual(len(created), 1)
            self.assertEqual(p1.cache_type, "MEM_CACHE")
            self.assertEqual(p1.cache_size, web3d_view.SHARED_WEBENGINE_HTTP_CACHE_BYTES)
            self.assertEqual(p1.cookies, "NO_COOKIES")
            self.assertFalse(p1.spell)
        finally:
            web3d_view._SHARED_WEBENGINE_PROFILE = old_singleton

    def test_blender_sculpted_accessory_glbs_and_ik_vrma_clips_exist_and_serve(self) -> None:
        acc_map = web3d_view.discover_affection_accessories()
        for acc_id in ("cat_ears", "sunglasses", "crown", "star_halo"):
            fp = paths.ASSETS_DIR / "accessories" / f"{acc_id}.glb"
            self.assertTrue(fp.is_file(), f"缺少 Blender 实体饰品模型：{fp}")
            self.assertEqual(fp.read_bytes()[:4], b"glTF")
            self.assertGreater(fp.stat().st_size, 15_000)
            self.assertIn(acc_id, acc_map)

        # Character-exclusive Blender PBR accessory & outfit-prop GLBs
        exclusive_expected = {
            "xingmo": ("star_beret", "cloud_halo"),
            "yume_3d": ("cyber_headphones", "angel_wings"),
            "moli": ("lucky_cap", "fish_scarf", "tuxedo_bowtie"),
        }
        for slug, acc_ids in exclusive_expected.items():
            cdir = paths.CHARACTERS_DIR / slug
            cat_entries = {item["id"]: item for item in web3d_view.discover_accessory_catalog(character_dir=cdir)}
            for aid in acc_ids:
                fp = cdir / "accessories" / f"{aid}.glb"
                self.assertTrue(fp.is_file(), f"缺少角色专属 Blender 饰品：{fp}")
                self.assertEqual(fp.read_bytes()[:4], b"glTF")
                self.assertGreater(fp.stat().st_size, 10_000)
                self.assertIn(aid, cat_entries)

        _idle_url, vrma_map = web3d_view.discover_vrma_library()
        for clip_key in (
            "equip_headwear",
            "equip_eyewear",
            "equip_aura",
            "heart_pose",
            "spin_twirl",
            "cheer_victory",
            "starlight_encore",
            "change_outfit",
        ):
            fp = paths.BUNDLED_ANIMATIONS_DIR / f"{clip_key}.vrma"
            self.assertTrue(fp.is_file(), f"缺少 Blender IK 动捕文件：{fp}")
            self.assertEqual(fp.read_bytes()[:4], b"glTF")
            self.assertGreater(fp.stat().st_size, 10_000)
            self.assertIn(clip_key, vrma_map)

    # ------------------------------------------------------------------
    # 5. Node JS verification: Accessories 3D, Hidden Actions, Live2D Math, Tuning
    # ------------------------------------------------------------------
    def test_js_v41_accessories_hidden_actions_live2d_math_and_bundle_freshness(self) -> None:
        bundle = (ROOT / "petapp" / "web3d" / "dist" / "pet3d.bundle.js").read_text(encoding="utf-8")
        for marker in (
            "loadLive2D",
            "starlight_encore",
            "star_halo",
            "headTrackGain",
            "windStrength",
            "setAccessoryAssets",
            "setAccessoryCatalog",
            "setOutfit",
            "change_outfit",
            "equip_headwear",
            "equip_eyewear",
            "equip_aura",
            "calibrateForVRM",
        ):
            self.assertIn(marker, bundle, f"Bundle missing v4.1 symbol: {marker}")

        script = r"""
import fs from 'node:fs';
globalThis.self = globalThis;
globalThis.createImageBitmap = async () => ({ width: 64, height: 64, close() {} });
import { Scene } from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { AffectionAccessoriesController, AFFECTION_ACCESSORY_IDS } from './src/accessories3d.js';
import { OutfitController } from './src/outfit_engine.js';
import { evaluateFramePose, ACTION_LIBRARY } from './src/pose_engine.js';
import { evaluateMotionCurve, parseMotion3, createPhysics3Rig, stepPhysics3Rig } from './src/live2d_stage.js';

// 0. All universal + character-exclusive Blender PBR accessory GLBs parse cleanly via GLTFLoader
const gltfLoader = new GLTFLoader();
const allGlbs = [
  ...AFFECTION_ACCESSORY_IDS.map((id) => '../../assets/accessories/' + id + '.glb'),
  '../../characters/xingmo/accessories/star_beret.glb',
  '../../characters/xingmo/accessories/cloud_halo.glb',
  '../../characters/yume_3d/accessories/cyber_headphones.glb',
  '../../characters/yume_3d/accessories/angel_wings.glb',
  '../../characters/moli/accessories/lucky_cap.glb',
  '../../characters/moli/accessories/fish_scarf.glb',
  '../../characters/moli/accessories/tuxedo_bowtie.glb',
];
for (const rel of allGlbs) {
  const buf = fs.readFileSync(rel);
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  const gltf = await new Promise((res, rej) => gltfLoader.parse(ab, '', res, rej));
  let meshes = 0;
  gltf.scene.traverse((o) => { if (o.isMesh) meshes++; });
  if (meshes < 3) throw new Error('Accessory GLB too sparse: ' + rel);
}

// 1. Dynamic universal + exclusive accessories (including back & neck slots) activate & dispose cleanly
const scene = new Scene();
const acc = new AffectionAccessoriesController(scene);
acc.setAccessoryCatalog([
  { id: 'angel_wings', slot: 'back', url: '' },
  { id: 'fish_scarf', slot: 'neck', url: '' },
]);
for (let i = 0; i < 20; i++) {
  acc.update(0.05, {
    time: i * 0.05,
    mode: 'idle',
    musicActive: true,
    musicBeat: 0.7,
    patIntensity: 0.5,
    affectionAccessories: ['cat_ears', 'sunglasses', 'crown', 'star_halo', 'angel_wings', 'fish_scarf'],
  }, { live2dActive: true });
}
if (acc.activeIds.length !== 6) {
  throw new Error('Expected 6 active 3D accessories across head/back/neck slots, got: ' + acc.activeIds.join(','));
}
const outfits = new OutfitController(scene);
outfits.setOutfit({ id: 'sakura_idol', materials: [], hideMeshes: [] }, { animate: false });
if (outfits.activeOutfitId !== 'sakura_idol') throw new Error('OutfitController did not record outfit id');
outfits.dispose();
acc.dispose();

// 2. All showcase + equip + change_outfit actions evaluate non-trivial poses
const idle = { ...evaluateFramePose({ mode: 'idle', t: 1.0, direction: 1 }).pose };
for (const name of [
  'equip_headwear', 'equip_eyewear', 'equip_aura', 'change_outfit',
  'heart_pose', 'spin_twirl', 'cheer_victory', 'starlight_encore',
]) {
  if (!ACTION_LIBRARY[name]) throw new Error('Missing action: ' + name);
  const res = evaluateFramePose({
    mode: 'idle', t: 1.0, direction: 1, performName: name, performTime: 0.85, performDuration: 2.4,
  });
  const diff =
    Math.abs(res.pose.facingYaw - idle.facingYaw) +
    Math.abs(res.pose.lArmDown - idle.lArmDown) +
    Math.abs(res.pose.rArmDown - idle.rArmDown) +
    Math.abs(res.pose.rootY - idle.rootY);
  if (diff < 0.20) throw new Error('Action had too little motion: ' + name);
}

// 3. Live2D .motion3.json curves (Linear, Bezier, Stepped, InverseStepped)
const lin = evaluateMotionCurve([0, 0, 0, 2, 10], 1.0);
if (Math.abs(lin - 5.0) > 1e-4) throw new Error('Linear curve mismatch: ' + lin);
const bez = evaluateMotionCurve([0, 0, 1, 0.3, 0.5, 0.7, 0.5, 1, 1], 0.5);
if (bez <= 0.4 || bez >= 0.6) throw new Error('Bezier curve mismatch: ' + bez);
const stp = evaluateMotionCurve([0, 2, 2, 1, 9], 0.6);
if (stp !== 2) throw new Error('Stepped curve mismatch: ' + stp);
const parsed = parseMotion3({ Meta: { Duration: 3, Loop: true }, Curves: [{ Target: 'Parameter', Id: 'ParamAngleX', Segments: [0, 0, 0, 3, 15] }] });
if (!parsed || parsed.curves.length !== 1) throw new Error('parseMotion3 failed');

// 4. Live2D .physics3.json pendulum responds to wind force
const rigs = createPhysics3Rig({
  PhysicsSettings: [{
    Input: [{ Source: { Id: 'ParamAngleX' }, Weight: 60, Type: 'Angle', Reflect: false }],
    Output: [{ Destination: { Id: 'ParamHairFront' }, Scale: 10, Weight: 100, Reflect: false }],
    Vertices: [
      { Position: { X: 0, Y: 0 }, Mobility: 1, Delay: 0.8, Acceleration: 1, Radius: 0 },
      { Position: { X: 0, Y: 1 }, Mobility: 1, Delay: 0.8, Acceleration: 1, Radius: 1 },
    ],
  }],
});
let hairOut = 0;
for (let k = 0; k < 25; k++) {
  stepPhysics3Rig(rigs, 0.03, () => 15, (_id, delta) => { hairOut = delta; }, { windX: 1.5, windY: 0 });
}
if (Math.abs(hairOut) < 0.05) throw new Error('Physics3 rig did not respond to wind: ' + hairOut);

console.log('V41_JS_OK');
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("V41_JS_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
