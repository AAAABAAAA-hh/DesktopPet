"""Regression & unit tests covering all 6 v3.2 optimizations."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QIODevice, QPointF
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from petapp import paths, renderer, vision, web3d_view
from petapp.assets import CharacterAssets, CommonAssets
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.cc0_store import CC0ModelStoreDialog, DiskThumbCache
from petapp.model import Activity
from petapp.window import PetWindow

ROOT = Path(__file__).resolve().parents[1]


def _png_bytes(color: str = "#88AACC") -> bytes:
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class OptimizationV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)
        cls.common = CommonAssets(cls.catalog, paths.ICON_FILE)

    def _make_window(self, slug: str = "xingmo") -> PetWindow:
        cfg = next(c for c in self.characters if c.slug == slug)
        assets = CharacterAssets(cfg, self.catalog, self.common)

        class _Mgr:
            audio = None
            windows: list[PetWindow] = []

        return PetWindow(
            _Mgr(),
            cfg,
            self.catalog,
            assets,
            self.common,
            Settings(first_run=False, auto_watch=False),
            drop_in=False,
        )

    # ------------------------------------------------------------------
    # Item 1: 3D transparent padding & layout metrics
    # ------------------------------------------------------------------
    def test_3d_viewport_padding_expands_canvas_without_changing_pet_box(self) -> None:
        pad_x, pad_top, pad_bottom = renderer.compute_3d_viewport_padding(144, 216)
        self.assertGreaterEqual(pad_x, 70)
        self.assertGreaterEqual(pad_top, 88)
        self.assertGreaterEqual(pad_bottom, 28)

        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        fake_view = mock.MagicMock()
        win._renderer = renderer.Web3DRenderer(fake_view)
        win._apply_layout_metrics()

        self.assertEqual(win._side, pad_x if win._pet_w == 144 else win._view_pad[0])
        self.assertGreater(win.width(), win._pet_w + 52)
        fake_view.setGeometry.assert_called()
        fake_view.set_viewport_padding.assert_called()
        # Verify normalized padding ratios were pushed cleanly
        left, top, right, bottom = fake_view.set_viewport_padding.call_args[0]
        self.assertAlmostEqual(left, right, places=4)
        self.assertGreater(left, 0.4)
        self.assertGreater(top, 0.35)
        self.assertGreater(bottom, 0.10)

    # ------------------------------------------------------------------
    # Item 4: OpenCV 2.5D face & eye landmark detection
    # ------------------------------------------------------------------
    def test_opencv_face_landmarks_detect_bundled_25d_characters(self) -> None:
        if not vision.opencv_available():
            self.skipTest("OpenCV not available")
        for slug in ("xingmo", "青岚"):
            char_dir = paths.CHARACTERS_DIR / slug
            img_path = web3d_view.anime25d_image_path(char_dir)
            if img_path is None:
                continue
            rig = web3d_view.anime25d_face_rig(char_dir, img_path)
            self.assertIsNotNone(rig, f"应检测到 {slug} 的面部关键点")
            assert rig is not None
            self.assertGreaterEqual(rig["confidence"], 0.45)
            self.assertLess(rig["leftEye"]["x"], rig["rightEye"]["x"])
            self.assertGreater(rig["leftCheek"]["y"], rig["leftEye"]["y"])
            self.assertEqual(len(rig["skinColor"]), 3)
            self.assertEqual(len(rig["lashColor"]), 3)

    # ------------------------------------------------------------------
    # Item 5: Body-zone differentiated interactions & state sync
    # ------------------------------------------------------------------
    def test_body_zone_classification_and_reactions(self) -> None:
        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        win._facing = 1
        hx, hy, hw, hh = win.config.head_rect
        bx, by, bw, bh = win.config.body_rect

        # Head top -> gentle pat without increasing anger
        head_top_pt = QPointF(
            win._side + (hx + hw * 0.5) * win._pet_w,
            win._top_space + (hy + hh * 0.22) * win._pet_h,
        )
        zone, _side = win._classify_hit_zone(head_top_pt)
        self.assertEqual(zone, "head_top")
        anger_before = win.model.anger
        win.pat_head_top()
        self.assertEqual(win._interaction_zone, "head_top")
        self.assertGreater(win._interaction_pulse, 0.9)
        self.assertLessEqual(win.model.anger, anger_before)

        # Cheek -> cheek poke raises anger and sets cheek zone
        cheek_pt = QPointF(
            win._side + (hx + hw * 0.72) * win._pet_w,
            win._top_space + (hy + hh * 0.62) * win._pet_h,
        )
        zone, side = win._classify_hit_zone(cheek_pt)
        self.assertEqual(zone, "cheek")
        self.assertEqual(side, 1)
        win._bubble = None
        win.poke(zone="cheek", side=side)
        self.assertEqual(win._interaction_zone, "cheek")
        self.assertGreater(win.model.anger, anger_before)

        # Belly -> ticklish belly reaction
        belly_pt = QPointF(
            win._side + (bx + bw * 0.5) * win._pet_w,
            win._top_space + (by + bh * 0.25) * win._pet_h,
        )
        zone, _side = win._classify_hit_zone(belly_pt)
        self.assertEqual(zone, "belly")
        win._bubble = None
        win.poke_belly()
        self.assertEqual(win._interaction_zone, "belly")
        self.assertIsNotNone(win._bubble)
        self.assertIn(win._bubble.text, win.config.lines["belly"])

    def test_sync_web3d_renderer_pushes_perched_pet_height_and_zone(self) -> None:
        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        fake_view = mock.MagicMock()
        win._renderer = renderer.Web3DRenderer(fake_view)
        win._perch_hwnd = 424242
        win._set_mode(Activity.SIT.value)
        win._trigger_zone_feedback("belly", -1)
        win._sync_web3d_renderer(time.monotonic(), 0.03)
        fake_view.push_state.assert_called_once()
        pushed = fake_view.push_state.call_args[0][0]
        self.assertTrue(pushed["perched"])
        self.assertEqual(pushed["petHeight"], win._pet_h)
        self.assertEqual(pushed["interactionZone"], "belly")
        self.assertEqual(pushed["interactionSide"], -1)
        self.assertGreater(pushed["interactionPulse"], 0.9)

    # ------------------------------------------------------------------
    # Item 6: Persistent CC0 thumbnail disk cache (safe names + LRU cap)
    # ------------------------------------------------------------------
    def test_disk_thumb_cache_safe_filenames_persistence_and_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cc0_thumbs"
            cache = DiskThumbCache(cache_dir, max_files=3, max_bytes=120_000)

            # Path traversal / reserved Windows names stay strictly inside cache_dir
            for bad_id in ("../../etc/passwd", "CON", "NUL", "a/b\\c\x00d"):
                p = cache.cache_path(bad_id, "https://example.com/t.png")
                self.assertTrue(p.is_relative_to(cache_dir.resolve()))

            raw = _png_bytes("#9966CC")
            written = cache.put_bytes("model_1", "https://example.com/1.png", raw)
            self.assertIsNotNone(written)
            assert written is not None
            self.assertTrue(written.is_file())
            self.assertEqual(cache.get_bytes("model_1", "https://example.com/1.png"), raw)
            # Different URL for same ID does not collide with stale image
            self.assertIsNone(cache.get_bytes("model_1", "https://example.com/1_v2.png"))

            # Enforce max_files=3 eviction (oldest mtime removed first)
            for idx in range(2, 6):
                time.sleep(0.015)
                cache.put_bytes(f"model_{idx}", f"https://example.com/{idx}.png", raw)
            remaining = list(cache_dir.glob("*.img"))
            self.assertLessEqual(len(remaining), 3)
            self.assertIsNotNone(cache.get_bytes("model_5", "https://example.com/5.png"))

            # CC0ModelStoreDialog hits disk cache directly on reopen (zero network fetch)
            entry = {
                "id": "online_cached_hero",
                "name": "缓存测试",
                "subtitle": "test",
                "style": "anime",
                "size": "5MB",
                "license": "CC0",
                "url": "https://example.com/hero.vrm",
                "thumbnail_url": "https://example.com/hero.png",
            }
            cache.put_bytes(entry["id"], entry["thumbnail_url"], raw)
            dlg = CC0ModelStoreDialog(None, thumb_cache_dir=cache_dir)
            self.addCleanup(dlg.close)
            pix = dlg._local_pixmap(entry)
            self.assertFalse(pix.isNull(), "二次打开 CC0 模型库应直接命中磁盘缩略图缓存")

    # ------------------------------------------------------------------
    # Frontend JS mathematical verification for Items 1, 2, 3, 4, 5
    # ------------------------------------------------------------------
    def test_js_v32_camera_padding_circadian_walk_study_perch_and_25d_face(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
import * as THREE from 'three';
import { applyViewportPadding, computeCircadianLighting } from './src/stage_helpers.js';
import { BookPropController, computeStudyPageTurn } from './src/book_prop.js';
import { evaluateFramePose } from './src/pose_engine.js';
import { Anime25DMesh } from './src/anime25d.js';

// 1. Off-axis viewport padding preserves pixel-exact character framing while unclipping jump/arms
const camUnpadded = new THREE.PerspectiveCamera(26, 144 / 216, 0.1, 40);
camUnpadded.position.set(0, 0.80, 3.55);
camUnpadded.lookAt(0, 0.72, 0);
camUnpadded.updateMatrixWorld(true);
applyViewportPadding(camUnpadded, 144, 216, { left: 0, right: 0, top: 0, bottom: 0 });

const pad = { left: 0.50, right: 0.50, top: 0.42, bottom: 0.14 };
const padW = 144 * 2.0;
const padH = 216 * 1.56;
const camPadded = new THREE.PerspectiveCamera(26, 1, 0.1, 40);
camPadded.position.set(0, 0.80, 3.55);
camPadded.lookAt(0, 0.72, 0);
camPadded.updateMatrixWorld(true);
applyViewportPadding(camPadded, padW, padH, pad);

function projectToLogicalPx(cam, w, h, pt, offX = 0, offY = 0) {
  const v = pt.clone().project(cam);
  const px = (v.x * 0.5 + 0.5) * w - offX;
  const py = (0.5 - v.y * 0.5) * h - offY;
  return { px, py, ndcX: v.x, ndcY: v.y };
}
const headTop = new THREE.Vector3(0, 1.52, 0);
const p0 = projectToLogicalPx(camUnpadded, 144, 216, headTop, 0, 0);
const p1 = projectToLogicalPx(camPadded, padW, padH, headTop, 144 * 0.50, 216 * 0.42);
if (Math.abs(p0.px - p1.px) > 0.05 || Math.abs(p0.py - p1.py) > 0.05) {
  throw new Error('Padded projection shifted logical pixel position: ' + JSON.stringify({ p0, p1 }));
}
// Non-zero X point MUST also match 1:1 (catches horizontal aspect squish in setViewOffset!)
const sidePt = new THREE.Vector3(0.35, 1.0, 0);
const s0 = projectToLogicalPx(camUnpadded, 144, 216, sidePt, 0, 0);
const s1 = projectToLogicalPx(camPadded, padW, padH, sidePt, 144 * 0.50, 216 * 0.42);
if (Math.abs(s0.px - s1.px) > 0.05 || Math.abs(s0.py - s1.py) > 0.05) {
  throw new Error('Padded projection squished horizontal aspect ratio: ' + JSON.stringify({ s0, s1 }));
}
// High jump + raised hands (y = 2.05) and wide waving hand (x = 0.92) must be strictly inside [-1, 1] NDC!
const highHand = new THREE.Vector3(0, 2.05, 0).project(camPadded);
const wideHand = new THREE.Vector3(0.92, 1.15, 0).project(camPadded);
if (Math.abs(highHand.y) > 0.95 || Math.abs(wideHand.x) > 0.95) {
  throw new Error('Large motion still clipped in padded frustum: ' + JSON.stringify({ highHand, wideHand }));
}

// 2. Idle procedural headYaw no longer bakes lookX (prevents VRMA head-tracking fight)
const idleA = { ...evaluateFramePose({ mode: 'idle', t: 2.0, lookX: -1.0, lookY: 0.8, direction: 1 }).pose };
const idleB = { ...evaluateFramePose({ mode: 'idle', t: 2.0, lookX: 1.0, lookY: -0.8, direction: 1 }).pose };
if (Math.abs(idleA.headYaw - idleB.headYaw) > 1e-6 || Math.abs(idleA.headPitch - idleB.headPitch) > 1e-6) {
  throw new Error('Mouse look-at leaked into procedural head channels');
}

// 3A. Walk gait scales cleanly to zero at rest (zero foot sliding) and turns ~49 deg when moving
const walkStill = { ...evaluateFramePose({ mode: 'walk', t: 5.0, direction: 1, walkPhase: 1.5, walkAmp: 0.0 }).pose };
const walkFull = { ...evaluateFramePose({ mode: 'walk', t: 5.0, direction: 1, walkPhase: 1.5, walkAmp: 1.0 }).pose };
if (Math.abs(walkStill.lThighFwd) > 1e-5 || Math.abs(walkFull.lThighFwd) < 0.30) {
  throw new Error('Walk stride did not scale with walkAmp');
}
if (walkFull.facingYaw < 0.80) {
  throw new Error('Walk 3/4 facingYaw too narrow: ' + walkFull.facingYaw);
}

// 3B. Study pose + 3D book prop with animated page turning
const studyRes = { ...evaluateFramePose({ mode: 'study', t: 4.0, perched: false, direction: 1 }).pose };
if (studyRes.headPitch < 0.20 || studyRes.lElbowIn < 0.9) {
  throw new Error('Study pose did not tilt head / raise reading arms');
}
const turnMid = computeStudyPageTurn(4.0);
const turnIdle = computeStudyPageTurn(1.0);
if (turnIdle !== 0 || turnMid <= 0.1 || turnMid >= 0.99) {
  throw new Error('Study page turn timing unexpected: ' + JSON.stringify({ turnIdle, turnMid }));
}
const scene = new THREE.Scene();
const book = new BookPropController(scene);
book.update(0.2, { mode: 'study', time: 4.0, facingYaw: 0.1 }, null, null, null);
if (!book.visible) throw new Error('BookPropController stayed hidden during study mode');
book.dispose();

// 3C. Perched sit pose differs from floor sit (dangling legs + chin prop)
const floorSit = { ...evaluateFramePose({ mode: 'sit', t: 1.2, perched: false, direction: 1 }).pose };
const perchSit = { ...evaluateFramePose({ mode: 'sit', t: 1.2, perched: true, direction: 1 }).pose };
if (perchSit.rElbowIn <= floorSit.rElbowIn + 0.5) {
  throw new Error('Perched sit did not raise cheek-prop arm');
}

// 4. Anime25D accepts faceRig & updates blush/happyEyes cleanly in headless mode
const fakeTex = { image: { width: 720, height: 1080 }, colorSpace: '', anisotropy: 1, dispose() {} };
const fakeRig = {
  confidence: 0.9,
  leftEye: { x: 0.45, y: 0.20, rx: 0.025, ry: 0.015 },
  rightEye: { x: 0.55, y: 0.20, rx: 0.025, ry: 0.015 },
  leftCheek: { x: 0.43, y: 0.24, rx: 0.03, ry: 0.014 },
  rightCheek: { x: 0.57, y: 0.24, rx: 0.03, ry: 0.014 },
  skinColor: [250, 224, 212],
  lashColor: [48, 36, 44],
};
const a25 = new Anime25DMesh(fakeTex, fakeRig);
a25.update(0.1, { mode: 'study', time: 4.0, lookX: 0, lookY: 0, scaleX: 1, scaleY: 1, rootY: 0, bodyTiltZ: 0, patIntensity: 0.9, interactionZone: 'cheek', interactionPulse: 0.8 });
if (a25.blushAlpha <= 0.1) throw new Error('Anime25D blushAlpha did not react to pat/cheek');
a25.dispose();

// 5A. Circadian lighting transitions smoothly from midday to golden hour to late night
const day = computeCircadianLighting(13.5);
const sunset = computeCircadianLighting(17.8);
const night = computeCircadianLighting(23.5);
if (!(day.keyInt > night.keyInt && sunset.keyColor.r > sunset.keyColor.b && night.rimInt > day.rimInt)) {
  throw new Error('Circadian lighting curve invalid: ' + JSON.stringify({ dayInt: day.keyInt, nightInt: night.keyInt, nightRim: night.rimInt }));
}

// 5B. Body-zone cheek / belly reactions deform pose channels cleanly
const idleRef = { ...evaluateFramePose({ mode: 'idle', t: 1.0, direction: 1 }).pose };
const cheekPose = { ...evaluateFramePose({ mode: 'idle', t: 1.0, interactionZone: 'cheek', interactionPulse: 1.0, interactionSide: 1 }).pose };
const bellyPose = { ...evaluateFramePose({ mode: 'idle', t: 1.0, interactionZone: 'belly', interactionPulse: 1.0, interactionSide: 1 }).pose };
if (cheekPose.headRoll <= idleRef.headRoll + 0.1 || bellyPose.spineFwd <= idleRef.spineFwd + 0.08) {
  throw new Error('Body-zone reactions did not modulate pose');
}

console.log('V32_JS_OK');
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("V32_JS_OK", proc.stdout)

    # ------------------------------------------------------------------
    # Frozen / Unzipped 3D model loading & fallback regressions
    # ------------------------------------------------------------------
    def test_frozen_webengine_env_and_build_qt_conf_patch(self) -> None:
        import main as app_main
        from tools import build_exe

        with tempfile.TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "Deskling"
            meipass = dist_dir / "_internal"
            qt6 = meipass / "PyQt6" / "Qt6"
            proc_dir = qt6 / "lib" / "qt6"
            res_dir = qt6 / "resources"
            loc_dir = qt6 / "translations" / "qtwebengine_locales"
            proc_dir.mkdir(parents=True)
            res_dir.mkdir(parents=True)
            loc_dir.mkdir(parents=True)
            (proc_dir / "QtWebEngineProcess.exe").write_bytes(b"MZ")
            (proc_dir / "qt.conf").write_text("[Paths]\nPrefix = ..\n", encoding="utf-8")
            (res_dir / "icudtl.dat").write_bytes(b"ICU")
            (res_dir / "qtwebengine_resources.pak").write_bytes(b"PAK")
            (meipass / "petapp" / "web3d" / "dist").mkdir(parents=True)
            (meipass / "petapp" / "web3d" / "index.html").write_text("<html/>", encoding="utf-8")
            (meipass / "petapp" / "web3d" / "dist" / "pet3d.bundle.js").write_text("js", encoding="utf-8")
            (meipass / "characters" / "xiaoman").mkdir(parents=True)
            (meipass / "characters" / "xiaoman" / "model.vrm").write_bytes(b"glTF")
            (meipass / "cv2" / "data").mkdir(parents=True)
            (meipass / "cv2" / "data" / "haarcascade_frontalface_default.xml").write_text(
                "<opencv_storage/>", encoding="utf-8"
            )
            (qt6 / "bin").mkdir(parents=True, exist_ok=True)
            (qt6 / "bin" / "Qt6WebEngineCore.dll").write_bytes(b"DLL")
            (loc_dir / "en-US.pak").write_bytes(b"LOC")
            (meipass / "assets" / "animations").mkdir(parents=True, exist_ok=True)
            (meipass / "assets" / "animations" / "idle_loop.vrma").write_bytes(b"glTF")
            (meipass / "assets" / "templates").mkdir(parents=True, exist_ok=True)
            (meipass / "assets" / "templates" / "shibainu.glb").write_bytes(b"glTF")
            (meipass / "assets" / "templates" / "fox.glb").write_bytes(b"glTF")
            (meipass / "assets" / "templates" / "husky.glb").write_bytes(b"glTF")
            (meipass / "assets" / "models").mkdir(parents=True, exist_ok=True)
            (meipass / "assets" / "models" / "mobilenetv2-12.onnx").write_bytes(b"ONNX")

            # build_exe fixes Conda's broken `Prefix = ..` to `Prefix = ../..`
            build_exe._patch_qtwebengine_conf(dist_dir)
            patched = (proc_dir / "qt.conf").read_text(encoding="utf-8")
            self.assertIn("Prefix = ../..", patched)
            self.assertEqual(build_exe._verify_frozen_3d_bundle(dist_dir), [])

            # main._configure_frozen_webengine_env exports exact runtime paths
            with mock.patch.object(app_main.sys, "frozen", True, create=True), mock.patch.object(
                app_main.sys, "_MEIPASS", str(meipass), create=True
            ), mock.patch.dict(os.environ, {}, clear=False):
                for key in (
                    "QTWEBENGINEPROCESS_PATH",
                    "QTWEBENGINE_RESOURCES_PATH",
                    "QTWEBENGINE_LOCALES_PATH",
                ):
                    os.environ.pop(key, None)
                app_main._configure_frozen_webengine_env()
                self.assertEqual(
                    Path(os.environ["QTWEBENGINEPROCESS_PATH"]),
                    proc_dir / "QtWebEngineProcess.exe",
                )
                self.assertEqual(Path(os.environ["QTWEBENGINE_RESOURCES_PATH"]), res_dir)
                self.assertEqual(Path(os.environ["QTWEBENGINE_LOCALES_PATH"]), loc_dir)

    def test_ensure_characters_dir_upgrades_legacy_2d_copy_with_bundled_3d(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bundled = base / "bundled_chars"
            appdata_chars = base / "appdata_chars"
            (bundled / "xiaoman").mkdir(parents=True)
            (bundled / "xiaoman" / "config.json").write_text('{"name":"bundled"}', encoding="utf-8")
            (bundled / "xiaoman" / "model.vrm").write_bytes(b"glTF_VRM")
            (bundled / "xingmo").mkdir(parents=True)
            (bundled / "xingmo" / "anime25d.json").write_text('{"mode":"anime25d"}', encoding="utf-8")
            (bundled / "xingmo" / "body_full.png").write_bytes(b"PNG")

            # Simulate legacy 2D character folders already existing in %APPDATA%
            (appdata_chars / "xiaoman").mkdir(parents=True)
            (appdata_chars / "xiaoman" / "config.json").write_text('{"name":"user_custom"}', encoding="utf-8")
            (appdata_chars / "xingmo").mkdir(parents=True)
            (appdata_chars / "xingmo" / "config.json").write_text('{"name":"elaina_user"}', encoding="utf-8")

            with mock.patch.object(paths, "FROZEN", True), mock.patch.object(
                paths, "BUNDLED_CHARACTERS_DIR", bundled
            ), mock.patch.object(paths, "CHARACTERS_DIR", appdata_chars):
                paths.ensure_characters_dir()

            self.assertTrue((appdata_chars / "xiaoman" / "model.vrm").is_file())
            self.assertEqual(
                (appdata_chars / "xiaoman" / "config.json").read_text(encoding="utf-8"),
                '{"name":"user_custom"}',
                "不得覆盖用户已有 config.json",
            )
            self.assertTrue((appdata_chars / "xingmo" / "anime25d.json").is_file())
            self.assertTrue((appdata_chars / "xingmo" / "body_full.png").is_file())

    def test_runtime_3d_failure_falls_back_cleanly_to_2d_renderer(self) -> None:
        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        fake_view = mock.MagicMock()
        win._renderer = renderer.Web3DRenderer(fake_view)
        win._apply_layout_metrics()
        self.assertTrue(win._renderer.is_3d)

        win._fallback_to_2d_renderer("WebGL init failed")
        self.assertFalse(win._renderer.is_3d)
        self.assertEqual(win._side, 26)
        fake_view.dispose.assert_called_once()

    def test_import_dialog_defaults_to_live_25d_and_packager_supports_anime25d(self) -> None:
        from petapp import packager
        from petapp.dialogs.import_dialog import CharacterImportDialog

        dlg = CharacterImportDialog(None)
        self.addCleanup(dlg.close)
        dlg._name_edit.setText("幻化测试")
        info = dlg.info()
        # v4.0 upgrades default image import to smart visual auto-routing (human VRM vs cat/dog 3D)
        self.assertEqual(info.generation_mode, "auto_3d")
        self.assertFalse(info.recreate_3d)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "portrait.png"
            img = QImage(360, 540, QImage.Format.Format_ARGB32)
            img.fill(QColor(0, 0, 0, 0))
            for y in range(60, 480):
                for x in range(110, 250):
                    img.setPixelColor(x, y, QColor(245, 215, 200, 255))
            img.save(str(src), "PNG")
            cfg = packager.package_character(
                src,
                base / "chars",
                name="立体测试",
                generation_mode="anime25d",
                ai_cutout=False,
            )
            self.assertTrue((cfg.folder / "anime25d.json").is_file())
            self.assertTrue(web3d_view.character_has_3d(cfg.folder))

    def test_js_all_motions_anatomical_limits_and_no_head_spin(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
import * as THREE from 'three';
import { evaluateFramePose, IDLE_MICRO_NAMES, ACTION_LIBRARY } from './src/pose_engine.js';
import { clampBoneRotationYXZ } from './src/stage_helpers.js';

function check(label, fn) {
  for (let i = 0; i <= 24; i++) {
    const p = i / 24;
    const pose = fn(p).pose;
    if (Math.abs(pose.lElbowUp) > 0.20 || Math.abs(pose.rElbowUp) > 0.20) {
      throw new Error(label + ' sideways elbow bend: ' + pose.lElbowUp + '/' + pose.rElbowUp);
    }
    if (Math.abs(pose.headYaw) > 0.35 || Math.abs(pose.headPitch) > 0.35 || Math.abs(pose.headRoll) > 0.35) {
      throw new Error(label + ' extreme head angle');
    }
    for (const [k, v] of Object.entries(pose)) {
      if (!Number.isFinite(v)) throw new Error(label + ' non-finite ' + k);
    }
  }
}

check('idle', (p) => evaluateFramePose({ mode: 'idle', t: p * 15, lookX: -1, lookY: 1, direction: 1 }));
check('walk', (p) => evaluateFramePose({ mode: 'walk', t: p * 4, walkPhase: p * Math.PI * 2, walkAmp: 1.0, direction: 1 }));
check('sit_floor', (p) => evaluateFramePose({ mode: 'sit', t: p * 6, perched: false, direction: 1 }));
check('sit_perch', (p) => evaluateFramePose({ mode: 'sit', t: p * 6, perched: true, direction: 1 }));
check('study', (p) => evaluateFramePose({ mode: 'study', t: p * 5, perched: false, direction: 1 }));
check('sleep', (p) => evaluateFramePose({ mode: 'sleep', t: p * 6, direction: 1 }));
check('drag', (p) => evaluateFramePose({ mode: 'drag', t: p * 4, hangAngle: 0.25, direction: 1 }));
check('rage', (p) => evaluateFramePose({ mode: 'rage', t: p * 3, modeElapsed: p * 3, direction: 1 }));
for (const m of IDLE_MICRO_NAMES) check('micro:' + m, (p) => evaluateFramePose({ mode: 'idle', t: p * 3, idleMicroName: m, idleMicroTime: p * 3, idleMicroDuration: 3, direction: 1 }));
for (const a of Object.keys(ACTION_LIBRARY)) check('action:' + a, (p) => evaluateFramePose({ mode: 'idle', t: p * 3, performName: a, performTime: p * 3, performDuration: 3, direction: 1 }));

// Clamp extreme VRMA lookaround neck/head angles
const crazy = new THREE.Quaternion().setFromEuler(new THREE.Euler(0.6, 0.85, 0.5, 'YXZ'));
clampBoneRotationYXZ(crazy, 0.32, 0.28, 0.30, 0.22);
const e = new THREE.Euler().setFromQuaternion(crazy, 'YXZ');
if (Math.abs(e.y) > 0.321 || Math.abs(e.x) > 0.301 || Math.abs(e.z) > 0.221) {
  throw new Error('clampBoneRotationYXZ failed: ' + JSON.stringify(e));
}
console.log('ANATOMY_OK');
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("ANATOMY_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
