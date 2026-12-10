"""Tests for Deskling v3.1: cross-version progression sync, music rhythm, AI chat, dizzy & health."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from petapp import ai_chat, paths, renderer
from petapp.assets import CharacterAssets, CommonAssets
from petapp.config import Catalog, Settings, load_characters
from petapp.music_meter import MusicRhythmDetector
from petapp.profile import CompanionProfile, affection_level_info
from petapp.window import PetWindow

ROOT = Path(__file__).resolve().parents[1]


class CompanionV31Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)
        cls.common = CommonAssets(cls.catalog, paths.ICON_FILE)

    def _make_window(self, slug: str = "elaina") -> PetWindow:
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
    # 1. Cross-version companion profile, forward compat, backup & merge
    # ------------------------------------------------------------------
    def test_profile_progression_forward_compat_backup_and_legacy_merge(self) -> None:
        # Shared user profile path must live in SHARED_USER_DATA_DIR (never isolated per repo)
        self.assertEqual(paths.PROFILE_FILE.parent, paths.SHARED_USER_DATA_DIR)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            primary = base / "shared" / "profile.json"
            backup = base / "shared" / "profile.backup.json"
            legacy = base / "old_v2" / "profile.json"

            # Seed a legacy v2 install profile
            old = CompanionProfile()
            old.check_in_today("xiaoman", today="2026-12-08")
            old.record_interaction("xiaoman", "pomodoro", xp=45)
            old.save(legacy)

            # Seed a primary profile with a hypothetical future v4 field
            cur = CompanionProfile()
            cur.extra["future_sync_flag"] = True
            cur.for_character("xiaoman").extra["future_badge"] = "starlight"
            cur.check_in_today("xiaoman", today="2026-12-09")
            cur.record_interaction("xiaoman", "chat", xp=15)
            cur.save(primary, backup_path=backup)
            # Save twice so backup file is populated
            cur.save(primary, backup_path=backup)
            self.assertTrue(backup.is_file())

            # Load synced -> merges legacy max XP & preserves future unknown keys
            synced = CompanionProfile.load_synced(
                primary, backup_path=backup, legacy_paths=(legacy,)
            )
            xm = synced.for_character("xiaoman")
            self.assertGreaterEqual(xm.affection_xp, 55)
            self.assertGreaterEqual(xm.level, 2)
            self.assertEqual(xm.extra.get("future_badge"), "starlight")
            self.assertTrue(synced.extra.get("future_sync_flag"))

            # Consecutive day check-in increments streak
            first, streak, _lvl = synced.check_in_today("xiaoman", today="2026-12-10")
            self.assertTrue(first)
            self.assertEqual(streak, 2)
            # Same day check-in is idempotent
            first2, streak2, _ = synced.check_in_today("xiaoman", today="2026-12-10")
            self.assertFalse(first2)
            self.assertEqual(streak2, 2)

            # Corrupt primary -> auto-recovers seamlessly from backup
            synced.save(primary, backup_path=backup)
            synced.save(primary, backup_path=backup)
            primary.write_text("{corrupt json!!!", encoding="utf-8")
            recovered = CompanionProfile.load_synced(primary, backup_path=backup)
            self.assertGreaterEqual(recovered.for_character("xiaoman").affection_xp, 55)

            # Level curve sanity
            lv5, title5, _b5, _f5, _n5 = affection_level_info(600)
            self.assertEqual(lv5, 5)
            self.assertEqual(title5, "灵魂搭子")

    # ------------------------------------------------------------------
    # 2. WASAPI Music Rhythm Detector state machine
    # ------------------------------------------------------------------
    def test_music_rhythm_detector_ignores_beeps_and_tracks_beats(self) -> None:
        det = MusicRhythmDetector(threshold=0.03, engage_seconds=1.5, release_seconds=2.0)

        # Short 0.4s notification beep -> must NOT engage music dance
        for _ in range(8):
            active, _e, _b = det.feed(0.35, 0.05)
        self.assertFalse(active)

        # Silence clears ramp
        for _ in range(10):
            det.feed(0.0, 0.05)

        # Sustained music >= 1.6s -> engages with energy & beat spike
        for _ in range(36):
            active, energy, _beat = det.feed(0.18, 0.05)
        self.assertTrue(active)
        self.assertGreater(energy, 0.3)

        # Bass drum onset triggers beat pulse
        _a, _e, beat = det.feed(0.68, 0.05)
        self.assertGreater(beat, 0.5)

        # Self-voice suppression yields zero peak and eventually releases
        for _ in range(50):
            active, energy, _beat = det.feed(0.5, 0.05, suppress=True)
        self.assertFalse(active)
        self.assertLess(energy, 0.05)

    # ------------------------------------------------------------------
    # 3. AI Companion Chat parsing, Ollama localhost & offline fallback
    # ------------------------------------------------------------------
    def test_ai_chat_parsing_offline_fallback_and_ollama_request(self) -> None:
        parsed = ai_chat.parse_llm_reply("嘿嘿，今天也一起加油呀！ [mood:happy] [action:wave]")
        self.assertEqual(parsed.mood, "happy")
        self.assertEqual(parsed.action, "wave")
        self.assertNotIn("[mood:", parsed.text)
        self.assertIn("今天也一起加油", parsed.text)

        cfg = next(c for c in self.characters if c.slug == "xiaoman")
        prof = CompanionProfile()
        prof.record_interaction("xiaoman", "pomodoro", xp=260)
        prog = prof.for_character("xiaoman")

        # Without API key on remote host -> graceful offline companion reply
        svc = ai_chat.CompanionChatService()
        offline = svc.send_message(cfg, "好累啊", Settings(chat_api_key=""), prog)
        self.assertFalse(offline.from_llm)
        self.assertEqual(offline.action, "stretch")

        # Local Ollama endpoint (no key needed) -> passes allow_localhost_http=True
        ollama_settings = Settings(
            chat_api_base="http://localhost:11434/v1",
            chat_api_key="",
            chat_api_model="qwen2.5:7b",
        )
        fake_resp = {
            "choices": [
                {"message": {"content": "收到啦，一起加油写代码！ [mood:happy] [action:jump]"}}
            ]
        }
        with mock.patch("petapp.ai_chat.net.fetch_json", return_value=fake_resp) as m_fetch:
            reply = svc.send_message(cfg, "帮我打打气", ollama_settings, prog)
            self.assertTrue(reply.from_llm)
            self.assertEqual(reply.action, "jump")
            self.assertTrue(m_fetch.call_args.kwargs.get("allow_localhost_http"))
            sent_sys = m_fetch.call_args.kwargs["payload"]["messages"][0]["content"]
            self.assertIn("Lv.4", sent_sys)

    def test_chat_natural_language_commands_short_long_split_and_connection_test(self) -> None:
        # Natural-language command extraction (works offline without API key)
        cmd_pomo = ai_chat.extract_local_command("帮我开个15分钟番茄钟")
        assert cmd_pomo is not None
        self.assertEqual(cmd_pomo.kind, "pomodoro")
        self.assertEqual(cmd_pomo.value, 15.0)

        cmd_rem = ai_chat.extract_local_command("10分钟后提醒我拿外卖")
        assert cmd_rem is not None
        self.assertEqual(cmd_rem.kind, "remind")
        self.assertEqual(cmd_rem.value, 600.0)
        self.assertIn("外卖", cmd_rem.target)

        cmd_dance = ai_chat.extract_local_command("跳支舞给我看")
        assert cmd_dance is not None
        self.assertEqual(cmd_dance.kind, "action")
        self.assertEqual(cmd_dance.target, "dance")

        cmd_sum = ai_chat.extract_local_command("把小满叫出来")
        assert cmd_sum is not None
        self.assertEqual(cmd_sum.kind, "summon")
        self.assertEqual(cmd_sum.target, "小满")

        # Short/long split: full text stays readable in chat box, bubble/TTS stays concise
        long_text = (
            "这是一个简洁的第一句话总结。"
            + "接下来是很长很详细的补充说明内容，包含很多技术细节与多条步骤建议，不应该全部塞进头顶气泡里念一分钟。"
            * 3
        )
        parsed = ai_chat.parse_llm_reply(long_text + " [mood:happy] [cmd:pomodoro:25]")
        self.assertGreater(len(parsed.text), 120)
        self.assertLessEqual(len(parsed.bubble_text), 56)
        self.assertEqual(parsed.bubble_text, "这是一个简洁的第一句话总结。")
        assert parsed.command is not None
        self.assertEqual(parsed.command.kind, "pomodoro")

        # Connection test diagnostics for missing key / refused local Ollama
        ok_empty, msg_empty = ai_chat.test_chat_connection(Settings(chat_api_key=""))
        self.assertFalse(ok_empty)
        self.assertIn("Key", msg_empty)
        with mock.patch(
            "petapp.ai_chat.net.fetch_json",
            side_effect=RuntimeError("WinError 10061 Connection refused"),
        ):
            ok_local, msg_local = ai_chat.test_chat_connection(
                Settings(chat_api_base="http://localhost:11434/v1", chat_api_key="")
            )
            self.assertFalse(ok_local)
            self.assertIn("Ollama", msg_local)

    # ------------------------------------------------------------------
    # 4. Settings roundtrip + Window dizzy/health/music/level-up hooks
    # ------------------------------------------------------------------
    def test_settings_and_window_v31_interactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            s = Settings(
                music_dance_enabled=False,
                health_reminder_enabled=True,
                health_reminder_minutes=30,
                chat_api_base="http://localhost:11434/v1",
                chat_api_key="sk-test-secret",
                chat_api_model="deepseek-chat",
            )
            s.save(p)
            raw = json.loads(p.read_text(encoding="utf-8"))
            if os.name == "nt":
                self.assertNotEqual(raw["chat_api_key"], "sk-test-secret")
            loaded = Settings.load(p)
            self.assertFalse(loaded.music_dance_enabled)
            self.assertTrue(loaded.health_reminder_enabled)
            self.assertEqual(loaded.health_reminder_minutes, 30)
            self.assertEqual(loaded.chat_api_key, "sk-test-secret")
            self.assertEqual(loaded.chat_api_model, "deepseek-chat")

        win = self._make_window("elaina")
        self.addCleanup(win.dispose)
        fake_view = mock.MagicMock()
        win._renderer = renderer.Web3DRenderer(fake_view)

        win.set_music_state(True, 0.72, 0.85)
        win.trigger_dizzy()
        self.assertEqual(win._interaction_zone, "dizzy")
        win._sync_web3d_renderer(100.0, 0.03)
        pushed = fake_view.push_state.call_args[0][0]
        self.assertTrue(pushed["musicActive"])
        self.assertAlmostEqual(pushed["musicEnergy"], 0.72, places=2)

        win.celebrate_level_up(3, "默契好友", "💛")
        self.assertTrue(any(p.kind == "confetti" for p in win._particles))
        self.assertTrue(win.trigger_health_reminder())

    # ------------------------------------------------------------------
    # 5. JS verification: music groove, dizzy pose & 2.5D comic faces
    # ------------------------------------------------------------------
    def test_js_v31_music_groove_dizzy_and_25d_comic_expressions(self) -> None:
        bundle = (ROOT / "petapp" / "web3d" / "dist" / "pet3d.bundle.js").read_text(encoding="utf-8")
        self.assertIn("musicActive", bundle)
        self.assertIn("angryBrowAlpha", bundle)
        self.assertIn("dizzyAlpha", bundle)

        script = r"""
