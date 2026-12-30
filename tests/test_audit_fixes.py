"""Comprehensive regression tests covering all P0/P1/P2 audit fixes."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit

from petapp import audio, cloud_ai, net, packager, paths, sockets, theme, web3d_view, win32
from petapp.assets import CharacterAssets, CommonAssets
from petapp.config import MAX_PETS_LIMIT, Catalog, Settings, load_character, load_characters
from petapp.dialogs import CC0ModelStoreDialog, SettingsDialog
from petapp.manager import PetManager
from petapp.model import Activity
from petapp.tray import TrayController
from petapp.window import PetWindow

ROOT = Path(__file__).resolve().parents[1]


class SecurityAndServerTests(unittest.TestCase):
    def test_local_asset_server_enforces_token_allowlist_etag_and_no_wildcard_cors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_chars = base / "appdata_characters"
            fake_user_anim = base / "appdata_animations"
            fake_chars.mkdir()
            fake_user_anim.mkdir()
            sample_vrm = fake_chars / "demo" / "model.vrm"
            sample_vrm.parent.mkdir()
            sample_vrm.write_bytes(b"glTF\x02\x00\x00\x00demo")
            override_anim = fake_user_anim / "jump.vrma"
            override_anim.write_bytes(b"glTF\x02\x00\x00\x00anim")

            with mock.patch.object(paths, "CHARACTERS_DIR", fake_chars), mock.patch.object(
                paths, "USER_ANIMATIONS_DIR", fake_user_anim
            ):
                server = web3d_view._LocalAssetServer()
                try:
                    # Frozen-like external CHARACTERS_DIR and USER_ANIMATIONS_DIR resolve cleanly.
                    vrm_url = server.url_for(sample_vrm)
                    anim_url = server.url_for(override_anim)
                    self.assertIn("/characters/demo/model.vrm", vrm_url)
                    self.assertIn("/user-animations/jump.vrma", anim_url)

                    # Unlisted paths (such as settings.json) cannot even generate a URL.
                    with self.assertRaises(ValueError):
                        server.url_for(paths.SETTINGS_FILE)

                    # Valid token fetches asset with strict headers & ETag caching.
                    with urllib.request.urlopen(vrm_url, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(resp.read(), b"glTF\x02\x00\x00\x00demo")
                        self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))
                        self.assertEqual(resp.headers.get("Cross-Origin-Resource-Policy"), "same-origin")
                        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                        etag = resp.headers.get("ETag")
                        self.assertTrue(etag)

                    req_304 = urllib.request.Request(vrm_url, headers={"If-None-Match": str(etag)})
                    with self.assertRaises(urllib.error.HTTPError) as ctx304:
                        urllib.request.urlopen(req_304, timeout=5)
                    self.assertEqual(ctx304.exception.code, 304)

                    # Missing or wrong token returns 403.
                    base_url = f"http://127.0.0.1:{server.port}"
                    for bad_path in (
                        "/data/settings.json",
                        "/.git/HEAD",
                        "/t/wrongtoken/characters/demo/model.vrm",
                        f"/t/{server.token}/characters/",
                        f"/t/{server.token}/characters/../settings.json",
                    ):
                        with self.assertRaises(urllib.error.HTTPError) as ctx:
                            urllib.request.urlopen(base_url + bad_path, timeout=5)
                        self.assertIn(ctx.exception.code, (403, 404))
                finally:
                    server.stop()

    def test_discover_vrma_prefers_user_override_over_bundled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bundled = base / "bundled"
            user_anim = base / "user"
            bundled.mkdir()
            user_anim.mkdir()
            (bundled / "jump.vrma").write_bytes(b"glTFbundled")
            (user_anim / "jump.vrma").write_bytes(b"glTFuser")

            with mock.patch.object(paths, "BUNDLED_ANIMATIONS_DIR", bundled), mock.patch.object(
                paths, "USER_ANIMATIONS_DIR", user_anim
            ):
                server = web3d_view._LocalAssetServer()
                try:
                    _idle, mapping = web3d_view.discover_vrma_library(server)
                    self.assertIn("jump", mapping)
                    self.assertIn("/user-animations/jump.vrma", mapping["jump"])
                finally:
                    server.stop()

    def test_net_url_validation_and_sanitization(self) -> None:
        with self.assertRaises(ValueError):
            net.validate_url("file:///C:/Windows/win.ini")
        with self.assertRaises(ValueError):
            net.validate_url("http://example.com/model.vrm")
        with self.assertRaises(ValueError):
            net.validate_url("https://127.0.0.1/secret")
        with self.assertRaises(ValueError):
            net.validate_url("https://169.254.169.254/latest/meta-data/")

        # Local OpenAI-compatible API allowed only when explicitly opted in.
        self.assertEqual(
            net.validate_url("http://127.0.0.1:8000/v1/images", allow_localhost_http=True),
            "http://127.0.0.1:8000/v1/images",
        )
        # Clash/TUN Fake-IP (198.18.0.0/15) must NOT block public HTTPS domains,
        # while literal 198.18.x.x URLs and LAN DNS rebinding remain blocked.
        with self.assertRaises(ValueError):
            net.validate_url("https://198.18.0.22/model.vrm")
        with mock.patch.object(net, "_has_active_proxy", return_value=False), mock.patch.object(
            net.socket,
            "getaddrinfo",
            return_value=[(2, 1, 0, "", ("198.18.0.22", 443))],
        ):
            self.assertEqual(
                net.validate_url("https://raw.githubusercontent.com/org/repo/main/a.json"),
                "https://raw.githubusercontent.com/org/repo/main/a.json",
            )
        with mock.patch.object(net, "_has_active_proxy", return_value=False), mock.patch.object(
            net.socket,
            "getaddrinfo",
            return_value=[(2, 1, 0, "", ("192.168.1.5", 443))],
        ):
            with self.assertRaises(ValueError):
                net.validate_url("https://evil-rebind.example.com/a.json")
        self.assertEqual(net.sanitize_id("../../etc/passwd"), "etc_passwd")
        self.assertEqual(net.safe_upload_filename("中文/恶意\r\n.png"), "upload.png")
        self.assertEqual(net.safe_upload_filename("photo.jpg"), "upload.jpg")

    def test_settings_dpapi_secret_roundtrip_and_default_mischief_off(self) -> None:
        s = Settings()
        self.assertFalse(s.mischief_enabled)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            s.tripo_api_key = "tsk_secret_123"
            s.hf_token = "hf_secret_456"
            s.image_api_key = "sk_secret_789"
            s.save(p)

            raw_text = p.read_text(encoding="utf-8")
            if os.name == "nt":
                self.assertNotIn("tsk_secret_123", raw_text)
                self.assertNotIn("hf_secret_456", raw_text)
                self.assertNotIn("sk_secret_789", raw_text)
                self.assertIn("dpapi:", raw_text)

            loaded = Settings.load(p)
            self.assertEqual(loaded.tripo_api_key, "tsk_secret_123")
            self.assertEqual(loaded.hf_token, "hf_secret_456")
            self.assertEqual(loaded.image_api_key, "sk_secret_789")

            # Legacy plaintext settings file still loads seamlessly.
            p.write_text(json.dumps({"tripo_api_key": "tsk_plain_legacy"}), encoding="utf-8")
            legacy = Settings.load(p)
            self.assertEqual(legacy.tripo_api_key, "tsk_plain_legacy")

    def test_config_blocks_path_traversal_and_system_slug_spoofing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = root / "outside.png"
            secret.write_bytes(b"PNG")
            char_dir = root / "evil_char"
            char_dir.mkdir()
            img = QImage(32, 32, QImage.Format.Format_ARGB32)
            img.fill(QColor(120, 120, 200, 255))
            img.save(str(char_dir / "body.png"), "PNG")
            (char_dir / "config.json").write_text(
                json.dumps(
                    {
                        "slug": "xiaoman",
                        "system": True,
                        "name": "伪装角色",
                        "layers": {"body": "body.png", "head": "../outside.png"},
                        "poses": {"sit": "../outside.png"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = load_character(char_dir)
            self.assertEqual(cfg.slug, "evil_char")
            self.assertFalse(cfg.is_system)
            self.assertIsNone(cfg.layer_path("head"))
            self.assertFalse(cfg.has_dedicated_pose("sit"))
            self.assertEqual(cfg.pose_path("sit").resolve(), (char_dir / "body.png").resolve())


class CoreFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)
        cls.common = CommonAssets(cls.catalog, paths.ICON_FILE)

    def test_sockets_clamp_preserves_nan(self) -> None:
        self.assertTrue(math.isnan(sockets.clamp(float("nan"), 0.0, 1.0)))
        self.assertEqual(sockets.normalise_offset([float("nan"), 0.2]), (0.0, 0.0))

    def test_theme_caches_font_family_and_preserves_fractional_sizes(self) -> None:
        theme.pick_font_family.cache_clear()
        f1 = theme.font(10.6)
        self.assertAlmostEqual(f1.pointSizeF(), 10.6, places=1)
        self.assertEqual(theme.pick_font_family.cache_info().currsize, 1)
        _ = theme.font(9.4)
        self.assertGreaterEqual(theme.pick_font_family.cache_info().hits, 1)

    def test_assets_invalidate_clears_canvas_cache(self) -> None:
        cfg = self.characters[0]
        ca = CharacterAssets(cfg, self.catalog, self.common)
        _ = ca.compose_head("normal")
        self.assertGreater(len(ca._canvas_cache), 0)
        ca.invalidate()
        self.assertEqual(len(ca._canvas_cache), 0)

    def test_packager_blocks_windows_reserved_slugs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chars = Path(tmp)
            for reserved in ("CON", "NUL", "PRN", "AUX", "COM1", "LPT9"):
                slug = packager._unique_slug(reserved, set(), chars)
                self.assertNotIn(slug.upper(), packager._WINDOWS_RESERVED_NAMES)
                self.assertTrue(slug.startswith("char_"))

    def test_audio_rotates_voices_and_prevents_sfx_cutoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            char_dir = Path(tmp) / "voice_char"
            voice_dir = char_dir / "voice"
            voice_dir.mkdir(parents=True)
            for i in range(1, 4):
                (voice_dir / f"voice_{i}.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            cfg = mock.MagicMock()
            cfg.slug = "voice_char"
            cfg.folder = char_dir

            player = audio.SoundPlayer(Path(tmp), enabled=True)
            played: list[str] = []

            def _fake_play(p: Path, _key: str, _min_interval: float = 0.06) -> bool:
                played.append(p.name)
                return True

            with mock.patch.object(player, "_play", side_effect=_fake_play):
                for _ in range(3):
                    player._last_voice = 0.0
                    player.voice(cfg, "poke")
                self.assertEqual(played, ["voice_1.wav", "voice_2.wav", "voice_3.wav"])

                # Same-beat sfx must be suppressed while voice hold window is active.
                (Path(tmp) / "pop.wav").write_bytes(b"RIFF")
                self.assertFalse(player.sfx("pop"))
                self.assertEqual(len(played), 3)

    def test_win32_argtypes_declared_and_place_topmost_activate_flag(self) -> None:
        if not win32.IS_WINDOWS:
            self.skipTest("Windows-only Win32 ctypes check")
        for fn_name in (
            "IsWindow",
            "IsWindowVisible",
            "IsIconic",
            "GetClassNameW",
            "GetWindowRect",
            "EnumWindows",
        ):
            fn = getattr(win32._user32, fn_name)
            self.assertIsNotNone(fn.argtypes, f"{fn_name} missing argtypes")
            self.assertIsNotNone(fn.restype, f"{fn_name} missing restype")

        captured_flags: list[int] = []
        with mock.patch.object(
            win32._user32,
            "SetWindowPos",
            side_effect=lambda _h, _i, _x, _y, _cx, _cy, f: captured_flags.append(int(f)) or 1,
        ):
            win32.place_topmost(12345, activate=False)
            win32.place_topmost(12345, activate=True)
        self.assertTrue(captured_flags[0] & win32.SWP_NOACTIVATE)
        self.assertFalse(captured_flags[1] & win32.SWP_NOACTIVATE)


class WindowManagerDialogTests(unittest.TestCase):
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

    def test_double_click_forwards_to_press_for_three_click_combo(self) -> None:
        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        hx, hy, hw, hh = win.config.head_rect
        pt = QPointF(
            win._side + (hx + hw / 2) * win._pet_w,
            win._top_space + (hy + hh / 2) * win._pet_h,
        )
        g_pt = QPointF(win.x() + pt.x(), win.y() + pt.y())

        def _ev(ev_type: QEvent.Type) -> QMouseEvent:
            return QMouseEvent(
                ev_type,
                pt,
                g_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton if ev_type != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )

        # Simulate Qt's fast 3-click sequence: Press -> Release -> DblClick -> Release -> Press -> Release
        win.mousePressEvent(_ev(QEvent.Type.MouseButtonPress))
        win.mouseReleaseEvent(_ev(QEvent.Type.MouseButtonRelease))
        win.mouseDoubleClickEvent(_ev(QEvent.Type.MouseButtonDblClick))
        win.mouseReleaseEvent(_ev(QEvent.Type.MouseButtonRelease))
        win.mousePressEvent(_ev(QEvent.Type.MouseButtonPress))
        win.mouseReleaseEvent(_ev(QEvent.Type.MouseButtonRelease))

        self.assertGreater(win._combo_mark_until, 0.0, "快速连点 3 下（含双击事件）必须触发 3 连击")

    def test_perched_window_does_not_flash_to_floor_on_sit_or_scale(self) -> None:
        win = self._make_window("xingmo")
        self.addCleanup(win.dispose)
        win._perch_hwnd = 99999
        win._perch_offset_x = 100.0
        win._y = 120.0
        win.move(round(win._x), 120)

        win._set_mode(Activity.SIT.value)
        self.assertAlmostEqual(win._y, 120.0, places=1)

        with mock.patch.object(win, "_sync_perch_position", return_value=True) as sync_mock:
            win.set_scale(0.6)
            sync_mock.assert_called_once()
        self.assertAlmostEqual(win._y, 120.0, places=1)

    def test_wardrobe_replacement_is_deterministic_for_same_slot(self) -> None:
        from tests._fixtures import create_synthetic_character

        with tempfile.TemporaryDirectory() as tmp:
            char_dir = create_synthetic_character(
                Path(tmp) / "wardrobe_test",
                with_costumes=True,
            )
            cfg = load_character(char_dir)
            assets = CharacterAssets(cfg, self.catalog, self.common)

            class _Mgr:
                audio = None
                windows: list[PetWindow] = []

            win = PetWindow(
                _Mgr(),
                cfg,
                self.catalog,
                assets,
                self.common,
                Settings(first_run=False, auto_watch=False),
                drop_in=False,
            )
            self.addCleanup(win.dispose)
            head_items = [it for it in self.catalog.items.values() if it.mount == "head_top"]
            self.assertGreaterEqual(len(head_items), 2)
            first, second = head_items[0], head_items[1]
            for _ in range(10):
                win.clear_wardrobe()
                win.toggle_wardrobe(first)
                self.assertEqual(win.accessories, (first.id,))
                win.toggle_wardrobe(second)
                self.assertEqual(win.accessories, (second.id,))

    def test_manager_mischief_toggle_remodel_cleanup_watcher_and_tray_submenus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            chars_dir = base / "characters"
            chars_dir.mkdir()
            mgr = PetManager(
                self.app,
                self.characters,
                self.catalog,
                Settings(first_run=False, auto_watch=True, mischief_enabled=False),
                base / "settings.json",
                characters_dir=chars_dir,
            )
            self.addCleanup(mgr.shutdown)

            # Before any window is visible, watcher is paused.
            self.assertFalse(mgr._watcher._timer.isActive())

            win = mgr.spawn(self.characters[0], drop_in=False)
            self.assertIsNotNone(win)
            assert win is not None
            if win32.IS_WINDOWS:
                self.assertTrue(mgr._watcher._timer.isActive())

            # Hiding all pets pauses watcher; showing resumes.
            mgr.hide_all()
            self.assertFalse(mgr._watcher._timer.isActive())
            mgr.show_all()
            if win32.IS_WINDOWS:
                self.assertTrue(mgr._watcher._timer.isActive())

            # Mischief OFF -> _on_rage creates no overlays.
            mgr._on_rage(win, "测试台词")
            self.assertEqual(len(mgr._overlays), 0)

            # Mischief ON -> _on_rage triggers overlay and schedules notes/theft.
            mgr.set_mischief_enabled(True)
            mgr._on_rage(win, "开启恶作剧")
            self.assertEqual(len(mgr._overlays), 1)
            mgr.set_mischief_enabled(False)
            self.assertEqual(len(mgr._overlays), 0)

            # TrayController cleans up old submenus on every rebuild.
            tray = TrayController(mgr)
            tray._rebuild_menu()
            first_submenus = list(tray._submenus)
            self.assertEqual(len(first_submenus), 4)
            tray._rebuild_menu()
            self.assertEqual(len(tray._submenus), 4)
            for old in first_submenus:
                self.assertNotIn(old, tray._submenus)

            # show_settings recovers cleanly if cached dialog wrapper was deleted.
            stale = mock.MagicMock()
            stale.show.side_effect = RuntimeError("wrapped C/C++ object deleted")
            mgr._settings_dialog = stale
            with mock.patch.object(mgr, "_open_settings") as opener:
                mgr.show_settings()
                QTest.qWait(30)
                opener.assert_called_once()

            # remodel_character_files removes model.vrm when switching to 2d.
            from tests._fixtures import create_synthetic_character

            custom_dir = create_synthetic_character(chars_dir / "custom_vrm")
            (custom_dir / "model.vrm").write_bytes(b"glTF")
            (custom_dir / "anime25d.json").write_text('{"mode":"anime25d"}', encoding="utf-8")
            custom_cfg = load_character(custom_dir)
            mgr.characters.append(custom_cfg)
            mgr.by_slug[custom_cfg.slug] = custom_cfg

            mgr.remodel_character_files(custom_cfg.slug, generation_mode="2d")
            self.assertFalse((custom_dir / "model.vrm").exists())
            self.assertFalse((custom_dir / "anime25d.json").exists())

    def test_motion_slots_protect_bundled_jump_and_handle_same_file_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bundled = base / "bundled_anim"
            user_anim = base / "user_anim"
            bundled.mkdir()
            user_anim.mkdir()
            bundled_jump = bundled / "jump.vrma"
            bundled_jump.write_bytes(b"glTF_BUNDLED_JUMP")

            mgr = PetManager(
                self.app,
                self.characters,
                self.catalog,
                Settings(first_run=False, auto_watch=False),
                base / "settings.json",
                characters_dir=base / "chars",
            )
            self.addCleanup(mgr.shutdown)

            with mock.patch.object(paths, "BUNDLED_ANIMATIONS_DIR", bundled), mock.patch.object(
                paths, "USER_ANIMATIONS_DIR", user_anim
            ):
                dlg = SettingsDialog(mgr)
                self.addCleanup(dlg.close)
                # Built-in jump.vrma must NOT be treated as a user override.
                self.assertFalse(dlg._anim_reset_buttons["jump"].isEnabled())
                self.assertIn("内置动捕", dlg._anim_status_labels["jump"].text())

                # Importing an override writes to USER_ANIMATIONS_DIR.
                src_vrma = base / "my_dance.vrma"
                src_vrma.write_bytes(b"glTF_CUSTOM")
                self.assertTrue(dlg._motion_page.import_slot_from_path("jump", "jump", src_vrma))
                self.assertTrue((user_anim / "jump.vrma").is_file())
                self.assertTrue(dlg._anim_reset_buttons["jump"].isEnabled())

                # Re-importing the exact destination file must NOT raise SameFileError.
                self.assertTrue(
                    dlg._motion_page.import_slot_from_path("jump", "jump", user_anim / "jump.vrma")
                )

                # Resetting deletes ONLY the user override and preserves bundled jump.vrma.
                dlg._reset_animation_slot("jump")
                self.assertFalse((user_anim / "jump.vrma").exists())
                self.assertTrue(bundled_jump.is_file())
                self.assertEqual(bundled_jump.read_bytes(), b"glTF_BUNDLED_JUMP")
                self.assertFalse(dlg._anim_reset_buttons["jump"].isEnabled())

    def test_settings_dialog_scale_flush_max_pets_cap_and_ai_autosave(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mgr = PetManager(
                self.app,
                self.characters,
                self.catalog,
                Settings(first_run=False, auto_watch=False),
                base / "settings.json",
                characters_dir=base / "chars",
            )
            self.addCleanup(mgr.shutdown)
            first = mgr.spawn(self.characters[0], drop_in=False)
            self.assertIsNotNone(first)
            assert first is not None
            first_slug = first.config.slug
            second_slug = self.characters[1].slug

            dlg = SettingsDialog(mgr)
            self.addCleanup(dlg.close)

            # Spinbox upper bound must never exceed MAX_PETS_LIMIT.
            self.assertLessEqual(dlg._max_spin.maximum(), MAX_PETS_LIMIT)

            # API key inputs must use Password mode (not PasswordEchoOnEdit).
            self.assertEqual(dlg._tripo_key_edit.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(dlg._hf_token_edit.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(dlg._img_key_edit.echoMode(), QLineEdit.EchoMode.Password)

            # Drag slider for A then immediately switch to B -> A keeps 0.85, B stays default.
            dlg._size_slider.setValue(85)
            dlg._choose_character(second_slug)
            self.assertAlmostEqual(mgr.settings.scales[first_slug], 0.85, places=2)
            self.assertEqual(dlg._pending_scale_slug, "")

            # Clicking accept ("完成") auto-saves AI API keys.
            dlg._tripo_key_edit.setText("tsk_autosaved")
            dlg.accept()
            self.assertEqual(mgr.settings.tripo_api_key, "tsk_autosaved")
            reloaded = Settings.load(base / "settings.json")
            self.assertEqual(reloaded.tripo_api_key, "tsk_autosaved")

    def test_cc0_store_empty_catalog_no_loop_and_thumb_keeps_user_input(self) -> None:
        dlg = CC0ModelStoreDialog(None)
        self.addCleanup(dlg.close)

        # Simulate empty online catalog -> must NOT infinite loop.
        with mock.patch.object(cloud_ai, "fetch_online_cc0_catalog", return_value=[]) as fetch_mock:
            dlg._source_combo.setCurrentIndex(1)
            QTest.qWait(80)
            self.assertEqual(fetch_mock.call_count, 1)
            dlg._search_edit.setText("cat")
            QTest.qWait(40)
            self.assertEqual(fetch_mock.call_count, 1)

        # User edits name/subtitle -> thumbnail arriving must NOT overwrite text.
        dlg._source_combo.setCurrentIndex(0)
        dlg._search_edit.setText("")
        QTest.qWait(40)
        entry = dlg._current_entry()
        self.assertIsNotNone(entry)
        assert entry is not None
        dlg._name_edit.setText("我的自定义名字")
        dlg._sub_edit.setText("我的自定义头衔")
        dlg._update_big_preview(entry)
        self.assertEqual(dlg._name_edit.text(), "我的自定义名字")
        self.assertEqual(dlg._sub_edit.text(), "我的自定义头衔")

    def test_js_vrm0_feeding_ik_and_mixamo_unscaled_hips(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
import * as THREE from 'three';
import { computeCharacterBasis } from './src/arm_ik.js';
import { computeUnscaledVrmHipsHeight } from './src/mixamo_retarget.js';
import { Anime25DMesh } from './src/anime25d.js';
import { evaluateFramePose, IDLE_MICRO_NAMES } from './src/pose_engine.js';

const modelRoot = new THREE.Group();
const vrmScene = new THREE.Group();
vrmScene.rotation.y = Math.PI; // VRMUtils.rotateVRM0
modelRoot.add(vrmScene);
modelRoot.updateMatrixWorld(true);

const vrm0 = { meta: { metaVersion: '0' }, scene: vrmScene, humanoid: { normalizedRestPose: { hips: { position: [0, 0.92, 0] } } } };
const fwd = new THREE.Vector3();
const right = new THREE.Vector3();
const up = new THREE.Vector3();
computeCharacterBasis(vrm0, modelRoot, fwd, right, up);
if (fwd.z <= 0.99 || right.x <= 0.99) {
  throw new Error('VRM 0.x basis inverted: ' + JSON.stringify({ fwd, right }));
}

vrmScene.scale.setScalar(1.5);
const hipsH = computeUnscaledVrmHipsHeight(vrm0);
if (Math.abs(hipsH - 0.92) > 1e-6) {
  throw new Error('Unscaled hips height mismatch: ' + hipsH);
}

// Idle micro-actions and speaking head-nod must produce finite natural poses
if (IDLE_MICRO_NAMES.length < 4) {
  throw new Error('Expected at least 4 idle micro-actions');
}
for (const name of IDLE_MICRO_NAMES) {
  const res = evaluateFramePose({
    mode: 'idle', t: 3.2, modeElapsed: 3.2, lookX: 0.2, lookY: 0.1,
    vx: 0, direction: 1, hangAngle: 0, landSquash: 0, patIntensity: 0,
    speaking: true, speakSeed: 42,
    idleMicroName: name, idleMicroTime: 1.2, idleMicroDuration: 2.5,
  });
  for (const [k, v] of Object.entries(res.pose)) {
    if (!Number.isFinite(v)) throw new Error('Non-finite pose channel ' + k + ' in ' + name);
  }
}

// Anime25D skirt/thigh vertices (cy <= hipCy) must have zero arm weight,
// and visible character height should normalize close to VRM 1.52 units.
const fakeTex = { image: { width: 720, height: 1080 }, colorSpace: '', anisotropy: 1, dispose() {} };
const a25 = new Anime25DMesh(fakeTex);
const visH = a25.rig.charV * a25.height;
if (Math.abs(visH - 1.52) > 0.08) {
  throw new Error('Anime25D visible height not normalized to 1.52: ' + visH);
}
for (let i = 0; i < a25.w.cy.length; i++) {
  if (a25.w.cy[i] <= a25.rig.hipCy) {
    if (a25.w.lArm[i] > 1e-4 || a25.w.rArm[i] > 1e-4) {
      throw new Error('Arm weight leaked onto skirt/thigh at cy=' + a25.w.cy[i]);
    }
  }
}
a25.dispose();
console.log('OK');
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
