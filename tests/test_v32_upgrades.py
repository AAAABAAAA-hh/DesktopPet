"""Regression tests for v3.2 stability, companion UX, 3D props/quality, and packaging upgrades."""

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

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from petapp import ai_chat, paths, win32
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.about import check_latest_release, parse_version_tuple
from petapp.hotkeys import HOTKEY_BOSS_ID, HOTKEY_CHAT_ID, GlobalHotkeyManager
from petapp.manager import PetManager
from petapp.music_meter import _WasapiPeakReader
from petapp.reminders import ReminderStore, TodoStore
from petapp.single_instance import SingleInstanceServer, notify_running_instance
from petapp.tts import EdgeTTSCircuitBreaker
from petapp.watchers import FullscreenWatcher
from tools import build_exe

ROOT = Path(__file__).resolve().parents[1]


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


class PackagingAndReleaseTests(unittest.TestCase):
    def test_requirements_excludes_unused_scipy(self) -> None:
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("scipy", req)

    def test_stage_release_characters_excludes_unlisted_local_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src_chars"
            dst = Path(tmp) / "staged_chars"
            (src / "xingmo").mkdir(parents=True)
            (src / "xingmo" / "config.json").write_text("{}", encoding="utf-8")
            (src / "local_private_test").mkdir(parents=True)
            (src / "local_private_test" / "config.json").write_text("{}", encoding="utf-8")

            build_exe.stage_release_characters(src, dst)
            self.assertTrue((dst / "xingmo" / "config.json").is_file())
            self.assertFalse((dst / "local_private_test").exists())

    def test_write_sha256_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Deskling-v3.2.0-win64.zip"
            archive.write_bytes(b"deskling-test-zip")
            sha_path = build_exe._write_sha256_file(archive)
            self.assertTrue(sha_path.is_file())
            content = sha_path.read_text(encoding="utf-8").strip()
            self.assertTrue(content.endswith("  Deskling-v3.2.0-win64.zip"))
            self.assertEqual(len(content.split()[0]), 64)

    def test_github_workflows_exist(self) -> None:
        ci = ROOT / ".github" / "workflows" / "ci.yml"
        rel = ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(ci.is_file())
        self.assertTrue(rel.is_file())
        self.assertIn("pytest -q", ci.read_text(encoding="utf-8"))
        self.assertIn("tools/build_exe.py --zip", rel.read_text(encoding="utf-8"))

    def test_version_update_check_helper(self) -> None:
        self.assertGreater(parse_version_tuple("v3.3.0"), parse_version_tuple("3.2.0"))
        self.assertEqual(parse_version_tuple("v3.2.0"), parse_version_tuple("3.2.0"))
        with mock.patch("petapp.dialogs.about.net.fetch_json", return_value={"tag_name": "v3.9.0", "html_url": "https://example.com/rel"}):
            has_upd, msg, url = check_latest_release("3.2.0")
            self.assertTrue(has_upd)
            self.assertIn("v3.9.0", msg)
            self.assertEqual(url, "https://example.com/rel")


