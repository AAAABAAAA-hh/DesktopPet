"""Lightweight floating AI chat, natural-language command, and mini-todo popup beside the pet."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..ai_chat import CHAT_API_PRESETS, ChatReply
from ..theme import font
from ..voice_input import MicRecorder, capture_screen_snapshot, transcribe_wav_bytes
from .task_runner import TaskManager

if TYPE_CHECKING:
    from ..manager import PetManager
    from ..window import PetWindow

_WELCOME_TIP = (
    "直接打字、语音或看屏幕聊天（回车发送 · Esc 关闭）：\n"
    "• 换装操控：「换套衣服」「戴上猫耳」「戴上墨镜」「狂炫白米饭」\n"
    "• 专注记忆：「记住我喜欢喝拿铁」「开25分钟番茄钟」「待办 写周报」"
)


class PetChatDialog(QDialog):
    """Compact non-modal chat, quick-command & mini-todo composer anchored near the pet window.

    Restores recent conversation history automatically when reopened, streams
    LLM responses smoothly in real time, and lets users tick off desktop todos
    with celebratory pet animations.
    """

    def __init__(self, manager: "PetManager", window: "PetWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.pet_window = window
        self._tasks = TaskManager()
        self._busy = False
        self._lines: list[str] = []
        self._streaming_active = False
        self._pending_image_uri: str = ""
        self._mic = MicRecorder()

        self.setWindowTitle(f"💬 和 {window.config.name} 聊天")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowIcon(manager.character_icon(window.config))
        self.setFixedWidth(404)
        self._build()
        self._load_existing_history()
        self._position_near_pet()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        avatar = QLabel()
        avatar.setPixmap(self.manager.character_icon(self.pet_window.config).pixmap(34, 34))
        avatar.setFixedSize(36, 36)
        header.addWidget(avatar)

        meta = QVBoxLayout()
        meta.setSpacing(1)
        name_lbl = QLabel(f"{self.pet_window.config.name} · {self.pet_window.config.subtitle}")
        name_lbl.setFont(font(10.2, QFont.Weight.Bold))
        meta.addWidget(name_lbl)
        self._affection_lbl = QLabel(
            self.manager.profile.for_character(self.pet_window.config.slug).summary_text()
        )
        self._affection_lbl.setObjectName("muted")
        self._affection_lbl.setFont(font(8.6))
        meta.addWidget(self._affection_lbl)
        header.addLayout(meta, 1)

        self._memory_toggle = QPushButton("🧠 记忆")
        self._memory_toggle.setCheckable(True)
        self._memory_toggle.setToolTip("查看或编辑宠物关于你的跨会话长期记忆本")
        self._memory_toggle.toggled.connect(self._toggle_memory_panel)
        header.addWidget(self._memory_toggle)

        self._todo_toggle = QPushButton("📝 待办")
        self._todo_toggle.setCheckable(True)
        self._todo_toggle.setToolTip("展开或收起桌面迷你待办清单（勾选完成会触发桌宠撒花庆祝）")
        self._todo_toggle.toggled.connect(self._toggle_todo_panel)
        header.addWidget(self._todo_toggle)

        clear_btn = QPushButton("🧹")
        clear_btn.setFixedWidth(30)
        clear_btn.setToolTip("清空当前角色的聊天记录")
        clear_btn.clicked.connect(self._clear_history)
        header.addWidget(clear_btn)
        root.addLayout(header)

        # Quick LLM model / DeepSeek-R1 preset switcher bar right inside chat!
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        m_lbl = QLabel("🧠 对话模型：")
        m_lbl.setObjectName("muted")
        m_lbl.setFont(font(8.3, QFont.Weight.DemiBold))
        self._model_combo = QComboBox()
        self._model_combo.setFont(font(8.3))
        self._populate_model_combo()
        self._model_combo.currentIndexChanged.connect(self._on_model_preset_switched)
        model_row.addWidget(m_lbl)
        model_row.addWidget(self._model_combo, 1)
        root.addLayout(model_row)

        self._transcript = QTextBrowser()
        self._transcript.setOpenExternalLinks(False)
        self._transcript.setFont(font(9.2))
        self._transcript.setMinimumHeight(118)
        self._transcript.setMaximumHeight(196)
        self._transcript.setPlainText(_WELCOME_TIP)
        root.addWidget(self._transcript)

        # Collapsible mini todo panel
        self._todo_panel = QFrame()
        self._todo_panel.setObjectName("card")
        self._todo_panel.setVisible(False)
        todo_box = QVBoxLayout(self._todo_panel)
        todo_box.setContentsMargins(8, 6, 8, 6)
        todo_box.setSpacing(6)

        todo_add_row = QHBoxLayout()
        todo_add_row.setSpacing(6)
        self._todo_input = QLineEdit()
        self._todo_input.setPlaceholderText("记一条小待办，回车添加…")
        self._todo_input.setFont(font(8.8))
        self._todo_input.returnPressed.connect(self._add_todo_from_input)
        todo_add_row.addWidget(self._todo_input, 1)
        todo_add_btn = QPushButton("➕")
        todo_add_btn.setFixedWidth(32)
        todo_add_btn.clicked.connect(self._add_todo_from_input)
        todo_add_row.addWidget(todo_add_btn)
        todo_box.addLayout(todo_add_row)

        self._todo_scroll = QScrollArea()
        self._todo_scroll.setWidgetResizable(True)
        self._todo_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._todo_scroll.setMaximumHeight(118)
        self._todo_list_host = QWidget()
        self._todo_list_layout = QVBoxLayout(self._todo_list_host)
        self._todo_list_layout.setContentsMargins(0, 0, 0, 0)
        self._todo_list_layout.setSpacing(4)
        self._todo_scroll.setWidget(self._todo_list_host)
        todo_box.addWidget(self._todo_scroll)
        root.addWidget(self._todo_panel)

        # Collapsible long-term user memory panel (persisted across restarts!)
        self._memory_panel = QFrame()
        self._memory_panel.setObjectName("card")
        self._memory_panel.setVisible(False)
        mem_box = QVBoxLayout(self._memory_panel)
        mem_box.setContentsMargins(8, 6, 8, 6)
        mem_box.setSpacing(6)

        mem_add_row = QHBoxLayout()
        mem_add_row.setSpacing(6)
        self._memory_input = QLineEdit()
        self._memory_input.setPlaceholderText("记一条偏好/习惯（如：我叫小明，喜欢深蓝），回车添加…")
        self._memory_input.setFont(font(8.6))
        self._memory_input.returnPressed.connect(self._add_memory_from_input)
        mem_add_row.addWidget(self._memory_input, 1)
        mem_add_btn = QPushButton("➕")
        mem_add_btn.setFixedWidth(32)
        mem_add_btn.clicked.connect(self._add_memory_from_input)
        mem_add_row.addWidget(mem_add_btn)
        mem_box.addLayout(mem_add_row)

        self._memory_scroll = QScrollArea()
        self._memory_scroll.setWidgetResizable(True)
        self._memory_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._memory_scroll.setMaximumHeight(110)
        self._memory_list_host = QWidget()
        self._memory_list_layout = QVBoxLayout(self._memory_list_host)
        self._memory_list_layout.setContentsMargins(0, 0, 0, 0)
        self._memory_list_layout.setSpacing(4)
        self._memory_scroll.setWidget(self._memory_list_host)
        mem_box.addWidget(self._memory_scroll)
        root.addWidget(self._memory_panel)

        self._hint_lbl = QLabel("")
        self._hint_lbl.setObjectName("muted")
        self._hint_lbl.setFont(font(8.3))
        self._hint_lbl.setWordWrap(True)
        self._hint_lbl.setVisible(False)
        root.addWidget(self._hint_lbl)

        # Quick-action chips + multimodal vision & voice input controls
        chips = QHBoxLayout()
        chips.setSpacing(5)
        for label, prompt in (
            ("👗 换衣服", "换套衣服"),
            ("🍅 番茄钟", "开25分钟番茄钟"),
            ("💃 跳支舞", "跳支舞"),
            ("💧 喝水提醒", "10分钟后提醒我喝水"),
        ):
            btn = QPushButton(label)
            btn.setFont(font(8.2))
            btn.clicked.connect(lambda _=False, p=prompt: self._send_quick(p))
            chips.addWidget(btn)
        root.addLayout(chips)

        # Opt-in screen snapshot preview banner (hidden until user clicks "看一眼屏幕")
        self._vision_bar = QFrame()
        self._vision_bar.setObjectName("card")
        self._vision_bar.setVisible(False)
        vb_lay = QHBoxLayout(self._vision_bar)
        vb_lay.setContentsMargins(8, 5, 8, 5)
        vb_lay.setSpacing(8)
        self._vision_thumb = QLabel()
        self._vision_thumb.setFixedSize(48, 30)
        self._vision_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vb_lay.addWidget(self._vision_thumb)
        self._vision_lbl = QLabel("👁️ 已附带当前屏幕截图（发送后自动清除）")
        self._vision_lbl.setFont(font(8.4))
        vb_lay.addWidget(self._vision_lbl, 1)
        clear_img_btn = QPushButton("×")
        clear_img_btn.setFixedSize(22, 22)
        clear_img_btn.setToolTip("取消附带屏幕截图")
        clear_img_btn.clicked.connect(self._clear_pending_image)
        vb_lay.addWidget(clear_img_btn)
        root.addWidget(self._vision_bar)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._vision_btn = QPushButton("👁️")
        self._vision_btn.setFixedWidth(34)
        self._vision_btn.setToolTip("看一眼当前屏幕（仅点击时截一次图发给多模态 AI，绝不后台静默截屏）")
        self._vision_btn.clicked.connect(self._capture_screen_for_chat)
        row.addWidget(self._vision_btn)

        self._voice_btn = QPushButton("🎙️")
        self._voice_btn.setFixedWidth(34)
        self._voice_btn.setToolTip("语音输入（点击开始录音，再点结束并自动转文字发送）")
        self._voice_btn.clicked.connect(self._toggle_voice_input)
        row.addWidget(self._voice_btn)

        self._input = QLineEdit()
        self._input.setPlaceholderText(f"对 {self.pet_window.config.name} 说点什么、语音或下指令…")
        self._input.setFont(font(9.5))
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input, 1)

        self._send_btn = QPushButton("发送")
        self._send_btn.setObjectName("primary")
        self._send_btn.clicked.connect(self._send)
        row.addWidget(self._send_btn)
        root.addLayout(row)

    def _load_existing_history(self) -> None:
        cfg = self.pet_window.config
        history = self.manager.chat_service.get_history(cfg.slug)
        if not history:
            return
        self._lines = []
        for msg in history[-16:]:
            prefix = "你" if msg.get("role") == "user" else cfg.name
            content = str(msg.get("content") or "").strip()
            if content:
                self._lines.append(f"{prefix}：{content}")
        if self._lines:
            self._render_transcript()

    def _render_transcript(self) -> None:
        self._transcript.setPlainText("\n\n".join(self._lines) if self._lines else _WELCOME_TIP)
        sb = self._transcript.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _append_line(self, line: str) -> None:
        self._lines.append(line)
        if len(self._lines) > 20:
            del self._lines[: len(self._lines) - 20]
        self._render_transcript()

    def _replace_last_line(self, line: str) -> None:
        if self._lines:
            self._lines[-1] = line
        else:
            self._lines.append(line)
        self._render_transcript()

    def _clear_history(self) -> None:
        self.manager.chat_service.clear_history(self.pet_window.config.slug)
        self._lines = []
        self._streaming_active = False
        self._render_transcript()

    def _populate_model_combo(self) -> None:
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        s = self.manager.settings
        cur_base = str(s.chat_api_base or "").strip().rstrip("/")
        cur_model = str(s.chat_api_model or "").strip()
        matched_idx = -1
        for idx, (_pid, label, base, model) in enumerate(CHAT_API_PRESETS):
            self._model_combo.addItem(label, (base, model))
            if base.rstrip("/") == cur_base and model == cur_model:
                matched_idx = idx
        if matched_idx < 0:
            custom_label = f"⚙️ 自定义：{cur_model or '离线本地模式'}"
            self._model_combo.insertItem(0, custom_label, (cur_base, cur_model))
            matched_idx = 0
        self._model_combo.setCurrentIndex(matched_idx)
        self._model_combo.blockSignals(False)

    def _on_model_preset_switched(self, _index: int = 0) -> None:
        data = self._model_combo.currentData()
        if not isinstance(data, tuple) or len(data) != 2:
            return
        base, model = str(data[0]), str(data[1])
        if not base or not model:
            return
        self.manager.settings.chat_api_base = base
        self.manager.settings.chat_api_model = model
        self.manager.save_settings()
        is_local = base.startswith(("http://127.0.0.1", "http://localhost"))
        if not self.manager.settings.chat_api_key and not is_local:
            self._hint_lbl.setText(f"已切换至 {model}；如尚未填 Key，请前往「偏好设置 → AI 接口」填入对应 API Key。")
        else:
            self._hint_lbl.setText(f"✅ 已切换对话模型：{model}")
        self._hint_lbl.setVisible(True)

    def _toggle_memory_panel(self, visible: bool) -> None:
        self._memory_panel.setVisible(visible)
        if visible:
            self.refresh_memories()
        self.adjustSize()

    def refresh_memories(self) -> None:
        while self._memory_list_layout.count():
            child = self._memory_list_layout.takeAt(0)
            if child is not None:
                w = child.widget()
                if w is not None:
                    w.deleteLater()
        facts = self.manager.chat_service.get_memory_facts()
        self._memory_toggle.setText(f"🧠 记忆 ({len(facts)})" if facts else "🧠 记忆")
        if not facts:
            empty = QLabel("还没有长期记忆，聊天说「记住我喜欢…」或在上方添加，所有角色都会记住你～")
            empty.setObjectName("muted")
            empty.setFont(font(8.2))
            empty.setWordWrap(True)
            self._memory_list_layout.addWidget(empty)
            return
        for idx, fact in enumerate(facts):
            row_w = QWidget()
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            row_l.setSpacing(4)
            lbl = QLabel(f"• {fact}")
            lbl.setFont(font(8.5))
            lbl.setWordWrap(True)
            row_l.addWidget(lbl, 1)
            del_btn = QPushButton("×")
            del_btn.setFixedSize(22, 22)
            del_btn.clicked.connect(lambda _=False, i=idx: self._on_memory_deleted(i))
            row_l.addWidget(del_btn)
            self._memory_list_layout.addWidget(row_w)

    def _add_memory_from_input(self) -> None:
        fact = self._memory_input.text().strip()
        if not fact:
            return
        self._memory_input.clear()
        if self.manager.chat_service.add_memory_fact(fact):
            self.refresh_memories()

    def _on_memory_deleted(self, index: int) -> None:
        if self.manager.chat_service.remove_memory_fact(index):
            self.refresh_memories()

    def _toggle_todo_panel(self, visible: bool) -> None:
        self._todo_panel.setVisible(visible)
        if visible:
            self.refresh_todos()
        self.adjustSize()

    def open_todo_panel(self) -> None:
        self._todo_toggle.setChecked(True)
        self.refresh_todos()

    def refresh_todos(self) -> None:
        while self._todo_list_layout.count():
            child = self._todo_list_layout.takeAt(0)
            if child is not None:
                w = child.widget()
                if w is not None:
                    w.deleteLater()
        items = self.manager.todos.list_items()
        pending_count = sum(1 for it in items if not it.done)
        self._todo_toggle.setText(f"📝 待办 ({pending_count})" if pending_count else "📝 待办")
        if not items:
            empty = QLabel("还没有待办，在上方输入回车或聊天说「待办 xxx」添加～")
            empty.setObjectName("muted")
            empty.setFont(font(8.3))
            empty.setWordWrap(True)
            self._todo_list_layout.addWidget(empty)
            return
        for it in items:
            row_w = QWidget()
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            row_l.setSpacing(4)
            cb = QCheckBox(it.text)
            cb.setChecked(it.done)
            cb.setFont(font(8.8))
            cb.toggled.connect(lambda checked, tid=it.id: self._on_todo_toggled(tid, checked))
            row_l.addWidget(cb, 1)
            del_btn = QPushButton("×")
            del_btn.setFixedSize(22, 22)
            del_btn.clicked.connect(lambda _=False, tid=it.id: self._on_todo_deleted(tid))
            row_l.addWidget(del_btn)
            self._todo_list_layout.addWidget(row_w)

    def _add_todo_from_input(self) -> None:
        text = self._todo_input.text().strip()
        if not text:
            return
        self._todo_input.clear()
        self.manager.add_todo(text, window=self.pet_window)
        self.refresh_todos()

    def _on_todo_toggled(self, item_id: str, checked: bool) -> None:
        self.manager.toggle_todo(item_id, checked, window=self.pet_window)
        self.refresh_todos()
        self._affection_lbl.setText(
            self.manager.profile.for_character(self.pet_window.config.slug).summary_text()
        )

    def _on_todo_deleted(self, item_id: str) -> None:
        self.manager.todos.remove(item_id)
        self.refresh_todos()

    def _position_near_pet(self) -> None:
        self.adjustSize()
        center = self.pet_window.window_center()
        screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        x = self.pet_window.x() + (self.pet_window.width() - self.width()) // 2
        y = self.pet_window.y() - self.height() - 8
        if avail is not None:
            if y < avail.top() + 12:
                y = min(avail.bottom() - self.height() - 12, self.pet_window.y() + self.pet_window.height() + 8)
            x = max(avail.left() + 12, min(avail.right() - self.width() - 12, x))
            y = max(avail.top() + 12, min(avail.bottom() - self.height() - 12, y))
        self.move(x, y)

    def focus_input(self) -> None:
        self._input.setFocus()
        self._input.selectAll()

    def _send_quick(self, prompt: str) -> None:
        if self._busy:
            return
        self._input.setText(prompt)
        self._send()

    def _clear_pending_image(self) -> None:
        self._pending_image_uri = ""
        self._vision_thumb.clear()
        self._vision_bar.setVisible(False)
        self.adjustSize()

    def _capture_screen_for_chat(self) -> None:
        if self._busy:
            return
        self.hide()
        QTimer.singleShot(90, self._finish_screen_capture)

    def _finish_screen_capture(self) -> None:
        uri, pix = capture_screen_snapshot(max_side=1024)
        self.show()
        self.raise_()
        self.activateWindow()
        if uri and pix is not None:
            self._pending_image_uri = uri
            self._vision_thumb.setPixmap(
                pix.scaled(
                    48,
                    30,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self._vision_bar.setVisible(True)
            self.adjustSize()
            if not self._input.text().strip():
                self._input.setPlaceholderText("直接回车让它点评屏幕，或输入问题（如：这个报错怎么修？）")
            self._input.setFocus()
        else:
            self._hint_lbl.setText("💡 没能截取当前屏幕，请重试。")
            self._hint_lbl.setVisible(True)

    def _toggle_voice_input(self) -> None:
        if self._busy:
            return
        if not self._mic.is_recording:
            if self._mic.start():
                self._voice_btn.setText("⏹️")
                self._hint_lbl.setText("🎙️ 正在录音（最长 15 秒）… 说完再点 ⏹️ 立即识别发送")
                self._hint_lbl.setVisible(True)
            else:
                self._hint_lbl.setText(f"💡 {self._mic.last_error or '无法打开麦克风'}")
                self._hint_lbl.setVisible(True)
            return

        self._voice_btn.setText("🎙️")
        self._voice_btn.setEnabled(False)
        self._hint_lbl.setText("🎙️ 正在识别刚才说的话…")
        self._hint_lbl.setVisible(True)
        wav_bytes = self._mic.stop()
        settings = self.manager.settings

        def _work(_prog, _cancel) -> tuple[bool, str]:
            return transcribe_wav_bytes(wav_bytes, settings)

        def _done(ok: bool, res: object, err: str) -> None:
            self._voice_btn.setEnabled(True)
            if ok and isinstance(res, tuple) and len(res) == 2:
                asr_ok, text = res
                if asr_ok and text:
                    self._hint_lbl.setVisible(False)
                    self._input.setText(text)
                    self._send()
                    return
                self._hint_lbl.setText(f"💡 {text}")
                self._hint_lbl.setVisible(True)
            else:
                self._hint_lbl.setText(f"💡 语音识别失败：{err}")
                self._hint_lbl.setVisible(True)

        self._tasks.run(_work, on_done=_done)

    def _send(self) -> None:
        if self._busy:
            return
        text = self._input.text().strip()
        image_uri = self._pending_image_uri
        if not text and not image_uri:
            return
        if not text and image_uri:
            text = "帮我看看当前屏幕上是什么，给点简洁建议吧～"
        self._input.clear()
        self._clear_pending_image()
        self._busy = True
        self._send_btn.setEnabled(False)
        self._hint_lbl.setVisible(False)
        self._append_line(f"你：{'[已附带屏幕截图] ' if image_uri else ''}{text}")
        cfg = self.pet_window.config
        self._append_line(f"{cfg.name}：正在思考中…")
        self._streaming_active = True

        mood_label = self.pet_window.model.mood_label()
        progress = self.manager.profile.for_character(cfg.slug)
        settings = self.manager.settings
        chat_svc = self.manager.chat_service
        activity_hint = self.manager.foreground_activity_hint()

        def _work(progress_cb, _cancelled) -> ChatReply:
            return chat_svc.send_message(
                cfg,
                text,
                settings,
                progress,
                mood_label=mood_label,
                activity_hint=activity_hint,
                image_data_uri=image_uri,
                on_delta=lambda partial: progress_cb(("delta", partial)),
                on_reasoning=lambda r_partial: progress_cb(("reason", r_partial)),
            )

        def _on_progress(event: object) -> None:
            if not self._streaming_active:
                return
            if isinstance(event, tuple) and len(event) == 2:
                kind, payload = event
                if kind == "reason" and payload:
                    snippet = str(payload).replace("\n", " ").strip()
                    if len(snippet) > 68:
                        snippet = "…" + snippet[-67:]
                    self._replace_last_line(f"{cfg.name}：💭 深度思考中（{snippet}）")
                elif kind == "delta" and payload:
                    self._replace_last_line(f"{cfg.name}：{payload}▌")
            elif isinstance(event, str) and event:
                self._replace_last_line(f"{cfg.name}：{event}▌")

        def _done(ok: bool, result: object, err: str) -> None:
            self._busy = False
            self._streaming_active = False
            self._send_btn.setEnabled(True)
            if ok and isinstance(result, ChatReply):
                if result.reasoning:
                    r_sum = result.reasoning.replace("\n", " ").strip()
                    if len(r_sum) > 90:
                        r_sum = r_sum[:89] + "…"
                    self._replace_last_line(f"💭 [深度思考] {r_sum}\n{cfg.name}：{result.text}")
                else:
                    self._replace_last_line(f"{cfg.name}：{result.text}")
                if result.error_hint:
                    self._hint_lbl.setText(f"💡 {result.error_hint}")
                    self._hint_lbl.setVisible(True)
                self.pet_window.apply_chat_reply(result)
                if result.memory_fact:
                    self.refresh_memories()
                if result.command is not None:
                    self.manager.execute_chat_command(self.pet_window, result.command)
                    if self.manager.last_command_feedback:
                        self._append_line(f"📌 {self.manager.last_command_feedback}")
                    if result.command.kind in {"todo_add", "todo_list"}:
                        self.open_todo_panel()
                    elif result.command.kind == "memory_add":
                        self.refresh_memories()
                self.manager.record_companion_interaction(self.pet_window, "chat", xp=5)
                self._affection_lbl.setText(
                    self.manager.profile.for_character(cfg.slug).summary_text()
                )
            else:
                self._replace_last_line(f"系统：聊天出了点小差错（{err}）")
            self._input.setFocus()

        self._tasks.run(_work, on_progress=_on_progress, on_done=_done)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        if self._mic.is_recording:
            self._mic.stop()
        self._tasks.cancel_all(wait_ms=1200)
        super().closeEvent(event)
