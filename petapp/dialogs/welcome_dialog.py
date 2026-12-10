"""First-run one-click desktop software setup wizard for Deskling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, desktop_app, win32
from ..assets import make_character_icon
from ..config import CharacterConfig, Settings
from ..theme import font


@dataclass(frozen=True)
class WelcomeChoices:
    """User selections collected by the first-run one-click setup dialog."""

    starter_slug: str
    create_shortcuts: bool
    autostart: bool
    tts_enabled: bool
    music_dance_enabled: bool
    social_enabled: bool
    health_reminder_enabled: bool


class FirstRunSetupDialog(QDialog):
    """Friendly 3-second first-launch setup wizard so Deskling works like a native desktop app."""

    def __init__(
        self,
        characters: Sequence[CharacterConfig],
        settings: Settings,
        app_icon: QIcon,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._characters = list(characters)
        self._settings = settings
        self.setWindowTitle(f"欢迎使用 桌面宠物 Deskling v{__version__}")
        self.setWindowIcon(app_icon)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setFixedWidth(480)
        self._build(app_icon)

    def _build(self, app_icon: QIcon) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(app_icon.pixmap(QSize(52, 52)))
        icon_lbl.setFixedSize(56, 56)
        header.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel(f"🎉 欢迎使用 桌面宠物 Deskling v{__version__}")
        title.setFont(font(13.5, QFont.Weight.Bold))
        title_col.addWidget(title)
        sub = QLabel("首次启动一键配好桌面图标与陪伴偏好，以后像普通桌面软件一样直接双击启动！")
        sub.setObjectName("muted")
        sub.setFont(font(9))
        sub.setWordWrap(True)
        title_col.addWidget(sub)
        header.addLayout(title_col, 1)
        root.addLayout(header)

        # Starter character selector
        char_card = QFrame()
        char_card.setObjectName("settingsSection")
        char_lay = QVBoxLayout(char_card)
        char_lay.setContentsMargins(14, 10, 14, 10)
        char_lay.setSpacing(6)
        char_lbl = QLabel("✨ 选择第一位出场的桌宠伙伴（之后随时可切换或同时召唤多位）")
        char_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        char_lay.addWidget(char_lbl)

        self._char_combo = QComboBox()
        self._char_combo.setIconSize(QSize(26, 26))
        self._char_combo.setFont(font(9.8))
        for char in self._characters:
            self._char_combo.addItem(
                make_character_icon(char, 48),
                f"{char.name} · {char.subtitle}",
                char.slug,
            )
        if self._settings.last_character:
            idx = self._char_combo.findData(self._settings.last_character)
            if idx >= 0:
                self._char_combo.setCurrentIndex(idx)
        char_lay.addWidget(self._char_combo)
        root.addWidget(char_card)

        # Desktop software & companion options
        opt_card = QFrame()
        opt_card.setObjectName("settingsSection")
        opt_lay = QVBoxLayout(opt_card)
        opt_lay.setContentsMargins(14, 12, 14, 12)
        opt_lay.setSpacing(8)
        opt_title = QLabel("⚙️ 一键配置选项（随时可在「偏好设置」里修改）")
        opt_title.setFont(font(9.5, QFont.Weight.DemiBold))
        opt_lay.addWidget(opt_title)

        self._shortcut_check = QCheckBox("🖥️ 创建桌面与开始菜单软件图标（无黑框直接双击启动）")
        self._shortcut_check.setChecked(win32.IS_WINDOWS)
        self._shortcut_check.setEnabled(win32.IS_WINDOWS)
        self._shortcut_check.setFont(font(9.4))
        opt_lay.addWidget(self._shortcut_check)

        self._autostart_check = QCheckBox("🚀 开机自动启动桌面宠物")
        self._autostart_check.setChecked(desktop_app.is_autostart_enabled())
        self._autostart_check.setEnabled(win32.IS_WINDOWS)
        self._autostart_check.setFont(font(9.4))
        opt_lay.addWidget(self._autostart_check)

        self._music_check = QCheckBox("🎵 开启听歌律动起舞（放音乐时自动跟着节拍摇摆）")
        self._music_check.setChecked(self._settings.music_dance_enabled)
        self._music_check.setFont(font(9.4))
        opt_lay.addWidget(self._music_check)

        self._social_check = QCheckBox("🤝 开启多宠同屏社交（召唤多位同学相遇会自动打招呼）")
        self._social_check.setChecked(self._settings.social_enabled)
        self._social_check.setFont(font(9.4))
        opt_lay.addWidget(self._social_check)

        self._tts_check = QCheckBox("🗣️ 开启全局真人神经语音朗读（关闭时仍保留内置角色真人配音）")
        self._tts_check.setChecked(self._settings.tts_enabled)
        self._tts_check.setFont(font(9.4))
        opt_lay.addWidget(self._tts_check)

        self._health_check = QCheckBox("💧 开启每 45 分钟喝水 / 久坐拉伸提醒")
        self._health_check.setChecked(self._settings.health_reminder_enabled)
        self._health_check.setFont(font(9.4))
        opt_lay.addWidget(self._health_check)

        root.addWidget(opt_card)

        tip = QLabel("💖 养成档案统一同步在 %APPDATA%\\Deskling\\profile.json，以后更新版本自动继承不丢档。")
        tip.setObjectName("muted")
        tip.setFont(font(8.6))
        tip.setWordWrap(True)
        root.addWidget(tip)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        skip_btn = QPushButton("使用默认直接启动")
        skip_btn.clicked.connect(self.reject)
        start_btn = QPushButton("🚀 一键配置并启动桌宠")
        start_btn.setObjectName("primary")
        start_btn.setDefault(True)
        start_btn.clicked.connect(self.accept)
        btns.addWidget(skip_btn)
        btns.addStretch(1)
        btns.addWidget(start_btn)
        root.addLayout(btns)

    def choices(self) -> WelcomeChoices:
        slug = str(self._char_combo.currentData() or (self._characters[0].slug if self._characters else ""))
        return WelcomeChoices(
            starter_slug=slug,
            create_shortcuts=self._shortcut_check.isChecked(),
            autostart=self._autostart_check.isChecked(),
            tts_enabled=self._tts_check.isChecked(),
            music_dance_enabled=self._music_check.isChecked(),
            social_enabled=self._social_check.isChecked(),
            health_reminder_enabled=self._health_check.isChecked(),
        )
