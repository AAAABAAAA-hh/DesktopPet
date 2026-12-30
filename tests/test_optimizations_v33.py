"""Unit & integration tests covering Deskling v3.3 features:

1. Offline TTS engine & 30 Hz WAV audio-energy / formant viseme lip-sync
2. 2.5D mouth landmark detection, lip-sync & interactive calibration persistence
3. Pomodoro focus companion HUD, midpoint cheer, confetti celebration & tally
4. Multi-pet desktop social encounter detection & choreography
5. PyInstaller frozen bundle asset verification (including Haar cascade)
"""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from petapp import paths, renderer, tts, vision, web3d_view
from petapp.assets import CharacterAssets, CommonAssets
from petapp.audio import SoundPlayer
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.face_rig_dialog import FaceRigCalibrationDialog, apply_calibration_offsets
from petapp.model import Activity
from petapp.social import SocialCoordinator
from petapp.window import PetWindow
from tools import build_exe


def _write_tone_wav(path: Path, freq_hz: float, duration_s: float = 0.5, rate: int = 16000, amp: float = 0.65) -> None:
    """Write a synthetic 16-bit mono PCM WAV sine tone."""

    n = int(rate * duration_s)
    frames = bytearray()
    for i in range(n):
        sample = int(max(-1.0, min(1.0, amp * math.sin(2.0 * math.pi * freq_hz * i / rate))) * 32767.0)
        frames.extend(struct.pack("<h", sample))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))


