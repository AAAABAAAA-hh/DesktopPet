"""Curated open-source CC0 3D VRM & MIT VRMA animation catalog metadata."""

from __future__ import annotations

import json
from pathlib import Path

OPEN_SOURCE_AVATARS_URL = (
    "https://raw.githubusercontent.com/ToxSam/open-source-avatars/main/data/avatars.json"
)

# Curated 100% CC0 open-source 3D VRM anime models (54 humanoid bones + VRMA mocap ready)
CC0_VRM_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "darkness_shibu",
        "name": "暗影汐布",
        "subtitle": "暗黑哥特少女 · 3D",
        "style": "黑紫哥特风 · 魔女/暗系气质 · 54 骨骼",
        "size": "19.5 MB",
        "license": "CC0",
        "accent": "#7C3AED",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Darkness_Shibu.vrm",
    },
    {
        "id": "victoria_rubin",
        "name": "维多利亚",
        "subtitle": "甜美公主 · 3D",
        "style": "金发侧马尾 · 粉白礼服 · 54 骨骼",
        "size": "14.8 MB",
        "license": "CC0",
        "accent": "#EC4899",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Victoria_Rubin.vrm",
    },
    {
        "id": "sakurada_fumiriya",
        "name": "樱田文莉",
        "subtitle": "校园少女 · 3D",
        "style": "元气校服少女 · 清爽二次元 · 54 骨骼",
        "size": "18.4 MB",
        "license": "CC0",
        "accent": "#F472B6",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Sakurada_Fumiriya.vrm",
    },
    {
        "id": "hair_female",
        "name": "长发星语",
        "subtitle": "飘逸长发 · 3D",
        "style": "顺滑长发物理 · 温柔少女 · 54 骨骼",
        "size": "16.7 MB",
        "license": "CC0",
        "accent": "#6366F1",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/HairSample_Female.vrm",
    },
    {
        "id": "sendagaya_shibu",
        "name": "千驮谷汐布",
        "subtitle": "街头潮酷 · 3D",
        "style": "潮流街头穿搭 · 活力少女 · 54 骨骼",
        "size": "16.3 MB",
        "license": "CC0",
        "accent": "#0EA5E9",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Sendagaya_Shibu.vrm",
    },
    {
        "id": "vita",
        "name": "薇塔",
        "subtitle": "酷飒中性 · 3D",
        "style": "帅气利落短发 · 酷飒风格 · 54 骨骼",
        "size": "13.7 MB",
        "license": "CC0",
        "accent": "#10B981",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Vita.vrm",
    },
    {
        "id": "sendagaya_shino",
        "name": "诗乃",
        "subtitle": "经典双马尾 · 3D",
        "style": "VRoid 经典双马尾开源角色 · 54 骨骼",
        "size": "14.4 MB",
        "license": "CC0",
        "accent": "#8B5CF6",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Sendagaya_Shino.vrm",
    },
    {
        "id": "vivi",
        "name": "薇薇",
        "subtitle": "元气短发 · 3D",
        "style": "阳光活泼短发少女 · 54 骨骼",
        "size": "17.3 MB",
        "license": "CC0",
        "accent": "#F59E0B",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/Vivi.vrm",
    },
    {
        "id": "hair_male",
        "name": "青空少年",
        "subtitle": "清爽少年 · 3D",
        "style": "日系清爽男角色 · 54 骨骼",
        "size": "17.6 MB",
        "license": "CC0",
        "accent": "#3B82F6",
        "url": "https://raw.githubusercontent.com/madjin/vrm-samples/master/vroid/beta/HairSample_Male.vrm",
    },
)

# Curated 100% open-source (MIT) VRMA mocap animations ready for 1-click install
ONLINE_VRMA_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "vrma_peace",
        "name": "✌️ 比耶卖萌",
        "desc": "经典二次元剪刀手比耶 + 俏皮歪头（VRMA 动捕）",
        "default_slot": "shy",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_03.vrma",
    },
    {
        "id": "vrma_spin",
        "name": "💃 原地转圈圈",
        "desc": "丝滑优雅的原地旋转舞步，裙摆和长发会跟着飘动",
        "default_slot": "dance",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_05.vrma",
    },
    {
        "id": "vrma_shoot",
        "name": "💘 发射指枪 / 比心",
        "desc": "帅气可爱的向前指枪 / 发射爱心手势",
        "default_slot": "wave",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_04.vrma",
    },
    {
        "id": "vrma_model",
        "name": "✨ 偶像摆拍",
        "desc": "动漫偶像风定格摆拍，气场拉满",
        "default_slot": "bow",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_06.vrma",
    },
    {
        "id": "vrma_squat",
        "name": "🏋️ 活力深蹲",
        "desc": "元气满满的全身健身深蹲动作",
        "default_slot": "stretch",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_07.vrma",
    },
    {
        "id": "vrma_greeting",
        "name": "👋 元气招手问候",
        "desc": "活泼自然的双手/单手打招呼动作",
        "default_slot": "wave",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_02.vrma",
    },
    {
        "id": "vrma_fullbody",
        "name": "🌟 全身展示",
        "desc": "优雅转身展示全身穿搭与细节",
        "default_slot": "dance",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/ARPAHLS/avatar/main/avatar/src/assets/avatars/VRMA/VRMA_01.vrma",
    },
    {
        "id": "vrma_sad",
        "name": "😢 委屈低落",
        "desc": "可怜巴巴低头垂肩的委屈动作",
        "default_slot": "shy",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/tk256ailab/vrm-viewer/main/VRMA/Sad.vrma",
    },
    {
        "id": "vrma_surprised",
        "name": "😲 吓一跳",
        "desc": "生动夸张的受惊后仰反应",
        "default_slot": "jump",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/tk256ailab/vrm-viewer/main/VRMA/Surprised.vrma",
    },
    {
        "id": "vrma_lookaround",
        "name": "👀 好奇四处张望",
        "desc": "左右探头好奇观察桌面的自然待机动作",
        "default_slot": "bow",
        "license": "MIT",
        "url": "https://raw.githubusercontent.com/tk256ailab/vrm-viewer/main/VRMA/LookAround.vrma",
    },
)


def get_cc0_vrm_entry(entry_id: str) -> dict[str, str]:
    for item in CC0_VRM_CATALOG:
        if item["id"] == entry_id:
            return item
    raise ValueError(f"未找到开源 CC0 模型：{entry_id}")


def load_animation_labels(anim_dir: Path) -> dict[str, str]:
    """Read custom display names for overridden animation slots (labels.json)."""

    path = Path(anim_dir) / "labels.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items() if str(v).strip()}
    except Exception:
        pass
    return {}


def save_animation_label(anim_dir: Path, key: str, label: str | None) -> dict[str, str]:
    """Set or clear a custom display name for an animation slot in labels.json."""

    labels = load_animation_labels(anim_dir)
    if label and str(label).strip():
        labels[str(key)] = str(label).strip()
    else:
        labels.pop(str(key), None)
    path = Path(anim_dir) / "labels.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(labels, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return labels
