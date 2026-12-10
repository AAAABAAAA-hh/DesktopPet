"""Unit tests for Deskling v2 3D/2.5D features, smooth walk, and cloud GLB parsing."""

from __future__ import annotations

import os
import shutil
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication

from petapp.assets import CharacterAssets, CommonAssets
from petapp.cloud_ai import _extract_glb_candidates
from petapp.config import Catalog, Settings, load_characters
from petapp.model import Activity
from petapp.web3d_view import WEB3D_BUNDLE, WEB3D_INDEX, character_has_3d
from petapp.window import PetWindow

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class V2FeaturesTests(unittest.TestCase):
    app: QApplication | None = None

    @classmethod
    def setUpClass(cls) -> None:
        DATA.mkdir(exist_ok=True)
        cls.app = QApplication.instance() or QApplication([])

    def make_temp_dir(self) -> Path:
        folder = DATA / f"_test_v2_{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def test_extract_glb_candidates_prefers_canonical_and_deduplicates(self) -> None:
        base = "https://example.hf.space"
        payload = [
            {
                "url": "https://example.hf.space/call/gen/file=/tmp/mesh.glb",
                "path": "/tmp/mesh.glb",
            },
            {"nested": [{"path": "/tmp/preview.png", "url": "https://example.hf.space/file=/tmp/preview.png"}]},
            {"url": "https://example.hf.space/file=/tmp/mesh.glb"},
        ]
        urls = _extract_glb_candidates(payload, base)
        self.assertGreaterEqual(len(urls), 2)
        self.assertEqual(urls[0], "https://example.hf.space/file=/tmp/mesh.glb")
        self.assertEqual(urls[1], "https://example.hf.space/gradio_api/file=/tmp/mesh.glb")
        # Non-GLB assets must be excluded and URLs must be deduplicated
        self.assertEqual(len(urls), len(set(urls)))
        for url in urls:
            self.assertIn(".glb", url.lower())

    def test_web3d_bundle_and_character_has_3d(self) -> None:
        self.assertTrue(WEB3D_INDEX.is_file(), f"Missing {WEB3D_INDEX}")
        self.assertTrue(WEB3D_BUNDLE.is_file(), f"Missing {WEB3D_BUNDLE}")
        bundle_text = WEB3D_BUNDLE.read_text(encoding="utf-8", errors="ignore")
        self.assertIn("setPaused", bundle_text)
        self.assertIn("loadAnime25D", bundle_text)

        tmp = self.make_temp_dir()
        self.assertFalse(character_has_3d(tmp))
        (tmp / "anime25d.json").write_text('{"mode":"anime25d"}', encoding="utf-8")
        self.assertTrue(character_has_3d(tmp))

        tmp_glb = self.make_temp_dir()
        (tmp_glb / "model.glb").write_bytes(b"glTF")
        self.assertTrue(character_has_3d(tmp_glb))

        tmp_vrm = self.make_temp_dir()
        (tmp_vrm / "model.vrm").write_bytes(b"glTF")
        self.assertTrue(character_has_3d(tmp_vrm))

    def test_settings_default_max_pets_is_two(self) -> None:
        s = Settings()
        self.assertEqual(s.max_pets, 2)

    def test_cc0_vrm_catalog_has_valid_entries(self) -> None:
        from petapp.cloud_ai import CC0_VRM_CATALOG, get_cc0_vrm_entry

        self.assertGreaterEqual(len(CC0_VRM_CATALOG), 6)
        ids = set()
        for item in CC0_VRM_CATALOG:
            self.assertEqual(item["license"], "CC0")
            self.assertTrue(item["url"].endswith(".vrm"))
            self.assertNotIn(item["id"], ids)
            ids.add(item["id"])
        entry = get_cc0_vrm_entry("darkness_shibu")
        self.assertEqual(entry["name"], "暗影汐布")
        with self.assertRaises(ValueError):
            get_cc0_vrm_entry("nonexistent_id")

    def test_online_vrma_catalog_has_valid_entries(self) -> None:
        from petapp.cloud_ai import ONLINE_VRMA_CATALOG

        self.assertGreaterEqual(len(ONLINE_VRMA_CATALOG), 8)
        for item in ONLINE_VRMA_CATALOG:
            self.assertTrue(item["url"].endswith(".vrma"))
            self.assertEqual(item["license"], "MIT")

    def test_smooth_walk_step_moves_bounces_and_finishes(self) -> None:
        chars = load_characters(ROOT / "characters")
        cfg = chars[0]
        catalog = Catalog.load(ROOT / "assets" / "items")
        common = CommonAssets(catalog, ROOT / "assets" / "icon.png")
        assets = CharacterAssets(cfg, catalog, common)
        settings = Settings()

        class _DummyManager:
            audio = None
            windows: list[PetWindow] = []

        win = PetWindow(
            _DummyManager(),
            cfg,
            catalog,
            assets,
            common,
            settings,
            drop_in=False,
        )
        self.addCleanup(win.dispose)

        rect = QRect(0, 0, 800, 600)
        with patch.object(win, "_current_screen_rect", return_value=rect):
            win._mode = Activity.WALK.value
            win._direction = 1
            win._facing = 1
            win._x = 200.0
            win._vx = 0.0
            now = time.monotonic()
            win._walk_until = now + 2.0

            win._smooth_walk_step(now, 0.05)
            self.assertGreater(win._x, 200.0)
            self.assertEqual(win._facing, 1)

            # Reaching right edge flips direction cleanly to -1
            win._x = 790.0
            win._direction = 1
            win._smooth_walk_step(now + 0.1, 0.05)
            self.assertEqual(win._direction, -1)
            self.assertEqual(win._facing, -1)

            # Passing walk_until returns to IDLE and resets horizontal velocity
            win._smooth_walk_step(now + 2.5, 0.05)
            self.assertEqual(win._mode, Activity.IDLE.value)
            self.assertEqual(win._vx, 0.0)


if __name__ == "__main__":
    unittest.main()