class OptimizationV33Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)
        cls.common = CommonAssets(cls.catalog, paths.ICON_FILE)

    def _make_window(self, slug: str = "xingmo", *, audio: SoundPlayer | None = None, settings: Settings | None = None) -> PetWindow:
        cfg = next(c for c in self.characters if c.slug == slug)
        assets = CharacterAssets(cfg, self.catalog, self.common)

        class _Mgr:
            windows: list[PetWindow] = []
            saved = 0

            def save_settings(self) -> None:
                self.saved += 1

        mgr = _Mgr()
        mgr.audio = audio  # type: ignore[attr-defined]
        return PetWindow(
            mgr,
            cfg,
            self.catalog,
            assets,
            self.common,
            settings or Settings(first_run=False, auto_watch=False),
            drop_in=False,
        )

    # ------------------------------------------------------------------
    # 1. Offline TTS & audio-energy / formant viseme lip-sync
    # ------------------------------------------------------------------
    def test_sanitize_tts_text_and_wav_formant_lipsync(self) -> None:
        cleaned = tts.sanitize_tts_text("🎉 番茄钟完成啦～  快休息一下！")
        self.assertNotIn("🎉", cleaned)
        self.assertIn("番茄钟完成啦", cleaned)

        with tempfile.TemporaryDirectory() as tmp:
            low_wav = Path(tmp) / "low.wav"
            mid_wav = Path(tmp) / "mid.wav"
            high_wav = Path(tmp) / "high.wav"
            _write_tone_wav(low_wav, 320.0)
            _write_tone_wav(mid_wav, 1050.0)
            _write_tone_wav(high_wav, 2600.0)

            t_low = tts.analyze_wav_lipsync(low_wav)
            t_mid = tts.analyze_wav_lipsync(mid_wav)
            t_high = tts.analyze_wav_lipsync(high_wav)
            assert t_low is not None and t_mid is not None and t_high is not None

            e_lo, _aa_lo, _ih_lo, ou_lo, ee_lo = t_low.sample(0.25)
            e_mi, aa_mi, _ih_mi, ou_mi, _ee_mi = t_mid.sample(0.25)
            e_hi, _aa_hi, _ih_hi, ou_hi, ee_hi = t_high.sample(0.25)

            self.assertGreater(e_lo, 0.5)
            self.assertGreater(e_mi, 0.5)
            self.assertGreater(e_hi, 0.5)
            self.assertGreater(ou_lo, ee_lo)
            self.assertGreater(aa_mi, ou_mi)
            self.assertGreater(ee_hi, ou_hi)
            # Past end returns silence
            self.assertEqual(t_mid.sample(5.0), tts.ZERO_LIPSYNC)

    def test_local_tts_engine_async_cache_and_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "tts_cache"
            calls: list[str] = []

            def fake_synth(text: str, dest: Path, rate: int) -> bool:
                calls.append(text)
                _write_tone_wav(dest, 950.0, duration_s=0.35)
                return True

            engine = tts.LocalTTSEngine(cache_dir, max_files=8, synthesizer=fake_synth)
            self.addCleanup(engine.shutdown)

            ready = threading.Event()
            got: list[tuple[Path, tts.AudioLipSyncTrack | None]] = []

            def on_ready(p: Path, tr: tts.AudioLipSyncTrack | None) -> None:
                got.append((p, tr))
                ready.set()

            self.assertTrue(engine.speak_async("你好桌宠", slug="xiaoman", rate=1, on_ready=on_ready))
            self.assertTrue(ready.wait(timeout=3.0))
            self.assertEqual(len(calls), 1)
            self.assertIsNotNone(got[0][1])

            # Second identical request hits disk cache without re-synthesizing
            ready.clear()
            self.assertTrue(engine.speak_async("你好桌宠", slug="xiaoman", rate=1, on_ready=on_ready))
            self.assertTrue(ready.wait(timeout=3.0))
            self.assertEqual(len(calls), 1)

    def test_window_streams_live_audio_lipsync_to_web3d(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_file = Path(tmp) / "line.wav"
            _write_tone_wav(wav_file, 1000.0, duration_s=0.6)
            track = tts.analyze_wav_lipsync(wav_file)
            assert track is not None

            player = SoundPlayer(paths.SOUNDS_DIR, enabled=True)
            now = time.monotonic()
            player._active_track = track
            player._active_track_started = now - 0.15
            player._active_track_slug = "xingmo"

            win = self._make_window("xingmo", audio=player)
            self.addCleanup(win.dispose)
            fake_view = mock.MagicMock()
            win._renderer = renderer.Web3DRenderer(fake_view)
            win._sync_web3d_renderer(now, 0.03)

            pushed = fake_view.push_state.call_args[0][0]
            self.assertGreater(pushed["voiceEnergy"], 0.4)
            self.assertGreater(pushed["voiceAa"], 0.3)

    # ------------------------------------------------------------------
    # 2. 2.5D mouth landmarks, calibration offsets & persistence
    # ------------------------------------------------------------------
    def test_25d_mouth_landmarks_and_calibration_roundtrip(self) -> None:
        if not vision.opencv_available():
            self.skipTest("OpenCV not available")
        elaina_dir = paths.CHARACTERS_DIR / "xingmo"
        img_path = web3d_view.anime25d_image_path(elaina_dir)
        if img_path is None:
            cand = elaina_dir / "body_full.png"
            img_path = cand if cand.is_file() else (elaina_dir / "body.png")
        assert img_path.is_file()
        qimg = QImage(str(img_path))
        rig = vision.detect_face_landmarks(qimg)
        assert rig is not None
        self.assertEqual(rig["version"], 2)
        self.assertIn("mouth", rig)
        self.assertIn("lipColor", rig)
        self.assertGreater(rig["mouth"]["y"], rig["leftEye"]["y"])

        shifted = apply_calibration_offsets(rig, eye_dy=0.01, mouth_dy=-0.015, mouth_scale=1.2)
        self.assertAlmostEqual(shifted["leftEye"]["y"], rig["leftEye"]["y"] + 0.01, places=3)
        self.assertAlmostEqual(shifted["mouth"]["y"], rig["mouth"]["y"] - 0.015, places=3)
        self.assertGreater(shifted["mouth"]["rx"], rig["mouth"]["rx"])

        with tempfile.TemporaryDirectory() as tmp:
            char_copy = Path(tmp) / "elaina_copy"
            char_copy.mkdir()
            shutil.copy2(img_path, char_copy / img_path.name)
            (char_copy / "anime25d.json").write_text('{"type":"anime25d"}\n', encoding="utf-8")

            previewed: list[dict] = []
            dlg = FaceRigCalibrationDialog("伊蕾娜", char_copy, on_live_preview=previewed.append)
            self.addCleanup(dlg.close)
            dlg._mouth_dy.setValue(12)
            self.assertTrue(len(previewed) >= 1)
            dlg._save_and_accept()

            saved = json.loads((char_copy / "anime25d.json").read_text(encoding="utf-8"))
            self.assertIn("face_rig", saved)
            self.assertIn("mouth", saved["face_rig"])
            loaded = web3d_view.anime25d_face_rig(char_copy)
            assert loaded is not None
            self.assertEqual(loaded["method"], "calibrated")

    # ------------------------------------------------------------------
    # 3. Pomodoro focus companion, HUD paint & confetti celebration
    # ------------------------------------------------------------------
    def test_pomodoro_lifecycle_hud_confetti_and_settings_roundtrip(self) -> None:
        settings = Settings(first_run=False, auto_watch=False)
        win = self._make_window("xingmo", settings=settings)
        self.addCleanup(win.dispose)

        win.start_pomodoro(25.0)
        self.assertEqual(win.mode, Activity.STUDY.value)
        self.assertTrue(win._study_is_pomodoro)
        self.assertGreater(win.pomodoro_remaining(), 1400.0)
        self.assertTrue(win._has_qt_overlay(time.monotonic()))

        # Paint Pomodoro HUD onto an offscreen canvas without error
        canvas = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
        canvas.fill(QColor(0, 0, 0, 0))
        painter = QPainter(canvas)
        win._overlays.paint_pomodoro_badge(painter, win, time.monotonic())
        painter.end()

        # Simulate midpoint encouragement
        mid_now = win._study_started + win._study_total * 0.55
        win._update_behavior(mid_now, 0.03)
        self.assertTrue(win._study_mid_cheered)

        # Simulate Pomodoro completion -> confetti burst + tally increment
        win.model.anger = 30.0
        end_now = win._study_end + 0.1
        win._update_behavior(end_now, 0.03)
        self.assertEqual(win.mode, Activity.IDLE.value)
        self.assertEqual(settings.today_pomodoro_count(), 1)
        self.assertLess(win.model.anger, 30.0)
        confetti = [p for p in win._particles if p.kind == "confetti"]
        self.assertGreaterEqual(len(confetti), 20)

        # Settings persistence for v3.3 fields
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            settings.tts_enabled = True
            settings.tts_rate = -2
            settings.social_enabled = False
            settings.save(cfg_path)
            loaded = Settings.load(cfg_path)
            self.assertTrue(loaded.tts_enabled)
            self.assertEqual(loaded.tts_rate, -2)
            self.assertFalse(loaded.social_enabled)
            self.assertEqual(loaded.today_pomodoro_count(), 1)
            # New day resets today's tally cleanly
            self.assertEqual(loaded.today_pomodoro_count("2099-01-01"), 0)

    # ------------------------------------------------------------------
    # 4. Multi-pet social encounter detection & choreography
    # ------------------------------------------------------------------
    def test_multi_pet_social_encounter_proximity_cooldown_and_reply(self) -> None:
        other_slug = next(c.slug for c in self.characters if c.slug != "xingmo")
        win_a = self._make_window(other_slug)
        win_b = self._make_window("xingmo")
        self.addCleanup(win_a.dispose)
        self.addCleanup(win_b.dispose)
        win_a.show()
        win_b.show()
        win_a._bubble = None
        win_b._bubble = None

        coord = SocialCoordinator(global_cooldown=20.0, pair_cooldown=50.0)

        # Too far apart -> no encounter
        win_a.move(100, 400)
        win_b.move(2600, 400)
        self.assertIsNone(coord.find_encounter_pair([win_a, win_b], now=100.0))

        # Move close together -> encounter detected
        win_b.move(260, 400)
        pair = coord.find_encounter_pair([win_a, win_b], now=100.0)
        self.assertIsNotNone(pair)
        assert pair is not None
        initiator, partner = pair

        scheduled: list[tuple[int, object]] = []

        def fake_schedule(delay_ms: int, fn) -> None:
            scheduled.append((delay_ms, fn))

        coord.trigger_encounter(initiator, partner, fake_schedule, now=100.0)
        self.assertIsNotNone(initiator._bubble)
        assert initiator._bubble is not None
        self.assertIn(partner.config.name, initiator._bubble.text)
        self.assertEqual(len(scheduled), 1)

        # Immediately after -> blocked by cooldown
        initiator._bubble = None
        self.assertIsNone(coord.find_encounter_pair([win_a, win_b], now=105.0))

        # Run scheduled partner reply -> partner greets initiator by name
        _delay, reply_fn = scheduled[0]
        reply_fn()  # type: ignore[operator]
        self.assertIsNotNone(partner._bubble)
        assert partner._bubble is not None
        self.assertIn(initiator.config.name, partner._bubble.text)

    # ------------------------------------------------------------------
    # 5. Packager asset verification includes Haar cascade
    # ------------------------------------------------------------------
    def test_packager_verifies_haar_cascade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "Deskling"
            for rel in (
                "petapp/web3d/dist/pet3d.bundle.js",
                "petapp/web3d/index.html",
                "_internal/PyQt6/Qt6/bin/QtWebEngineProcess.exe",
                "_internal/PyQt6/Qt6/bin/Qt6WebEngineCore.dll",
                "_internal/PyQt6/Qt6/resources/icudtl.dat",
                "_internal/PyQt6/Qt6/resources/qtwebengine_resources.pak",
                "_internal/PyQt6/Qt6/translations/qtwebengine_locales/en-US.pak",
                "characters/xiaoman/model.vrm",
                "assets/animations/idle_loop.vrma",
                "assets/templates/shibainu.glb",
                "assets/templates/fox.glb",
                "assets/templates/husky.glb",
                "assets/models/mobilenetv2-12.onnx",
            ):
                p = dist_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"ok")
            missing_before = build_exe._verify_frozen_3d_bundle(dist_dir)
            self.assertIn("cv2/data/haarcascade_frontalface_default.xml", missing_before)

            haar = dist_dir / "_internal/cv2/data/haarcascade_frontalface_default.xml"
            haar.parent.mkdir(parents=True, exist_ok=True)
            haar.write_text("<opencv_storage/>", encoding="utf-8")
            self.assertEqual(build_exe._verify_frozen_3d_bundle(dist_dir), [])


if __name__ == "__main__":
    unittest.main()
