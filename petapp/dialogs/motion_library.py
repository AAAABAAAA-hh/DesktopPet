"""3D motion library management page and online VRMA motion store dialog."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import cloud_ai, paths
from ..theme import font
from .task_runner import TaskManager

if TYPE_CHECKING:
    from ..manager import PetManager

ANIMATION_SLOTS: tuple[tuple[str, str, str], ...] = (
    ("wave", "👋 挥手打招呼", "goodbye.vrma"),
    ("dance", "💃 跳舞律动", "clapping.vrma"),
    ("jump", "🦘 开心跳跃", "jump.vrma"),
    ("stretch", "🙆 伸懒腰", "sleepy.vrma"),
    ("shy", "😳 害羞卖萌", "blush.vrma"),
    ("bow", "🙇 鞠躬致意", "relax.vrma"),
    ("rage", "💢 暴走生气", "angry.vrma"),
    ("walk", "🚶 走路漫游", ""),
)


class MotionLibraryPage(QWidget):
    """Settings page for previewing, importing, downloading, and resetting 3D animations.

    User overrides are stored strictly under ``paths.USER_ANIMATIONS_DIR``;
    bundled clips under ``paths.BUNDLED_ANIMATIONS_DIR`` are never mutated or deleted.
    """

    def __init__(self, manager: "PetManager", tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._tasks = tasks
        self.setObjectName("settingsPageBody")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(10)

        section = QFrame()
        section.setObjectName("settingsSection")
        inner = QVBoxLayout(section)
        inner.setContentsMargins(18, 15, 18, 16)
        inner.setSpacing(10)

        head_row = QHBoxLayout()
        title = QLabel("🎬 3D 动作库")
        title.setFont(font(13, QFont.Weight.Bold))
        head_row.addWidget(title)
        head_row.addStretch(1)

        store_btn = QPushButton("🌐 在线免费动捕动作库（一键下载）")
        store_btn.setObjectName("primary")
        store_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        store_btn.setToolTip("像选 CC0 模型一样，直接挑喜欢的开源动捕动作一键下载并套用")
        store_btn.clicked.connect(self.open_motion_store)
        head_row.addWidget(store_btn)
        inner.addLayout(head_row)

        tip = QLabel(
            "💡 点右上角「🌐 在线免费动捕动作库」可直接挑选比耶、转圈圈、发射爱心、偶像摆拍等开源真人动捕一键替换，"
            "也可以点每行右侧「📥 本地导入」使用自己的 .fbx / .vrma 文件。自定义覆盖保存在用户数据目录，恢复默认不会删除内置动捕！"
        )
        tip.setObjectName("importTipBanner")
        tip.setFont(font(8.8))
        tip.setWordWrap(True)
        inner.addWidget(tip)

        self.anim_slots = ANIMATION_SLOTS
        self.anim_name_labels: dict[str, QLabel] = {}
        self.anim_status_labels: dict[str, QLabel] = {}
        self.anim_reset_buttons: dict[str, QPushButton] = {}

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1)

        for row_idx, (key, label, _builtin) in enumerate(self.anim_slots):
            name_lbl = QLabel(label)
            name_lbl.setFont(font(9.8, QFont.Weight.DemiBold))
            self.anim_name_labels[key] = name_lbl
            grid.addWidget(name_lbl, row_idx, 0)

            status_lbl = QLabel("")
            status_lbl.setObjectName("muted")
            status_lbl.setFont(font(8.8))
            self.anim_status_labels[key] = status_lbl
            grid.addWidget(status_lbl, row_idx, 1)

            play_btn = QPushButton("▶ 试播")
            play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            play_btn.clicked.connect(lambda _=False, k=key: self.preview_slot(k))
            grid.addWidget(play_btn, row_idx, 2)

            imp_btn = QPushButton("📥 本地导入")
            imp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            imp_btn.clicked.connect(lambda _=False, k=key, lbl=label: self.import_slot(k, lbl))
            grid.addWidget(imp_btn, row_idx, 3)

            rst_btn = QPushButton("↺ 恢复默认")
            rst_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rst_btn.clicked.connect(lambda _=False, k=key: self.reset_slot(k))
            self.anim_reset_buttons[key] = rst_btn
            grid.addWidget(rst_btn, row_idx, 4)

        inner.addLayout(grid)
        self.anim_feedback = QLabel("")
        self.anim_feedback.setObjectName("muted")
        self.anim_feedback.setFont(font(9))
        inner.addWidget(self.anim_feedback)

        self.refresh_slots()
        layout.addWidget(section)
        layout.addStretch(1)

    @staticmethod
    def user_animations_dir() -> Path:
        return paths.ensure_user_animations_dir()

    @staticmethod
    def bundled_animations_dir() -> Path:
        return paths.BUNDLED_ANIMATIONS_DIR

    def refresh_slots(self) -> None:
        user_dir = self.user_animations_dir()
        bundled_dir = self.bundled_animations_dir()
        custom_labels = cloud_ai.load_animation_labels(user_dir)
        for key, default_label, builtin in self.anim_slots:
            custom_fbx = user_dir / f"{key}.fbx"
            custom_vrma = user_dir / f"{key}.vrma"
            has_custom = False
            if custom_fbx.is_file():
                text = f"自定义动捕：{custom_fbx.name}"
                has_custom = True
            elif custom_vrma.is_file():
                text = f"已下载动捕：{custom_vrma.name}"
                has_custom = True
            elif builtin and (bundled_dir / builtin).is_file():
                text = f"内置动捕：{builtin}"
            else:
                text = "默认内置动作"
            display_name = custom_labels.get(key, default_label) if has_custom else default_label
            if key in self.anim_name_labels:
                self.anim_name_labels[key].setText(display_name)
            self.anim_status_labels[key].setText(text)
            self.anim_reset_buttons[key].setEnabled(has_custom)

    def hot_reload_all_3d(self) -> None:
        for win in getattr(self.manager, "windows", ()):
            web3d = getattr(win, "_web3d", None)
            if web3d is not None and hasattr(web3d, "reload_animations"):
                web3d.reload_animations()

    def preview_slot(self, key: str) -> None:
        active = self.manager.active_window
        if active is None:
            self.anim_feedback.setText("当前桌面上没有活跃桌宠，请先召唤一位角色。")
            return
        if key in {"wave", "dance", "stretch", "jump", "shy", "bow"}:
            active.perform_action(key)
        elif key == "rage":
            active.force_rage(manual=True)
        elif key == "walk":
            active._start_walk(duration=3.0)
        else:
            return
        self.anim_feedback.setText(f"已触发动作试播：{key}")

    def import_slot_from_path(self, key: str, label: str, src: Path) -> bool:
        """Install a local ``.fbx`` or ``.vrma`` into ``USER_ANIMATIONS_DIR`` safely."""

        ext = src.suffix.lower()
        if ext not in {".fbx", ".vrma"}:
            QMessageBox.warning(self, "格式不支持", "请选择 .fbx（Mixamo Without Skin）或 .vrma 文件。")
            return False
        if not src.is_file():
            QMessageBox.warning(self, "导入动作失败", f"找不到文件：{src}")
            return False

        user_dir = self.user_animations_dir()
        dest = user_dir / f"{key}{ext}"
        other_ext = ".vrma" if ext == ".fbx" else ".fbx"

        try:
            same_file = dest.exists() and src.resolve() == dest.resolve()
        except OSError:
            same_file = False

        if not same_file:
            tmp_dest = user_dir / f"._{key}{ext}.tmp"
            try:
                shutil.copy2(src, tmp_dest)
                tmp_dest.replace(dest)
            except Exception as exc:
                tmp_dest.unlink(missing_ok=True)
                QMessageBox.warning(self, "导入动作失败", str(exc))
                return False

        # Only remove the alternate extension after the new file is safely in place.
        (user_dir / f"{key}{other_ext}").unlink(missing_ok=True)
        cloud_ai.save_animation_label(user_dir, key, f"🎬 {src.stem[:14]}")
        self.refresh_slots()
        self.hot_reload_all_3d()
        self.anim_feedback.setText(f"已为「{label}」导入动捕 {dest.name}（名称已同步更新），已立即生效！")
        return True

    def import_slot(self, key: str, label: str) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            f"为「{label}」选择 3D 动捕文件",
            "",
            "3D 动捕文件 (*.fbx *.vrma);;所有文件 (*.*)",
        )
        if not path_str:
            return
        self.import_slot_from_path(key, label, Path(path_str))

    def reset_slot(self, key: str) -> None:
        user_dir = self.user_animations_dir()
        for ext in (".fbx", ".vrma"):
            (user_dir / f"{key}{ext}").unlink(missing_ok=True)
        cloud_ai.save_animation_label(user_dir, key, None)
        self.refresh_slots()
        self.hot_reload_all_3d()
        self.anim_feedback.setText(f"已恢复「{key}」为默认动作和默认名称。")

    def open_motion_store(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("桌面宠物 · 在线免费 3D 动捕动作库")
        dlg.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        dlg.setMinimumSize(560, 460)
        dlg.setStyleSheet("QLabel { background: transparent; }")

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        h = QLabel("🌐 免费开源 3D 动捕动作库（一键下载套用）")
        h.setFont(font(14, QFont.Weight.Black))
        h.setStyleSheet("color:#1E2235;")
        lay.addWidget(h)

        sub = QLabel("选中喜欢的开源动捕动作，再选择要套用到哪个按钮，点击下载即可自动安装并立即试播！")
        sub.setObjectName("muted")
        sub.setFont(font(9))
        sub.setWordWrap(True)
        lay.addWidget(sub)

        lst = QListWidget()
        lst.setFont(font(9.8))
        for item in cloud_ai.ONLINE_VRMA_CATALOG:
            lst.addItem(f"{item['name']}  —  {item['desc']}  [{item['license']}]")
        lst.setCurrentRow(0)
        lay.addWidget(lst, 1)

        slot_row = QHBoxLayout()
        slot_lbl = QLabel("套用到动作槽位：")
        slot_lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        slot_combo = QComboBox()
        slot_combo.setFont(font(9.5))
        for key, label, _b in self.anim_slots:
            slot_combo.addItem(label, key)
        slot_row.addWidget(slot_lbl)
        slot_row.addWidget(slot_combo, 1)
        lay.addLayout(slot_row)

        def _sync_default_slot(row: int) -> None:
            if 0 <= row < len(cloud_ai.ONLINE_VRMA_CATALOG):
                def_key = cloud_ai.ONLINE_VRMA_CATALOG[row]["default_slot"]
                idx = slot_combo.findData(def_key)
                if idx >= 0:
                    slot_combo.setCurrentIndex(idx)

        lst.currentRowChanged.connect(_sync_default_slot)
        _sync_default_slot(0)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(dlg.reject)
        ok_btn = QPushButton("下载并立即套用")
        ok_btn.setObjectName("primary")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(dlg.accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        row = lst.currentRow()
        if not (0 <= row < len(cloud_ai.ONLINE_VRMA_CATALOG)):
            return
        entry = cloud_ai.ONLINE_VRMA_CATALOG[row]
        target_key = str(slot_combo.currentData() or entry["default_slot"])
        self.download_online_motion_async(entry["url"], entry["name"], target_key)

    def download_online_motion_async(self, url: str, motion_name: str, target_key: str) -> None:
        user_dir = self.user_animations_dir()
        dest = user_dir / f"{target_key}.vrma"

        progress = QProgressDialog(f"正在下载开源动捕「{motion_name}」…", None, 0, 0, self)
        progress.setWindowTitle("下载动作中")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumWidth(340)
        progress.setCancelButton(None)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()

        def _work(_progress, _is_cancelled) -> Path:
            return cloud_ai.download_vrma_from_url(url, dest, label=motion_name)

        def _on_done(ok: bool, _result: object, err: str) -> None:
            progress.close()
            progress.deleteLater()
            if not ok:
                msg = f"下载动捕失败：{err}"
                self.anim_feedback.setText(msg)
                QMessageBox.warning(self, "下载失败", msg)
                return
            (user_dir / f"{target_key}.fbx").unlink(missing_ok=True)
            cloud_ai.save_animation_label(user_dir, target_key, motion_name)
            self.refresh_slots()
            self.hot_reload_all_3d()
            self.anim_feedback.setText(
                f"已将「{motion_name}」套用到 {target_key}（名称已同步更新），正在为你演示！"
            )
            QTimer.singleShot(450, lambda k=target_key: self.preview_slot(k))

        self._tasks.run(_work, on_done=_on_done)
