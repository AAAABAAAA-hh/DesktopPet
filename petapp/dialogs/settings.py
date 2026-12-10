"""Main non-modal settings panel for Deskling."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QFont, QGuiApplication, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, ai_chat, cloud_ai, desktop_app, net, packager, tts, web3d_view, win32
from ..config import MAX_PETS_LIMIT, CharacterConfig
from ..theme import font
from ..window import MAX_SCALE, MIN_SCALE, PetWindow
from .cc0_store import CC0ModelStoreDialog
from .face_rig_dialog import FaceRigCalibrationDialog
from .import_dialog import CharacterEditDialog, CharacterImportDialog, CharacterImportInfo
from .motion_library import MotionLibraryPage
from .task_runner import TaskManager

if TYPE_CHECKING:
    from ..manager import PetManager


def _make_secret_line_edit(initial: str, placeholder: str) -> QLineEdit:
    """Create a password-masked QLineEdit with an explicit reveal/hide toggle action."""

    edit = QLineEdit(initial)
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setPlaceholderText(placeholder)
    toggle = QAction("显", edit)
    toggle.setToolTip("点击显示或隐藏密钥")

    def _toggle() -> None:
        if edit.echoMode() == QLineEdit.EchoMode.Password:
            edit.setEchoMode(QLineEdit.EchoMode.Normal)
            toggle.setText("隐")
        else:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            toggle.setText("显")

    toggle.triggered.connect(_toggle)
    edit.addAction(toggle, QLineEdit.ActionPosition.TrailingPosition)
    return edit


class SettingsDialog(QDialog):
    """A two-column settings panel: sections on the left, details on the right."""

    def __init__(self, manager: "PetManager") -> None:
        super().__init__(None)
        self.manager = manager
        self._tasks = TaskManager()
        self._cards: dict[str, QToolButton] = {}
        self._pending_scale_slug = ""
        self._pending_scale_value = 0.0
        self.setWindowTitle("桌面宠物 · 设置")
        self.setWindowIcon(manager.common.icon)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setMinimumSize(760, 560)
        self.setSizeGripEnabled(True)
        self.resize(1040, 720)
        self._build()
        self._refresh()
        QTimer.singleShot(0, self._relayout_cards)

        screen = None
        active = manager.active_window
        if active is not None:
            screen = QGuiApplication.screenAt(active.window_center())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                min(self.width(), max(self.minimumWidth(), available.width() - 40)),
                min(self.height(), max(self.minimumHeight(), available.height() - 40)),
            )
            self.move(
                available.center().x() - self.width() // 2,
                available.center().y() - self.height() // 2,
            )

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001
        super().resizeEvent(event)
        if hasattr(self, "_cards_grid"):
            self._relayout_cards()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._relayout_cards)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        viewport = getattr(self, "_cards_viewport", None)
        if (
            event.type() == QEvent.Type.Resize
            and viewport is not None
            and viewport is obj
            and viewport.width() != self._last_card_viewport_width
        ):
            QTimer.singleShot(0, self._relayout_cards)
        return super().eventFilter(obj, event)

    def accept(self) -> None:
        self._commit_size()
        self._save_ai_cfg(show_status=False)
        super().accept()

    def done(self, result: int) -> None:
        self._commit_size()
        if result == QDialog.DialogCode.Accepted:
            self._save_ai_cfg(show_status=False)
        self._tasks.cancel_all(wait_ms=2500)
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._commit_size()
        self._tasks.cancel_all(wait_ms=2500)
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(14)
        root.addWidget(self._build_header_card())

        body = QHBoxLayout()
        body.setSpacing(14)
        sidebar = QFrame()
        sidebar.setObjectName("settingsSidebar")
        sidebar.setFixedWidth(168)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(6, 10, 6, 10)
        side_layout.setSpacing(4)

        self._nav = QListWidget()
        self._nav.setObjectName("settingsNav")
        self._nav.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for title in ("✨  人物模型", "🎬  动作库", "🎮  桌面行为", "☁️  AI 3D 接口", "📦  关于 / 数据"):
            self._nav.addItem(title)
        self._nav.setCurrentRow(0)
        side_layout.addWidget(self._nav)
        side_layout.addStretch(1)
        body.addWidget(sidebar, 0)

        self._pages = QStackedWidget()
        self._pages.addWidget(self._wrap_page(self._page_model()))
        self._motion_page = MotionLibraryPage(self.manager, self._tasks, self)
        self._pages.addWidget(self._wrap_page(self._motion_page))
        self._pages.addWidget(self._wrap_page(self._page_behavior()))
        self._pages.addWidget(self._wrap_page(self._page_ai()))
        self._pages.addWidget(self._wrap_page(self._page_about()))
        body.addWidget(self._pages, 1)
        self._nav.currentRowChanged.connect(self._pages.setCurrentIndex)
        root.addLayout(body, 1)

        root.addLayout(self._build_footer())
        self._connect_actions()

    def _build_header_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("settingsHeaderCard")
        header = QHBoxLayout(card)
        header.setContentsMargins(18, 14, 18, 14)
        header.setSpacing(14)

        self._avatar = QLabel()
        self._avatar.setObjectName("headerAvatarFrame")
        self._avatar.setFixedSize(72, 72)
        self._avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._avatar, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(4)
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        title = QLabel("桌面宠物 · 偏好设置")
        title.setObjectName("settingsTitle")
        title.setFont(font(17, QFont.Weight.Black))
        top_row.addWidget(title)
        version = QLabel(f"3D v{__version__}")
        version.setObjectName("versionBadge")
        version.setFont(font(8.5, QFont.Weight.DemiBold))
        top_row.addWidget(version)
        top_row.addStretch(1)
        info.addLayout(top_row)

        self._current_label = QLabel("当前：")
        self._current_label.setFont(font(10, QFont.Weight.DemiBold))
        self._current_label.setWordWrap(True)
        info.addWidget(self._current_label)

        self._status_label = QLabel("")
        self._status_label.setObjectName("statusPill")
        self._status_label.setFont(font(8.8))
        self._status_label.setWordWrap(False)
        self._status_label.setMinimumHeight(24)
        info.addWidget(self._status_label, 0, Qt.AlignmentFlag.AlignLeft)

        header.addLayout(info, 1)
        return card

    def _wrap_page(self, page: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("settingsPage")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _page_model(self) -> QWidget:
        page = QWidget()
        page.setObjectName("settingsPageBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(10)

        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(18, 15, 18, 16)
        inner.setSpacing(8)
        title_row = QHBoxLayout()
        title = QLabel("人物模型")
        title.setFont(font(13, QFont.Weight.Bold))
        title_row.addWidget(title)
        title_row.addStretch(1)
        self._face_cal_btn = QPushButton("🎭 校准 2.5D 面部")
        self._face_cal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._face_cal_btn.setToolTip("微调当前 2.5D 角色的眨眼眼睑、脸颊腮红与说话嘴型位置")
        self._face_cal_btn.clicked.connect(self._on_calibrate_active_face)
        title_row.addWidget(self._face_cal_btn)
        self._cc0_store_btn = QPushButton("🌐 开源免费 CC0 3D 模型库")
        self._cc0_store_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cc0_store_btn.setToolTip("从免费开源 CC0 模型库里自由挑选 54 骨骼 3D 动漫角色，一键下载使用")
        self._cc0_store_btn.clicked.connect(self._on_open_cc0_store)
        title_row.addWidget(self._cc0_store_btn)
        inner.addLayout(title_row)
        hint = QLabel(
            "点一下卡片立刻切换当前桌宠；点「➕ 导入新角色」上传立绘或照片，"
            "填写名称、头衔与姿态后生成新卡片。小满、老王、林林、伊蕾娜是系统初始角色，"
            "只可切换、不可删除；自定义角色卡片右上角可删除，右键还能编辑角色信息。"
        )
        hint.setObjectName("muted")
        hint.setFont(font(9))
        hint.setWordWrap(True)
        inner.addWidget(hint)

        self._card_group = QButtonGroup(self)
        self._card_group.setExclusive(True)
        self._cards_scroll = QScrollArea()
        self._cards_scroll.setObjectName("cardScroll")
        self._cards_scroll.setWidgetResizable(True)
        self._cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._cards_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._cards_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._cards_scroll.setMinimumHeight(126)
        self._cards_host = QWidget()
        self._cards_host.setObjectName("cardsHost")
        self._cards_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._cards_grid = QGridLayout(self._cards_host)
        self._cards_grid.setContentsMargins(2, 4, 2, 4)
        self._cards_grid.setHorizontalSpacing(12)
        self._cards_grid.setVerticalSpacing(12)
        self._cards_row = self._cards_grid
        self._cards_scroll.setWidget(self._cards_host)
        inner.addWidget(self._cards_scroll)
        self._card_widgets: list[QToolButton] = []
        self._card_columns = 1
        self._last_card_viewport_width = -1
        self._cards_viewport = self._cards_scroll.viewport()
        if self._cards_viewport is not None:
            self._cards_viewport.installEventFilter(self)
        self._import_status = QLabel("")
        self._import_status.setObjectName("muted")
        self._import_status.setFont(font(9))
        self._import_status.setWordWrap(True)
        inner.addWidget(self._import_status)

        self._rebuild_cards()

        divider = QFrame()
        divider.setObjectName("settingsDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        inner.addWidget(divider)

        size_title = QLabel("显示大小")
        size_title.setFont(font(10.5, QFont.Weight.DemiBold))
        inner.addWidget(size_title)
        size_row = QHBoxLayout()
        size_row.setSpacing(10)
        self._size_slider = QSlider(Qt.Orientation.Horizontal)
        self._size_slider.setRange(int(MIN_SCALE * 100), int(MAX_SCALE * 100))
        self._size_slider.setSingleStep(5)
        self._size_slider.setPageStep(10)
        self._size_slider.setMinimumWidth(200)
        self._size_slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._size_slider.setToolTip("拖动即可实时调整当前桌宠的大小，每只同学分别记住自己的尺寸。")
        size_row.addWidget(self._size_slider, 1)
        self._size_value = QLabel("40%")
        self._size_value.setFont(font(10, QFont.Weight.DemiBold))
        self._size_value.setMinimumWidth(48)
        size_row.addWidget(self._size_value)
        size_hint = QLabel("默认 40% · 可缩到 20% 当桌角小挂件 · 不影响互动")
        size_hint.setObjectName("muted")
        size_hint.setFont(font(9))
        size_hint.setWordWrap(True)
        size_row.addWidget(size_hint, 0)
        size_row.addStretch(1)
        inner.addLayout(size_row)
        layout.addWidget(section)
        layout.addStretch(1)
        return page

    # Motion library compatibility proxies
    @property
    def _anim_slots(self) -> tuple[tuple[str, str, str], ...]:
        return self._motion_page.anim_slots

    @property
    def _anim_name_labels(self) -> dict[str, QLabel]:
        return self._motion_page.anim_name_labels

    @property
    def _anim_status_labels(self) -> dict[str, QLabel]:
        return self._motion_page.anim_status_labels

    @property
    def _anim_reset_buttons(self) -> dict[str, QPushButton]:
        return self._motion_page.anim_reset_buttons

    @property
    def _anim_feedback(self) -> QLabel:
        return self._motion_page.anim_feedback

    def _animations_dir(self) -> Path:
        return self._motion_page.user_animations_dir()

    def _refresh_animation_slots(self) -> None:
        self._motion_page.refresh_slots()

    def _preview_animation_slot(self, key: str) -> None:
        self._motion_page.preview_slot(key)

    def _import_animation_slot(self, key: str, label: str) -> None:
        self._motion_page.import_slot(key, label)

    def _reset_animation_slot(self, key: str) -> None:
        self._motion_page.reset_slot(key)

    def _max_pets_limit(self) -> int:
        return min(MAX_PETS_LIMIT, max(1, len(self.manager.characters)))

    def _page_behavior(self) -> QWidget:
        page = QWidget()
        page.setObjectName("settingsPageBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(18, 15, 18, 16)
        inner.setSpacing(7)
        title = QLabel("桌面行为")
        title.setFont(font(13, QFont.Weight.Bold))
        inner.addWidget(title)
        hint = QLabel("下面的开关会立即生效，并自动保存到 data/settings.json。")
        hint.setObjectName("muted")
        hint.setFont(font(9))
        inner.addWidget(hint)

        grid = QGridLayout()
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        self._sound_check = QCheckBox("音效")
        self._sound_check.setChecked(self.manager.settings.sound_enabled)
        self._sound_check.setFont(font(10))
        grid.addWidget(self._sound_check, 0, 0)
        sound_hint = QLabel("摸头、投喂、开饭和说话时的提示音")
        sound_hint.setObjectName("muted")
        sound_hint.setFont(font(9))
        grid.addWidget(sound_hint, 0, 1)

        self._tts_check = QCheckBox("🗣️ 真人神经语音 (TTS)")
        self._tts_check.setChecked(self.manager.settings.tts_enabled)
        self._tts_check.setEnabled(self.manager.audio.tts_available)
        self._tts_check.setFont(font(10))
        self._tts_check.setToolTip(
            "优先使用免费微软 Edge 神经网络真人声线朗读台词（断网自动切换本机语音），并实时驱动 3D / 2.5D 口型同步。"
        )
        grid.addWidget(self._tts_check, 1, 0)
        tts_row = QHBoxLayout()
        tts_row.setSpacing(8)
        self._tts_voice_combo = QComboBox()
        self._tts_voice_combo.setFont(font(9.2))
        self._tts_voice_combo.setEnabled(self.manager.audio.tts_available)
        for vid, vlabel in tts.NEURAL_VOICE_PRESETS:
            self._tts_voice_combo.addItem(vlabel, vid)
        cur_idx = self._tts_voice_combo.findData(self.manager.settings.tts_voice)
        self._tts_voice_combo.setCurrentIndex(cur_idx if cur_idx >= 0 else 0)
        tts_row.addWidget(self._tts_voice_combo)
        self._tts_rate_spin = QSpinBox()
        self._tts_rate_spin.setRange(-4, 4)
        self._tts_rate_spin.setValue(self.manager.settings.tts_rate)
        self._tts_rate_spin.setPrefix("语速 ")
        self._tts_rate_spin.setFont(font(9.5))
        self._tts_rate_spin.setEnabled(self.manager.audio.tts_available)
        tts_row.addWidget(self._tts_rate_spin)
        self._tts_test_btn = QPushButton("🔊 试听")
        self._tts_test_btn.setEnabled(self.manager.audio.tts_available)
        self._tts_test_btn.clicked.connect(self._on_test_tts)
        tts_row.addWidget(self._tts_test_btn)
        tts_row.addStretch(1)
        grid.addLayout(tts_row, 1, 1)

        self._social_check = QCheckBox("🤝 多宠同屏社交")
        self._social_check.setChecked(self.manager.settings.social_enabled)
        self._social_check.setFont(font(10))
        self._social_check.setToolTip(
            "同时召唤多只桌宠时，它们在桌面相遇会自动转身面向彼此、挥手打招呼并接梗互动。"
        )
        grid.addWidget(self._social_check, 2, 0)
        social_hint = QLabel("多只桌宠同屏相遇时自动互相打招呼、挥手聊天并冒爱心")
        social_hint.setObjectName("muted")
        social_hint.setFont(font(9))
        grid.addWidget(social_hint, 2, 1)

        self._watch_check = QCheckBox("状态监听")
        self._watch_check.setChecked(self.manager.settings.auto_watch)
        self._watch_check.setFont(font(10))
        self._watch_check.setEnabled(win32.IS_WINDOWS)
        self._watch_check.setToolTip(
            "只读取前台窗口的程序名和标题，用来吐槽你在卷还是在摸鱼。不会读取内容或上传。"
        )
        grid.addWidget(self._watch_check, 3, 0)
        watch_hint = QLabel("识别前台 IDE / 学习软件 / 游戏 / 视频，吐槽你在卷还是在摸鱼")
        watch_hint.setObjectName("muted")
        watch_hint.setFont(font(9))
        grid.addWidget(watch_hint, 3, 1)

        self._mischief_check = QCheckBox("恶作剧模式")
        self._mischief_check.setChecked(self.manager.settings.mischief_enabled)
        self._mischief_check.setFont(font(10))
        self._mischief_check.setToolTip(
            "默认关闭。开启后，怒气满格时允许全屏遮挡、贴便利贴和短暂抢鼠标（最多约 2.35 秒，按 Esc 可立即中断）。"
        )
        grid.addWidget(self._mischief_check, 4, 0)
        mischief_hint = QLabel("默认关闭 · 开启后暴走会触发大头遮挡、便利贴和短暂鼠标牵引（Esc 中断）")
        mischief_hint.setObjectName("muted")
        mischief_hint.setFont(font(9))
        grid.addWidget(mischief_hint, 4, 1)

        max_label = QLabel("同时召唤上限")
        max_label.setFont(font(10))
        grid.addWidget(max_label, 5, 0)
        max_row = QHBoxLayout()
        self._max_spin = QSpinBox()
        limit = self._max_pets_limit()
        self._max_spin.setRange(1, limit)
        self._max_spin.setValue(max(1, min(self.manager.settings.max_pets, limit)))
        self._max_spin.setSuffix(" 位")
        self._max_spin.setFont(font(10))
        self._max_spin.setToolTip(
            f"最多支持 {MAX_PETS_LIMIT} 位同时在线；减少上限不会移除已经在桌面上的同学，只是不允许再召唤新人。"
        )
        max_row.addWidget(self._max_spin)
        max_row.addSpacing(8)
        max_hint = QLabel(f"最多 {MAX_PETS_LIMIT} 位 · 减少上限不会赶走已经在桌面上的同学")
        max_hint.setObjectName("muted")
        max_hint.setFont(font(9))
        max_row.addWidget(max_hint)
        max_row.addStretch(1)
        grid.addLayout(max_row, 5, 1)

        pomo_label = QLabel("🍅 今日番茄统计")
        pomo_label.setFont(font(10))
        grid.addWidget(pomo_label, 6, 0)
        self._pomo_summary_label = QLabel("")
        self._pomo_summary_label.setObjectName("muted")
        self._pomo_summary_label.setFont(font(9.5))
        grid.addWidget(self._pomo_summary_label, 6, 1)

        self._music_check = QCheckBox("🎵 听歌律动起舞")
        self._music_check.setChecked(self.manager.settings.music_dance_enabled)
        self._music_check.setEnabled(win32.IS_WINDOWS)
        self._music_check.setFont(font(10))
        self._music_check.setToolTip(
            "零侵入只读监测系统播放电平，检测到持续放音乐时桌宠自动踩点点头、摇摆并飘出音符。"
        )
        grid.addWidget(self._music_check, 7, 0)
        music_hint = QLabel("播放音乐时自动跟着节拍点头摇摆、飘出音符（不录音、隐藏自动暂停）")
        music_hint.setObjectName("muted")
        music_hint.setFont(font(9))
        grid.addWidget(music_hint, 7, 1)

        self._health_check = QCheckBox("💧 喝水 / 久坐提醒")
        self._health_check.setChecked(self.manager.settings.health_reminder_enabled)
        self._health_check.setFont(font(10))
        self._health_check.setToolTip("到点时桌宠自动伸懒腰并语音提醒喝水、活动肩颈。")
        grid.addWidget(self._health_check, 8, 0)
        health_row = QHBoxLayout()
        health_row.setSpacing(8)
        self._health_spin = QSpinBox()
        self._health_spin.setRange(15, 180)
        self._health_spin.setSingleStep(5)
        self._health_spin.setValue(max(15, min(180, int(self.manager.settings.health_reminder_minutes))))
        self._health_spin.setPrefix("每 ")
        self._health_spin.setSuffix(" 分钟")
        self._health_spin.setFont(font(9.5))
        health_row.addWidget(self._health_spin)
        health_hint = QLabel("定时温馨伸懒腰提醒，不打扰番茄钟与睡眠")
        health_hint.setObjectName("muted")
        health_hint.setFont(font(9))
        health_row.addWidget(health_hint)
        health_row.addStretch(1)
        grid.addLayout(health_row, 8, 1)

        self._autostart_check = QCheckBox("🚀 开机自动启动")
        self._autostart_check.setChecked(desktop_app.is_autostart_enabled())
        self._autostart_check.setEnabled(win32.IS_WINDOWS)
        self._autostart_check.setFont(font(10))
        self._autostart_check.setToolTip("登录 Windows 后自动在桌面启动桌宠（无需管理员权限）。")
        grid.addWidget(self._autostart_check, 9, 0)
        app_row = QHBoxLayout()
        app_row.setSpacing(8)
        shortcut_btn = QPushButton("🖥️ 创建桌面与开始菜单图标")
        shortcut_btn.setEnabled(win32.IS_WINDOWS)
        shortcut_btn.clicked.connect(self._on_create_shortcuts)
        self._desktop_app_status = QLabel("像普通桌面软件一样直接双击图标启动（无黑框）")
        self._desktop_app_status.setObjectName("muted")
        self._desktop_app_status.setFont(font(9))
        app_row.addWidget(shortcut_btn)
        app_row.addWidget(self._desktop_app_status, 1)
        grid.addLayout(app_row, 9, 1)

        inner.addLayout(grid)
        layout.addWidget(section)

        # Cross-version persistent companion progression & sync card
        prog_card = QFrame()
        prog_card.setObjectName("settingsSection")
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(18, 14, 18, 14)
        prog_lay.setSpacing(8)
        prog_title = QLabel("💖 亲密度养成与跨版本自动同步")
        prog_title.setFont(font(11.5, QFont.Weight.Bold))
        prog_lay.addWidget(prog_title)
        self._affection_detail_lbl = QLabel("")
        self._affection_detail_lbl.setFont(font(9.6, QFont.Weight.DemiBold))
        self._affection_detail_lbl.setWordWrap(True)
        prog_lay.addWidget(self._affection_detail_lbl)
        sync_hint = QLabel(
            f"档案位置：{self.manager.profile_path}\n"
            "统一存储在用户目录，源码版/新版 exe 升级或更换安装目录均自动无损迁移与同步，不隔离、不丢档。"
        )
        sync_hint.setObjectName("muted")
        sync_hint.setFont(font(8.8))
        sync_hint.setWordWrap(True)
        prog_lay.addWidget(sync_hint)
        prog_btns = QHBoxLayout()
        prog_btns.setSpacing(8)
        export_btn = QPushButton("📤 导出养成档案…")
        export_btn.clicked.connect(self._on_export_profile)
        import_btn = QPushButton("📥 导入并无损合并…")
        import_btn.clicked.connect(self._on_import_profile)
        self._profile_sync_status = QLabel("")
        self._profile_sync_status.setObjectName("muted")
        self._profile_sync_status.setFont(font(9))
        prog_btns.addWidget(export_btn)
        prog_btns.addWidget(import_btn)
        prog_btns.addWidget(self._profile_sync_status, 1)
        prog_lay.addLayout(prog_btns)
        layout.addWidget(prog_card)
        layout.addStretch(1)
        return page

    def _save_ai_cfg(self, *, show_status: bool = True) -> None:
        if not hasattr(self, "_tripo_key_edit"):
            return
        self.manager.settings.tripo_api_key = self._tripo_key_edit.text().strip()
        self.manager.settings.hf_token = self._hf_token_edit.text().strip()
        self.manager.settings.image_api_base = (
            self._img_base_edit.text().strip() or "https://api.siliconflow.cn/v1"
        )
        self.manager.settings.image_api_key = self._img_key_edit.text().strip()
        self.manager.settings.image_api_model = (
            self._img_model_edit.text().strip() or "Kwai-Kolors/Kolors"
        )
        if hasattr(self, "_chat_base_edit"):
            self.manager.settings.chat_api_base = (
                self._chat_base_edit.text().strip() or "https://api.siliconflow.cn/v1"
            )
            self.manager.settings.chat_api_key = self._chat_key_edit.text().strip()
            self.manager.settings.chat_api_model = (
                self._chat_model_edit.text().strip() or "Qwen/Qwen2.5-7B-Instruct"
            )
        self.manager.save_settings()
        if show_status and hasattr(self, "_ai_save_status"):
            self._ai_save_status.setText("✅ 已加密保存到本地设置")

    def _page_ai(self) -> QWidget:
        page = QWidget()
        page.setObjectName("settingsPageBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(12)

        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(20, 18, 20, 18)
        inner.setSpacing(12)

        title = QLabel("☁️ 云端3D 与二次元重绘接口")
        title.setFont(font(13, QFont.Weight.Bold))
        inner.addWidget(title)

        optional_note = QLabel(
            "💡 这里全部可以留空不填！内置 3D 角色、直接导入 .vrm / .glb 以及本地 2D 立绘导入"
            "均可 100% 离线免费使用；仅当你主动选择云端单图转 3D 或云端重绘时才会上传原图至对应接口。"
        )
        optional_note.setObjectName("importTipBanner")
        optional_note.setFont(font(8.8))
        optional_note.setWordWrap(True)
        inner.addWidget(optional_note)

        hint = QLabel(
            "配置 API Key 后，在「导入新角色」上传单张图片即可调用云端大模型生成 3D 模型（.glb）或全身重绘；"
            "Key 会使用 Windows DPAPI 加密后保存在本地 data/settings.json，点击「保存接口配置」或底部「完成」均会自动保存。"
        )
        hint.setObjectName("muted")
        hint.setFont(font(9))
        hint.setWordWrap(True)
        inner.addWidget(hint)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        tripo_lbl = QLabel("Tripo3D API Key")
        tripo_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._tripo_key_edit = _make_secret_line_edit(
            self.manager.settings.tripo_api_key,
            "tsk_... （用于单图直出3D .glb 模型）",
        )
        form.addWidget(tripo_lbl, 0, 0)
        form.addWidget(self._tripo_key_edit, 0, 1)

        hf_lbl = QLabel("HuggingFace Token")
        hf_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._hf_token_edit = _make_secret_line_edit(
            self.manager.settings.hf_token,
            "hf_... （可选，免费账号即可将混元 3D 云端额度提升 5 倍）",
        )
        form.addWidget(hf_lbl, 1, 0)
        form.addWidget(self._hf_token_edit, 1, 1)

        img_base_lbl = QLabel("生图 API 地址")
        img_base_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._img_base_edit = QLineEdit(self.manager.settings.image_api_base)
        self._img_base_edit.setPlaceholderText("https://api.siliconflow.cn/v1")
        form.addWidget(img_base_lbl, 2, 0)
        form.addWidget(self._img_base_edit, 2, 1)

        img_key_lbl = QLabel("生图 API Key")
        img_key_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._img_key_edit = _make_secret_line_edit(
            self.manager.settings.image_api_key,
            "sk-... （硅基流动 SiliconFlow 或 OpenAI 兼容 Key）",
        )
        form.addWidget(img_key_lbl, 3, 0)
        form.addWidget(self._img_key_edit, 3, 1)

        img_model_lbl = QLabel("生图模型名称")
        img_model_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._img_model_edit = QLineEdit(self.manager.settings.image_api_model)
        self._img_model_edit.setPlaceholderText("Kwai-Kolors/Kolors 或 black-forest-labs/FLUX.1-dev")
        form.addWidget(img_model_lbl, 4, 0)
        form.addWidget(self._img_model_edit, 4, 1)

        chat_base_lbl = QLabel("💬 对话 API 地址")
        chat_base_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._chat_base_edit = QLineEdit(self.manager.settings.chat_api_base)
        self._chat_base_edit.setPlaceholderText("https://api.siliconflow.cn/v1 或 http://localhost:11434/v1")
        form.addWidget(chat_base_lbl, 5, 0)
        form.addWidget(self._chat_base_edit, 5, 1)

        chat_key_lbl = QLabel("💬 对话 API Key")
        chat_key_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._chat_key_edit = _make_secret_line_edit(
            self.manager.settings.chat_api_key,
            "sk-... （OpenAI / DeepSeek / 硅基流动 Key；本机 Ollama 可留空）",
        )
        form.addWidget(chat_key_lbl, 6, 0)
        form.addWidget(self._chat_key_edit, 6, 1)

        chat_model_lbl = QLabel("💬 对话模型名称")
        chat_model_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        self._chat_model_edit = QLineEdit(self.manager.settings.chat_api_model)
        self._chat_model_edit.setPlaceholderText("Qwen/Qwen2.5-7B-Instruct / deepseek-chat / qwen2.5:7b")
        form.addWidget(chat_model_lbl, 7, 0)
        form.addWidget(self._chat_model_edit, 7, 1)
        inner.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        save_ai = QPushButton("保存接口配置")
        save_ai.setObjectName("primary")
        self._chat_preset_combo = QComboBox()
        self._chat_preset_combo.setFont(font(9))
        self._chat_preset_combo.addItem("⚡ 一键填入常用对话预设…", "")
        for pid, plabel, _pbase, _pmodel in ai_chat.CHAT_API_PRESETS:
            self._chat_preset_combo.addItem(plabel, pid)
        self._chat_preset_combo.currentIndexChanged.connect(self._on_chat_preset_chosen)
        self._test_chat_btn = QPushButton("🔌 测试对话连接")
        self._test_chat_btn.clicked.connect(self._on_test_chat_api)
        save_ai.clicked.connect(lambda _=False: self._save_ai_cfg(show_status=True))
        btn_row.addWidget(save_ai)
        btn_row.addWidget(self._chat_preset_combo)
        btn_row.addWidget(self._test_chat_btn)
        btn_row.addStretch(1)
        inner.addLayout(btn_row)

        self._ai_save_status = QLabel("")
        self._ai_save_status.setObjectName("muted")
        self._ai_save_status.setFont(font(9))
        self._ai_save_status.setWordWrap(True)
        inner.addWidget(self._ai_save_status)

        divider = QFrame()
        divider.setObjectName("settingsDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        inner.addWidget(divider)

        free_lbl = QLabel("没有 API Key 也能玩3D：用下面免费网页版一键单图生成 .glb 后，点「导入新角色」直接选中即可！")
        free_lbl.setObjectName("importTipBanner")
        free_lbl.setFont(font(8.8))
        free_lbl.setWordWrap(True)
        inner.addWidget(free_lbl)

        web_row = QHBoxLayout()
        web_row.setSpacing(10)
        hunyuan_btn = QPushButton("🌐 打开腾讯混元 3D 官网（免费生成 .glb）")
        hunyuan_btn.clicked.connect(lambda: webbrowser.open("https://3d.hunyuan.tencent.com/"))
        tripo_btn = QPushButton("🌐 打开 Tripo3D 官网（免费生成 .glb）")
        tripo_btn.clicked.connect(lambda: webbrowser.open("https://www.tripo3d.ai/"))
        web_row.addWidget(hunyuan_btn)
        web_row.addWidget(tripo_btn)
        web_row.addStretch(1)
        inner.addLayout(web_row)

        layout.addWidget(section)
        layout.addStretch(1)
        return page

    def _page_about(self) -> QWidget:
        page = QWidget()
        page.setObjectName("settingsPageBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 4, 0)
        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(18, 15, 18, 16)
        inner.setSpacing(8)
        title = QLabel("关于 / 数据")
        title.setFont(font(13, QFont.Weight.Bold))
        inner.addWidget(title)
        about = QLabel(
            f"桌面宠物 Deskling v{__version__}\n"
            "核心桌宠交互、本地 2D/VRM/GLB 渲染与状态监听均在本机离线运行；\n"
            "仅当你主动使用在线模型/动作库、首次本地 AI 动漫化下载开源权重，或启用云端 3D/重绘接口时才会发起 HTTPS 网络请求。"
        )
        about.setObjectName("muted")
        about.setFont(font(9.5))
        about.setWordWrap(True)
        inner.addWidget(about)

        import_hint = QLabel(
            "导入的新角色会写到 characters/ 下（exe 版为 %APPDATA%\\Deskling\\characters\\）；\n"
            "自定义动作覆盖保存在 data/animations/（exe 版为 %APPDATA%\\Deskling\\animations\\），不会修改内置资源。"
        )
        import_hint.setObjectName("muted")
        import_hint.setFont(font(9))
        import_hint.setWordWrap(True)
        inner.addWidget(import_hint)

        folder = QPushButton("打开人物素材文件夹")
        folder.clicked.connect(self.manager.open_characters_folder)
        inner.addWidget(folder, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(section)
        layout.addStretch(1)
        return page

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        note = QLabel("所有改动即时生效，点击「完成」也会一并保存接口配置")
        note.setObjectName("muted")
        note.setFont(font(9))
        note.setWordWrap(True)
        footer.addWidget(note)
        footer.addStretch(1)
        done = QPushButton("完成")
        done.setObjectName("primary")
        done.clicked.connect(self.accept)
        footer.addWidget(done)
        return footer

    def _connect_actions(self) -> None:
        self._sound_check.toggled.connect(self.manager.set_sound_enabled)
        self._tts_check.toggled.connect(self.manager.set_tts_enabled)
        self._tts_voice_combo.currentIndexChanged.connect(self._on_tts_voice_changed)
        self._tts_rate_spin.valueChanged.connect(self.manager.set_tts_rate)
        self._social_check.toggled.connect(self.manager.set_social_enabled)
        self._music_check.toggled.connect(self.manager.set_music_dance_enabled)
        self._health_check.toggled.connect(self.manager.set_health_reminder_enabled)
        self._health_spin.valueChanged.connect(self.manager.set_health_reminder_minutes)
        self._autostart_check.toggled.connect(self._on_autostart_toggled)
        self._watch_check.toggled.connect(self.manager.set_auto_watch_enabled)
        self._mischief_check.toggled.connect(self.manager.set_mischief_enabled)
        self._max_spin.valueChanged.connect(self.manager.set_max_pets)
        self._size_slider.valueChanged.connect(self._on_size_changed)
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(220)
        self._size_timer.timeout.connect(self._commit_size)
        self.finished.connect(lambda _result=0: self._commit_size())

    # ------------------------------------------------------------------
    # cards
    # ------------------------------------------------------------------
    def _rebuild_cards(self) -> None:
        while self._cards_grid.count():
            item = self._cards_grid.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                if isinstance(widget, QToolButton):
                    self._card_group.removeButton(widget)
                widget.setParent(None)
                widget.deleteLater()
        self._card_widgets.clear()
        self._cards.clear()

        for character in self.manager.characters:
            card = QToolButton()
            card.setObjectName("characterCard")
            card.setCheckable(True)
            card.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            card.setIcon(self.manager.character_icon(character))
            card.setIconSize(QSize(64, 64))
            card.setFont(font(9, QFont.Weight.DemiBold))
            short_sub = character.subtitle if len(character.subtitle) <= 10 else character.subtitle[:9] + "…"
            card.setText(f"{character.name}\n{short_sub}")
            card.setFixedSize(144, 140)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            lock_note = "系统预置初始角色（不可删除）" if character.is_system else "右键可编辑或删除"
            card.setToolTip(
                f"更换为 {character.name} · {character.subtitle}\n"
                f"点一下就生效；{lock_note}。"
            )
            card.clicked.connect(
                lambda _=False, slug=character.slug: self._choose_character(slug)
            )
            card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            card.customContextMenuRequested.connect(
                lambda pos, slug=character.slug, button=card: self._show_card_menu(
                    slug, button.mapToGlobal(pos)
                )
            )
            self._add_card_delete_button(card, character)
            self._card_group.addButton(card)
            self._cards[character.slug] = card
            self._card_widgets.append(card)

        self._import_button = QToolButton()
        self._import_button.setObjectName("importCard")
        self._import_button.setText("＋\n导入新角色\n照片AI再造 / VRM")
        self._import_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._import_button.setFont(font(9.2, QFont.Weight.DemiBold))
        self._import_button.setFixedSize(144, 140)
        self._import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._import_button.setToolTip(
            "导入任意人物照片（自动本地 AI 二次元再造 + 2.5D 化）或直接导入 .vrm 3D 二次元模型。"
        )
        self._import_button.clicked.connect(self._on_import_character)
        self._card_widgets.append(self._import_button)

        self._relayout_cards()

        if hasattr(self, "_max_spin"):
            limit = self._max_pets_limit()
            self._max_spin.setRange(1, limit)
            if self._max_spin.value() > limit:
                self._max_spin.setValue(limit)

    def _relayout_cards(self) -> None:
        widgets = getattr(self, "_card_widgets", None)
        if not hasattr(self, "_cards_grid") or not widgets:
            return
        for widget in widgets:
            self._cards_grid.removeWidget(widget)

        card_w, card_h, gap = 144, 140, 12
        viewport = self._cards_scroll.viewport()
        viewport_w = viewport.width() if viewport is not None else 0
        if viewport_w <= 0:
            viewport_w = max(card_w, self.width() - 280)
        columns = max(1, (viewport_w + gap) // (card_w + gap))
        for index, widget in enumerate(widgets):
            row, col = divmod(index, columns)
            self._cards_grid.addWidget(widget, row, col)

        rows = (len(widgets) + columns - 1) // columns
        for col in range(self._cards_grid.columnCount()):
            self._cards_grid.setColumnStretch(col, 0)
        self._cards_grid.setColumnStretch(columns, 1)
        height = rows * card_h + max(0, rows - 1) * gap + 10
        self._cards_host.setMinimumHeight(height)
        self._cards_host.setMaximumHeight(height)
        self._cards_scroll.setMinimumHeight(height)
        self._cards_scroll.setMaximumHeight(height + 2)
        self._card_columns = columns
        self._last_card_viewport_width = viewport_w

    def _choose_character(self, slug: str) -> None:
        # Flush & clear any debounced scale for the previous character before switching.
        self._commit_size()
        active_slug = self.manager.active_window.config.slug if self.manager.active_window else ""
        if slug == active_slug:
            self._refresh()
            return
        self.manager.switch_character(slug)
        self.raise_()
        self.activateWindow()
        self._refresh()

    # ------------------------------------------------------------------
    # per-card management (edit / delete)
    # ------------------------------------------------------------------
    def _add_card_delete_button(self, card: QToolButton, character: CharacterConfig) -> None:
        button = QToolButton(card)
        button.setObjectName("deleteCharacterCard")
        button.setFixedSize(19, 19)
        button.move(max(2, card.width() - 22), 4)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if character.is_system:
            button.setText("🔒")
            button.setEnabled(False)
            button.setToolTip("系统预置初始角色（不可删除）")
        else:
            button.setText("✕")
            button.setToolTip(f"删除「{character.name}」及其角色文件夹。")
            button.clicked.connect(
                lambda _=False, slug=character.slug: self._confirm_delete_character(slug)
            )
        button.raise_()

    def _show_card_menu(self, slug: str, global_pos) -> None:  # noqa: ANN001
        character = self.manager.by_slug.get(slug)
        if character is None:
            return
        menu = QMenu(self)
        try:
            if web3d_view.anime25d_image_path(character.folder) is not None:
                cal = menu.addAction("🎭 校准 2.5D 面部关键点…")
                if cal is not None:
                    cal.triggered.connect(lambda _=False, s=slug: self._calibrate_face_rig(s))
                menu.addSeparator()
            if character.is_system:
                locked = menu.addAction("🔒 系统初始角色 · 不可删除")
                if locked is not None:
                    locked.setEnabled(False)
            else:
                edit = menu.addAction("编辑角色信息…")
                if edit is not None:
                    edit.triggered.connect(lambda _=False, s=slug: self._edit_character(s))
                remove = menu.addAction("删除该角色")
                if remove is not None:
                    remove.triggered.connect(
                        lambda _=False, s=slug: self._confirm_delete_character(s)
                    )
            menu.exec(global_pos)
        finally:
            menu.deleteLater()

    def _edit_character(self, slug: str) -> None:
        character = self.manager.by_slug.get(slug)
        if character is None:
            return
        if character.is_system:
            self._import_status.setText(f"「{character.name}」是系统初始角色，信息已锁定。")
            return
        initial = CharacterImportInfo(
            name=character.name,
            subtitle=character.subtitle,
            posture=character.posture,
        )
        preview = self.manager.character_icon(character).pixmap(QSize(96, 96))
        info = CharacterEditDialog.ask(
            self,
            preview,
            initial=initial,
            title=f"编辑「{character.name}」",
            accept_text="保存修改",
        )
        if info is None:
            return
        ok, message = self.manager.update_character(
            slug,
            name=info.name,
            subtitle=info.subtitle,
            posture=info.posture,
        )
        if ok:
            self._rebuild_cards()
            self._refresh()
        self._import_status.setText(message)
        if not ok:
            return

        gen_mode = info.generation_mode
        if not gen_mode or gen_mode == "keep":
            return
        if gen_mode == "tripo3d" and not self.manager.settings.tripo_api_key.strip():
            self._prompt_missing_cloud_key("tripo3d")
            return
        if gen_mode == "cloud_anime" and not self.manager.settings.image_api_key.strip():
            self._prompt_missing_cloud_key("cloud_anime")
            return
        if gen_mode == "2d":
            try:
                updated = self.manager.remodel_character_files(slug, generation_mode=gen_mode)
                _, msg = self.manager.reload_character(updated)
                self._rebuild_cards()
                self._refresh()
                self._import_status.setText(msg)
            except Exception as exc:
                QMessageBox.warning(self, "切换模型失败", str(exc))
            return
        self._run_remodel_async(slug, gen_mode)

    def _run_remodel_async(self, slug: str, gen_mode: str) -> None:
        manager = self.manager
        progress_dlg = QProgressDialog("正在重新生成角色模型，请稍候…", None, 0, 0, self)
        progress_dlg.setWindowTitle("重新建模中")
        progress_dlg.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dlg.setMinimumWidth(360)
        progress_dlg.setCancelButton(None)
        progress_dlg.setAutoClose(False)
        progress_dlg.setAutoReset(False)
        progress_dlg.show()

        def _work(progress_cb, _is_cancelled) -> CharacterConfig:
            return manager.remodel_character_files(
                slug,
                generation_mode=gen_mode,
                progress_cb=progress_cb,
            )

        def _on_progress(text: str) -> None:
            progress_dlg.setLabelText(text)
            self._import_status.setText(text)

        def _on_done(ok: bool, updated: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            if ok and isinstance(updated, CharacterConfig):
                _, msg = self.manager.reload_character(updated)
                self._rebuild_cards()
                self._refresh()
                self._import_status.setText(msg)
            else:
                msg = f"重新建模失败：{err}"
                self._import_status.setText(msg)
                QMessageBox.warning(self, "重新建模失败", msg)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _confirm_delete_character(self, slug: str) -> None:
        character = self.manager.by_slug.get(slug)
        if character is None:
            return
        if character.is_system:
            self._import_status.setText(f"「{character.name}」是系统初始角色，不能删除。")
            return
        answer = QMessageBox.question(
            self,
            "删除角色",
            f"确定要删除「{character.name}」吗？\n\n"
            f"角色文件夹 {character.folder.name}/ 和它的全部配置都会被清理，"
            "此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        ok, message = self.manager.delete_character(slug)
        if ok:
            self._rebuild_cards()
            self._refresh()
        self._import_status.setText(message)

    # ------------------------------------------------------------------
    # refresh & scale
    # ------------------------------------------------------------------
    def _refresh(self) -> None:
        active = self.manager.active_window
        if active is not None:
            icon = self.manager.character_icon(active.config)
            self._avatar.setPixmap(icon.pixmap(QSize(60, 60)))
            self._current_label.setText(f"当前：{active.config.name} · {active.config.subtitle}")
            self._status_label.setText(
                f"{active.model.stat_line()} · 桌面上共 {len(self.manager.windows)} 位"
            )
            active_slug = active.config.slug
        else:
            self._avatar.setPixmap(self.manager.common.icon.pixmap(QSize(60, 60)))
            self._current_label.setText("桌面上暂无桌宠")
            self._status_label.setText("点一张人物卡，就能召唤一位伙伴。")
            active_slug = ""
        self._card_group.setExclusive(False)
        for slug, card in self._cards.items():
            card.setChecked(slug == active_slug)
        self._card_group.setExclusive(True)
        self._refresh_size(active)
        if hasattr(self, "_face_cal_btn"):
            is_25d = bool(
                active is not None and web3d_view.anime25d_image_path(active.config.folder) is not None
            )
            self._face_cal_btn.setEnabled(is_25d)
            self._face_cal_btn.setVisible(is_25d)
        if hasattr(self, "_pomo_summary_label"):
            cnt = self.manager.settings.today_pomodoro_count()
            self._pomo_summary_label.setText(
                f"今天已完成 {cnt} 个专注番茄钟 · 右键桌宠或托盘菜单可随时开启"
                if cnt > 0
                else "今天还没有完成的番茄钟 · 右键桌宠「🍅 番茄钟陪学」即可开始"
            )
        if hasattr(self, "_affection_detail_lbl"):
            if active is not None:
                prog = self.manager.profile.for_character(active.config.slug)
                self._affection_detail_lbl.setText(
                    f"当前「{active.config.name}」：{prog.summary_text()} · "
                    f"连续打卡 {max(1, prog.streak_days)} 天 · "
                    f"累计陪伴 {int(prog.companion_minutes)} 分钟"
                    f"（摸头 {prog.pats} · 投喂 {prog.feeds} · 聊天 {prog.chats} · 番茄 {prog.pomodoros}）"
                )
            else:
                self._affection_detail_lbl.setText(
                    f"已同步 {len(self.manager.profile.characters)} 位角色的养成档案 · "
                    f"累计完成 {self.manager.profile.total_pomodoros} 个番茄钟"
                )

    def _on_chat_preset_chosen(self, index: int) -> None:
        pid = str(self._chat_preset_combo.currentData() or "")
        if not pid:
            return
        for preset_id, label, base_url, model_name in ai_chat.CHAT_API_PRESETS:
            if preset_id == pid:
                self._chat_base_edit.setText(base_url)
                self._chat_model_edit.setText(model_name)
                if preset_id == "ollama":
                    self._chat_key_edit.setText("")
                self._save_ai_cfg(show_status=False)
                hint = (
                    "请先安装 Ollama 并在本机运行 ollama serve"
                    if preset_id == "ollama"
                    else "填入对应免费/个人 API Key 后点击「🔌 测试对话连接」即可"
                )
                self._ai_save_status.setText(f"✅ 已填入 {label} · {hint}")
                break
        self._chat_preset_combo.blockSignals(True)
        self._chat_preset_combo.setCurrentIndex(0)
        self._chat_preset_combo.blockSignals(False)

    def _on_test_chat_api(self) -> None:
        self._save_ai_cfg(show_status=False)
        self._test_chat_btn.setEnabled(False)
        self._ai_save_status.setText("⏳ 正在测试对话接口连接…")
        settings = self.manager.settings

        def _work(_prog, _cancel) -> tuple[bool, str]:
            return ai_chat.test_chat_connection(settings)

        def _done(ok: bool, result: object, err: str) -> None:
            self._test_chat_btn.setEnabled(True)
            if ok and isinstance(result, tuple) and len(result) == 2:
                self._ai_save_status.setText(str(result[1]))
            else:
                self._ai_save_status.setText(f"❌ 测试异常：{err}")

        self._tasks.run(_work, on_done=_done)

    def _on_autostart_toggled(self, enabled: bool) -> None:
        ok, msg = desktop_app.set_autostart_enabled(enabled)
        if hasattr(self, "_desktop_app_status"):
            self._desktop_app_status.setText(("✅ " if ok else "⚠️ ") + msg)

    def _on_create_shortcuts(self) -> None:
        ok, msg = desktop_app.create_app_shortcuts(desktop=True, start_menu=True)
        if hasattr(self, "_desktop_app_status"):
            self._desktop_app_status.setText(("✅ " if ok else "⚠️ ") + msg)

    def _on_export_profile(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "导出跨版本养成档案",
            str(Path.home() / "deskling_profile_backup.json"),
            "JSON 档案 (*.json)",
        )
        if not dest:
            return
        try:
            self.manager.export_profile(Path(dest))
            self._profile_sync_status.setText(f"✅ 已导出：{Path(dest).name}")
        except Exception as exc:
            self._profile_sync_status.setText(f"导出失败：{exc}")

    def _on_import_profile(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self,
            "选择要无损合并的养成档案",
            str(Path.home()),
            "JSON 档案 (*.json)",
        )
        if not src:
            return
        ok, msg = self.manager.import_merge_profile(Path(src))
        self._profile_sync_status.setText(("✅ " if ok else "⚠️ ") + msg)
        self._refresh()

    def _on_test_tts(self) -> None:
        self.manager.test_tts_voice()

    def _on_tts_voice_changed(self, _index: int) -> None:
        voice_id = str(self._tts_voice_combo.currentData() or "auto")
        self.manager.set_tts_voice(voice_id)

    def _on_calibrate_active_face(self) -> None:
        active = self.manager.active_window
        if active is None:
            return
        self._calibrate_face_rig(active.config.slug)

    def _calibrate_face_rig(self, slug: str) -> None:
        character = self.manager.by_slug.get(slug)
        if character is None or web3d_view.anime25d_image_path(character.folder) is None:
            return
        dlg = FaceRigCalibrationDialog(
            character.name,
            character.folder,
            on_live_preview=lambda rig: self.manager.apply_face_rig(slug, rig),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._import_status.setText(f"✅ 已保存「{character.name}」的 2.5D 面部校准并实时生效")

    def _refresh_size(self, active: PetWindow | None) -> None:
        enabled = active is not None
        self._size_slider.setEnabled(enabled)
        self._size_value.setEnabled(enabled)
        self._size_slider.blockSignals(True)
        if active is not None:
            percent = int(round(self.manager.effective_scale(active.config) * 100))
            self._size_slider.setValue(
                max(self._size_slider.minimum(), min(self._size_slider.maximum(), percent))
            )
            self._size_value.setText(f"{percent}%")
        else:
            self._size_value.setText("—")
        self._size_slider.blockSignals(False)

    def _on_size_changed(self, value: int) -> None:
        self._size_value.setText(f"{value}%")
        active = self.manager.active_window
        if active is None:
            self._pending_scale_slug = ""
            return
        self._pending_scale_slug = active.config.slug
        self._pending_scale_value = value / 100.0
        active.set_scale(self._pending_scale_value)
        self._size_timer.start()

    def _commit_size(self) -> None:
        if hasattr(self, "_size_timer"):
            self._size_timer.stop()
        slug = self._pending_scale_slug
        value = self._pending_scale_value
        self._pending_scale_slug = ""
        if not slug:
            return
        self.manager.set_character_scale(slug, value)

    # ------------------------------------------------------------------
    # CC0 model store & character import
    # ------------------------------------------------------------------
    def _on_open_cc0_store(self) -> None:
        dlg = CC0ModelStoreDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        choice = dlg.selected_choice()
        if choice is None:
            return
        entry_id, model_url, char_name, char_subtitle = choice
        self._download_cc0_model_async(entry_id, model_url, char_name, char_subtitle)

    def _download_cc0_model_async(
        self, entry_id: str, model_url: str, char_name: str, char_subtitle: str
    ) -> None:
        safe_eid = net.sanitize_id(entry_id, fallback="cc0_model")
        characters_dir = self.manager.characters_dir
        characters_dir.mkdir(parents=True, exist_ok=True)
        tmp_vrm = characters_dir / f"._cc0_{safe_eid}.vrm"

        progress_dlg = QProgressDialog(f"正在下载开源 CC0 3D 模型「{char_name}」…", None, 0, 0, self)
        progress_dlg.setWindowTitle("下载 3D 模型中")
        progress_dlg.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dlg.setMinimumWidth(360)
        progress_dlg.setCancelButton(None)
        progress_dlg.setAutoClose(False)
        progress_dlg.setAutoReset(False)
        progress_dlg.show()

        def _work(progress_cb, _is_cancelled) -> Path:
            return cloud_ai.download_vrm_from_url(
                model_url,
                tmp_vrm,
                label=char_name,
                progress_cb=progress_cb,
            )

        def _on_progress(text: str) -> None:
            progress_dlg.setLabelText(text)
            self._import_status.setText(text)

        def _on_done(ok: bool, _result: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            try:
                if not ok:
                    msg = f"下载开源模型失败：{err}"
                    self._import_status.setText(msg)
                    QMessageBox.warning(self, "下载失败", msg)
                    return
                imported, message, _ = self.manager.import_character(
                    tmp_vrm,
                    name=char_name,
                    subtitle=char_subtitle,
                    posture="stand",
                )
                self._import_status.setText(message)
                if imported:
                    self._rebuild_cards()
                    self._refresh()
                else:
                    QMessageBox.warning(self, "导入模型失败", message)
            finally:
                tmp_vrm.unlink(missing_ok=True)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _ask_character_info(self, image_path: Path) -> CharacterImportInfo | None:
        preview = QPixmap(str(image_path))
        return CharacterImportDialog.ask(self, preview, title="导入新角色")

    def _open_ai_settings_tab(self, focus_field: str = "") -> None:
        self._nav.setCurrentRow(3)
        self._pages.setCurrentIndex(3)
        if focus_field == "tripo" and hasattr(self, "_tripo_key_edit"):
            self._tripo_key_edit.setFocus()
        elif focus_field == "image" and hasattr(self, "_img_key_edit"):
            self._img_key_edit.setFocus()

    def _prompt_missing_cloud_key(self, mode: str) -> None:
        if mode == "tripo3d":
            title = "需要填写 Tripo3D API Key"
            body = (
                "你选择了「Tripo3D 云端单图生成3D 模型」，但尚未配置 Tripo3D API Key。\n\n"
                "• 已有 Key：点击「去填写 API Key」填入并保存后再生成；\n"
                "• 不想填 Key：也可以点击「打开免费网页版」去腾讯混元 3D 官网免费单图生成 .glb，"
                "下载后点「导入新角色」直接选中 .glb 即可！"
            )
            focus_field = "tripo"
            web_url = "https://3d.hunyuan.tencent.com/"
        else:
            title = "需要填写云端生图 API Key"
            body = (
                "你选择了「云端 AI 二次元全身重绘」，但尚未配置生图 API Key（如硅基流动 SiliconFlow）。\n\n"
                "• 已有 Key：点击「去填写 API Key」填入并保存后再生成；\n"
                "• 不想填 Key：重新导入时选择「保留原始 2D 立绘（本地去背景）」即可完全免费离线使用。"
            )
            focus_field = "image"
            web_url = "https://cloud.siliconflow.cn/"

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(title)
        box.setText(body)
        go_cfg = box.addButton("去填写 API Key", QMessageBox.ButtonRole.AcceptRole)
        open_web = box.addButton("打开免费网页版", QMessageBox.ButtonRole.ActionRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is go_cfg:
            self._open_ai_settings_tab(focus_field)
        elif clicked is open_web:
            webbrowser.open(web_url)

    def _run_cloud_import_async(self, source: Path, info: CharacterImportInfo) -> None:
        bust_mode = self.manager._posture_to_bust(info.posture)
        existing_slugs = set(self.manager.by_slug)
        existing_names = {c.name for c in self.manager.characters}
        order = max((c.order for c in self.manager.characters), default=0.0)
        settings = self.manager.settings
        characters_dir = self.manager.characters_dir

        is_local_ai = info.generation_mode == "local_anime25d"
        title = "本地 AI 生成中" if is_local_ai else "云端生成中"
        initial_msg = (
            "正在本地 AI 二次元重绘与抠图，请稍候…"
            if is_local_ai
            else "正在连接云端 AI 接口，请稍候…"
        )
        progress_dlg = QProgressDialog(initial_msg, None, 0, 0, self)
        progress_dlg.setWindowTitle(title)
        progress_dlg.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dlg.setMinimumWidth(360)
        progress_dlg.setCancelButton(None)
        progress_dlg.setAutoClose(False)
        progress_dlg.setAutoReset(False)
        progress_dlg.show()

        def _work(progress_cb, _is_cancelled) -> CharacterConfig:
            return packager.package_character(
                source,
                characters_dir,
                existing_slugs=existing_slugs,
                existing_names=existing_names,
                order=order,
                name=info.name,
                subtitle=info.subtitle,
                bust_mode=bust_mode,
                posture="sit" if bust_mode else ("stand" if bust_mode is False else None),
                recreate_3d=info.recreate_3d,
                anime_style=info.anime_style,
                generation_mode=info.generation_mode,
                tripo_api_key=settings.tripo_api_key,
                hf_token=settings.hf_token,
                image_api_key=settings.image_api_key,
                image_api_base=settings.image_api_base,
                image_api_model=settings.image_api_model,
                progress_cb=progress_cb,
            )

        def _on_progress(text: str) -> None:
            progress_dlg.setLabelText(text)
            self._import_status.setText(text)

        def _on_done(ok: bool, character: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            if ok and isinstance(character, CharacterConfig):
                reg_ok, message, reg_char = self.manager.register_imported_character(character)
                if reg_ok:
                    self._rebuild_cards()
                    self._refresh()
                self._import_status.setText(message)
                if reg_ok and reg_char is not None:
                    self.raise_()
                    self.activateWindow()
            else:
                prefix = "本地 AI 生成失败" if is_local_ai else "云端生成失败"
                message = f"{prefix}：{err}"
                self._import_status.setText(message)
                if info.generation_mode == "free_hunyuan3d":
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Warning)
                    box.setWindowTitle(prefix)
                    box.setText(message)
                    fallback_btn = box.addButton(
                        "立即改用本地 AI 二次元 2.5D 生成",
                        QMessageBox.ButtonRole.AcceptRole,
                    )
                    box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                    box.exec()
                    if box.clickedButton() is fallback_btn:
                        local_info = CharacterImportInfo(
                            name=info.name,
                            subtitle=info.subtitle,
                            posture=info.posture,
                            recreate_3d=True,
                            anime_style=info.anime_style,
                            generation_mode="local_anime25d",
                        )
                        self._run_cloud_import_async(source, local_info)
                else:
                    QMessageBox.warning(self, prefix, message)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _on_import_character(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入新角色（照片 / 立绘 / VRM / GLB 3D模型）",
            "",
            "图片或 3D 模型 (*.png *.jpg *.jpeg *.bmp *.webp *.vrm *.glb);;3D 模型 (*.vrm *.glb);;图片 (*.png *.jpg *.jpeg *.webp);;所有文件 (*)",
        )
        if not path:
            return
        source = Path(path)
        info = self._ask_character_info(source)
        if info is None:
            return

        is_image = source.suffix.lower() not in {".vrm", ".glb"}
        if is_image and info.generation_mode in {"local_anime25d", "free_hunyuan3d"}:
            self._run_cloud_import_async(source, info)
            return
        if is_image and info.generation_mode == "tripo3d":
            if not self.manager.settings.tripo_api_key.strip():
                self._import_status.setText("未填写 Tripo3D API Key，已弹出配置提示。")
                self._prompt_missing_cloud_key("tripo3d")
                return
            self._run_cloud_import_async(source, info)
            return
        if is_image and info.generation_mode == "cloud_anime":
            if not self.manager.settings.image_api_key.strip():
                self._import_status.setText("未填写云端生图 API Key，已弹出配置提示。")
                self._prompt_missing_cloud_key("cloud_anime")
                return
            self._run_cloud_import_async(source, info)
            return

        ok, message, character = self.manager.import_character(
            source,
            name=info.name,
            subtitle=info.subtitle,
            posture=info.posture,
            recreate_3d=info.recreate_3d,
            anime_style=info.anime_style,
            generation_mode=info.generation_mode,
        )
        if ok:
            self._rebuild_cards()
            self._refresh()
        else:
            QMessageBox.warning(self, "导入角色失败", message)
        self._import_status.setText(message)
        if ok and character is not None:
            self.raise_()
            self.activateWindow()
