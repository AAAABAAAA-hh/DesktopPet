"""Main non-modal settings panel for Deskling."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QGuiApplication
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

from .. import __version__, ai_chat, cloud_ai, desktop_app, live2d, net, packager, tts, web3d_view, win32
from ..config import MAX_PETS_LIMIT, CharacterConfig
from ..theme import font
from ..window import MAX_SCALE, MIN_SCALE, PetWindow
from .cc0_store import CC0ModelStoreDialog
from .face_rig_dialog import FaceRigCalibrationDialog
from .import_dialog import CharacterEditDialog, CharacterImportDialog, CharacterImportInfo
from .motion_library import MotionLibraryPage
from .settings_sections import (
    build_about_page,
    build_affection_card,
    build_ai_config_page,
    build_motion_tuning_card,
    build_system_experience_card,
    make_secret_line_edit as _make_secret_line_edit,  # noqa: F401
)
from .task_runner import TaskManager

if TYPE_CHECKING:
    from ..manager import PetManager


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
        if event.type() == QEvent.Type.Resize:
            vp_h = getattr(self, "_cards_viewport", None)
            vp_a = getattr(self, "_animal_cards_viewport", None)
            if (vp_h is not None and vp_h is obj and vp_h.width() != self._last_card_viewport_width) or (
                vp_a is not None and vp_a is obj and vp_a.width() != getattr(self, "_last_animal_viewport_width", -1)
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
        for title in (
            "✨  人物模型",
            "🐾  动物萌宠",
            "🎬  动作库",
            "🎮  桌面行为",
            "☁️  AI 3D 接口",
            "📦  关于 / 数据",
        ):
            self._nav.addItem(title)
        self._nav.setCurrentRow(0)
        side_layout.addWidget(self._nav)
        side_layout.addStretch(1)
        body.addWidget(sidebar, 0)

        self._pages = QStackedWidget()
        self._pages.addWidget(self._wrap_page(self._page_model()))
        self._pages.addWidget(self._wrap_page(self._page_animals()))
        self._motion_page = MotionLibraryPage(self.manager, self._tasks, self)
        self._pages.addWidget(self._wrap_page(self._motion_page))
        self._pages.addWidget(self._wrap_page(self._page_behavior()))
        self._pages.addWidget(self._wrap_page(self._page_ai()))
        self._pages.addWidget(self._wrap_page(self._page_about()))
        body.addWidget(self._pages, 1)
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        self._rebuild_cards()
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
        self._cc0_store_btn = QPushButton("🌐 在线搜免费 CC0 3D 模型")
        self._cc0_store_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cc0_store_btn.setToolTip("在线直搜 CC0 免版权 3D 人物/动物/恐龙，无需手动下载，一键绑定骨骼添加到桌面")
        self._cc0_store_btn.clicked.connect(lambda _=False: self._on_open_cc0_store(initial_source="curated"))
        title_row.addWidget(self._cc0_store_btn)
        self._export_pack_btn = QPushButton("📦 导出分享包")
        self._export_pack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._export_pack_btn.setToolTip("将当前角色打包为纯数据安全 .deskling 分享包发给朋友（拖到桌宠身上即可秒装）")
        self._export_pack_btn.clicked.connect(self._on_export_share_pack)
        title_row.addWidget(self._export_pack_btn)
        inner.addLayout(title_row)
        hint = QLabel(
            "点一下卡片立刻切换当前桌宠；点「＋ 导入新角色」上传立绘、照片或 VRM 模型。"
            "如果在这里误导入了猫/狗/企鹅/熊猫等动物照片，AI 会自动归类到「🐾 动物萌宠」并为你跳转。"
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

    def _page_animals(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(18, 15, 18, 16)
        inner.setSpacing(8)
        title_row = QHBoxLayout()
        title = QLabel("动物萌宠")
        title.setFont(font(13, QFont.Weight.Bold))
        title_row.addWidget(title)
        title_row.addStretch(1)
        self._animal_cc0_btn = QPushButton("🌐 在线搜 1,100+ 免费 3D 动物")
        self._animal_cc0_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._animal_cc0_btn.setToolTip("中英文直搜 1,118+ CC0 免版权高精 3D 动物/海洋生物/恐龙，自动绑骨一键添加上桌")
        self._animal_cc0_btn.clicked.connect(lambda _=False: self._on_open_cc0_store(initial_source="animals"))
        title_row.addWidget(self._animal_cc0_btn)
        export_btn = QPushButton("📦 导出分享包")
        export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_btn.setToolTip("将当前萌宠打包为纯数据安全 .deskling 分享包发给朋友")
        export_btn.clicked.connect(self._on_export_share_pack)
        title_row.addWidget(export_btn)
        inner.addLayout(title_row)

        hint = QLabel(
            "这里专门收纳猫、狗、狐狸、企鹅、兔子、大熊猫、萌熊、萌鸟等 3D 动物萌宠。"
            "点「＋ 导入新萌宠」可直接传照片生成；如果误传了人物照片，AI 会自动归类回「✨ 人物模型」并跳转。"
        )
        hint.setObjectName("muted")
        hint.setFont(font(9))
        hint.setWordWrap(True)
        inner.addWidget(hint)

        self._animal_cards_scroll = QScrollArea()
        self._animal_cards_scroll.setObjectName("cardScroll")
        self._animal_cards_scroll.setWidgetResizable(True)
        self._animal_cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._animal_cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._animal_cards_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._animal_cards_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._animal_cards_scroll.setMinimumHeight(126)
        self._animal_cards_host = QWidget()
        self._animal_cards_host.setObjectName("cardsHost")
        self._animal_cards_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._animal_cards_grid = QGridLayout(self._animal_cards_host)
        self._animal_cards_grid.setContentsMargins(2, 4, 2, 4)
        self._animal_cards_grid.setHorizontalSpacing(12)
        self._animal_cards_grid.setVerticalSpacing(12)
        self._animal_cards_scroll.setWidget(self._animal_cards_host)
        inner.addWidget(self._animal_cards_scroll)
        self._animal_card_widgets: list[QToolButton] = []
        self._last_animal_viewport_width = -1
        self._animal_cards_viewport = self._animal_cards_scroll.viewport()
        if self._animal_cards_viewport is not None:
            self._animal_cards_viewport.installEventFilter(self)
        self._animal_import_status = QLabel("")
        self._animal_import_status.setObjectName("muted")
        self._animal_import_status.setFont(font(9))
        self._animal_import_status.setWordWrap(True)
        inner.addWidget(self._animal_import_status)

        divider = QFrame()
        divider.setObjectName("settingsDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        inner.addWidget(divider)

        size_title = QLabel("显示大小")
        size_title.setFont(font(10.5, QFont.Weight.DemiBold))
        inner.addWidget(size_title)
        size_row = QHBoxLayout()
        size_row.setSpacing(10)
        self._animal_size_slider = QSlider(Qt.Orientation.Horizontal)
        self._animal_size_slider.setRange(int(MIN_SCALE * 100), int(MAX_SCALE * 100))
        self._animal_size_slider.setSingleStep(5)
        self._animal_size_slider.setPageStep(10)
        self._animal_size_slider.setMinimumWidth(200)
        self._animal_size_slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._animal_size_slider.setToolTip("拖动即可实时调整当前萌宠的大小。")
        size_row.addWidget(self._animal_size_slider, 1)
        self._animal_size_value = QLabel("40%")
        self._animal_size_value.setFont(font(10, QFont.Weight.DemiBold))
        self._animal_size_value.setMinimumWidth(48)
        size_row.addWidget(self._animal_size_value)
        size_hint = QLabel("每只萌宠独立记住自己的大小 · 可与人物同时在桌面陪伴")
        size_hint.setObjectName("muted")
        size_hint.setFont(font(9))
        size_hint.setWordWrap(True)
        size_row.addWidget(size_hint, 0)
        size_row.addStretch(1)
        inner.addLayout(size_row)
        layout.addWidget(section)
        layout.addStretch(1)
        return page

    def _on_nav_changed(self, row: int) -> None:
        self._pages.setCurrentIndex(row)
        if row in {0, 1}:
            QTimer.singleShot(0, self._relayout_cards)

    def _set_import_status(self, text: str) -> None:
        self._import_status.setText(text)
        if hasattr(self, "_animal_import_status"):
            self._animal_import_status.setText(text)

    def _focus_category_for_character(
        self,
        character: CharacterConfig,
        *,
        from_category: str = "",
        base_message: str = "",
    ) -> str:
        target_row = 1 if character.is_animal else 0
        self._nav.setCurrentRow(target_row)
        self._pages.setCurrentIndex(target_row)
        QTimer.singleShot(0, self._relayout_cards)
        if from_category == "human" and character.is_animal:
            return f"🐾 已自动识别「{character.name}」为动物萌宠，已归类到「动物萌宠」并为你跳转！"
        if from_category == "animal" and not character.is_animal:
            return f"🧍 已自动识别「{character.name}」为人物角色，已归类到「人物模型」并为你跳转！"
        return base_message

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
            "按角色自动匹配专属音色（支持角色内置专属语音包、零样本音色克隆、角色声线共振峰定制与断网本机回退），并实时驱动 3D / 2.5D 口型同步。"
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

        # Modular v3.2 system experience card (Fullscreen DND, Global Hotkeys, 3D Quality)
        self._sys_exp = build_system_experience_card(self.manager.settings)
        layout.addWidget(self._sys_exp.card)

        # Modular v4.1 head / spine / wind physics sliders & Live2D runtime status card
        self._motion_tuning = build_motion_tuning_card(self.manager.settings)
        layout.addWidget(self._motion_tuning.card)

        # Cross-version persistent companion progression, Lv.2~Lv.5 3D headwear & sync card
        self._affection_card = build_affection_card(self.manager.profile_path)
        self._affection_detail_lbl = self._affection_card.detail_label
        self._profile_sync_status = self._affection_card.status_label
        self._affection_card.export_btn.clicked.connect(self._on_export_profile)
        self._affection_card.import_btn.clicked.connect(self._on_import_profile)
        self._affection_card.outfit_combo.currentIndexChanged.connect(self._on_outfit_changed)
        layout.addWidget(self._affection_card.card)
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
        ai_ui = build_ai_config_page(
            self.manager.settings,
            on_open_url=webbrowser.open,
        )
        self._tripo_key_edit = ai_ui.tripo_key_edit
        self._hf_token_edit = ai_ui.hf_token_edit
        self._img_base_edit = ai_ui.img_base_edit
        self._img_key_edit = ai_ui.img_key_edit
        self._img_model_edit = ai_ui.img_model_edit
        self._chat_base_edit = ai_ui.chat_base_edit
        self._chat_key_edit = ai_ui.chat_key_edit
        self._chat_model_edit = ai_ui.chat_model_edit
        self._chat_preset_combo = ai_ui.chat_preset_combo
        self._test_chat_btn = ai_ui.test_chat_btn
        self._ai_save_status = ai_ui.save_status_lbl
        self._blender_rig_check = ai_ui.blender_rig_check
        self._blender_status_lbl = ai_ui.blender_status_lbl

        ai_ui.chat_preset_combo.currentIndexChanged.connect(self._on_chat_preset_chosen)
        ai_ui.test_chat_btn.clicked.connect(self._on_test_chat_api)
        ai_ui.save_btn.clicked.connect(lambda _=False: self._save_ai_cfg(show_status=True))
        ai_ui.blender_redetect_btn.clicked.connect(lambda: self._refresh_blender_status(refresh=True))
        self._refresh_blender_status(refresh=False)
        return ai_ui.page

    def _page_about(self) -> QWidget:
        return build_about_page(__version__, self.manager.open_characters_folder)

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
        self._sys_exp.fullscreen_dnd_check.toggled.connect(self.manager.set_fullscreen_dnd_enabled)
        self._sys_exp.hotkeys_check.toggled.connect(self.manager.set_global_hotkeys_enabled)
        self._sys_exp.typing_check.toggled.connect(self.manager.set_typing_companion_enabled)
        self._sys_exp.edge_peek_check.toggled.connect(self.manager.set_edge_peek_enabled)
        self._sys_exp.quality_combo.currentIndexChanged.connect(self._on_render_quality_changed)
        self._motion_tuning.head_slider.valueChanged.connect(self._on_motion_tuning_changed)
        self._motion_tuning.spine_slider.valueChanged.connect(self._on_motion_tuning_changed)
        self._motion_tuning.wind_slider.valueChanged.connect(self._on_motion_tuning_changed)
        self._motion_tuning.reset_btn.clicked.connect(self._on_reset_motion_tuning)
        self._motion_tuning.live2d_download_btn.clicked.connect(self._on_download_live2d_core)
        for acc_id, chk in self._affection_card.accessory_checks.items():
            chk.toggled.connect(
                lambda checked, aid=acc_id: self._on_affection_accessory_toggled(aid, checked)
            )
        if hasattr(self, "_blender_rig_check"):
            self._blender_rig_check.toggled.connect(self.manager.set_use_blender_rig)
        self._autostart_check.toggled.connect(self._on_autostart_toggled)
        self._watch_check.toggled.connect(self.manager.set_auto_watch_enabled)
        self._mischief_check.toggled.connect(self.manager.set_mischief_enabled)
        self._max_spin.valueChanged.connect(self.manager.set_max_pets)
        self._size_slider.valueChanged.connect(self._on_size_changed)
        if hasattr(self, "_animal_size_slider"):
            self._animal_size_slider.valueChanged.connect(self._on_size_changed)
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(220)
        self._size_timer.timeout.connect(self._commit_size)
        self.finished.connect(lambda _result=0: self._commit_size())

    # ------------------------------------------------------------------
    # cards
    # ------------------------------------------------------------------
    def _clear_card_grid(self, grid: QGridLayout) -> None:
        while grid.count():
            item = grid.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                if isinstance(widget, QToolButton):
                    self._card_group.removeButton(widget)
                widget.setParent(None)
                widget.deleteLater()

    def _make_character_card(self, character: CharacterConfig) -> QToolButton:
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
        return card

    def _rebuild_cards(self) -> None:
        self._clear_card_grid(self._cards_grid)
        if hasattr(self, "_animal_cards_grid"):
            self._clear_card_grid(self._animal_cards_grid)
        self._card_widgets.clear()
        if hasattr(self, "_animal_card_widgets"):
            self._animal_card_widgets.clear()
        self._cards.clear()

        for character in self.manager.characters:
            card = self._make_character_card(character)
            self._cards[character.slug] = card
            if character.is_animal and hasattr(self, "_animal_card_widgets"):
                self._animal_card_widgets.append(card)
            else:
                self._card_widgets.append(card)

        self._import_button = QToolButton()
        self._import_button.setObjectName("importCard")
        self._import_button.setText("＋\n导入新角色\n智能 3D / VRM")
        self._import_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._import_button.setFont(font(9.2, QFont.Weight.DemiBold))
        self._import_button.setFixedSize(144, 140)
        self._import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._import_button.setToolTip(
            "导入任意人物立绘/照片或 .vrm；若上传了动物照片，将自动归类到「🐾 动物萌宠」并跳转。"
        )
        self._import_button.clicked.connect(lambda _=False: self._on_import_character(from_category="human"))
        self._card_widgets.append(self._import_button)

        if hasattr(self, "_animal_card_widgets"):
            self._animal_import_button = QToolButton()
            self._animal_import_button.setObjectName("importCard")
            self._animal_import_button.setText("＋\n导入新萌宠\n猫/狗/企鹅/熊猫…")
            self._animal_import_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            self._animal_import_button.setFont(font(9.2, QFont.Weight.DemiBold))
            self._animal_import_button.setFixedSize(144, 140)
            self._animal_import_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._animal_import_button.setToolTip(
                "导入猫、狗、狐狸、企鹅、兔子、熊猫、熊、鸟等照片自动构建 3D 萌宠；若上传人物将自动归类至「✨ 人物模型」。"
            )
            self._animal_import_button.clicked.connect(
                lambda _=False: self._on_import_character(from_category="animal")
            )
            self._animal_card_widgets.append(self._animal_import_button)

        self._relayout_cards()

        if hasattr(self, "_max_spin"):
            limit = self._max_pets_limit()
            self._max_spin.setRange(1, limit)
            if self._max_spin.value() > limit:
                self._max_spin.setValue(limit)

    def _layout_card_grid(
        self,
        grid: QGridLayout,
        host: QWidget,
        scroll: QScrollArea,
        widgets: list[QToolButton],
    ) -> tuple[int, int]:
        for widget in widgets:
            grid.removeWidget(widget)
        card_w, card_h, gap = 144, 140, 12
        viewport = scroll.viewport()
        viewport_w = viewport.width() if viewport is not None else 0
        if viewport_w <= 0:
            viewport_w = max(card_w, self.width() - 280)
        columns = max(1, (viewport_w + gap) // (card_w + gap))
        for index, widget in enumerate(widgets):
            row, col = divmod(index, columns)
            grid.addWidget(widget, row, col)
        rows = (len(widgets) + columns - 1) // columns
        for col in range(grid.columnCount()):
            grid.setColumnStretch(col, 0)
        grid.setColumnStretch(columns, 1)
        height = rows * card_h + max(0, rows - 1) * gap + 10
        host.setMinimumHeight(height)
        host.setMaximumHeight(height)
        scroll.setMinimumHeight(height)
        scroll.setMaximumHeight(height + 2)
        return columns, viewport_w

    def _relayout_cards(self) -> None:
        widgets = getattr(self, "_card_widgets", None)
        if hasattr(self, "_cards_grid") and widgets:
            cols, vw = self._layout_card_grid(self._cards_grid, self._cards_host, self._cards_scroll, widgets)
            self._card_columns = cols
            self._last_card_viewport_width = vw
        a_widgets = getattr(self, "_animal_card_widgets", None)
        if hasattr(self, "_animal_cards_grid") and a_widgets:
            _acols, avw = self._layout_card_grid(
                self._animal_cards_grid,
                self._animal_cards_host,
                self._animal_cards_scroll,
                a_widgets,
            )
            self._last_animal_viewport_width = avw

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
        full_img = character.folder / "body_full.png"
        preview_src: Path | object = (
            full_img if full_img.is_file() else self.manager.character_icon(character).pixmap(QSize(96, 96))
        )
        info = CharacterEditDialog.ask(
            self,
            preview_src,  # type: ignore[arg-type]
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
                final_msg = self._focus_category_for_character(updated, base_message=msg)
                self._set_import_status(final_msg)
            else:
                msg = f"重新建模失败：{err}"
                self._set_import_status(msg)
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
        self._refresh_affection_accessories(active)

    def _refresh_affection_accessories(self, active: PetWindow | None) -> None:
        if not hasattr(self, "_affection_card"):
            return
        from ..profile import (
            AFFECTION_ACCESSORIES,
            character_all_accessories,
            character_exclusive_accessories,
            character_outfits,
        )

        card = self._affection_card
        cfg = active.config if active is not None else None
        prog = self.manager.profile.for_character(cfg.slug) if cfg is not None else None
        catalog = character_all_accessories(cfg)
        equipped = set(prog.active_accessories(catalog_map=catalog)) if prog is not None else set()

        # 1. Refresh outfit dropdown
        combo = card.outfit_combo
        combo.blockSignals(True)
        combo.clear()
        if cfg is not None:
            outfits = character_outfits(cfg)
            cur_outfit = self.manager.active_outfit(cfg.slug)
            sel_idx = 0
            for idx, outfit in enumerate(outfits):
                combo.addItem(outfit.label, outfit.id)
                if outfit.description:
                    combo.setItemData(idx, outfit.description, Qt.ItemDataRole.ToolTipRole)
                if outfit.id == cur_outfit.id:
                    sel_idx = idx
            combo.setCurrentIndex(sel_idx)
            combo.setEnabled(True)
        else:
            combo.addItem("（请先召唤一位桌宠）", "default")
            combo.setEnabled(False)
        combo.blockSignals(False)

        # 2. Rebuild dynamic character-exclusive 3D accessories row
        exclusives = character_exclusive_accessories(cfg) if cfg is not None else ()
        while card.exclusive_grid.count():
            child = card.exclusive_grid.takeAt(0)
            w = child.widget() if child is not None else None
            if w is not None:
                w.deleteLater()
        card.exclusive_checks.clear()
        has_excl = bool(exclusives and cfg is not None)
        card.exclusive_label.setVisible(has_excl)
        if has_excl and cfg is not None:
            card.exclusive_label.setText(f"🌟 「{cfg.name}」专属 3D 饰品（即刻穿戴，免刷好感）：")
            for idx, exc_acc in enumerate(exclusives):
                chk = QCheckBox(exc_acc.label)
                chk.setFont(font(9.2))
                chk.setToolTip(exc_acc.description)
                chk.setChecked(exc_acc.id in equipped)
                chk.toggled.connect(
                    lambda checked, aid=exc_acc.id: self._on_affection_accessory_toggled(aid, checked)
                )
                row, col = divmod(idx, 2)
                card.exclusive_grid.addWidget(chk, row, col)
                card.exclusive_checks[exc_acc.id] = chk

        # 3. Refresh universal 3D accessories (always unlocked immediately when a pet is active!)
        for uni_acc in AFFECTION_ACCESSORIES:
            chk = card.accessory_checks.get(uni_acc.id)
            if chk is None:
                continue
            chk.blockSignals(True)
            chk.setEnabled(cfg is not None)
            chk.setChecked(cfg is not None and uni_acc.id in equipped)
            chk.setText(uni_acc.label)
            chk.blockSignals(False)

    def _on_outfit_changed(self, _index: int = 0) -> None:
        active = self.manager.active_window
        if active is None:
            return
        outfit_id = str(self._affection_card.outfit_combo.currentData() or "default")
        _ok, msg = self.manager.set_character_outfit(active.config.slug, outfit_id, animate=True)
        self._profile_sync_status.setText(msg)

    def _on_affection_accessory_toggled(self, acc_id: str, checked: bool) -> None:
        active = self.manager.active_window
        if active is None:
            return
        _ok, msg = self.manager.toggle_affection_accessory(
            active.config.slug, acc_id, equipped=checked
        )
        self._profile_sync_status.setText(msg)
        self._refresh_affection_accessories(active)

    def _on_motion_tuning_changed(self, _value: int = 0) -> None:
        mt = self._motion_tuning
        h_pct = mt.head_slider.value()
        s_pct = mt.spine_slider.value()
        w_pct = mt.wind_slider.value()
        mt.head_value.setText(f"{h_pct}%")
        mt.spine_value.setText(f"{s_pct}%")
        mt.wind_value.setText(f"{w_pct}%")
        self.manager.set_motion_tuning(
            head_track_gain=h_pct / 100.0,
            spine_sway_gain=s_pct / 100.0,
            wind_strength=w_pct / 100.0,
        )

    def _on_reset_motion_tuning(self) -> None:
        mt = self._motion_tuning
        for sl in (mt.head_slider, mt.spine_slider, mt.wind_slider):
            sl.blockSignals(True)
            sl.setValue(100)
            sl.blockSignals(False)
        self._on_motion_tuning_changed()

    def _on_download_live2d_core(self) -> None:
        mt = self._motion_tuning
        mt.live2d_download_btn.setEnabled(False)
        mt.live2d_status_lbl.setText("⏳ 正在下载官方 Live2D Cubism Core 运行时…")

        def _work(progress_cb, _cancel) -> Path:
            return live2d.download_cubism_core(progress_cb=progress_cb)

        def _on_done(ok: bool, _result: object, err: str) -> None:
            mt.live2d_download_btn.setEnabled(True)
            if ok:
                mt.live2d_status_lbl.setText(
                    "✅ Live2D Cubism Core 运行时已安装就绪，已自动刷新 Live2D 角色！"
                )
                mt.live2d_download_btn.setText("🔄 重新拉取 Live2D 运行时")
                self.manager.reload_live2d_windows()
            else:
                mt.live2d_status_lbl.setText(f"⚠️ 拉取 Live2D 运行时失败：{err}")

        self._tasks.run(_work, on_progress=mt.live2d_status_lbl.setText, on_done=_on_done)

    def _refresh_blender_status(self, *, refresh: bool = False) -> None:
        if not hasattr(self, "_blender_status_lbl"):
            return
        from .. import blender_engine

        exe = blender_engine.find_blender_executable(refresh=refresh)
        if exe is not None:
            ver = blender_engine.get_blender_version(exe) or "Blender"
            self._blender_status_lbl.setText(f"✅ 已检测到 {ver}：{exe}")
        else:
            self._blender_status_lbl.setText(
                "⚪ 尚未检测到本机 Blender（兼容官方安装与 Steam 版），当前使用内置零依赖自动蒙皮。"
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

    def _on_render_quality_changed(self, _index: int) -> None:
        mode = str(self._sys_exp.quality_combo.currentData() or "auto")
        self.manager.set_render_quality(mode)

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
        sliders: list[tuple[QSlider, QLabel]] = [(self._size_slider, self._size_value)]
        if hasattr(self, "_animal_size_slider") and hasattr(self, "_animal_size_value"):
            sliders.append((self._animal_size_slider, self._animal_size_value))
        percent = int(round(self.manager.effective_scale(active.config) * 100)) if active is not None else 0
        for slider, lbl in sliders:
            slider.setEnabled(enabled)
            lbl.setEnabled(enabled)
            slider.blockSignals(True)
            if active is not None:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), percent)))
                lbl.setText(f"{percent}%")
            else:
                lbl.setText("—")
            slider.blockSignals(False)

    def _on_size_changed(self, value: int) -> None:
        self._size_value.setText(f"{value}%")
        if hasattr(self, "_animal_size_value"):
            self._animal_size_value.setText(f"{value}%")
        for slider in (self._size_slider, getattr(self, "_animal_size_slider", None)):
            if slider is not None and slider.value() != value:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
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
    def _on_open_cc0_store(self, _checked: bool = False, *, initial_source: str = "curated") -> None:
        from_cat = "animal" if self._nav.currentRow() == 1 else "human"
        dlg = CC0ModelStoreDialog(self, initial_source=initial_source)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        entry = dlg.selected_entry()
        if entry is None:
            return
        if entry.get("format") == "glb":
            self._add_online_cc0_glb_async(entry, from_category=from_cat)
            return
        self._download_cc0_model_async(
            entry["id"],
            entry["url"],
            entry["name"],
            entry["subtitle"],
            from_category=from_cat,
        )

    def _add_online_cc0_glb_async(self, entry: dict[str, str], *, from_category: str = "animal") -> None:
        from .. import animal_catalog, auto_rigger
        from ..config import load_character

        char_name = entry["name"]
        char_subtitle = entry["subtitle"]
        model_url = entry["url"]
        thumb_url = entry.get("thumbnail_url", "")
        local_raw = entry.get("local_path", "")
        slug_hint = entry.get("slug") or entry.get("id") or "cc0_pet"
        safe_slug = net.sanitize_id(slug_hint, fallback="cc0_pet")
        target_cat = "animal" if entry.get("category") == "animal" else "human"
        is_biped = entry.get("is_biped") == "1"
        use_blender = bool(getattr(self.manager.settings, "use_blender_rig", True))
        characters_dir = self.manager.characters_dir
        characters_dir.mkdir(parents=True, exist_ok=True)
        existing_slugs = {c.slug for c in self.manager.characters}
        existing_names = {c.name for c in self.manager.characters}

        progress_dlg = QProgressDialog(f"正在一键添加 CC0 3D 模型「{char_name}」…", None, 0, 0, self)
        progress_dlg.setWindowTitle("添加在线 3D 模型中")
        progress_dlg.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dlg.setMinimumWidth(380)
        progress_dlg.setCancelButton(None)
        progress_dlg.setAutoClose(False)
        progress_dlg.setAutoReset(False)
        progress_dlg.show()

        def _work(progress_cb, _is_cancelled) -> CharacterConfig:
            import tempfile

            src_glb = Path(local_raw) if local_raw and Path(local_raw).is_file() else None
            if src_glb is None:
                cached = animal_catalog.CACHE_DIR / f"{safe_slug}.glb"
                if not cached.is_file():
                    progress_cb(f"正在拉取 CC0 高精模型「{char_name}」…")
                    net.download_file(
                        model_url,
                        cached,
                        timeout=60.0,
                        max_bytes=35 * 1024 * 1024,
                        expected_magic=b"glTF",
                    )
                src_glb = cached

            with tempfile.TemporaryDirectory(prefix="deskling_cc0_glb_") as tmpdir:
                tmp_path = Path(tmpdir)
                rigged_glb = tmp_path / "model.glb"
                engine_txt = "本机 Blender 热图蒙皮" if use_blender else "自动 8 骨蒙皮"
                progress_cb(f"正在为「{char_name}」执行{engine_txt}…")
                auto_rigger.auto_rig_glb(
                    src_glb,
                    rigged_glb,
                    force_biped=is_biped,
                    prefer_blender=use_blender,
                )

                preview_img: Path | None = None
                if thumb_url:
                    try:
                        thumb_bytes = net.fetch_bytes(thumb_url, timeout=10.0, max_bytes=2_500_000)
                        if thumb_bytes:
                            preview_img = tmp_path / "thumb.img"
                            preview_img.write_bytes(thumb_bytes)
                    except Exception:
                        preview_img = None

                # Pick unique slug & display name
                final_slug = safe_slug
                suffix_n = 2
                while final_slug in existing_slugs or (characters_dir / final_slug).exists():
                    final_slug = f"{safe_slug}_{suffix_n}"
                    suffix_n += 1
                final_name = char_name
                if final_name in existing_names:
                    final_name = f"{char_name} {suffix_n}"

                folder = cloud_ai.package_glb_character(
                    rigged_glb,
                    characters_dir,
                    name=final_name,
                    slug=final_slug,
                    subtitle=char_subtitle[:60],
                    preview_source=preview_img,
                    category=target_cat,
                )
                return load_character(folder)

        def _on_progress(text: str) -> None:
            progress_dlg.setLabelText(text)
            self._set_import_status(text)

        def _on_done(ok: bool, result: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            if ok and isinstance(result, CharacterConfig):
                reg_ok, message, reg_char = self.manager.register_imported_character(result)
                if reg_ok:
                    self._rebuild_cards()
                    self._refresh()
                final_msg = message
                if reg_ok and reg_char is not None:
                    final_msg = self._focus_category_for_character(
                        reg_char,
                        from_category=from_category,
                        base_message=message,
                    )
                    self.raise_()
                    self.activateWindow()
                self._set_import_status(final_msg)
            else:
                msg = f"添加在线 CC0 3D 模型失败：{err}"
                self._set_import_status(msg)
                QMessageBox.warning(self, "添加失败", msg)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _download_cc0_model_async(
        self,
        entry_id: str,
        model_url: str,
        char_name: str,
        char_subtitle: str,
        *,
        from_category: str = "human",
    ) -> None:
        safe_eid = net.sanitize_id(entry_id, fallback="cc0_model")
        characters_dir = self.manager.characters_dir
        characters_dir.mkdir(parents=True, exist_ok=True)
        tmp_vrm = characters_dir / f"._cc0_{safe_eid}.vrm"

        progress_dlg = QProgressDialog(f"正在拉取开源 CC0 3D 模型「{char_name}」…", None, 0, 0, self)
        progress_dlg.setWindowTitle("添加 3D 模型中")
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
            self._set_import_status(text)

        def _on_done(ok: bool, _result: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            try:
                if not ok:
                    msg = f"拉取开源模型失败：{err}"
                    self._set_import_status(msg)
                    QMessageBox.warning(self, "添加失败", msg)
                    return
                imported, message, reg_char = self.manager.import_character(
                    tmp_vrm,
                    name=char_name,
                    subtitle=char_subtitle,
                    posture="stand",
                )
                if imported:
                    self._rebuild_cards()
                    self._refresh()
                    if reg_char is not None:
                        message = self._focus_category_for_character(
                            reg_char,
                            from_category=from_category,
                            base_message=message,
                        )
                else:
                    QMessageBox.warning(self, "导入模型失败", message)
                self._set_import_status(message)
            finally:
                tmp_vrm.unlink(missing_ok=True)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _ask_character_info(self, image_path: Path) -> CharacterImportInfo | None:
        return CharacterImportDialog.ask(self, image_path, title="导入新角色")

    def _open_ai_settings_tab(self, focus_field: str = "") -> None:
        self._nav.setCurrentRow(4)
        self._pages.setCurrentIndex(4)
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

    def _run_cloud_import_async(
        self,
        source: Path,
        info: CharacterImportInfo,
        *,
        from_category: str = "",
    ) -> None:
        bust_mode = self.manager._posture_to_bust(info.posture)
        existing_slugs = set(self.manager.by_slug)
        existing_names = {c.name for c in self.manager.characters}
        order = max((c.order for c in self.manager.characters), default=0.0)
        settings = self.manager.settings
        characters_dir = self.manager.characters_dir

        is_local_3d = info.generation_mode in {
            "auto_3d",
            "reconstruct_vrm",
            "reconstruct_pet3d",
            "reconstruct_dog3d",
            "reconstruct_cat3d",
            "reconstruct_fox3d",
            "reconstruct_penguin3d",
            "reconstruct_rabbit3d",
            "reconstruct_panda3d",
            "reconstruct_bear3d",
            "reconstruct_bird3d",
            "local_mesh3d",
            "local_anime_mesh3d",
        }
        is_local_ai = is_local_3d or info.generation_mode == "local_anime25d"
        title = "真 3D 骨骼模型重建中" if is_local_3d else ("本地 AI 生成中" if is_local_ai else "云端生成中")
        initial_msg = (
            "正在提取角色外观并重构完整 3D 骨骼与表情模型，请稍候…"
            if is_local_3d
            else (
                "正在本地 AI 二次元重绘与抠图，请稍候…"
                if is_local_ai
                else "正在连接云端 AI 接口，请稍候…"
            )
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
                use_blender_rig=bool(getattr(settings, "use_blender_rig", True)),
                progress_cb=progress_cb,
            )

        def _on_progress(text: str) -> None:
            progress_dlg.setLabelText(text)
            self._set_import_status(text)

        def _on_done(ok: bool, character: object, err: str) -> None:
            progress_dlg.close()
            progress_dlg.deleteLater()
            if ok and isinstance(character, CharacterConfig):
                reg_ok, message, reg_char = self.manager.register_imported_character(character)
                if reg_ok:
                    self._rebuild_cards()
                    self._refresh()
                final_msg = message
                if reg_ok and reg_char is not None:
                    final_msg = self._focus_category_for_character(
                        reg_char,
                        from_category=from_category,
                        base_message=message,
                    )
                    self.raise_()
                    self.activateWindow()
                self._set_import_status(final_msg)
            else:
                prefix = "本地 AI 生成失败" if is_local_ai else "云端生成失败"
                message = f"{prefix}：{err}"
                self._set_import_status(message)
                if info.generation_mode == "free_hunyuan3d":
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Warning)
                    box.setWindowTitle(prefix)
                    box.setText(message)
                    fallback_btn = box.addButton(
                        "立即改用本地 54 骨骼 VRM 真 3D 重建",
                        QMessageBox.ButtonRole.AcceptRole,
                    )
                    box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                    box.exec()
                    if box.clickedButton() is fallback_btn:
                        local_info = CharacterImportInfo(
                            name=info.name,
                            subtitle=info.subtitle,
                            posture=info.posture,
                            recreate_3d=False,
                            anime_style=info.anime_style,
                            generation_mode="reconstruct_vrm",
                        )
                        self._run_cloud_import_async(source, local_info)
                else:
                    QMessageBox.warning(self, prefix, message)

        self._tasks.run(_work, on_progress=_on_progress, on_done=_on_done)

    def _on_export_share_pack(self) -> None:
        active = self.manager.active_window
        character = active.config if active is not None else (self.manager.characters[0] if self.manager.characters else None)
        if character is None:
            return
        default_name = f"{character.name}.deskling"
        path, _ = QFileDialog.getSaveFileName(
            self,
            f"导出「{character.name}」角色分享包",
            default_name,
            "Deskling 角色分享包 (*.deskling)",
        )
        if not path:
            return
        ok, msg = self.manager.export_share_pack(character.slug, Path(path))
        self._import_status.setText(msg)
        if not ok:
            QMessageBox.warning(self, "导出分享包失败", msg)

    def _on_import_character(self, _checked: bool = False, *, from_category: str | None = None) -> None:
        origin_cat = from_category or ("animal" if self._nav.currentRow() == 1 else "human")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入新角色 / 萌宠（照片 / 立绘 / VRM / GLB / Live2D / .deskling 分享包）",
            "",
            "角色文件 (*.png *.jpg *.jpeg *.bmp *.webp *.vrm *.glb *.model3.json *.zip *.deskling);;Live2D 模型 (*.model3.json *.zip);;分享包 (*.deskling);;3D 模型 (*.vrm *.glb);;图片 (*.png *.jpg *.jpeg *.webp);;所有文件 (*)",
        )
        if not path:
            return
        source = Path(path)
        if source.suffix.lower() == ".deskling":
            ok, msg, imported_char = self.manager.import_share_pack(source)
            if ok:
                self._rebuild_cards()
                self._refresh()
                if imported_char is not None:
                    msg = self._focus_category_for_character(
                        imported_char,
                        from_category=origin_cat,
                        base_message=msg,
                    )
            else:
                QMessageBox.warning(self, "导入分享包失败", msg)
            self._set_import_status(msg)
            return
        info = self._ask_character_info(source)
        if info is None:
            return

        is_image = (
            source.suffix.lower() not in {".vrm", ".glb"}
            and not live2d.is_live2d_source(source)
        )
        if is_image and info.generation_mode in {
            "auto_3d",
            "reconstruct_vrm",
            "reconstruct_pet3d",
            "reconstruct_dog3d",
            "reconstruct_cat3d",
            "reconstruct_fox3d",
            "reconstruct_penguin3d",
            "reconstruct_rabbit3d",
            "reconstruct_panda3d",
            "reconstruct_bear3d",
            "reconstruct_bird3d",
            "local_mesh3d",
            "local_anime_mesh3d",
            "local_anime25d",
            "free_hunyuan3d",
        }:
            self._run_cloud_import_async(source, info, from_category=origin_cat)
            return
        if is_image and info.generation_mode == "tripo3d":
            if not self.manager.settings.tripo_api_key.strip():
                self._set_import_status("未填写 Tripo3D API Key，已弹出配置提示。")
                self._prompt_missing_cloud_key("tripo3d")
                return
            self._run_cloud_import_async(source, info, from_category=origin_cat)
            return
        if is_image and info.generation_mode == "cloud_anime":
            if not self.manager.settings.image_api_key.strip():
                self._set_import_status("未填写云端生图 API Key，已弹出配置提示。")
                self._prompt_missing_cloud_key("cloud_anime")
                return
            self._run_cloud_import_async(source, info, from_category=origin_cat)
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
            if character is not None:
                message = self._focus_category_for_character(
                    character,
                    from_category=origin_cat,
                    base_message=message,
                )
        else:
            QMessageBox.warning(self, "导入角色失败", message)
        self._set_import_status(message)
        if ok and character is not None:
            self.raise_()
            self.activateWindow()
