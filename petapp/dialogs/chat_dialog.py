"""Lightweight floating AI chat & natural-language command popup beside the pet."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QGuiApplication
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..ai_chat import ChatReply
from ..theme import font
from .task_runner import TaskManager

if TYPE_CHECKING:
    from ..manager import PetManager
    from ..window import PetWindow


class PetChatDialog(QDialog):
    """Compact non-modal chat & command composer anchored near the pet window.

    Displays full multi-turn replies cleanly in a scrollable card while the
    pet's overhead speech bubble and neural TTS speak only a crisp 1-2 sentence
    summary so long answers never flood the desktop.
    """

    def __init__(self, manager: "PetManager", window: "PetWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.pet_window = window
        self._tasks = TaskManager()
        self._busy = False
        self._lines: list[str] = []

        self.setWindowTitle(f"💬 和 {window.config.name} 聊天")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowIcon(manager.character_icon(window.config))
        self.setFixedWidth(380)
        self._build()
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
        root.addLayout(header)

        self._transcript = QTextBrowser()
        self._transcript.setOpenExternalLinks(False)
        self._transcript.setFont(font(9.2))
        self._transcript.setMinimumHeight(112)
        self._transcript.setMaximumHeight(180)
        self._transcript.setPlainText(
            "直接打字聊天或下指令（回车发送 · Esc 关闭）：\n"
            "• 「开25分钟番茄钟」「10分钟后提醒我喝水」\n"
            "• 「跳支舞」「伸个懒腰」「把小满叫出来」"
        )
        root.addWidget(self._transcript)

        self._hint_lbl = QLabel("")
        self._hint_lbl.setObjectName("muted")
        self._hint_lbl.setFont(font(8.3))
        self._hint_lbl.setWordWrap(True)
        self._hint_lbl.setVisible(False)
        root.addWidget(self._hint_lbl)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._input = QLineEdit()
        self._input.setPlaceholderText(f"对 {self.pet_window.config.name} 说点什么或下个指令…")
        self._input.setFont(font(9.6))
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input, 1)

        self._send_btn = QPushButton("发送")
        self._send_btn.setObjectName("primary")
        self._send_btn.clicked.connect(self._send)
        row.addWidget(self._send_btn)
        root.addLayout(row)

    def _append_line(self, line: str) -> None:
        self._lines.append(line)
        if len(self._lines) > 16:
            del self._lines[: len(self._lines) - 16]
        self._transcript.setPlainText("\n\n".join(self._lines))
        sb = self._transcript.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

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

    def _send(self) -> None:
        if self._busy:
            return
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self._busy = True
        self._send_btn.setEnabled(False)
        self._hint_lbl.setVisible(False)
        self._append_line(f"你：{text}")

        cfg = self.pet_window.config
        mood_label = self.pet_window.model.mood_label()
        progress = self.manager.profile.for_character(cfg.slug)
        settings = self.manager.settings
        chat_svc = self.manager.chat_service
        activity_hint = self.manager.foreground_activity_hint()

        def _work(_progress, _cancelled) -> ChatReply:
            return chat_svc.send_message(
                cfg,
                text,
                settings,
                progress,
                mood_label=mood_label,
                activity_hint=activity_hint,
            )

        def _done(ok: bool, result: object, err: str) -> None:
            self._busy = False
            self._send_btn.setEnabled(True)
            if ok and isinstance(result, ChatReply):
                self._append_line(f"{cfg.name}：{result.text}")
                if result.error_hint:
                    self._hint_lbl.setText(f"💡 {result.error_hint}")
                    self._hint_lbl.setVisible(True)
                self.pet_window.apply_chat_reply(result)
                if result.command is not None:
                    self.manager.execute_chat_command(self.pet_window, result.command)
                self.manager.record_companion_interaction(self.pet_window, "chat", xp=5)
                self._affection_lbl.setText(
                    self.manager.profile.for_character(cfg.slug).summary_text()
                )
            else:
                self._append_line(f"系统：聊天出了点小差错（{err}）")
            self._input.setFocus()

        self._tasks.run(_work, on_done=_done)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._tasks.cancel_all(wait_ms=1200)
        super().closeEvent(event)
