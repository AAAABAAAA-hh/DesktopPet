"""Tests for local AI anime recreation and 3D VRM / Chibi3D packaging."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from petapp import ai_recreate, packager
from petapp.web3d_view import character_has_3d


class AIRecreateAnd3DTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_portrait(self, path: Path) -> None:
        img = QImage(240, 360, QImage.Format.Format_RGBA8888)
        img.fill(QColor(0, 0, 0, 0))
        for y in range(20, 110):
            for x in range(70, 170):
                img.setPixelColor(x, y, QColor(70, 50, 120, 255))
        for y in range(110, 260):
            for x in range(60, 180):
                img.setPixelColor(x, y, QColor(50, 110, 200, 255))
        for y in range(260, 345):
            for x in range(80, 160):
                img.setPixelColor(x, y, QColor(40, 40, 55, 255))
        img.save(str(path), "PNG")

    def test_recreate_3d_writes_chibi3d_spec_and_stylizes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "portrait.png"
            chars = root / "characters"
            chars.mkdir()
            self._make_portrait(src)

            cfg = packager.package_character(
                src,
                chars,
                name="测试二次元",
                recreate_3d=True,
                anime_style="shinkai",
                ai_cutout=False,
            )
            self.assertTrue(character_has_3d(cfg.folder))
            marker_path = cfg.folder / "anime25d.json"
            self.assertTrue(marker_path.is_file())
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            self.assertEqual(marker.get("mode"), "anime25d")

    def test_vrm_direct_import_packages_character(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_vrm = root / "demo.vrm"
            fake_vrm.write_bytes(b"glTF\x02\x00\x00\x00")
            chars = root / "characters"
            chars.mkdir()

            cfg = packager.package_character(
                fake_vrm,
                chars,
                name="测试VRM",
            )
            self.assertTrue((cfg.folder / "model.vrm").is_file())
            self.assertTrue(character_has_3d(cfg.folder))
            self.assertIsNotNone(cfg.expression_path("normal"))

    def test_glb_direct_import_packages_character(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_glb = root / "figure.glb"
            fake_glb.write_bytes(b"glTF\x02\x00\x00\x00")
            chars = root / "characters"
            chars.mkdir()

            cfg = packager.package_character(
                fake_glb,
                chars,
                name="混元3D测试",
            )
            self.assertTrue((cfg.folder / "model.glb").is_file())
            self.assertTrue(character_has_3d(cfg.folder))
            self.assertIsNotNone(cfg.expression_path("normal"))


if __name__ == "__main__":
    unittest.main()
