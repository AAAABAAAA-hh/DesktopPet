"""Modular settings cards & page builders extracted from ``settings.py`` to keep UI panels maintainable."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import ai_chat, live2d
from ..profile import AFFECTION_ACCESSORIES
from ..theme import font

if TYPE_CHECKING:
    from ..config import Settings

RENDER_QUALITY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "✨ 智能自适应（单宠超清 · 多宠/软渲染自动省电）"),
    ("ultra", "💎 极致超清（2× 超采样 · 60fps）"),
    ("balanced", "⚖️ 均衡流畅（1.5× 采样 · 兼顾画质与续航）"),
    ("eco", "🍃 轻快省电（低 GPU 占用 · 笔记本续航优先）"),
)


@dataclass
class SystemExperienceWidgets:
    """Handles to the v3.2/v4.0 system experience controls for signal wiring."""

    card: QFrame
    fullscreen_dnd_check: QCheckBox
    hotkeys_check: QCheckBox
    typing_check: QCheckBox
    edge_peek_check: QCheckBox
    quality_combo: QComboBox


@dataclass
class MotionTuningWidgets:
    """Handles to the v4.1 head / spine / wind physics sliders & Live2D runtime controls."""

    card: QFrame
    head_slider: QSlider
    head_value: QLabel
    spine_slider: QSlider
    spine_value: QLabel
    wind_slider: QSlider
    wind_value: QLabel
    reset_btn: QPushButton
    live2d_status_lbl: QLabel
    live2d_download_btn: QPushButton


@dataclass
class AffectionCardWidgets:
    """Handles to the unlocked 3D outfit/accessory wardrobe & cross-version companionship profile."""

    card: QFrame
    detail_label: QLabel
    outfit_combo: QComboBox
    exclusive_label: QLabel
    exclusive_grid: QGridLayout
    exclusive_checks: dict[str, QCheckBox]
    accessory_checks: dict[str, QCheckBox]
    export_btn: QPushButton
    import_btn: QPushButton
    status_label: QLabel


def build_system_experience_card(settings: "Settings") -> SystemExperienceWidgets:
    """Build the Fullscreen DND, Global Hotkeys, and 3D Render Quality card."""

    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)

    title = QLabel("🛡️ 免打扰、快捷键与 3D 画质")
    title.setFont(font(10.5, QFont.Weight.Bold))
    layout.addWidget(title)

    dnd_check = QCheckBox("全屏游戏 / 看视频 / 演示时自动隐身免打扰（推荐）")
    dnd_check.setFont(font(9.5))
    dnd_check.setChecked(settings.fullscreen_dnd_enabled)
    dnd_check.setToolTip("检测到全屏应用时自动静默隐藏并暂停 WebGL 渲染，退出全屏立即恢复。")
    layout.addWidget(dnd_check)

    hotkeys_check = QCheckBox("启用全局快捷键：Ctrl+Alt+H 老板键隐身/恢复 · Ctrl+Alt+K 快捷聊天")
    hotkeys_check.setFont(font(9.5))
    hotkeys_check.setChecked(settings.global_hotkeys_enabled)
    hotkeys_check.setToolTip("在任何窗口下都可以秒速隐藏桌宠或呼出对话与待办窗口。")
    layout.addWidget(hotkeys_check)

    typing_check = QCheckBox("⌨️ 打字陪敲实时伴奏（仅检测匿名敲击节奏，绝不记录输入内容）")
    typing_check.setFont(font(9.5))
    typing_check.setChecked(settings.typing_companion_enabled)
    typing_check.setToolTip("写代码或打字时桌宠跟着节拍同步拍手/敲字陪伴，高速打字触发鼓励火花。")
    layout.addWidget(typing_check)

    edge_peek_check = QCheckBox("👀 屏幕左右边缘「探头偷看」交互（拖至屏边松手吸附）")
    edge_peek_check.setFont(font(9.5))
    edge_peek_check.setChecked(settings.edge_peek_enabled)
    edge_peek_check.setToolTip("把桌宠拖到屏幕最左或最右边缘松手，它会扒着屏边好奇探头张望。")
    layout.addWidget(edge_peek_check)

    q_row = QHBoxLayout()
    q_row.setSpacing(8)
    q_lbl = QLabel("3D 渲染画质：")
    q_lbl.setFont(font(9.4))
    q_combo = QComboBox()
    q_combo.setFont(font(9.3))
    cur_idx = 0
    for idx, (key, label) in enumerate(RENDER_QUALITY_OPTIONS):
        q_combo.addItem(label, key)
        if key == settings.render_quality:
            cur_idx = idx
    q_combo.setCurrentIndex(cur_idx)
    q_row.addWidget(q_lbl)
    q_row.addWidget(q_combo, 1)
    layout.addLayout(q_row)

    return SystemExperienceWidgets(
        card=card,
        fullscreen_dnd_check=dnd_check,
        hotkeys_check=hotkeys_check,
        typing_check=typing_check,
        edge_peek_check=edge_peek_check,
        quality_combo=q_combo,
    )


def build_motion_tuning_card(settings: "Settings") -> MotionTuningWidgets:
    """Build fine-grained Head Tracking / Spine Sway / Hair Wind sliders + Live2D runtime status."""

    card = QFrame()
    card.setObjectName("settingsSection")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(8)

    header = QHBoxLayout()
    title = QLabel("🎛️ 头 / 脊柱 / 风力物理微调与 Live2D 运行时")
    title.setFont(font(11.0, QFont.Weight.Bold))
    header.addWidget(title)
    header.addStretch(1)
    reset_btn = QPushButton("↺ 恢复默认")
    reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    header.addWidget(reset_btn)
    layout.addLayout(header)

    hint = QLabel(
        "实时生效于 VRM 3D、Live2D（.model3.json）、GLB 与 2.5D 全部渲染引擎，拖动即可微调转头灵动度、身体起伏与发丝/裙摆微风。"
    )
    hint.setObjectName("muted")
    hint.setFont(font(8.8))
    hint.setWordWrap(True)
    layout.addWidget(hint)

    grid = QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    grid.setColumnStretch(1, 1)

    def _slider_row(row_idx: int, label_text: str, lo: int, hi: int, val: int, tip: str) -> tuple[QSlider, QLabel]:
        lbl = QLabel(label_text)
        lbl.setFont(font(9.4, QFont.Weight.DemiBold))
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setSingleStep(5)
        sl.setPageStep(10)
        sl.setValue(max(lo, min(hi, val)))
        sl.setToolTip(tip)
        val_lbl = QLabel(f"{sl.value()}%")
        val_lbl.setFont(font(9.2, QFont.Weight.DemiBold))
        val_lbl.setMinimumWidth(46)
        grid.addWidget(lbl, row_idx, 0)
        grid.addWidget(sl, row_idx, 1)
        grid.addWidget(val_lbl, row_idx, 2)
        return sl, val_lbl

    head_slider, head_val = _slider_row(
        0,
        "👀 头部追踪灵敏度",
        0,
        200,
        int(round(float(getattr(settings, "head_track_gain", 1.0)) * 100)),
        "控制鼠标注视转头与点头的跟随幅度（0% 关闭转头，100% 默认，200% 更灵动）",
    )
    spine_slider, spine_val = _slider_row(
        1,
        "💃 脊柱 / 身体联动",
        0,
        200,
        int(round(float(getattr(settings, "spine_sway_gain", 1.0)) * 100)),
        "控制待机呼吸起伏、身体跟随与走路/听歌摆动幅度",
    )
    wind_slider, wind_val = _slider_row(
        2,
        "🍃 发丝 / 裙摆风力",
        0,
        250,
        int(round(float(getattr(settings, "wind_strength", 1.0)) * 100)),
        "控制 VRM SpringBone 与 Live2D physics3 的微风与拖拽飘动强度",
    )
    layout.addLayout(grid)

    divider = QFrame()
    divider.setObjectName("settingsDivider")
    divider.setFrameShape(QFrame.Shape.HLine)
    layout.addWidget(divider)

    l2d_row = QHBoxLayout()
    l2d_row.setSpacing(8)
    has_core = live2d.cubism_core_installed()
    l2d_status = QLabel(
        "✅ Live2D Cubism Core 运行时已就绪（可直接导入 .model3.json / .zip 模型）"
        if has_core
        else "🎭 支持导入 Live2D (.model3.json / .zip)；安装官方 Cubism Core 可解锁完整网格与物理渲染"
    )
    l2d_status.setObjectName("muted")
    l2d_status.setFont(font(8.8))
    l2d_status.setWordWrap(True)
    l2d_btn = QPushButton("🔄 重新拉取 Live2D 运行时" if has_core else "📥 一键安装 Live2D 运行时")
    l2d_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    l2d_row.addWidget(l2d_status, 1)
    l2d_row.addWidget(l2d_btn)
    layout.addLayout(l2d_row)

    return MotionTuningWidgets(
        card=card,
        head_slider=head_slider,
        head_value=head_val,
        spine_slider=spine_slider,
        spine_value=spine_val,
        wind_slider=wind_slider,
        wind_value=wind_val,
        reset_btn=reset_btn,
        live2d_status_lbl=l2d_status,
        live2d_download_btn=l2d_btn,
    )


def build_affection_card(profile_path: Path) -> AffectionCardWidgets:
    """Build the unlocked 3D outfit & exclusive/universal accessory wardrobe + profile sync card."""

    card = QFrame()
    card.setObjectName("settingsSection")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(18, 14, 18, 14)
    lay.setSpacing(8)

    title = QLabel("👗 角色换装、3D 精雕饰品与陪伴档案")
    title.setFont(font(11.5, QFont.Weight.Bold))
    lay.addWidget(title)

    # 1. Instant multi-outfit switcher (no affection lock!)
    outfit_row = QHBoxLayout()
    outfit_row.setSpacing(8)
    outfit_lbl = QLabel("👗 当前桌宠服装：")
    outfit_lbl.setFont(font(9.4, QFont.Weight.DemiBold))
    outfit_combo = QComboBox()
    outfit_combo.setFont(font(9.3))
    outfit_row.addWidget(outfit_lbl)
    outfit_row.addWidget(outfit_combo, 1)
    lay.addLayout(outfit_row)

    # 2. Dynamic character-exclusive Blender 3D accessories (populated per active character)
    excl_lbl = QLabel("🌟 角色专属 3D 饰品（即刻穿戴，无需刷好感）：")
    excl_lbl.setFont(font(9.2, QFont.Weight.DemiBold))
    lay.addWidget(excl_lbl)

    excl_grid = QGridLayout()
    excl_grid.setHorizontalSpacing(14)
    excl_grid.setVerticalSpacing(6)
    lay.addLayout(excl_grid)

    # 3. Universal sculpted Blender 3D accessories (all unlocked immediately!)
    wardrobe_lbl = QLabel("🎀 通用 3D 精雕饰品（全角色免解锁穿戴，右键菜单也可一键切换）：")
    wardrobe_lbl.setFont(font(9.2, QFont.Weight.DemiBold))
    lay.addWidget(wardrobe_lbl)

    acc_grid = QGridLayout()
    acc_grid.setHorizontalSpacing(14)
    acc_grid.setVerticalSpacing(6)
    acc_checks: dict[str, QCheckBox] = {}
    for idx, item in enumerate(AFFECTION_ACCESSORIES):
        chk = QCheckBox(item.label)
        chk.setFont(font(9.2))
        chk.setToolTip(item.description)
        row, col = divmod(idx, 2)
        acc_grid.addWidget(chk, row, col)
        acc_checks[item.id] = chk
    lay.addLayout(acc_grid)

    divider = QFrame()
    divider.setObjectName("settingsDivider")
    divider.setFrameShape(QFrame.Shape.HLine)
    lay.addWidget(divider)

    detail_lbl = QLabel("")
    detail_lbl.setFont(font(9.3, QFont.Weight.DemiBold))
    detail_lbl.setWordWrap(True)
    lay.addWidget(detail_lbl)

    sync_hint = QLabel(
        f"档案位置：{profile_path}\n"
        "服装搭配、饰品穿戴与陪伴记录统一存于用户目录，跨版本升级自动保留不丢档。"
    )
    sync_hint.setObjectName("muted")
    sync_hint.setFont(font(8.8))
    sync_hint.setWordWrap(True)
    lay.addWidget(sync_hint)

    btns = QHBoxLayout()
    btns.setSpacing(8)
    export_btn = QPushButton("📤 导出陪伴档案…")
    import_btn = QPushButton("📥 导入并无损合并…")
    status_lbl = QLabel("")
    status_lbl.setObjectName("muted")
    status_lbl.setFont(font(9))
    btns.addWidget(export_btn)
    btns.addWidget(import_btn)
    btns.addWidget(status_lbl, 1)
    lay.addLayout(btns)

    return AffectionCardWidgets(
        card=card,
        detail_label=detail_lbl,
        outfit_combo=outfit_combo,
        exclusive_label=excl_lbl,
        exclusive_grid=excl_grid,
        exclusive_checks={},
        accessory_checks=acc_checks,
        export_btn=export_btn,
        import_btn=import_btn,
        status_label=status_lbl,
    )


@dataclass
class AIConfigPageWidgets:
    """Handles to the Cloud 3D, Image, Chat API & local Blender config page."""

    page: QWidget
    tripo_key_edit: QLineEdit
    hf_token_edit: QLineEdit
    img_base_edit: QLineEdit
    img_key_edit: QLineEdit
    img_model_edit: QLineEdit
    chat_base_edit: QLineEdit
    chat_key_edit: QLineEdit
    chat_model_edit: QLineEdit
    chat_preset_combo: QComboBox
    test_chat_btn: QPushButton
    save_btn: QPushButton
    save_status_lbl: QLabel
    blender_rig_check: QCheckBox
    blender_status_lbl: QLabel
    blender_redetect_btn: QPushButton


def make_secret_line_edit(initial: str, placeholder: str) -> QLineEdit:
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


def build_ai_config_page(
    settings: "Settings",
    *,
    on_open_url: Callable[[str], object],
) -> AIConfigPageWidgets:
    """Build the Cloud 3D, Image, Chat API & local Blender config page."""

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
        "💡 这里全部可以留空不填！内置 3D 角色、直接导入 .vrm / .glb / Live2D 以及本地 2D 立绘导入"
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

    def _add_row(r: int, label_text: str, widget: QWidget) -> None:
        lbl = QLabel(label_text)
        lbl.setFont(font(9.5, QFont.Weight.DemiBold))
        form.addWidget(lbl, r, 0)
        form.addWidget(widget, r, 1)

    tripo_edit = make_secret_line_edit(settings.tripo_api_key, "tsk_... （用于单图直出3D .glb 模型）")
    _add_row(0, "Tripo3D API Key", tripo_edit)

    hf_edit = make_secret_line_edit(
        settings.hf_token, "hf_... （可选，免费账号即可将混元 3D 云端额度提升 5 倍）"
    )
    _add_row(1, "HuggingFace Token", hf_edit)

    img_base_edit = QLineEdit(settings.image_api_base)
    img_base_edit.setPlaceholderText("https://api.siliconflow.cn/v1")
    _add_row(2, "生图 API 地址", img_base_edit)

    img_key_edit = make_secret_line_edit(
        settings.image_api_key, "sk-... （硅基流动 SiliconFlow 或 OpenAI 兼容 Key）"
    )
    _add_row(3, "生图 API Key", img_key_edit)

    img_model_edit = QLineEdit(settings.image_api_model)
    img_model_edit.setPlaceholderText("Kwai-Kolors/Kolors 或 black-forest-labs/FLUX.1-dev")
    _add_row(4, "生图模型名称", img_model_edit)

    chat_base_edit = QLineEdit(settings.chat_api_base)
    chat_base_edit.setPlaceholderText("https://api.siliconflow.cn/v1 或 http://localhost:11434/v1")
    _add_row(5, "💬 对话 API 地址", chat_base_edit)

    chat_key_edit = make_secret_line_edit(
        settings.chat_api_key, "sk-... （OpenAI / DeepSeek / 硅基流动 Key；本机 Ollama 可留空）"
    )
    _add_row(6, "💬 对话 API Key", chat_key_edit)

    chat_model_edit = QLineEdit(settings.chat_api_model)
    chat_model_edit.setPlaceholderText("Qwen/Qwen2.5-7B-Instruct / deepseek-chat / qwen2.5:7b")
    _add_row(7, "💬 对话模型名称", chat_model_edit)
    inner.addLayout(form)

    btn_row = QHBoxLayout()
    btn_row.setSpacing(8)
    save_ai = QPushButton("保存接口配置")
    save_ai.setObjectName("primary")
    preset_combo = QComboBox()
    preset_combo.setFont(font(9))
    preset_combo.addItem("⚡ 一键填入常用对话预设…", "")
    for pid, plabel, _pbase, _pmodel in ai_chat.CHAT_API_PRESETS:
        preset_combo.addItem(plabel, pid)
    test_chat_btn = QPushButton("🔌 测试对话连接")
    btn_row.addWidget(save_ai)
    btn_row.addWidget(preset_combo)
    btn_row.addWidget(test_chat_btn)
    btn_row.addStretch(1)
    inner.addLayout(btn_row)

    save_status = QLabel("")
    save_status.setObjectName("muted")
    save_status.setFont(font(9))
    save_status.setWordWrap(True)
    inner.addWidget(save_status)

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
    hunyuan_btn.clicked.connect(lambda: on_open_url("https://3d.hunyuan.tencent.com/"))
    tripo_btn = QPushButton("🌐 打开 Tripo3D 官网（免费生成 .glb）")
    tripo_btn.clicked.connect(lambda: on_open_url("https://www.tripo3d.ai/"))
    web_row.addWidget(hunyuan_btn)
    web_row.addWidget(tripo_btn)
    web_row.addStretch(1)
    inner.addLayout(web_row)

    divider_bl = QFrame()
    divider_bl.setObjectName("settingsDivider")
    divider_bl.setFrameShape(QFrame.Shape.HLine)
    inner.addWidget(divider_bl)

    bl_title = QLabel("🎨 本机 Blender 工业级蒙皮与网格优化（免费可选）")
    bl_title.setFont(font(10.5, QFont.Weight.DemiBold))
    inner.addWidget(bl_title)

    bl_check = QCheckBox(
        "优先使用本机 Blender 执行热图自动骨骼蒙皮与网格法线优化（未安装时自动无缝回退内置引擎）"
    )
    bl_check.setFont(font(9.2))
    bl_check.setChecked(bool(getattr(settings, "use_blender_rig", True)))
    inner.addWidget(bl_check)

    bl_row = QHBoxLayout()
    bl_row.setSpacing(8)
    bl_status = QLabel("")
    bl_status.setObjectName("muted")
    bl_status.setFont(font(8.8))
    bl_status.setWordWrap(True)
    bl_row.addWidget(bl_status, 1)
    bl_redetect = QPushButton("🔄 重新检测 Blender")
    bl_redetect.setCursor(Qt.CursorShape.PointingHandCursor)
    bl_row.addWidget(bl_redetect)
    inner.addLayout(bl_row)

    layout.addWidget(section)
    layout.addStretch(1)

    return AIConfigPageWidgets(
        page=page,
        tripo_key_edit=tripo_edit,
        hf_token_edit=hf_edit,
        img_base_edit=img_base_edit,
        img_key_edit=img_key_edit,
        img_model_edit=img_model_edit,
        chat_base_edit=chat_base_edit,
        chat_key_edit=chat_key_edit,
        chat_model_edit=chat_model_edit,
        chat_preset_combo=preset_combo,
        test_chat_btn=test_chat_btn,
        save_btn=save_ai,
        save_status_lbl=save_status,
        blender_rig_check=bl_check,
        blender_status_lbl=bl_status,
        blender_redetect_btn=bl_redetect,
    )


def build_about_page(version: str, on_open_folder: Callable[[], None]) -> QWidget:
    """Build the About & Data storage settings page."""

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
        f"桌面宠物 Deskling v{version}\n"
        "核心桌宠交互、本地 2D/VRM/GLB/Live2D 渲染与状态监听均在本机离线运行；\n"
        "仅当你主动使用在线模型/动作库、安装 Live2D 运行时、首次本地 AI 动漫化下载开源权重，或启用云端 3D/重绘接口时才会发起 HTTPS 网络请求。"
    )
    about.setObjectName("muted")
    about.setFont(font(9.5))
    about.setWordWrap(True)
    inner.addWidget(about)

    import_hint = QLabel(
        "导入的新角色会写到 characters/ 下（exe 版为 %APPDATA%\\Deskling\\characters\\）；\n"
        "自定义动作覆盖保存在 data/animations/（exe 版为 %APPDATA%\\Deskling\\animations\\），不会修改内置资源。\n"
        "多宠渲染共享单一 QWebEngineProfile 内存缓存池，显著降低同时召唤多只桌宠的显存与内存占用。"
    )
    import_hint.setObjectName("muted")
    import_hint.setFont(font(9))
    import_hint.setWordWrap(True)
    inner.addWidget(import_hint)

    folder = QPushButton("打开人物素材文件夹")
    folder.clicked.connect(on_open_folder)
    inner.addWidget(folder, 0, Qt.AlignmentFlag.AlignLeft)

    layout.addWidget(section)
    layout.addStretch(1)
    return page
