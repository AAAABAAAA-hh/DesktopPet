"""v4.2 AI Dialogue Brain regression tests (copyright-free open-source edition).

Covers:
1. Reasoning-model SSE streaming (``reasoning_content`` & inline ``<think>`` stripping).
2. Cross-session long-term user memory persistence & ``[mem:...]`` extraction.
3. Natural-language 3D outfit / accessory / exclusive-action chat commands & PetChatDialog UI.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from petapp import paths
from petapp.ai_chat import (
    CHAT_API_PRESETS,
    CompanionChatService,
    extract_local_command,
    offline_companion_reply,
    parse_llm_reply,
)
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.chat_dialog import PetChatDialog
from petapp.manager import PetManager


class V42AIBrainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = Catalog.load(paths.ITEMS_DIR)
        cls.characters = load_characters(paths.CHARACTERS_DIR)

    def test_reasoning_stream_think_stripping_and_long_term_memory(self) -> None:
        preset_ids = {p[0] for p in CHAT_API_PRESETS}
        self.assertIn("deepseek", preset_ids)
        self.assertIn("deepseek_r1", preset_ids)

        parsed = parse_llm_reply(
            "<think>先分析一下用户的喜好，然后热情打招呼</think>\n好呀！我记住你爱喝美式咖啡啦～[mood:happy][action:star_cheer][mem:用户喜欢喝冰美式]"
        )
        self.assertEqual(parsed.reasoning, "先分析一下用户的喜好，然后热情打招呼")
        self.assertNotIn("<think>", parsed.text)
        self.assertNotIn("先分析一下", parsed.bubble_text)
        self.assertEqual(parsed.action, "star_cheer")
        self.assertEqual(parsed.memory_fact, "用户喜欢喝冰美式")

        xingmo = next(c for c in self.characters if c.slug == "xingmo")
        with tempfile.TemporaryDirectory() as tmp:
            mem_file = Path(tmp) / "chat_memory.json"
            svc = CompanionChatService(storage_path=mem_file)
            self.assertTrue(svc.add_memory_fact("用户叫阿明，在写 Python 桌面宠"))

            fake_chunks = [
                {"choices": [{"delta": {"reasoning_content": "先检查一下代码逻辑，"}}]},
                {"choices": [{"delta": {"reasoning_content": "再给出简洁建议。"}}]},
                {"choices": [{"delta": {"content": "收到！星沫给你加油打气～[action:star_cheer][mem:正在做桌宠项目]"}}]},
            ]
            captured_payload: dict[str, object] = {}

            def fake_sse(_url, *, payload=None, **_kw):
                if isinstance(payload, dict):
                    captured_payload.update(payload)
                yield from fake_chunks

            r_deltas: list[str] = []
            c_deltas: list[str] = []
            s = Settings(
                chat_api_base="https://api.deepseek.com/v1",
                chat_api_key="sk-test-key",
                chat_api_model="deepseek-reasoner",
            )
            with mock.patch("petapp.ai_chat.net.iter_sse_json", side_effect=fake_sse):
                reply = svc.send_message(
                    xingmo,
                    "帮我优化一下代码架构",
                    s,
                    on_delta=c_deltas.append,
                    on_reasoning=r_deltas.append,
                )

            self.assertTrue(reply.from_llm)
            self.assertNotIn("temperature", captured_payload)
            self.assertIn("阿明", str(captured_payload.get("messages", "")))
            self.assertTrue(r_deltas and "再给出简洁建议" in r_deltas[-1])
            self.assertTrue(c_deltas and "加油打气" in c_deltas[-1])
            self.assertEqual(reply.reasoning, "先检查一下代码逻辑，再给出简洁建议。")
            self.assertEqual(reply.action, "star_cheer")
            self.assertIn("正在做桌宠项目", svc.get_memory_facts())

            svc2 = CompanionChatService(storage_path=mem_file)
            self.assertEqual(svc2.get_memory_facts(), ["用户叫阿明，在写 Python 桌面宠", "正在做桌宠项目"])
            self.assertTrue(svc2.remove_memory_fact(0))
            self.assertEqual(svc2.get_memory_facts(), ["正在做桌宠项目"])

    def test_natural_language_wardrobe_commands_and_chat_dialog_ui(self) -> None:
        c_mem = extract_local_command("记住 我喜欢喝冰美式")
        assert c_mem is not None
        self.assertEqual((c_mem.kind, c_mem.target), ("memory_add", "我喜欢喝冰美式"))
        c_out = extract_local_command("帮我换套衣服")
        assert c_out is not None
        self.assertEqual(c_out.kind, "outfit")
        c_acc_on = extract_local_command("戴上墨镜")
        assert c_acc_on is not None
        self.assertEqual((c_acc_on.kind, c_acc_on.target, c_acc_on.value), ("accessory", "sunglasses", 1.0))
        c_acc_off = extract_local_command("摘下猫耳")
        assert c_acc_off is not None
        self.assertEqual((c_acc_off.kind, c_acc_off.target, c_acc_off.value), ("accessory", "cat_ears", 0.0))

        xingmo = next(c for c in self.characters if c.slug == "xingmo")
        rep = offline_companion_reply(xingmo, "摇摇你的大尾巴")
        self.assertEqual(rep.action, "tail_fluff")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = base / "settings.json"
            s = Settings(first_run=False, sound_enabled=False, auto_watch=False, social_enabled=False)
            s.save(cfg_path)
            with mock.patch("petapp.web3d_view.web3d_unavailable_reason", return_value="offscreen"):
                mgr = PetManager(
                    self.app,
                    self.characters,
                    self.catalog,
                    s,
                    cfg_path,
                    characters_dir=paths.CHARACTERS_DIR,
                    profile_path=base / "profile.json",
                )
                self.addCleanup(mgr.shutdown)
                win = mgr.spawn(xingmo, drop_in=False)
                assert win is not None
                dlg = PetChatDialog(mgr, win)
                self.addCleanup(dlg.close)
                self.assertGreaterEqual(dlg._model_combo.count(), 4)
                dlg._input.setText("记住我爱喝海盐汽水")
                dlg._send()
                self.app.processEvents()
                self.assertIn("我爱喝海盐汽水", mgr.chat_service.get_memory_facts())


if __name__ == "__main__":
    unittest.main()
