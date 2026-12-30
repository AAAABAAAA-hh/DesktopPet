"""Comprehensive v4.0 regression tests:
- True 3D volumetric watertight skinned .glb reconstruction (verified via Three.js GLTFLoader!)
- Opt-in screen vision multimodal chat & zero-dep WinMM voice ASR pipeline
- Privacy-safe typing companion cadence & screen edge-peek posture
- Safe data-only .deskling character share packs (including anti-malware security checks)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QApplication

from petapp import (
    ai_chat,
    mesh3d,
    packager,
    paths,
    pet3d_reconstructor,
    share_pack,
    voice_input,
    vrm_reconstructor,
)
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.import_dialog import CharacterImportDialog
from petapp.manager import PetManager
from petapp.repository import CharacterRepository
from petapp.typing_meter import TypingCadenceTracker

ROOT = Path(__file__).resolve().parents[1]


_APP: QApplication | None = None


def _ensure_app() -> QApplication:
    global _APP
    app = QApplication.instance()
    if isinstance(app, QApplication):
        _APP = app
        return app
    _APP = QApplication([])
    return _APP


def _make_sample_character_png(path: Path) -> Path:
    """Draw a synthetic anime silhouette RGBA PNG with distinct head, hair, torso, arms, legs."""

    img = QImage(320, 480, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    from PyQt6.QtGui import QPainter

    p = QPainter(img)
    p.setPen(QColor(0, 0, 0, 0))
    # Hair & head
    p.setBrush(QColor(78, 62, 118, 255))
    p.drawEllipse(105, 36, 110, 108)
    p.setBrush(QColor(252, 224, 206, 255))
    p.drawEllipse(118, 56, 84, 82)
    # Torso & skirt
    p.setBrush(QColor(110, 145, 232, 255))
    p.drawRoundedRect(108, 142, 104, 150, 24, 24)
    # Arms
    p.setBrush(QColor(246, 214, 198, 255))
    p.drawRoundedRect(64, 152, 42, 128, 16, 16)
    p.drawRoundedRect(214, 152, 42, 128, 16, 16)
    # Legs
    p.setBrush(QColor(64, 68, 92, 255))
    p.drawRoundedRect(118, 290, 36, 156, 14, 14)
    p.drawRoundedRect(166, 290, 36, 156, 14, 14)
    p.end()
    img.save(str(path), "PNG")
    return path


class True3DVolumetricMeshTests(unittest.TestCase):
    def test_generated_glb_parses_cleanly_in_threejs_with_volume_and_skeleton(self) -> None:
        _ensure_app()
        with tempfile.TemporaryDirectory() as tmp:
            src = _make_sample_character_png(Path(tmp) / "char.png")
            out_glb = Path(tmp) / "model.glb"
            info = mesh3d.build_volumetric_glb_from_image(
                src,
                out_glb,
                grid_max_dim=56,
                allow_depth_download=False,
            )
            self.assertTrue(out_glb.is_file())
            self.assertEqual(out_glb.read_bytes()[:4], b"glTF")
            self.assertGreater(info["vertices"], 400)
            self.assertGreater(info["triangles"], 600)
            self.assertGreaterEqual(info["depth_ratio"], 0.20, "Must have genuine 3D volume, not a flat paper cutout")

            node = shutil.which("node")
            if node:
                script = f"""
                import fs from 'node:fs';
                import assert from 'node:assert/strict';
                globalThis.self = globalThis;
                globalThis.createImageBitmap = async () => ({{ width: 256, height: 256, close() {{}} }});
                import {{ GLTFLoader }} from './node_modules/three/examples/jsm/loaders/GLTFLoader.js';
                import {{ Box3, Vector3 }} from './node_modules/three/build/three.module.js';

                const buf = fs.readFileSync({json.dumps(str(out_glb))});
                const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
                const loader = new GLTFLoader();
                loader.parse(ab, '', (gltf) => {{
                  let skinned = 0;
                  const boneNames = [];
                  gltf.scene.traverse((o) => {{
                    if (o.isSkinnedMesh) {{
                      skinned++;
                      assert.ok(o.skeleton && o.skeleton.bones.length === 7, 'Expected 7 humanoid bones');
                      const nrm = o.geometry.getAttribute('normal');
                      const wgt = o.geometry.getAttribute('skinWeight');
                      assert.ok(nrm && nrm.count > 400);
                      assert.ok(wgt && wgt.count === nrm.count);
                      for (let i = 0; i < Math.min(200, wgt.count); i++) {{
                        const sum = wgt.getX(i) + wgt.getY(i) + wgt.getZ(i) + wgt.getW(i);
                        assert.ok(Math.abs(sum - 1.0) < 0.01, `Weights must sum to 1, got ${{sum}}`);
                      }}
                    }}
                    if (o.isBone) boneNames.push(o.name);
                  }});
                  assert.equal(skinned, 1);
                  for (const req of ['hips', 'spine', 'head', 'leftUpperArm', 'rightUpperArm', 'leftUpperLeg', 'rightUpperLeg']) {{
                    assert.ok(boneNames.includes(req), `Missing bone ${{req}}`);
                  }}
                  const size = new Box3().setFromObject(gltf.scene).getSize(new Vector3());
                  assert.ok(size.z / Math.max(0.01, size.y) >= 0.20, `Thin mesh: z=${{size.z}}, y=${{size.y}}`);
                  console.log('GLB_THREE_VERIFIED');
                }}, (err) => {{
                  console.error(err);
                  process.exit(1);
                }});
                """
                proc = subprocess.run(
                    [node, "--input-type=module", "-e", script],
                    cwd=ROOT / "petapp" / "web3d",
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"Three.js GLTFLoader failed:\n{proc.stdout}\n{proc.stderr}")
                self.assertIn("GLB_THREE_VERIFIED", proc.stdout)

    def test_packager_and_repository_local_mesh3d_mode(self) -> None:
        _ensure_app()
        with tempfile.TemporaryDirectory() as tmp:
            chars_dir = Path(tmp) / "chars"
            chars_dir.mkdir()
            src = _make_sample_character_png(Path(tmp) / "hero.png")
            with mock.patch("petapp.mesh3d.ensure_depth_model", return_value=None):
                cfg = packager.package_character(
                    src,
                    chars_dir,
                    name="测试手办",
                    generation_mode="local_mesh3d",
                    ai_cutout=False,
                )
            self.assertTrue((cfg.folder / "model.glb").is_file())
            self.assertFalse((cfg.folder / "anime25d.json").exists())
            self.assertEqual(cfg.raw.get("render_mode"), "glb3d")

            # Remodel existing character from 2D -> local_mesh3d
            repo = CharacterRepository(chars_dir)
            cfg_2d = repo.remodel_character(cfg, generation_mode="2d", settings=Settings())
            self.assertFalse((cfg_2d.folder / "model.glb").exists())
            with mock.patch("petapp.mesh3d.ensure_depth_model", return_value=None):
                cfg_3d = repo.remodel_character(cfg_2d, generation_mode="local_mesh3d", settings=Settings())
            self.assertTrue((cfg_3d.folder / "model.glb").is_file())
            self.assertEqual(cfg_3d.raw.get("render_mode"), "glb3d")

    def test_import_dialog_defaults_to_true_3d_mesh_mode(self) -> None:
        _ensure_app()
        dlg = CharacterImportDialog()
        dlg._name_edit.setText("小星")
        info = dlg.info()
        self.assertEqual(info.generation_mode, "auto_3d")
        self.assertEqual(dlg._recreate_combo.count(), 3, "Keep import dropdown concise (3 options)")
        dlg.close()

        # Verify offline visual classifier routes cleanly by subject kind
        from petapp import subject_classifier

        with tempfile.TemporaryDirectory() as tmp:
            anime_img = _make_sample_character_png(Path(tmp) / "random_001.png")
            cls_human = subject_classifier.classify_subject(anime_img, source_path=anime_img)
            self.assertEqual(cls_human.kind, "human")
            self.assertEqual(cls_human.recommended_mode, "reconstruct_vrm")

            # Explicit text hints work cleanly when no real photo is supplied
            cls_dog = subject_classifier.classify_subject(None, source_path=Path("萌宠柴犬.jpg"))
            self.assertEqual(cls_dog.kind, "dog")
            self.assertEqual(cls_dog.recommended_mode, "reconstruct_dog3d")
            cls_cat = subject_classifier.classify_subject(None, source_path=Path("正坐狸花猫.jpg"))
            self.assertEqual(cls_cat.kind, "cat")
            self.assertEqual(cls_cat.recommended_mode, "reconstruct_cat3d")

            # auto_3d end-to-end packaging routes human silhouette -> model.vrm
            chars_dir = Path(tmp) / "chars"
            chars_dir.mkdir()
            cfg_auto = packager.package_character(
                anime_img,
                chars_dir,
                name="智能少女",
                generation_mode="auto_3d",
                ai_cutout=False,
            )
            self.assertTrue((cfg_auto.folder / "model.vrm").is_file())
            self.assertEqual(cfg_auto.raw.get("render_mode"), "vrm3d")

    def test_reconstruct_humanoid_vrm_and_quadruped_pet3d(self) -> None:
        _ensure_app()
        with tempfile.TemporaryDirectory() as tmp:
            chars_dir = Path(tmp) / "chars"
            chars_dir.mkdir()
            src = _make_sample_character_png(Path(tmp) / "anime_girl.png")

            # 1. Humanoid 54-bone VRM reconstruction
            cfg_vrm = packager.package_character(
                src,
                chars_dir,
                name="重建少女",
                generation_mode="reconstruct_vrm",
                ai_cutout=False,
            )
            vrm_file = cfg_vrm.folder / "model.vrm"
            self.assertTrue(vrm_file.is_file())
            self.assertEqual(vrm_file.read_bytes()[:4], b"glTF")
            self.assertEqual(cfg_vrm.raw.get("render_mode"), "vrm3d")
            self.assertGreater(cfg_vrm.raw.get("reconstruct_info", {}).get("recolored_textures", 0), 0)

            # 2. Articulated Quadruped 3D animal reconstruction (offline deterministic)
            from petapp import animal_catalog

            with mock.patch("petapp.animal_catalog._download_cc0_glb", return_value=False):
                cfg_pet = packager.package_character(
                    src,
                    chars_dir,
                    name="重建小猫",
                    generation_mode="reconstruct_pet3d",
                    ai_cutout=False,
                )
                pet_glb = cfg_pet.folder / "model.glb"
                self.assertTrue(pet_glb.is_file())
                self.assertEqual(pet_glb.read_bytes()[:4], b"glTF")
                self.assertEqual(cfg_pet.raw.get("render_mode"), "glb3d")

                # Verify direct helpers return complete metadata
                direct_vrm = vrm_reconstructor.extract_character_appearance(QImage(str(src)))
                self.assertEqual(len(direct_vrm.hair_rgb), 3)
                direct_pet = pet3d_reconstructor.analyze_pet_photo(QImage(str(src)))
                self.assertIn(direct_pet.species, {"cat", "dog"})

                # 3. Verify species hint inference + CC0 ShibaInu dog template recoloring
                self.assertEqual(pet3d_reconstructor.infer_species_hint("萌宠柴犬"), "dog")
                self.assertEqual(pet3d_reconstructor.infer_species_hint("正坐狸花猫"), "cat")
                dog_glb = Path(tmp) / "shiba_dog.glb"
                dog_info = pet3d_reconstructor.reconstruct_quadruped_glb(
                    QImage(str(src)),
                    dog_glb,
                    species_hint="dog",
                    breed_variant="shiba",
                )
                self.assertEqual(dog_info["species"], "dog")
                self.assertEqual(dog_info["template"], "shibainu.glb")
                self.assertTrue(dog_glb.is_file())
                self.assertEqual(dog_glb.read_bytes()[:4], b"glTF")

                # Verify auto-rigged 20k-tri CC0 cat GLB has valid 8-bone SkinnedMesh rig
                import struct

                raw_cat = pet_glb.read_bytes()
                jlen, _ = struct.unpack("<II", raw_cat[12:20])
                cat_gltf = json.loads(raw_cat[20 : 20 + jlen].decode("utf-8"))
                node_map = {n.get("name"): n for n in cat_gltf.get("nodes", [])}
                for req_node in (
                    "deskling_autorig_root",
                    "ar_hips",
                    "ar_spine",
                    "ar_head",
                    "ar_leftFront",
                    "ar_rightFront",
                    "ar_leftBack",
                    "ar_rightBack",
                    "ar_tail",
                ):
                    self.assertIn(req_node, node_map)
                self.assertEqual(len(cat_gltf.get("skins", [])), 1)
                self.assertEqual(len(cat_gltf["skins"][0]["joints"]), 8)
                prim0 = cat_gltf["meshes"][0]["primitives"][0]["attributes"]
                self.assertIn("JOINTS_0", prim0)
                self.assertIn("WEIGHTS_0", prim0)

                # Verify recolored ShibaInu GLB preserves built-in CC0 animations
                raw_dog = dog_glb.read_bytes()
                djlen, _ = struct.unpack("<II", raw_dog[12:20])
                dog_gltf = json.loads(raw_dog[20 : 20 + djlen].decode("utf-8"))
                anim_names = [a.get("name", "") for a in dog_gltf.get("animations", [])]
                self.assertGreaterEqual(len(anim_names), 8)
                self.assertTrue(any("idle" in n.lower() for n in anim_names))
                self.assertTrue(any("walk" in n.lower() for n in anim_names))

                # 4. Verify data-driven CC0 catalog + auto-rigger across core species
                for species_key, expected_tpl in (
                    ("fox", "fox.glb"),
                    ("penguin", "king-penguin"),
                    ("rabbit", "white-pet-rabbit"),
                    ("panda", "giant-panda"),
                    ("bear", "brown-bear-cub"),
                    ("bird", "scarlet-macaw"),
                ):
                    sp_glb = Path(tmp) / f"{species_key}.glb"
                    sp_info = pet3d_reconstructor.reconstruct_quadruped_glb(
                        QImage(str(src)),
                        sp_glb,
                        species_hint=species_key,
                    )
                    self.assertEqual(sp_info["species"], species_key)
                    self.assertEqual(sp_info["template"], expected_tpl)
                    self.assertTrue(sp_glb.is_file())
                    self.assertEqual(sp_glb.read_bytes()[:4], b"glTF")

                husky_glb = Path(tmp) / "husky.glb"
                husky_info = pet3d_reconstructor.reconstruct_quadruped_glb(
                    QImage(str(src)),
                    husky_glb,
                    species_hint="dog",
                    breed_variant="husky",
                )
                self.assertEqual(husky_info["template"], "husky.glb")
                self.assertEqual(husky_glb.read_bytes()[:4], b"glTF")

                # 5. Verify fine-grained semantic matching (corgi, red_panda)
                for sp_key, bv_key, want_tpl in (
                    ("dog", "corgi", "corgi-dog"),
                    ("bear", "red_panda", "red-panda"),
                ):
                    sub_glb = Path(tmp) / f"{sp_key}_{bv_key}.glb"
                    sub_info = pet3d_reconstructor.reconstruct_quadruped_glb(
                        QImage(str(src)),
                        sub_glb,
                        species_hint=sp_key,
                        breed_variant=bv_key,
                    )
                    self.assertEqual(sub_info["template"], want_tpl)
                    self.assertEqual(sub_glb.read_bytes()[:4], b"glTF")

            # Verify 946-model semantic catalog scoring has zero substring collisions & prefers high-detail
            idx = animal_catalog._load_index()
            self.assertGreaterEqual(len(idx), 900)
            for query, must_contain, must_not_contain in (
                ("koala", "koala", "cattle"),
                ("capybara", "capybara", "cattle"),
                ("barn owl", "owl", "howler"),
                ("cat", "cat", "cattle"),
                ("deer", "deer", "low-poly"),
            ):
                qt = animal_catalog._tokenize(query)
                ct = {t for t in qt if t not in animal_catalog._STOP_WORDS}
                best_score, best_entry = max(
                    ((animal_catalog._score_entry(qt, ct, e, prefer_local=False), e) for e in idx),
                    key=lambda pair: pair[0],
                )
                self.assertGreater(best_score, 4.0)
                self.assertIn(must_contain, best_entry["slug"])
                self.assertNotIn(must_not_contain, best_entry["slug"])


class MultimodalVisionAndVoiceTests(unittest.TestCase):
    def test_pixmap_jpeg_data_uri_and_pcm_wav_wrap(self) -> None:
        _ensure_app()
        pm = QPixmap(64, 48)
        pm.fill(QColor(80, 120, 200))
        uri = voice_input.encode_pixmap_jpeg_data_uri(pm, max_side=64)
        self.assertTrue(uri.startswith("data:image/jpeg;base64,"))

        wav = voice_input.pcm_to_wav_bytes(b"\x00\x00" * 800)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertEqual(wav[8:12], b"WAVE")

    def test_asr_uses_siliconflow_free_sensevoice_model(self) -> None:
        s = Settings(chat_api_base="https://api.siliconflow.cn/v1", chat_api_key="sk-demo")
        endpoint, key, model, is_local = voice_input._resolve_asr_endpoint(s)
        self.assertEqual(endpoint, "https://api.siliconflow.cn/v1/audio/transcriptions")
        self.assertEqual(key, "sk-demo")
        self.assertEqual(model, "FunAudioLLM/SenseVoiceSmall")
        self.assertFalse(is_local)

    def test_vision_chat_sends_openai_image_url_payload(self) -> None:
        chars = load_characters(paths.BUNDLED_CHARACTERS_DIR)
        svc = ai_chat.CompanionChatService()
        settings = Settings(
            chat_api_base="https://api.siliconflow.cn/v1",
            chat_api_key="sk-vision",
            chat_api_model="Qwen/Qwen2.5-VL-72B-Instruct",
        )
        captured: dict[str, object] = {}

        def fake_fetch(_url, *, payload=None, **_kwargs):
            captured["payload"] = payload
            return {"choices": [{"message": {"content": "看到你的代码啦！[mood:happy]"}}]}

        with mock.patch("petapp.ai_chat.net.fetch_json", side_effect=fake_fetch):
            reply = svc.send_message(
                chars[0],
                "帮我看这个报错",
                settings,
                image_data_uri="data:image/jpeg;base64,AAAA",
            )
        self.assertTrue(reply.from_llm)
        self.assertIn("看到你的代码", reply.text)
        payload = captured["payload"]
        assert isinstance(payload, dict)
        user_msg = payload["messages"][-1]
        self.assertIsInstance(user_msg["content"], list)
        self.assertEqual(user_msg["content"][1]["type"], "image_url")


class TypingEdgePeekAndSharePackTests(unittest.TestCase):
    def test_typing_cadence_tracker(self) -> None:
        tr = TypingCadenceTracker(window_seconds=2.0, idle_release_seconds=1.0)
        t = 10.0
        for _ in range(6):
            active, cadence, pulse = tr.feed(1, 0.1, now=t)
            t += 0.1
        self.assertTrue(active)
        self.assertGreater(cadence, 0.2)
        self.assertGreater(pulse, 0.1)
        # Idle release after 1.5s of no typing
        active, cadence, _pulse = tr.feed(0, 0.2, now=t + 1.5)
        self.assertFalse(active)

    def test_pose_engine_typing_and_edge_peek_in_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
        import assert from 'node:assert/strict';
        import { evaluateFramePose } from './src/pose_engine.js';

        const idle = evaluateFramePose({ mode: 'idle', t: 2.0, modeElapsed: 2.0 }).pose;
        const idleSpineFwd = idle.spineFwd;
        const idleLArmFwd = idle.lArmFwd;

        const typing = evaluateFramePose({
          mode: 'idle', t: 2.0, modeElapsed: 2.0,
          typingActive: true, typingCadence: 0.85, typingPulse: 0.75,
        }).pose;
        assert.ok(typing.lArmFwd > idleLArmFwd + 0.15, 'Typing pose should lift arms forward');
        assert.ok(typing.spineFwd > idleSpineFwd, 'Typing pose should lean slightly forward');

        const peekL = evaluateFramePose({ mode: 'idle', t: 2.0, modeElapsed: 2.0, edgePeek: -1 }).pose;
        const peekL Facing = peekL.facingYaw;
        const peekR = evaluateFramePose({ mode: 'idle', t: 2.0, modeElapsed: 2.0, edgePeek: 1 }).pose;
        assert.ok(peekLFacing > 0.2, 'Left edge peek should turn toward screen center (+yaw)');
        assert.ok(peekR.facingYaw < -0.2, 'Right edge peek should turn toward screen center (-yaw)');
        for (const v of Object.values(peekR)) assert.ok(Number.isFinite(v));
        console.log('POSE_V40_OK');
        """.replace("peekL Facing", "peekLFacing")
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT / "petapp" / "web3d",
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node pose test failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("POSE_V40_OK", proc.stdout)

    def test_window_edge_peek_enter_and_clear(self) -> None:
        app = _ensure_app()
        chars = load_characters(paths.BUNDLED_CHARACTERS_DIR)
        catalog = Catalog.load(paths.ITEMS_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            mgr = PetManager(app, chars, catalog, Settings(first_run=False, global_hotkeys_enabled=False), Path(tmp) / "s.json")
            try:
                win = mgr.start()
                assert win is not None
                win.enter_edge_peek(-1, duration=10.0)
                self.assertEqual(win._edge_peek_side, -1)
                win.clear_edge_peek(hop_in=True)
                self.assertEqual(win._edge_peek_side, 0)
            finally:
                mgr.shutdown()

    def test_share_pack_export_import_and_security_guards(self) -> None:
        chars = load_characters(paths.BUNDLED_CHARACTERS_DIR)
        sample = chars[0]
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "shared.deskling"
            saved = share_pack.export_character_pack(sample, pack_path)
            self.assertTrue(saved.is_file())

            dest_chars = Path(tmp) / "imported_chars"
            imported = share_pack.import_character_pack(saved, dest_chars)
            self.assertEqual(imported.name, sample.name)
            self.assertFalse(imported.system)

            # Security test 1: reject executable/script payload (.py / .exe)
            evil_pack = Path(tmp) / "evil.deskling"
            with zipfile.ZipFile(evil_pack, "w") as zf:
                payload = b"print('pwned')"
                manifest = {
                    "format": "deskling-character-pack",
                    "format_version": 1,
                    "slug": "evil",
                    "files": {"config.json": share_pack._sha256_bytes(b"{}"), "run.py": share_pack._sha256_bytes(payload)},
                }
                zf.writestr("manifest.json", json.dumps(manifest))
                zf.writestr("character/config.json", b"{}")
                zf.writestr("character/run.py", payload)
            with self.assertRaisesRegex(ValueError, "安全拦截"):
                share_pack.import_character_pack(evil_pack, dest_chars)

            # Security test 2: reject tampered SHA-256
            tampered_pack = Path(tmp) / "tampered.deskling"
            with zipfile.ZipFile(tampered_pack, "w") as zf:
                manifest = {
                    "format": "deskling-character-pack",
                    "format_version": 1,
                    "slug": "badhash",
                    "files": {"config.json": "0" * 64},
                }
                zf.writestr("manifest.json", json.dumps(manifest))
                zf.writestr("character/config.json", b'{"name":"x"}')
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                share_pack.import_character_pack(tampered_pack, dest_chars)

    def test_settings_splits_humans_and_animals_with_auto_jump(self) -> None:
        from petapp.dialogs.settings import SettingsDialog

        app = _ensure_app()
        with tempfile.TemporaryDirectory() as tmp:
            chars_dir = Path(tmp) / "chars"
            chars_dir.mkdir()
            src = _make_sample_character_png(Path(tmp) / "sample.png")
            human = packager.package_character(
                src,
                chars_dir,
                name="测试人物",
                generation_mode="reconstruct_vrm",
                ai_cutout=False,
            )
            animal = packager.package_character(
                src,
                chars_dir,
                name="测试企鹅",
                generation_mode="reconstruct_penguin3d",
                ai_cutout=False,
            )
            self.assertEqual(human.category, "human")
            self.assertFalse(human.is_animal)
            self.assertEqual(animal.category, "animal")
            self.assertTrue(animal.is_animal)

            catalog = Catalog.load(paths.ITEMS_DIR)
            settings = Settings()
            mgr = PetManager(app, [human, animal], catalog, settings, Path(tmp) / "settings.json")
            dlg = SettingsDialog(mgr)
            try:
                self.assertEqual(dlg._nav.count(), 6)
                self.assertIn("人物模型", dlg._nav.item(0).text())
                self.assertIn("动物萌宠", dlg._nav.item(1).text())
                self.assertIn(human.slug, dlg._cards)
                self.assertIn(animal.slug, dlg._cards)
                # Human card lives on page 0 grid, animal card lives on page 1 grid
                self.assertIn(dlg._cards[human.slug], dlg._card_widgets)
                self.assertIn(dlg._cards[animal.slug], dlg._animal_card_widgets)

                # Importing an animal while on Human tab automatically jumps to Animal tab (row 1)
                dlg._nav.setCurrentRow(0)
                msg = dlg._focus_category_for_character(animal, from_category="human")
                self.assertEqual(dlg._nav.currentRow(), 1)
                self.assertEqual(dlg._pages.currentIndex(), 1)
                self.assertIn("动物萌宠", msg)

                # Importing a human while on Animal tab jumps back to Human tab (row 0)
                msg2 = dlg._focus_category_for_character(human, from_category="animal")
                self.assertEqual(dlg._nav.currentRow(), 0)
                self.assertEqual(dlg._pages.currentIndex(), 0)
                self.assertIn("人物模型", msg2)
            finally:
                dlg.close()
                mgr.shutdown()


class BlenderEngineIntegrationTests(unittest.TestCase):
    def test_settings_persists_use_blender_rig_and_auto_rigger_fallback(self) -> None:
        from petapp import auto_rigger, blender_engine

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            s = Settings(use_blender_rig=False)
            s.save(cfg_path)
            loaded = Settings.load(cfg_path)
            self.assertFalse(loaded.use_blender_rig)

            # When Blender is unavailable, auto_rig_glb(prefer_blender=True) seamlessly falls back to NumPy
            sample_cc0 = paths.ASSETS_DIR / "templates" / "cc0" / "king-penguin.glb"
            out_glb = Path(tmp) / "fallback.glb"
            with mock.patch.object(blender_engine, "find_blender_executable", return_value=None):
                info = auto_rigger.auto_rig_glb(sample_cc0, out_glb, force_biped=True, prefer_blender=True)
            self.assertEqual(info["rigged"], "auto_8bone_skin")
            self.assertEqual(info["bones"], 8)
            self.assertEqual(out_glb.read_bytes()[:4], b"glTF")

    def test_blender_headless_rigging_when_installed(self) -> None:
        from petapp import blender_engine

        exe = blender_engine.find_blender_executable(refresh=True)
        if exe is None:
            self.skipTest("Blender not installed on this machine")
        ver = blender_engine.get_blender_version(exe)
        self.assertIsNotNone(ver)
        self.assertIn("Blender", str(ver))

        sample_cc0 = paths.ASSETS_DIR / "templates" / "cc0" / "king-penguin.glb"
        with tempfile.TemporaryDirectory() as tmp:
            out_glb = Path(tmp) / "blender_penguin.glb"
            info = blender_engine.rig_and_optimize_glb_with_blender(
                sample_cc0,
                out_glb,
                force_biped=True,
                blender_exe=exe,
            )
            self.assertIn("blender_", str(info.get("rigged", "")))
            self.assertEqual(info.get("bones"), 8)
            self.assertTrue(out_glb.is_file())
            self.assertEqual(out_glb.read_bytes()[:4], b"glTF")

    def test_online_cc0_store_bilingual_animal_search_and_selection(self) -> None:
        _ensure_app()
        from petapp import animal_catalog
        from petapp.dialogs.cc0_store import CC0ModelStoreDialog

        # Verify bilingual Chinese -> English query expansion
        self.assertIn("capybara", animal_catalog.expand_bilingual_query("水豚"))
        self.assertIn("dolphin", animal_catalog.expand_bilingual_query("海豚"))
        self.assertIn("corgi", animal_catalog.expand_bilingual_query("柯基"))
        self.assertIn("knight", animal_catalog.expand_bilingual_query("骑士"))

        entries = animal_catalog.list_cc0_animal_store_entries()
        self.assertGreaterEqual(len(entries), 1000)
        self.assertEqual(entries[0]["size"], "内置秒开")

        with tempfile.TemporaryDirectory() as tmp:
            dlg = CC0ModelStoreDialog(thumb_cache_dir=Path(tmp), initial_source="animals")
            try:
                self.assertEqual(dlg._source_combo.currentData(), "animals")
                dlg._search_edit.setText("水豚")
                self.assertGreaterEqual(len(dlg._filtered), 1)
                self.assertTrue(any("capybara" in e["slug"] for e in dlg._filtered))
                entry = dlg.selected_entry()
                self.assertIsNotNone(entry)
                assert entry is not None
                self.assertEqual(entry["format"], "glb")
                self.assertEqual(entry["category"], "animal")
                self.assertIn("CC0", entry["license"])
                choice = dlg.selected_choice()
                self.assertIsNotNone(choice)
            finally:
                dlg.close()

    def test_per_character_exclusive_vrma_discovery(self) -> None:
        from petapp import web3d_view

        lt_dir = paths.PRIVATE_CHARACTERS_DIR / "luotianyi"
        if not (lt_dir / "model.vrm").is_file():
            self.skipTest("Luo Tianyi custom VRM not present in private_characters/")
        idle_url, vrma_map = web3d_view.discover_vrma_library(character_dir=lt_dir)
        self.assertIsNotNone(idle_url)
        self.assertIn("private-characters", str(idle_url))
        for key in (
            "idle",
            "walk",
            "drag",
            "fall",
            "sit",
            "sleep",
            "eat",
            "study",
            "rage",
            "sing",
            "idol_dance",
            "greet",
            "baozi",
            "stretch",
            "jump",
            "shy",
            "bow",
            "dance",
            "wave",
        ):
            self.assertIn(key, vrma_map)
            self.assertIn("luotianyi", vrma_map[key])

        props_map = web3d_view.discover_character_props(character_dir=lt_dir)
        for prop_key in ("idol_stage", "microphone", "glowstick", "bouquet", "baozi_steamer"):
            self.assertIn(prop_key, props_map)
            self.assertIn("private-characters", props_map[prop_key])

    def test_moli_original_dragon_li_cat_assets_and_props(self) -> None:
        import struct

        from petapp import config, web3d_view

        moli_dir = paths.CHARACTERS_DIR / "moli"
        self.assertTrue((moli_dir / "model.glb").is_file())
        cfg = config.load_character(moli_dir)
        self.assertEqual(cfg.category, "animal")
        self.assertEqual(cfg.name, "墨狸")

        # Verify all 14 native Blender feline animations are embedded in model.glb
        raw = (moli_dir / "model.glb").read_bytes()
        clen = struct.unpack_from("<I", raw, 12)[0]
        gltf = json.loads(raw[20 : 20 + clen].decode("utf-8"))
        anim_names = {a.get("name") for a in gltf.get("animations", [])}
        for req in ("idle", "walk", "sit", "sleep", "eat", "drag", "rage", "knead", "yarn_play", "groom", "box_nap", "stretch", "beckon"):
            self.assertIn(req, anim_names)

        # Verify all 5 custom 3D cat props are discovered
        props_map = web3d_view.discover_character_props(character_dir=moli_dir)
        for pkey in ("yarn_ball", "cat_box", "cat_cushion", "dried_fish", "lucky_mat"):
            self.assertIn(pkey, props_map)


class ExclusiveVoiceSystemTests(unittest.TestCase):
    def test_voice_profile_dsp_formant_shaping_and_cast_distinctness(self) -> None:
        import wave

        import numpy as np

        from petapp import tts
        from petapp.voice_dsp import VoiceProfile, process_wav_file_inplace, shape_vocal_pcm

        # Distinct timbres across bundled characters & custom override
        p_xm = tts.resolve_voice_profile("xingmo", "auto")
        p_ll = tts.resolve_voice_profile("yume_3d", "auto")
        p_az = tts.resolve_voice_profile("azhai", "auto")
        self.assertGreater(p_xm.formant_shift, p_az.formant_shift)
        self.assertNotEqual(p_ll.voice, p_az.voice)

        custom = VoiceProfile.from_mapping(
            {
                "voice": "zh-CN-XiaoyiNeural",
                "pitch": "+18Hz",
                "formant_shift": 1.12,
                "brightness": 0.35,
                "ref_audio": "voice/ref_custom.wav",
                "clone_backend": "gpt_sovits_gradio",
            }
        )
        merged = tts.resolve_voice_profile("my_custom_char", "auto", custom)
        self.assertEqual(merged.pitch, "+18Hz")
        self.assertAlmostEqual(merged.formant_shift, 1.12, places=3)
        self.assertEqual(merged.ref_audio, "voice/ref_custom.wav")
        self.assertTrue(merged.needs_dsp)

        # Verify spectral formant warping produces clean finite audio with shifted high-band energy
        sr = 24000
        t = np.linspace(0.0, 0.35, int(sr * 0.35), endpoint=False, dtype=np.float32)
        sig = (
            0.35 * np.sin(2.0 * np.pi * 240.0 * t)
            + 0.25 * np.sin(2.0 * np.pi * 720.0 * t)
            + 0.15 * np.sin(2.0 * np.pi * 2400.0 * t)
        ).astype(np.float32)
        shaped = shape_vocal_pcm(sig, sr, formant_shift=1.12, brightness=0.35, warmth=0.05)
        self.assertEqual(shaped.shape, sig.shape)
        self.assertTrue(np.all(np.isfinite(shaped)))
        self.assertLessEqual(float(np.max(np.abs(shaped))), 0.99)
        self.assertGreater(float(np.mean(np.abs(shaped - sig))), 1e-3)

        # In-place WAV processing keeps valid PCM header
        with tempfile.TemporaryDirectory() as tmp:
            wav_p = Path(tmp) / "clip.wav"
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes((sig * 22000.0).astype(np.int16).tobytes())
            self.assertTrue(process_wav_file_inplace(wav_p, custom))
            with wave.open(str(wav_p), "rb") as wf:
                self.assertEqual(wf.getframerate(), sr)
                self.assertEqual(wf.getnchannels(), 1)
                self.assertGreater(wf.getnframes(), 0)

    def test_audio_player_action_voice_routing_excludes_ref_and_matches_manifest(self) -> None:
        from petapp.audio import SoundPlayer
        from petapp.config import CharacterConfig

        with tempfile.TemporaryDirectory() as tmp:
            char_dir = Path(tmp) / "idol"
            vdir = char_dir / "voice"
            vdir.mkdir(parents=True)
            for name in ("ref_idol.wav", "sing.wav", "drag.wav", "drag_2.wav", "happy.wav", "voice_1.wav"):
                (vdir / name).write_bytes(b"RIFF0000WAVEfmt ")
            (vdir / "manifest.json").write_text(
                json.dumps({"啦啦啦，这首专属歌送给你听！": "sing.wav"}, ensure_ascii=False),
                encoding="utf-8",
            )
            cfg = CharacterConfig(slug="idol", name="偶像", subtitle="测试", folder=char_dir)
            player = SoundPlayer(Path(tmp), enabled=True)

            # Action-specific routing picks sing.wav first
            cands = player._pick_voice_candidates(cfg, "sing")
            self.assertEqual(cands[0].name, "sing.wav")

            # Numbered group rotates across drag.wav and drag_2.wav
            d1 = player._pick_voice_candidates(cfg, "drag")
            d2 = player._pick_voice_candidates(cfg, "drag")
            self.assertEqual({d1[0].name, d2[0].name}, {"drag.wav", "drag_2.wav"})

            # Reference audio (ref_*.wav) must NEVER be selected as a spoken line
            for kind in ("poke", "unknown", "happy", "drag"):
                picked = player._pick_voice_candidates(cfg, kind)
                self.assertTrue(all(not p.name.startswith("ref_") for p in picked))

            # Manifest lookup normalizes punctuation & emoji
            hit = player._lookup_manifest_clip(cfg, "啦啦啦～这首专属歌送给你听！♪")
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertEqual(hit.name, "sing.wav")


if __name__ == "__main__":
    unittest.main()