import { evaluateFramePose } from './src/pose_engine.js';
import { Anime25DMesh } from './src/anime25d.js';

const idle = { ...evaluateFramePose({ mode: 'idle', t: 2.0, direction: 1 }).pose };
const groove = { ...evaluateFramePose({
  mode: 'idle', t: 2.0, direction: 1, musicActive: true, musicEnergy: 0.85, musicBeat: 0.9,
}).pose };
if (Math.abs(groove.headPitch - idle.headPitch) < 0.03 || Math.abs(groove.spineRoll - idle.spineRoll) < 0.02) {
  throw new Error('Music groove layer did not animate pose');
}

const dizzy = { ...evaluateFramePose({
  mode: 'idle', t: 2.0, direction: 1, interactionZone: 'dizzy', interactionPulse: 1.0,
}).pose };
if (Math.abs(dizzy.lArmDown - idle.lArmDown) < 0.1) {
  throw new Error('Dizzy interaction did not modulate pose');
}

const fakeTex = { image: { width: 720, height: 1080 }, colorSpace: '', anisotropy: 1, dispose() {} };
const fakeRig = {
  confidence: 0.9,
  leftEye: { x: 0.45, y: 0.20, rx: 0.025, ry: 0.015 },
  rightEye: { x: 0.55, y: 0.20, rx: 0.025, ry: 0.015 },
  leftCheek: { x: 0.43, y: 0.24, rx: 0.03, ry: 0.014 },
  rightCheek: { x: 0.57, y: 0.24, rx: 0.03, ry: 0.014 },
  mouth: { x: 0.50, y: 0.27, rx: 0.022, ry: 0.012 },
  skinColor: [250, 224, 212],
  lashColor: [48, 36, 44],
};
const a25 = new Anime25DMesh(fakeTex, fakeRig);
a25.update(0.15, {
  mode: 'idle', expression: 'angry', time: 2.0, lookX: 0, lookY: 0,
  scaleX: 1, scaleY: 1, rootY: 0, bodyTiltZ: 0, musicActive: false,
  interactionZone: 'dizzy', interactionPulse: 0.9,
});
if (a25.angryBrowAlpha <= 0.1 || a25.dizzyAlpha <= 0.1) {
  throw new Error('2.5D comic emotion channels did not activate');
}
a25.dispose();
console.log('V31_JS_OK');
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
        self.assertIn("V31_JS_OK", proc.stdout)

    def test_first_run_setup_dialog_and_desktop_launch_resolution(self) -> None:
        from petapp import desktop_app
        from petapp.dialogs.welcome_dialog import FirstRunSetupDialog

        target, args, cwd = desktop_app.resolve_launch_command()
        self.assertTrue(Path(target).is_file())
        self.assertIn("main.py", args)
        self.assertTrue(Path(cwd).is_dir())

        dlg = FirstRunSetupDialog(
            self.characters,
            Settings(first_run=True, last_character="xiaoman"),
            self.common.icon,
        )
        self.addCleanup(dlg.close)
        choices = dlg.choices()
        self.assertEqual(choices.starter_slug, "xiaoman")
        self.assertTrue(choices.music_dance_enabled)
        self.assertTrue(choices.social_enabled)


if __name__ == "__main__":
    unittest.main()
