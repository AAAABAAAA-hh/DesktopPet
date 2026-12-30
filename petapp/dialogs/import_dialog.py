"""Character import and metadata edit dialogs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..theme import font


@dataclass(frozen=True)
class CharacterImportInfo:
    """Metadata collected before an image, VRM, or GLB is turned into a character."""

    name: str
    subtitle: str = "自定义导入角色"
    posture: str = "stand"
    recreate_3d: bool = False
    anime_style: str = "shinkai"
    generation_mode: str = "2d"


class CharacterImportDialog(QDialog):
    """Ask for a name, a subtitle and a posture before importing."""

    def __init__(
        self,
        parent: QWidget | None = None,
        preview: QPixmap | str | Path | None = None,
        *,
        initial: CharacterImportInfo | None = None,
        title: str = "导入新角色",
        accept_text: str = "生成角色",
        allow_keep_model: bool = False,
    ) -> None:
        super().__init__(parent)
        preview_path: Path | None = Path(preview) if isinstance(preview, (str, Path)) else None
        preview_pixmap: QPixmap | None = (
            QPixmap(str(preview)) if isinstance(preview, (str, Path)) else preview
        )
        self.setWindowTitle(f"桌面宠物 · {title}")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(490)
        self.setStyleSheet("QLabel { background: transparent; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        header_card = QFrame()
        header_card.setObjectName("importFormCard")
        header = QHBoxLayout(header_card)
        header.setContentsMargins(16, 14, 16, 14)
        header.setSpacing(14)

        self._preview = QLabel()
        self._preview.setObjectName("importPreviewFrame")
        self._preview.setFixedSize(92, 92)
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if preview_pixmap is not None and not preview_pixmap.isNull():
            self._preview.setPixmap(
                preview_pixmap.scaled(
                    84,
                    84,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            self._preview.setText("3D")
            self._preview.setFont(font(18, QFont.Weight.Bold))
        header.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignVCenter)

        heading = QVBoxLayout()
        heading.setSpacing(4)
        title_label = QLabel(title)
        title_label.setFont(font(16, QFont.Weight.Black))
        title_label.setStyleSheet("color:#1E2235;")
        subtitle = QLabel(
            "本地 2D 立绘、Live2D (.model3.json / .zip) 及 .vrm / .glb 均在本机离线处理；首次本地 AI 动漫化会下载开源 ONNX 权重，选择云端模式时才会上传原图至对应接口。"
        )
        subtitle.setObjectName("muted")
        subtitle.setFont(font(9))
        subtitle.setWordWrap(True)
        heading.addWidget(title_label)
        heading.addWidget(subtitle)
        heading.addStretch(1)
        header.addLayout(heading, 1)
        root.addWidget(header_card)

        form_card = QFrame()
        form_card.setObjectName("importFormCard")
        form_wrap = QVBoxLayout(form_card)
        form_wrap.setContentsMargins(18, 16, 18, 16)
        form_wrap.setSpacing(12)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(11)
        form.setColumnStretch(1, 1)

        name_label = QLabel("角色名称")
        name_label.setFont(font(9.5, QFont.Weight.DemiBold))
        self._name_edit = QLineEdit()
        self._name_edit.setMaxLength(24)
        self._name_edit.setPlaceholderText("例如：小夏 / 星野 / 隔壁班的猫")
        self._name_edit.setFont(font(10))
        form.addWidget(name_label, 0, 0)
        form.addWidget(self._name_edit, 0, 1)

        subtitle_label = QLabel("头衔 / 人设")
        subtitle_label.setFont(font(9.5, QFont.Weight.DemiBold))
        self._subtitle_edit = QLineEdit()
        self._subtitle_edit.setMaxLength(60)
        self._subtitle_edit.setPlaceholderText("例如：图书馆常驻 NPC / 元气二次元伙伴")
        self._subtitle_edit.setFont(font(10))
        form.addWidget(subtitle_label, 1, 0)
        form.addWidget(self._subtitle_edit, 1, 1)

        posture_label = QLabel("默认姿态")
        posture_label.setFont(font(9.5, QFont.Weight.DemiBold))
        self._posture_combo = QComboBox()
        self._posture_combo.setFont(font(9.5))
        self._posture_combo.addItem("站姿漫游（会走动、坐下、互动）", "stand")
        self._posture_combo.addItem("坐姿趴桌（固定在桌角陪伴）", "sit")
        form.addWidget(posture_label, 2, 0)
        form.addWidget(self._posture_combo, 2, 1)

        style_label = QLabel("建模 / 生成模式")
        style_label.setFont(font(9.5, QFont.Weight.DemiBold))
        self._recreate_combo = QComboBox()
        self._recreate_combo.setFont(font(9.5))
        is_live2d_src = preview_path is not None and (
            preview_path.name.lower().endswith(".model3.json")
            or preview_path.suffix.lower() == ".zip"
        )
        is_direct_3d = preview_path is not None and preview_path.suffix.lower() in {".vrm", ".glb"}
        if is_live2d_src:
            self._preview.setText("L2D")
            self._preview.setFont(font(16, QFont.Weight.Bold))
        if allow_keep_model:
            self._recreate_combo.addItem("🔒 保持当前模型不变（仅修改名称 / 头衔 / 姿态）", ("keep", False))
        if is_live2d_src:
            self._recreate_combo.addItem("🎭 Live2D 原生渲染（.model3.json 物理/表情/动作/口型）", ("live2d", False))
        elif is_direct_3d:
            self._recreate_combo.addItem("🧊 直接导入 3D 模型（VRM / GLB 原生渲染）", ("direct_3d", False))
        else:
            self._recreate_combo.addItem("✨ 智能 3D 建模（推荐 · AI 自动识别人物及猫/狗/狐/企鹅/兔/熊猫/熊/鸟）", ("auto_3d", False))
            self._recreate_combo.addItem("🌟 2.5D 原图立绘（保留原图画风与长相 · 眨眼/张嘴/互动）", ("anime25d", False))
            self._recreate_combo.addItem("☁️ 云端 AI 3D 建模（Tripo3D · 需填 Key，适合任意物体）", ("tripo3d", False))
        self._recreate_combo.setCurrentIndex(0)

        detect_banner = ""
        if is_live2d_src:
            detect_banner = "🎭 已识别 Live2D Cubism 模型包（.model3.json / .zip），将直接打包并启用 Live2D 动态渲染。\n"
        elif is_direct_3d:
            detect_banner = "🧊 已识别 3D 模型文件，将直接导入并启用原生 3D 舞台渲染。\n"
        elif preview_path is not None or (preview_pixmap is not None and not preview_pixmap.isNull()):
            from .. import subject_classifier

            preview_qimg = (
                preview_pixmap.toImage()
                if (preview_pixmap is not None and not preview_pixmap.isNull())
                else None
            )
            cls_res = subject_classifier.classify_subject(
                preview_qimg,
                source_path=preview_path,
                name=initial.name if initial is not None else "",
            )
            pct = int(round(cls_res.confidence * 100))
            detect_banner = f"{cls_res.emoji} AI 已识别：{cls_res.label_zh}（置信度 {pct}%），将自动匹配专属 3D 模型。\n"

        form.addWidget(style_label, 3, 0)
        form.addWidget(self._recreate_combo, 3, 1)
        form_wrap.addLayout(form)

        default_tip = (
            detect_banner
            + "💡 选择「✨ 智能 3D 建模」即可：离线视觉 AI 自动区分人物与常见萌宠并分别建模；想保留原图画风/真人长相可选「🌟 2.5D 原图立绘」。"
        )
        self._tip_label = QLabel(default_tip)
        self._tip_label.setObjectName("importTipBanner")
        self._tip_label.setFont(font(8.8))
        self._tip_label.setWordWrap(True)
        form_wrap.addWidget(self._tip_label)
        root.addWidget(form_card)

        if initial is not None:
            self._name_edit.setText(initial.name)
            self._subtitle_edit.setText(initial.subtitle)
            index = self._posture_combo.findData(initial.posture)
            self._posture_combo.setCurrentIndex(max(0, index))
        self._name_edit.setFocus()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.setDefault(False)
        cancel.clicked.connect(self.reject)
        self._accept_button = QPushButton(accept_text)
        self._accept_button.setObjectName("primary")
        self._accept_button.setDefault(True)
        self._accept_button.setAutoDefault(True)
        self._accept_button.clicked.connect(self._submit)
        self.save_btn = self._accept_button
        buttons.addWidget(cancel)
        buttons.addWidget(self._accept_button)
        root.addLayout(buttons)

        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.activated.connect(self.reject)
        self._escape_shortcut = escape

        self._name_edit.textChanged.connect(self._update_accept_state)
        self._name_edit.returnPressed.connect(self._submit)
        self._subtitle_edit.returnPressed.connect(self._submit)
        self._posture_combo.activated.connect(lambda _index: self._update_accept_state())
        self._update_accept_state()

    def _update_accept_state(self) -> None:
        self._accept_button.setEnabled(bool(self._name_edit.text().strip()))

    def _submit(self) -> None:
        if not self._name_edit.text().strip():
            self._name_edit.setFocus()
            return
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802, ANN001
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def info(self) -> CharacterImportInfo:
        style_data = self._recreate_combo.currentData()
        gen_mode, recreate_3d = style_data if isinstance(style_data, tuple) else ("2d", False)
        return CharacterImportInfo(
            name=self._name_edit.text().strip(),
            subtitle=self._subtitle_edit.text().strip() or "自定义导入角色",
            posture=str(self._posture_combo.currentData() or "stand"),
            recreate_3d=bool(recreate_3d),
            anime_style="shinkai",
            generation_mode=str(gen_mode),
        )

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        preview: QPixmap | str | Path | None = None,
        *,
        initial: CharacterImportInfo | None = None,
        title: str = "导入新角色",
        accept_text: str = "生成角色",
    ) -> CharacterImportInfo | None:
        dialog = cls(
            parent,
            preview,
            initial=initial,
            title=title,
            accept_text=accept_text,
        )
        dialog.raise_()
        dialog.activateWindow()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            info = dialog.info()
            if info.name:
                return info
        return None


class CharacterEditDialog(CharacterImportDialog):
    """Edit an existing custom character's metadata or remodel mode."""

    def __init__(
        self,
        parent: QWidget | None = None,
        preview: QPixmap | str | Path | None = None,
        *,
        initial: CharacterImportInfo | None = None,
        title: str = "编辑角色信息",
        accept_text: str = "保存修改",
    ) -> None:
        super().__init__(
            parent,
            preview,
            initial=initial,
            title=title,
            accept_text=accept_text,
            allow_keep_model=True,
        )


ImportCharacterDialog = CharacterImportDialog
EditCharacterDialog = CharacterEditDialog
