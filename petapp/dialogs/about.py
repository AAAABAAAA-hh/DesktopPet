"""Usage guide and About dialog."""

from __future__ import annotations

import re
import webbrowser
from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from .. import __version__, net
from ..theme import MUTED, PAPER, font
from .task_runner import TaskManager

RELEASE_API_URL = "https://api.github.com/repos/AAAABAAAA-hh/DesktopPet/releases/latest"
RELEASE_PAGE_URL = "https://github.com/AAAABAAAA-hh/DesktopPet/releases/latest"


def parse_version_tuple(raw: str) -> tuple[int, ...]:
    """Extract numeric semver components from strings like ``v3.2.0``."""

    parts = [int(x) for x in re.findall(r"\d+", str(raw or ""))]
    return tuple(parts) if parts else (0,)


def check_latest_release(current_version: str = __version__, timeout: float = 8.0) -> tuple[bool, str, str]:
    """Query GitHub Releases API once on user request.

    Returns ``(has_update, message, release_url)``.
    """

    try:
        data = net.fetch_json(
            RELEASE_API_URL,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"Deskling/{current_version}"},
            timeout=timeout,
        )
        if not isinstance(data, dict):
            return False, "未能解析版本信息，请稍后重试。", RELEASE_PAGE_URL
        tag = str(data.get("tag_name") or "").strip()
        url = str(data.get("html_url") or RELEASE_PAGE_URL).strip() or RELEASE_PAGE_URL
        if not tag:
            return False, f"当前已是 v{current_version}。", url
        if parse_version_tuple(tag) > parse_version_tuple(current_version):
            return True, f"发现新版本 {tag}（当前 v{current_version}）！是否打开下载页？", url
        return False, f"当前 v{current_version} 已是最新版本（最新 {tag}）。", url
    except Exception as exc:
        return False, f"检查更新失败：{str(exc)[:80]}", RELEASE_PAGE_URL

ABOUT_HTML = """
<div style="color:#3B3340">
  <div style="font-size:12pt; line-height:1.55">
    一个会趴在桌面右下角、可以拎起来、可以投喂、还能停靠在应用窗口顶部的 3D 桌面宠物。
  </div>
  <div style="height:8px"></div>
  <div style="font-weight:600; font-size:10.5pt">怎么玩</div>
  <ul style="margin-top:4px; margin-bottom:6px; line-height:1.55">
    <li><b>左键</b>：点一下会 Q 弹一下；按住拖动时会有自然的垂坠摆动物理，松手自由落体，轻放可停靠到其他窗口顶部。</li>
    <li><b>连击</b>：0.9 秒内连点 3 下，会冒出跳动的 💢、气到脸红并甩出暴走台词。</li>
    <li><b>滚轮</b>：在脑袋上滚一滚，摸头降火气。</li>
    <li><b>右键</b>：投喂、表演动作（挥手/跳舞/伸懒腰/跳跃/害羞/鞠躬）、更换/召唤人物模型、⚙️ 偏好设置、睡觉、学习，或者收起至托盘。</li>
    <li><b>拖文件</b>：把任意本地文件丢到它身上，可能会被吃掉，也可能会被吐出来。</li>
    <li><b>待机</b>：会轻轻呼吸、眨眼，偶尔自己晃两下或四处张望。</li>
    <li><b>托盘</b>：召唤更多伙伴、全员开饭、显示/隐藏桌宠和切换恶作剧模式。</li>
  </ul>
  <div style="font-weight:600; font-size:10.5pt">整蛊开关与隐私说明</div>
  <div style="line-height:1.55">
    「恶作剧模式」<b>默认关闭</b>；开启后，生气值满格会触发大头遮挡、桌面便签和短暂抢鼠标（按 <b>Esc</b> 可立刻中断）。
    状态监听仅在本机读取前台窗口的程序名和标题，不会上传任何数据；仅在你主动使用在线模型/动作库或云端生图/3D 接口时才会联网。
  </div>
  <div style="height:8px"></div>
  <div style="font-weight:600; font-size:10.5pt">换成你喜欢的角色</div>
  <div style="line-height:1.55">
    ⚙️ 偏好设置 →「人物模型」→「➕ 导入新角色」，支持直接导入 <b>.vrm</b> 3D 模型（推荐用免费 VRoid Studio 捏人导出，完整支持 54 骨骼动捕），
    也可以上传任意二次元立绘或照片生成 2.5D 可动角色。<br>
    也可以手动把角色放进 <b>characters/角色名/</b>；托盘菜单里能打开素材文件夹。
    设置里的「显示大小」支持 <b>20% ~ 200%</b>，默认 40%，能缩成桌角小挂件。
  </div>
</div>
"""


class AboutDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        open_folder_callback: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("桌面宠物 Deskling · 使用说明")
        self.setMinimumWidth(590)
        self.setStyleSheet(
            f"QDialog {{ background: {PAPER}; }}"
            f"QLabel {{ background: transparent; }}"
        )
        self._open_folder = open_folder_callback
        self._tasks = TaskManager()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(13)

        top = QHBoxLayout()
        icon = QLabel()
        icon.setFixedSize(78, 78)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        title = QLabel("桌面宠物")
        title.setFont(font(24, QFont.Weight.Black))
        title.setStyleSheet("color:#3B3340;")
        subtitle = QLabel("Deskling · 3D 二次元桌面宠物")
        subtitle.setFont(font(10))
        subtitle.setStyleSheet(f"color:{MUTED};")
        text.addWidget(title)
        text.addWidget(subtitle)
        text.addStretch(1)
        top.addLayout(text, 1)
        version = QLabel(f"v{__version__}")
        version.setStyleSheet(f"color:{MUTED}; font-size:9pt;")
        version.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        top.addWidget(version, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        body = QLabel(ABOUT_HTML)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setWordWrap(True)
        body.setOpenExternalLinks(False)
        body.setFont(font(10))
        body.setStyleSheet("color:#4B4149;")
        layout.addWidget(body, 1)

        buttons = QHBoxLayout()
        folder_button = QPushButton("打开角色素材文件夹")
        folder_button.clicked.connect(self._on_open_folder)
        self._update_btn = QPushButton("🔄 检查新版本")
        self._update_btn.setToolTip("仅在点击时查询一次 GitHub Releases 最新版本，不会后台静默联网。")
        self._update_btn.clicked.connect(self._on_check_update)
        close_button = QPushButton("知道了")
        close_button.setObjectName("primary")
        close_button.clicked.connect(self.accept)
        buttons.addWidget(folder_button)
        buttons.addWidget(self._update_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self._icon_label = icon

    def set_avatar(self, pixmap: QPixmap) -> None:
        if not pixmap.isNull():
            self._icon_label.setPixmap(
                pixmap.scaled(
                    78,
                    78,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def _on_open_folder(self) -> None:
        if self._open_folder is not None:
            self._open_folder()
        self.accept()

    def _on_check_update(self) -> None:
        self._update_btn.setEnabled(False)
        self._update_btn.setText("正在检查…")

        def _work(_progress, _cancelled) -> tuple[bool, str, str]:
            return check_latest_release(__version__)

        def _done(ok: bool, result: object, err: str) -> None:
            self._update_btn.setEnabled(True)
            self._update_btn.setText("🔄 检查新版本")
            if ok and isinstance(result, tuple) and len(result) == 3:
                has_update, msg, url = result
                if has_update:
                    ans = QMessageBox.question(
                        self,
                        "发现新版本",
                        msg,
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    if ans == QMessageBox.StandardButton.Yes:
                        webbrowser.open(url)
                else:
                    QMessageBox.information(self, "检查更新", msg)
            else:
                QMessageBox.information(self, "检查更新", f"检查失败：{err}")

        self._tasks.run(_work, on_done=_done)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._tasks.cancel_all(wait_ms=1000)
        super().closeEvent(event)
