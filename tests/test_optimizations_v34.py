"""Regression tests covering Deskling v3.4 audio, motion, and rendering upgrades."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from petapp import paths, tts, web3d_view
from petapp.config import Settings

ROOT = Path(__file__).resolve().parents[1]


class OptimizationV34Tests(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Neural TTS voice casting & Settings roundtrip
    # ------------------------------------------------------------------
    def test_neural_voice_casting_and_settings_roundtrip(self) -> None:
        v_xm, _ = tts.resolve_neural_voice("xiaoman", "auto")
        v_lw, _ = tts.resolve_neural_voice("laowang", "auto")
        v_ll, _ = tts.resolve_neural_voice("linlin", "auto")
        self.assertEqual(v_xm, "zh-CN-XiaoyiNeural")
        self.assertEqual(v_lw, "zh-CN-YunxiNeural")
        self.assertEqual(v_ll, "zh-CN-XiaoxiaoNeural")

        # Explicit user choice overrides auto cast
        v_custom, _ = tts.resolve_neural_voice("xiaoman", "zh-CN-XiaobeiNeural")
        self.assertEqual(v_custom, "zh-CN-XiaobeiNeural")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            s = Settings(tts_enabled=True, tts_voice="zh-CN-YunxiNeural", tts_rate=-1)
            s.save(cfg)
            loaded = Settings.load(cfg)
            self.assertEqual(loaded.tts_voice, "zh-CN-YunxiNeural")
            self.assertEqual(loaded.tts_rate, -1)

    # ------------------------------------------------------------------
    # 2. Remastered SFX & Neural Character Voice Packs
    # ------------------------------------------------------------------
    def test_remastered_sfx_and_neural_character_voice_packs(self) -> None:
        # All 7 UI SFX are crisp 44.1kHz PCM WAVs with non-zero audible signal
        for name in ("pop", "pat", "eat", "sparkle", "summon", "whoosh", "rage"):
            wav_path = paths.SOUNDS_DIR / f"{name}.wav"
            self.assertTrue(wav_path.is_file(), f"缺少音效：{wav_path}")
            with wave.open(str(wav_path), "rb") as wf:
                self.assertEqual(wf.getframerate(), 44100)
                self.assertGreater(wf.getnframes(), 4000)

        # Bundled characters with voice/ folders have high-quality 24kHz neural WAVs
        # with real analyzable lip-sync tracks (not short robotic beeps)
        checked_voice_dirs = 0
        for char_dir in sorted(paths.CHARACTERS_DIR.iterdir()):
            voice_dir = char_dir / "voice"
            if not voice_dir.is_dir():
                continue
            checked_voice_dirs += 1
            for fname in ("happy.wav", "angry.wav", "voice_1.wav"):
                clip = voice_dir / fname
                if not clip.is_file():
                    continue
                with wave.open(str(clip), "rb") as wf:
                    self.assertGreaterEqual(wf.getframerate(), 22050)
                    dur = wf.getnframes() / float(wf.getframerate())
                    self.assertGreater(dur, 0.35)
                track = tts.analyze_wav_lipsync(clip)
                self.assertIsNotNone(track)
                assert track is not None
                self.assertGreater(len(track.frames), 10)
        self.assertGreaterEqual(checked_voice_dirs, 1)

    # ------------------------------------------------------------------
    # 3. VRMA slot mapping fixes (no mismatched clapping/sleepy/relax/angry)
    # ------------------------------------------------------------------
    def test_vrma_clip_candidates_drop_mismatched_bundled_slots(self) -> None:
        self.assertNotIn("clapping.vrma", web3d_view.CLIP_CANDIDATES["dance"])
        self.assertNotIn("sleepy.vrma", web3d_view.CLIP_CANDIDATES["stretch"])
        self.assertNotIn("relax.vrma", web3d_view.CLIP_CANDIDATES["bow"])
        self.assertNotIn("angry.vrma", web3d_view.CLIP_CANDIDATES["rage"])
        # Wave prefers crisp 3.9s goodbye.vrma before 9.6s wave.vrma
        self.assertLess(
            web3d_view.CLIP_CANDIDATES["wave"].index("goodbye.vrma"),
            web3d_view.CLIP_CANDIDATES["wave"].index("wave.vrma"),
        )

    # ------------------------------------------------------------------
    # 4. Node JS unit check: VRMA root-motion centering + bundle freshness
    # ------------------------------------------------------------------
    def test_vrma_root_motion_centering_and_bundle_contains_v34_upgrades(self) -> None:
        bundle = ROOT / "petapp" / "web3d" / "dist" / "pet3d.bundle.js"
        text = bundle.read_text(encoding="utf-8")
        self.assertIn("_sanitizeClipRootMotion", text)
        self.assertIn("_buildStudioEnvironment", text)
        self.assertIn("_initSculpturalVertexLighting", text)
        self.assertIn("giEqualizationFactor", text)

        script = r"""
import { VRMAController } from './src/vrma_controller.js';

const ctrl = new VRMAController(null);
ctrl._hipsRestPos = { x: 0, y: 0.9, z: 0 };
const fakeVrm = {
  humanoid: {
    getNormalizedBoneNode: (name) => (name === 'hips' ? { name: 'Normalized_Hips' } : null),
  },
};
const clip = {
  tracks: [
    {
      name: 'Normalized_Hips.position',
      values: new Float32Array([
        -15.68, 0.90, 3.33,
        -14.00, 0.95, 3.60,
        -18.50, 0.88, 3.00,
      ]),
    },
  ],
};
ctrl._sanitizeClipRootMotion(clip, fakeVrm);
const v = clip.tracks[0].values;
if (Math.abs(v[0]) > 1e-4 || Math.abs(v[2]) > 1e-4) {
  throw new Error(`Frame-0 X/Z offset not centered: ${v[0]}, ${v[2]}`);
}
if (Math.abs(v[3]) > 0.141 || Math.abs(v[6]) > 0.141) {
  throw new Error(`Horizontal root drift exceeded clamp: ${v[3]}, ${v[6]}`);
}
if (Math.abs(v[4] - 0.95) > 1e-4) {
  throw new Error(`Vertical Y bounce was altered unexpectedly: ${v[4]}`);
}
console.log('VRMA_ROOT_MOTION_OK');
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("VRMA_ROOT_MOTION_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