class DndWasapiTtsTests(unittest.TestCase):
    def test_is_fullscreen_rect(self) -> None:
        mon = (0, 0, 1920, 1080)
        self.assertTrue(win32.is_fullscreen_rect((0, 0, 1920, 1080), mon))
        self.assertTrue(win32.is_fullscreen_rect((-2, -2, 1922, 1082), mon))
        self.assertFalse(win32.is_fullscreen_rect((100, 100, 1600, 900), mon))
        self.assertFalse(win32.is_fullscreen_rect((0, 0, 200, 150), mon))

    def test_fullscreen_watcher_debounce(self) -> None:
        _ensure_app()
        states = iter([True, True, False])
        emitted: list[bool] = []
        watcher = FullscreenWatcher(probe=lambda _ex: next(states, False))
        watcher.fullscreen_changed.connect(emitted.append)
        watcher._running = True
        watcher._poll()  # 1st True -> pending
        self.assertEqual(emitted, [])
        watcher._poll()  # 2nd True -> enters fullscreen DND
        self.assertEqual(emitted, [True])
        watcher._poll()  # 1st False -> exits immediately
        self.assertEqual(emitted, [True, False])

    def test_tts_circuit_breaker_trips_and_recovers(self) -> None:
        now = [100.0]
        cb = EdgeTTSCircuitBreaker(failure_threshold=2, cooldown_seconds=60.0, clock=lambda: now[0])
        self.assertTrue(cb.allow_attempt())
        self.assertFalse(cb.record_failure())
        self.assertTrue(cb.allow_attempt())
        self.assertTrue(cb.record_failure())
        self.assertFalse(cb.allow_attempt())
        now[0] += 61.0
        self.assertTrue(cb.allow_attempt())
        cb.record_success()
        self.assertFalse(cb.is_open)

    def test_wasapi_reader_rebinds_when_default_device_switches(self) -> None:
        reader = _WasapiPeakReader(device_check_interval=1.0)
        reader._meter_ptr.value = 1
        reader._device_id = "dev-speakers"
        reader._silent_since = time.monotonic() - 5.0
        reader._last_device_check = time.monotonic() - 5.0

        def fake_get_peak(_ptr, out_ptr):
            out_ptr._obj.value = 0.0
            return 0

        reader._get_peak_fn = fake_get_peak
        closed = []
        acquired = []
        reader._check_default_device_switched = lambda: True  # type: ignore[method-assign]
        reader.close = lambda: closed.append(True)  # type: ignore[method-assign]
        reader._acquire = lambda: (acquired.append(True) or False)  # type: ignore[method-assign]

        peak = reader.read_peak()
        self.assertEqual(peak, 0.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(len(acquired), 1)

    def test_settings_roundtrip_v32_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            s = Settings(
                fullscreen_dnd_enabled=False,
                render_quality="eco",
                global_hotkeys_enabled=False,
            )
            s.save(path)
            loaded = Settings.load(path)
            self.assertFalse(loaded.fullscreen_dnd_enabled)
            self.assertEqual(loaded.render_quality, "eco")
            self.assertFalse(loaded.global_hotkeys_enabled)


class ChatMemoryRemindersTodosTests(unittest.TestCase):
    def test_chat_memory_persistence_and_streaming(self) -> None:
        chars = load_characters(paths.BUNDLED_CHARACTERS_DIR)
        char = chars[0]
        with tempfile.TemporaryDirectory() as tmp:
            mem_file = Path(tmp) / "chat_memory.json"
            svc = ai_chat.CompanionChatService(storage_path=mem_file)
            settings = Settings(
                chat_api_base="https://api.example.com/v1",
                chat_api_key="sk-test",
                chat_api_model="test-model",
            )
            chunks = [
                {"choices": [{"delta": {"content": "你好呀，"}}]},
                {"choices": [{"delta": {"content": "今天辛苦啦！[mood:happy][action:wave]"}}]},
            ]
            partials: list[str] = []
            with mock.patch("petapp.ai_chat.net.iter_sse_json", return_value=iter(chunks)):
                reply = svc.send_message(char, "嗨", settings, on_delta=partials.append)
            self.assertTrue(reply.from_llm)
            self.assertEqual(reply.text, "你好呀，今天辛苦啦！")
            self.assertEqual(reply.mood, "happy")
            self.assertEqual(reply.action, "wave")
            self.assertGreaterEqual(len(partials), 2)
            self.assertTrue(mem_file.is_file())

            # Reload in a fresh service instance -> history is restored
            svc2 = ai_chat.CompanionChatService(storage_path=mem_file)
            hist = svc2.get_history(char.slug)
            self.assertEqual(len(hist), 2)
            self.assertEqual(hist[0]["content"], "嗨")
            self.assertEqual(hist[1]["content"], "你好呀，今天辛苦啦！")

    def test_local_todo_and_reminder_commands(self) -> None:
        cmd1 = ai_chat.extract_local_command("待办：写完毕业论文大纲")
        self.assertIsNotNone(cmd1)
        assert cmd1 is not None
        self.assertEqual(cmd1.kind, "todo_add")
        self.assertEqual(cmd1.target, "写完毕业论文大纲")

        cmd2 = ai_chat.extract_local_command("查看待办")
        self.assertIsNotNone(cmd2)
        assert cmd2 is not None
        self.assertEqual(cmd2.kind, "todo_list")

        cmd3 = ai_chat.extract_local_command("查看提醒")
        self.assertIsNotNone(cmd3)
        assert cmd3 is not None
        self.assertEqual(cmd3.kind, "remind_list")

    def test_reminder_store_and_todo_store_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r_path = Path(tmp) / "reminders.json"
            t_path = Path(tmp) / "todos.json"

            rs = ReminderStore(r_path)
            r1 = rs.add("喝水", 30.0, slug="xiaoman", now=1000.0)
            rs.add("过期很久", 10.0, slug="xiaoman", now=100.0)
            rs2 = ReminderStore(r_path)
            self.assertEqual(len(rs2.list_items()), 2)
            fire, stale = rs2.pop_due(now=1035.0, grace_expired_seconds=300.0)
            self.assertEqual([x.id for x in fire], [r1.id])
            self.assertEqual(len(stale), 1)
            self.assertEqual(rs2.list_items(), [])

            ts = TodoStore(t_path)
            t1 = ts.add("提交代码")
            assert t1 is not None
            ts.set_done(t1.id, True)
            ts2 = TodoStore(t_path)
            self.assertEqual(len(ts2.list_items()), 1)
            self.assertTrue(ts2.list_items()[0].done)
            self.assertEqual(ts2.clear_completed(), 1)
            self.assertEqual(ts2.list_items(), [])


class SingleInstanceHotkeysAndManagerTests(unittest.TestCase):
    def test_single_instance_ipc_wake(self) -> None:
        _ensure_app()
        woken = []
        srv_name = f"DesklingTestWake_{os.getpid()}_{int(time.time() * 1000)}"
        server = SingleInstanceServer(lambda: woken.append(True), server_name=srv_name)
        self.assertTrue(server.start())
        try:
            ok = notify_running_instance(srv_name, timeout_ms=800)
            self.assertTrue(ok)
            for _ in range(10):
                QCoreApplication.processEvents()
                if woken:
                    break
                time.sleep(0.02)
            self.assertEqual(woken, [True])
        finally:
            server.close()

    def test_global_hotkey_dispatch(self) -> None:
        hits: list[str] = []
        mgr = GlobalHotkeyManager(
            on_boss_key=lambda: hits.append("boss"),
            on_quick_chat=lambda: hits.append("chat"),
        )
        mgr._dispatch(HOTKEY_BOSS_ID)
        mgr._dispatch(HOTKEY_CHAT_ID)
        self.assertEqual(hits, ["boss", "chat"])

    def test_manager_fullscreen_dnd_and_todo_commands(self) -> None:
        app = _ensure_app()
        chars = load_characters(paths.BUNDLED_CHARACTERS_DIR)
        catalog = Catalog.load(paths.ITEMS_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            settings = Settings(first_run=False, fullscreen_dnd_enabled=True, global_hotkeys_enabled=False)
            manager = PetManager(app, chars, catalog, settings, settings_path)
            manager.reminders = ReminderStore(Path(tmp) / "reminders.json")
            manager.todos = TodoStore(Path(tmp) / "todos.json")
            try:
                win = manager.start()
                assert win is not None
                self.assertTrue(win.isVisible())

                # Enter fullscreen DND -> pet hides
                manager._on_fullscreen_changed(True)
                self.assertFalse(win.isVisible())
                self.assertTrue(manager._in_fullscreen_dnd)

                # Exit fullscreen DND -> pet restores
                manager._on_fullscreen_changed(False)
                self.assertTrue(win.isVisible())
                self.assertFalse(manager._in_fullscreen_dnd)

                # Todo & reminder chat commands
                self.assertTrue(manager.execute_chat_command(win, ai_chat.ChatCommand(kind="todo_add", target="复盘巡查")))
                self.assertEqual(len(manager.todos.pending_items()), 1)
                self.assertTrue(manager.execute_chat_command(win, ai_chat.ChatCommand(kind="remind", value=120.0, target="喝温水")))
                self.assertEqual(len(manager.reminders.list_items()), 1)
                self.assertTrue(manager.execute_chat_command(win, ai_chat.ChatCommand(kind="remind_list")))
                self.assertIn("喝温水", manager.last_command_feedback)
            finally:
                manager.shutdown()


class Web3DNodeModuleTests(unittest.TestCase):
    def test_stage_quality_props_and_dance_variants_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
        import assert from 'node:assert/strict';
        import { Scene } from 'three';
        import { computeRenderQualityProfile, isLateNightHour } from './src/stage_helpers.js';
        import { HeadphonePropController, CoffeePropController } from './src/props_extra.js';
        import { evaluateFramePose } from './src/pose_engine.js';

        // 1. Quality profiles
        const single = computeRenderQualityProfile('auto', { devicePixelRatio: 1, petCount: 1, isSoftwareRenderer: false });
        assert.equal(single.tier, 'ultra');
        assert.ok(single.pixelRatio >= 2.0);

        const crowd = computeRenderQualityProfile('auto', { devicePixelRatio: 1.5, petCount: 4, isSoftwareRenderer: false });
        assert.equal(crowd.tier, 'eco');
        assert.ok(crowd.pixelRatio <= 1.35);

        const sw = computeRenderQualityProfile('auto', { devicePixelRatio: 2.0, petCount: 1, isSoftwareRenderer: true });
        assert.equal(sw.tier, 'eco');

        assert.equal(isLateNightHour(23.5), true);
        assert.equal(isLateNightHour(2.0), true);
        assert.equal(isLateNightHour(14.0), false);

        // 2. Headphone & Coffee props visibility + disposal
        const scene = new Scene();
        const hp = new HeadphonePropController(scene);
        hp.update(0.2, { mode: 'idle', musicActive: true, musicEnergy: 0.7, musicBeat: 0.8, time: 1.2 });
        assert.equal(hp.visible, true);
        hp.dispose();

        const coffee = new CoffeePropController(scene);
        coffee.update(0.3, { mode: 'idle', musicActive: false, foodId: '', time: 2.0, facingYaw: 0 }, 23.0);
        assert.equal(coffee.visible, true);
        coffee.update(1.0, { mode: 'idle', musicActive: false, foodId: '', time: 3.0, facingYaw: 0 }, 13.0);
        coffee.dispose();

        // 3. Dance 3-style rotation produces distinct valid poses
        const samples = [0, 1, 2].map((v) => {
          const { pose } = evaluateFramePose({
            mode: 'idle',
            t: 1.5,
            modeElapsed: 1.5,
            performName: 'dance',
            performTime: 1.0,
            performDuration: 3.0,
            performVariant: v,
          });
          for (const val of Object.values(pose)) {
            assert.ok(Number.isFinite(val), `Non-finite pose value for dance variant ${v}`);
          }
          return pose.facingYaw;
        });
        assert.notEqual(samples[0], samples[1]);
        assert.notEqual(samples[1], samples[2]);
        console.log('NODE_V32_OK');
        """
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("NODE_V32_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
