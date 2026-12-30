"""Automated tests for the compact non-modal continuous WardrobePopup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QWidget

from petapp import renderer
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.wardrobe_popup import (
    WardrobePopup,
    compute_pet_visual_rect,
    compute_wardrobe_geometry,
)
from petapp.manager import PetManager
from petapp.paths import CHARACTERS_DIR, ITEMS_DIR
from petapp.profile import character_all_accessories


class WardrobePopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(ITEMS_DIR)
        cls.characters = load_characters(CHARACTERS_DIR)

    def setUp(self) -> None:
        patcher = mock.patch("petapp.web3d_view.web3d_unavailable_reason", return_value="offscreen test")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_manager(self, tmp_dir: Path) -> PetManager:
        settings = Settings(first_run=False, sound_enabled=False, auto_watch=False, social_enabled=False)
        cfg_path = tmp_dir / "settings.json"
        settings.save(cfg_path)
        return PetManager(
            self.app,
            self.characters,
            self.catalog,
            settings,
            cfg_path,
            characters_dir=CHARACTERS_DIR,
            profile_path=tmp_dir / "profile.json",
        )

    def test_continuous_3_outfits_multi_accessories_scroll_and_reopen_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mgr = self._make_manager(tmp_dir)
            self.addCleanup(mgr.shutdown)

            xingmo = next(c for c in self.characters if c.slug == "xingmo")
            win = mgr.spawn(xingmo, drop_in=False)
            assert win is not None
            fake_view = mock.MagicMock()
            win._renderer = renderer.Web3DRenderer(fake_view)
            win.show()
            self.app.processEvents()

            # 1. Context menu has direct non-submenu action for Wardrobe & preserves showcase submenu
            menu = mgr.build_context_menu(win)
            self.addCleanup(menu.deleteLater)
            wardrobe_act = next(
                (a for a in menu.actions() if "换装与 3D 饰品" in a.text()),
                None,
            )
            self.assertIsNotNone(wardrobe_act)
            assert wardrobe_act is not None
            self.assertIsNone(wardrobe_act.menu())
            self.assertTrue(
                any(a.menu() is not None and "特色表演动作" in a.text() for a in menu.actions())
            )

            # Trigger once -> opens compact non-modal wardrobe popup
            wardrobe_act.trigger()
            self.app.processEvents()
            popup = mgr._wardrobe_popup
            self.assertIsInstance(popup, WardrobePopup)
            assert popup is not None
            self.assertTrue(popup.isVisible())
            initial_pos = popup.pos()

            # Must not overlap visible pet body rect (when screen has room)
            pet_rect = compute_pet_visual_rect(win)
            self.assertFalse(
                popup.frameGeometry().intersects(pet_rect),
                f"Wardrobe {popup.frameGeometry()} overlapped pet {pet_rect}",
            )

            # 2. Switch outfits 3 times consecutively without popup ever closing or jumping
            outfit_ids = list(popup.outfit_buttons.keys())
            self.assertGreaterEqual(len(outfit_ids), 4)
            target_seq = [outfit_ids[1], outfit_ids[2], outfit_ids[3]]
            for oid in target_seq:
                popup.outfit_buttons[oid].click()
                self.app.processEvents()
                self.assertTrue(popup.isVisible(), f"Popup vanished after outfit {oid}")
                self.assertEqual(popup.pos(), initial_pos)
                self.assertEqual(mgr.active_outfit(xingmo.slug).id, oid)
                checked_outfits = [k for k, b in popup.outfit_buttons.items() if b.isChecked()]
                self.assertEqual(checked_outfits, [oid])
                self.assertEqual(popup.outfit_buttons[oid]._mark_lbl.text(), "✓")

            self.assertGreaterEqual(fake_view.set_outfit.call_count, 3)

            # 3. Force a compact scrollable height and verify scroll position persists across clicks
            popup.resize(popup.width(), 240)
            self.app.processEvents()
            sb = popup.scroll_area.verticalScrollBar()
            assert sb is not None
            self.assertGreater(sb.maximum(), 20)
            target_scroll = min(55, sb.maximum())
            sb.setValue(target_scroll)
            self.app.processEvents()

            # Equip multiple accessories across different slots, then unequip one
            catalog_map = character_all_accessories(xingmo)
            prog = mgr.profile.for_character(xingmo.slug)
            popup.accessory_buttons["sunglasses"].click()
            popup.accessory_buttons["cat_ears"].click()
            popup.accessory_buttons["cloud_halo"].click()
            self.app.processEvents()

            self.assertTrue(popup.isVisible())
            self.assertEqual(sb.value(), target_scroll)
            self.assertEqual(
                set(prog.active_accessories(catalog_map=catalog_map)),
                {"sunglasses", "cat_ears", "cloud_halo"},
            )
            for aid in ("sunglasses", "cat_ears", "cloud_halo"):
                self.assertTrue(popup.accessory_buttons[aid].isChecked())
                self.assertEqual(popup.accessory_buttons[aid]._mark_lbl.text(), "✓")

            # Same-slot headwear swap: clicking star_beret replaces cat_ears in-place cleanly
            popup.accessory_buttons["star_beret"].click()
            self.app.processEvents()
            self.assertTrue(popup.isVisible())
            self.assertEqual(sb.value(), target_scroll)
            self.assertTrue(popup.accessory_buttons["star_beret"].isChecked())
            self.assertFalse(popup.accessory_buttons["cat_ears"].isChecked())

            # Unequip one (cloud_halo) while keeping sunglasses + star_beret
            popup.accessory_buttons["cloud_halo"].click()
            self.app.processEvents()
            self.assertTrue(popup.isVisible())
            self.assertEqual(sb.value(), target_scroll)
            expected_accs = {"sunglasses", "star_beret"}
            self.assertEqual(set(prog.active_accessories(catalog_map=catalog_map)), expected_accs)
            self.assertFalse(popup.accessory_buttons["cloud_halo"].isChecked())

            # Verify live renderer state matches wardrobe checkmarks
            win._sync_web3d_renderer(100.0, 0.03)
            pushed = fake_view.push_state.call_args[0][0]
            self.assertEqual(set(pushed["affectionAccessories"]), expected_accs)

            # 4. Click "完成" closes wardrobe cleanly
            popup.done_btn.click()
            self.app.processEvents()
            self.assertFalse(popup.isVisible())
            self.assertIsNone(mgr._wardrobe_popup)

            # 5. Reopen in a brand-new manager loading the same isolated profile -> exact state restored
            mgr2 = self._make_manager(tmp_dir)
            self.addCleanup(mgr2.shutdown)
            win2 = mgr2.spawn(xingmo, drop_in=False)
            assert win2 is not None
            win2.show()
            self.app.processEvents()
            popup2 = mgr2.open_wardrobe_popup(win2)
            assert popup2 is not None
            self.assertTrue(popup2.isVisible())
            self.assertEqual(mgr2.active_outfit(xingmo.slug).id, target_seq[-1])
            self.assertTrue(popup2.outfit_buttons[target_seq[-1]].isChecked())
            checked_accs = {k for k, b in popup2.accessory_buttons.items() if b.isChecked()}
            self.assertEqual(checked_accs, expected_accs)
            popup2.close()

    def test_dismiss_via_esc_and_outside_click_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_manager(Path(tmp))
            self.addCleanup(mgr.shutdown)
            xingmo = next(c for c in self.characters if c.slug == "xingmo")
            win = mgr.spawn(xingmo, drop_in=False)
            assert win is not None
            win.show()
            self.app.processEvents()

            # Esc closes
            popup = mgr.open_wardrobe_popup(win)
            assert popup is not None
            self.assertTrue(popup.isVisible())
            esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(popup, esc)
            self.app.processEvents()
            self.assertFalse(popup.isVisible())

            # Click inside stays open; click outside closes
            popup2 = mgr.open_wardrobe_popup(win)
            assert popup2 is not None
            self.assertTrue(popup2.isVisible())
            popup2.accessory_buttons["cat_ears"].click()
            self.app.processEvents()
            self.assertTrue(popup2.isVisible())

            outside_widget = QWidget()
            self.addCleanup(outside_widget.deleteLater)
            outside_pos = QPointF(
                float(popup2.frameGeometry().right() + 80),
                float(popup2.frameGeometry().bottom() + 80),
            )
            outside_click = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(5.0, 5.0),
                outside_pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            popup2.eventFilter(outside_widget, outside_click)
            self.app.processEvents()
            self.assertFalse(popup2.isVisible())

    def test_multi_monitor_geometry_clamping_and_no_overlap(self) -> None:
        popup_sz = QSize(316, 420)

        # Primary screen: center pet -> placed to right with gap, zero overlap
        avail_main = QRect(0, 0, 1920, 1040)
        pet_center = QRect(600, 400, 160, 220)
        pos = compute_wardrobe_geometry(pet_center, popup_sz, avail_main)
        rect = QRect(pos, popup_sz)
        self.assertTrue(avail_main.contains(rect))
        self.assertFalse(rect.intersects(pet_center))
        self.assertGreater(rect.left(), pet_center.right())

        # Primary screen: pet near right edge -> flips cleanly to left
        pet_right = QRect(1720, 500, 160, 220)
        pos_l = compute_wardrobe_geometry(pet_right, popup_sz, avail_main)
        rect_l = QRect(pos_l, popup_sz)
        self.assertTrue(avail_main.contains(rect_l))
        self.assertFalse(rect_l.intersects(pet_right))
        self.assertLess(rect_l.right(), pet_right.left())

        # Secondary left monitor (negative X coordinates), pet near right edge of left monitor
        avail_left = QRect(-1920, 0, 1920, 1040)
        pet_sec_right = QRect(-200, 780, 150, 220)
        pos_sec = compute_wardrobe_geometry(pet_sec_right, popup_sz, avail_left)
        rect_sec = QRect(pos_sec, popup_sz)
        self.assertTrue(avail_left.contains(rect_sec), f"{rect_sec} clipped outside {avail_left}")
        self.assertFalse(rect_sec.intersects(pet_sec_right))

        # Ultra-narrow portrait monitor where neither side fits -> places above pet cleanly
        avail_narrow = QRect(0, 0, 420, 960)
        pet_bottom = QRect(120, 680, 180, 220)
        pos_top = compute_wardrobe_geometry(pet_bottom, popup_sz, avail_narrow)
        rect_top = QRect(pos_top, popup_sz)
        self.assertTrue(avail_narrow.contains(rect_top))
        self.assertFalse(rect_top.intersects(pet_bottom))

    def test_shawl_mesh_toggle_defaults_and_manual_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_manager(Path(tmp))
            self.addCleanup(mgr.shutdown)
            # Load a mock/private character config with mesh_toggles + night_concert hide_meshes
            xingmo = next(c for c in self.characters if c.slug == "xingmo")
            xingmo.raw["mesh_toggles"] = [
                {"id": "Xingmo_StarClip", "label": "✨ 星星发夹", "description": "星星发夹开关"}
            ]
            try:
                win = mgr.spawn(xingmo, drop_in=False)
                assert win is not None
                win.show()
                self.app.processEvents()
                popup = mgr.open_wardrobe_popup(win)
                assert popup is not None
                self.assertIn("Xingmo_StarClip", popup.mesh_toggle_buttons)
                # Default visible when no back wings & outfit doesn't hide it
                self.assertTrue(mgr.effective_mesh_visible(xingmo.slug, "Xingmo_StarClip"))
                self.assertTrue(popup.mesh_toggle_buttons["Xingmo_StarClip"].isChecked())
                # Manual click toggles OFF without closing popup
                popup.mesh_toggle_buttons["Xingmo_StarClip"].click()
                self.app.processEvents()
                self.assertTrue(popup.isVisible())
                self.assertFalse(mgr.effective_mesh_visible(xingmo.slug, "Xingmo_StarClip"))
                self.assertFalse(popup.mesh_toggle_buttons["Xingmo_StarClip"].isChecked())
                self.assertEqual(mgr.active_mesh_overrides(xingmo.slug), {"Xingmo_StarClip": False})
                # Manual click toggles back ON cleanly (clears override back to default)
                popup.mesh_toggle_buttons["Xingmo_StarClip"].click()
                self.app.processEvents()
                self.assertTrue(mgr.effective_mesh_visible(xingmo.slug, "Xingmo_StarClip"))
                self.assertEqual(mgr.active_mesh_overrides(xingmo.slug), {})
                popup.close()
            finally:
                xingmo.raw.pop("mesh_toggles", None)

    def test_all_characters_open_wardrobe_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_manager(Path(tmp))
            self.addCleanup(mgr.shutdown)
            for cfg in self.characters:
                win = mgr.spawn(cfg, drop_in=False)
                assert win is not None
                win.show()
                self.app.processEvents()
                popup = mgr.open_wardrobe_popup(win)
                assert popup is not None
                self.assertTrue(popup.isVisible())
                self.assertGreaterEqual(len(popup.accessory_buttons), 4)
                popup.close()
                win.dispose()
                if win in mgr._windows:
                    mgr._windows.remove(win)


if __name__ == "__main__":
    unittest.main()
