"""Lightweight AI companion chat engine with natural-language pet control.

Supports:
- OpenAI-compatible cloud APIs (SiliconFlow free tier, Zhipu GLM-4-Flash, DeepSeek, etc.)
- Zero-cost local Ollama (``http://localhost:11434/v1``)
- Offline smart companion fallback + natural-language command execution even without any API key
- Short/long output splitting: full answers stay readable in the chat dialog while the
  overhead speech bubble & neural TTS stay concise (<= 56 chars, never reads a wall of text).
"""

from __future__ import annotations

import json
import logging
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import net

if TYPE_CHECKING:
    from .config import CharacterConfig, Settings
    from .profile import CharacterProgress

log = logging.getLogger(__name__)

_TAG_MOOD_RE = re.compile(r"\[mood\s*:\s*([a-zA-Z_]+)\]", re.IGNORECASE)
_TAG_ACT_RE = re.compile(r"\[action\s*:\s*([a-zA-Z_]+)\]", re.IGNORECASE)
_TAG_CMD_RE = re.compile(r"\[cmd\s*:\s*([^\]]+)\]", re.IGNORECASE)
_TAG_MEM_RE = re.compile(r"\[mem\s*:\s*([^\]]+)\]", re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.IGNORECASE | re.DOTALL)

_VALID_MOODS = frozenset({"normal", "happy", "angry", "sad", "surprised", "smug"})
_VALID_ACTIONS = frozenset(
    {
        "wave",
        "dance",
        "stretch",
        "jump",
        "shy",
        "bow",
        "heart_pose",
        "spin_twirl",
        "cheer_victory",
        "starlight_encore",
        "star_cheer",
        "tail_fluff",
        "cloud_daydream",
        "pout_cute",
        "star_magic",
        "eat_rice",
        "deep_think",
        "fish_slacking",
        "whale_tsundere",
        "broom_ride",
        "magic_cast",
        "hat_bow",
        "tea_sip",
        "knead",
        "yarn_play",
        "groom",
        "box_nap",
        "beckon",
        "sing",
        "idol_dance",
        "greet",
        "baozi",
    }
)

#: One-click chat API presets shown in Settings -> AI interface & Chat quick-switcher.
CHAT_API_PRESETS: tuple[tuple[str, str, str, str], ...] = (
    (
        "deepseek",
        "🐋 DeepSeek-V3（deepseek-chat · 高情商高性价比）",
        "https://api.deepseek.com/v1",
        "deepseek-chat",
    ),
    (
        "deepseek_r1",
        "🧠 DeepSeek-R1 深度思考（deepseek-reasoner · 思维链）",
        "https://api.deepseek.com/v1",
        "deepseek-reasoner",
    ),
    (
        "siliconflow",
        "🎁 硅基流动（Qwen2.5-7B 免费 + 免费语音识别）",
        "https://api.siliconflow.cn/v1",
        "Qwen/Qwen2.5-7B-Instruct",
    ),
    (
        "siliconflow_ds",
        "🐋 硅基流动 DeepSeek-V3（兼容语音识别）",
        "https://api.siliconflow.cn/v1",
        "deepseek-ai/DeepSeek-V3",
    ),
    (
        "siliconflow_vl",
        "👁️ 硅基流动视觉（Qwen2.5-VL-72B 看屏幕 + 语音）",
        "https://api.siliconflow.cn/v1",
        "Qwen/Qwen2.5-VL-72B-Instruct",
    ),
    (
        "zhipu",
        "🎁 智谱清言（GLM-4-Flash 免费）",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-4-flash",
    ),
    (
        "zhipu_vl",
        "👁️ 智谱免费视觉（GLM-4V-Flash 看屏幕）",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-4v-flash",
    ),
    (
        "ollama",
        "🦙 本机离线 Ollama（免 Key · 支持 DeepSeek-R1/Qwen）",
        "http://localhost:11434/v1",
        "qwen2.5:7b",
    ),
)


@dataclass(frozen=True)
class ChatCommand:
    """Actionable desktop-pet command extracted from user intent or LLM tags."""

    kind: str  # pomodoro | stop_pomodoro | remind | action | sleep | wake | summon | feed | outfit | accessory | memory_add | todo_add | todo_list | remind_list
    value: float = 0.0  # minutes for pomodoro, seconds for remind, 1.0/0.0 for accessory equip/unequip
    target: str = ""  # action name / character name / food keyword / outfit keyword / accessory keyword / reminder text


@dataclass(frozen=True)
class ChatReply:
    """Structured pet chat reply driving chat log, bubble, expression, action, and TTS."""

    text: str
    mood: str = "happy"
    action: str = ""
    from_llm: bool = False
    spoken_text: str = ""
    command: ChatCommand | None = None
    error_hint: str = ""
    reasoning: str = ""
    memory_fact: str = ""

    @property
    def bubble_text(self) -> str:
        """Concise 1-2 sentence text used for the overhead bubble and TTS voice."""

        return self.spoken_text or summarize_for_speech(self.text)


def summarize_for_speech(text: str, max_chars: int = 56) -> str:
    """Condense a potentially long AI answer into a crisp 1-2 sentence bubble/TTS line."""

    cleaned = re.sub(r"[#*`>\-\[\]]+", "", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    # Prefer cutting cleanly at the first sentence boundary within max_chars
    for sep in ("。", "！", "？", "!", "?", "；", ";"):
        pos = cleaned.find(sep)
        if 8 <= pos < max_chars:
            return cleaned[: pos + 1].strip()
    return cleaned[: max_chars - 1].rstrip("，,、 ") + "…"


_REMIND_RE = re.compile(
    r"(\d+)\s*(秒钟?|分钟?|小时)\s*后?\s*(?:提醒我?|叫我|喊我|通知我)?\s*(.*)"
)
_POMO_MIN_RE = re.compile(r"(\d+)\s*(?:分钟?|min)")
_SUMMON_RE = re.compile(r"(?:召唤|叫|把|请)\s*([\u4e00-\u9fa5A-Za-z0-9_]{1,8}?)\s*(?:出来|过来|上线|叫出来)")
_TODO_ADD_RE = re.compile(r"(?:添加待办|新增待办|记个待办|记一下待办|待办|记一下|备忘)[：:\s]*(.+)")
_MEMORY_ADD_RE = re.compile(r"(?:请你)?记住[：:\s,，]*(.+)")
_OUTFIT_RE = re.compile(r"(?:换上|穿上|换套|换身|切换服装|换装|换衣服)\s*([\u4e00-\u9fa5A-Za-z0-9_]*)")
_ACCESSORY_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("猫耳", "cat_ears"),
    ("墨镜", "sunglasses"),
    ("皇冠", "crown"),
    ("光环", "star_halo"),
    ("贝雷帽", "star_beret"),
    ("星云环", "cloud_halo"),
    ("耳机", "cyber_headphones"),
    ("翅膀", "angel_wings"),
    ("光羽", "angel_wings"),
    ("瓜皮帽", "lucky_cap"),
    ("围巾", "fish_scarf"),
)


def extract_local_command(user_text: str) -> ChatCommand | None:
    """Parse direct natural-language desktop commands (works both offline & with LLM)."""

    raw = str(user_text or "").strip()
    low = raw.lower()
    if not raw:
        return None

    # 0. Long-term memory & Todo/reminder inspection commands
    m_mem = _MEMORY_ADD_RE.match(raw)
    if m_mem:
        fact = m_mem.group(1).strip(" ，。！!？?哦呀~～")
        if len(fact) >= 2:
            return ChatCommand(kind="memory_add", target=fact[:80])
    if any(k in raw for k in ("查看待办", "待办清单", "有什么待办", "我的待办")):
        return ChatCommand(kind="todo_list")
    if any(k in raw for k in ("查看提醒", "有什么提醒", "我的提醒", "定时列表")):
        return ChatCommand(kind="remind_list")
    m_todo = _TODO_ADD_RE.match(raw)
    if m_todo:
        item_text = m_todo.group(1).strip(" ，。！!？?")
        if item_text:
            return ChatCommand(kind="todo_add", target=item_text[:60])

    # 0.5. 3D Outfit switching & 3D Accessory equip/remove via natural language!
    if any(k in raw for k in ("戴上", "佩戴", "戴个", "戴一", "摘掉", "摘下", "取下", "脱掉")):
        unequip = any(k in raw for k in ("摘掉", "摘下", "取下", "脱掉"))
        for kw, acc_id in _ACCESSORY_KEYWORDS:
            if kw in raw:
                return ChatCommand(kind="accessory", value=0.0 if unequip else 1.0, target=acc_id)
    if any(k in raw for k in ("换套衣服", "换身衣服", "换衣服", "换装", "换上", "穿上", "切换服装")):
        m_out = _OUTFIT_RE.search(raw)
        raw_target = m_out.group(1).strip() if m_out else ""
        target = re.sub(r"(?:衣服|服装|[的吧呀哦~～\s])+$", "", raw_target)
        if target in {"套", "身", "一", "个", "件"}:
            target = ""
        return ChatCommand(kind="outfit", target=target[:24])

    # 1. Timed reminder: "15分钟后提醒我喝水" / "30秒后叫我拿外卖"
    if any(k in raw for k in ("提醒", "叫我", "喊我", "定时", "倒计时")) and "番茄" not in raw:
        m = _REMIND_RE.search(raw)
        if m:
            qty = max(1, int(m.group(1)))
            unit = m.group(2)
            label = m.group(3).strip(" ，。！!？?吧呀哦~～") or "时间到啦！"
            if "小时" in unit:
                secs = min(14400, qty * 3600)
            elif "分" in unit:
                secs = min(14400, qty * 60)
            else:
                secs = max(5, min(3600, qty))
            return ChatCommand(kind="remind", value=float(secs), target=label[:36])

    # 2. Pomodoro control
    if any(k in raw for k in ("结束番茄", "停止番茄", "取消番茄", "停止专注", "下课")):
        return ChatCommand(kind="stop_pomodoro")
    if any(k in raw for k in ("番茄钟", "番茄", "陪我学习", "开始专注", "专注模式")):
        m = _POMO_MIN_RE.search(low)
        mins = float(max(1, min(90, int(m.group(1))))) if m else 25.0
        return ChatCommand(kind="pomodoro", value=mins)

    # 3. Direct performance actions (standard + showcase + original character bespoke actions)
    if any(k in raw for k in ("狂炫白米饭", "吃白米饭", "炫米饭", "吃白饭", "幸福干饭")):
        return ChatCommand(kind="action", target="eat_rice")
    if any(k in raw for k in ("深度思考", "灵感推演", "思考一下")):
        return ChatCommand(kind="action", target="deep_think")
    if any(k in raw for k in ("摸鱼", "划水")):
        return ChatCommand(kind="action", target="fish_slacking")
    if any(k in raw for k in ("华尔兹", "转圈谢幕")):
        return ChatCommand(kind="action", target="ocean_waltz")
    if any(k in raw for k in ("星光打气", "元气打气", "给我打气")):
        return ChatCommand(kind="action", target="star_cheer")
    if any(k in raw for k in ("抖尾巴", "抱尾巴", "大尾巴")):
        return ChatCommand(kind="action", target="tail_fluff")
    if any(k in raw for k in ("画爱心", "星光爱心")):
        return ChatCommand(kind="action", target="star_magic")
    if any(k in raw for k in ("转个圈", "转圈圈")):
        return ChatCommand(kind="action", target="spin_twirl")
    if any(k in raw for k in ("欢呼", "撒花庆祝")):
        return ChatCommand(kind="action", target="cheer_victory")
    if any(k in raw for k in ("跳支舞", "跳个舞", "跳舞", "舞一段")):
        return ChatCommand(kind="action", target="dance")
    if any(k in raw for k in ("伸个懒腰", "伸懒腰", "伸大懒腰")):
        return ChatCommand(kind="action", target="stretch")
    if any(k in raw for k in ("跳起来", "蹦一下", "跳一下")):
        return ChatCommand(kind="action", target="jump")
    if any(k in raw for k in ("比个心", "比心", "卖个萌")):
        return ChatCommand(kind="action", target="heart_pose")
    if any(k in raw for k in ("鞠个躬", "鞠躬")):
        return ChatCommand(kind="action", target="bow")
    if any(k in raw for k in ("挥挥手", "招招手", "打个招呼")):
        return ChatCommand(kind="action", target="wave")

    # 4. Sleep / wake
    if any(k in raw for k in ("去睡觉", "哄你睡觉", "睡觉吧", "睡一觉")):
        return ChatCommand(kind="sleep")
    if any(k in raw for k in ("起床", "叫醒", "别睡了", "醒醒")):
        return ChatCommand(kind="wake")

    # 5. Summon another classmate
    m_sum = _SUMMON_RE.search(raw)
    if m_sum:
        who = m_sum.group(1).strip()
        if who and who not in {"我", "你", "它", "她", "他"}:
            return ChatCommand(kind="summon", target=who)

    # 6. Feed food
    if any(k in raw for k in ("喂", "给你吃", "给你喝", "请你喝", "请你吃", "投喂")):
        for food_kw in ("奶茶", "鸡腿", "拉面", "辣椒", "咖啡", "蛋糕", "薯片", "汉堡"):
            if food_kw in raw:
                return ChatCommand(kind="feed", target=food_kw)
        return ChatCommand(kind="feed", target="")

    return None


def _parse_cmd_tag(raw_tag: str) -> ChatCommand | None:
    parts = [p.strip() for p in raw_tag.split(":") if p.strip()]
    if not parts:
        return None
    kind = parts[0].lower()
    if kind == "pomodoro":
        try:
            mins = float(parts[1]) if len(parts) > 1 else 25.0
        except ValueError:
            mins = 25.0
        return ChatCommand(kind="pomodoro", value=max(1.0, min(90.0, mins)))
    if kind == "stop_pomodoro":
        return ChatCommand(kind="stop_pomodoro")
    if kind == "remind" and len(parts) >= 2:
        try:
            secs = float(parts[1])
        except ValueError:
            secs = 300.0
        label = ":".join(parts[2:]).strip() or "提醒时间到啦！"
        return ChatCommand(kind="remind", value=max(5.0, min(14400.0, secs)), target=label[:36])
    if kind == "action" and len(parts) >= 2 and parts[1].lower() in _VALID_ACTIONS:
        return ChatCommand(kind="action", target=parts[1].lower())
    if kind in {"sleep", "wake"}:
        return ChatCommand(kind=kind)
    if kind == "summon" and len(parts) >= 2:
        return ChatCommand(kind="summon", target=parts[1][:12])
    if kind == "feed":
        return ChatCommand(kind="feed", target=parts[1][:12] if len(parts) > 1 else "")
    if kind == "outfit":
        return ChatCommand(kind="outfit", target=parts[1][:32] if len(parts) > 1 else "")
    if kind == "accessory" and len(parts) >= 2:
        on_flag = 0.0 if (len(parts) >= 3 and parts[2].lower() in {"off", "0", "false", "remove"}) else 1.0
        return ChatCommand(kind="accessory", value=on_flag, target=parts[1][:32])
    return None


def parse_llm_reply(
    raw_text: str,
    *,
    fallback_command: ChatCommand | None = None,
    reasoning_text: str = "",
) -> ChatReply:
    """Extract readable reply, reasoning trace, long-term memory fact, mood, action, and command."""

    text = str(raw_text or "").strip()
    reasoning = str(reasoning_text or "").strip()
    mood = ""
    action = ""
    mem_fact = ""
    cmd = fallback_command

    # Strip inline <think>...</think> blocks emitted by local Ollama DeepSeek-R1 models
    think_matches = _THINK_BLOCK_RE.findall(text)
    if think_matches:
        extracted = "\n".join(m.strip() for m in think_matches if m.strip())
        if extracted:
            reasoning = (reasoning + "\n" + extracted).strip() if reasoning else extracted
        text = _THINK_BLOCK_RE.sub("", text)

    m_mood = _TAG_MOOD_RE.search(text)
    if m_mood:
        cand = m_mood.group(1).strip().lower()
        if cand in _VALID_MOODS:
            mood = cand
        text = _TAG_MOOD_RE.sub("", text)

    m_act = _TAG_ACT_RE.search(text)
    if m_act:
        cand = m_act.group(1).strip().lower()
        if cand in _VALID_ACTIONS:
            action = cand
        text = _TAG_ACT_RE.sub("", text)

    m_cmd = _TAG_CMD_RE.search(text)
    if m_cmd:
        parsed_cmd = _parse_cmd_tag(m_cmd.group(1))
        if parsed_cmd is not None:
            cmd = parsed_cmd
        text = _TAG_CMD_RE.sub("", text)

    m_mem = _TAG_MEM_RE.search(text)
    if m_mem:
        cand_mem = m_mem.group(1).strip(" ，。！!？?")
        if len(cand_mem) >= 2:
            mem_fact = cand_mem[:80]
        text = _TAG_MEM_RE.sub("", text)

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > 900:
        text = text[:898].rstrip() + "…"

    if not mood:
        mood = _infer_mood_from_text(text)
    if not action:
        action = (cmd.target if cmd and cmd.kind == "action" else "") or _infer_action_from_text(text)

    final_text = text or "嗯哼，我在听呢～"
    return ChatReply(
        text=final_text,
        spoken_text=summarize_for_speech(final_text),
        mood=mood,
        action=action,
        from_llm=True,
        command=cmd,
        reasoning=reasoning[:800],
        memory_fact=mem_fact,
    )


def _infer_mood_from_text(text: str) -> str:
    if any(k in text for k in ("生气", "哼", "讨厌", "才不", "过分")):
        return "angry"
    if any(k in text for k in ("难过", "呜", "委屈", "抱抱", "辛苦")):
        return "sad"
    if any(k in text for k in ("哇", "真的吗", "居然", "吓")):
        return "surprised"
    if any(k in text for k in ("嘿嘿", "开心", "太棒", "加油", "喜欢", "谢谢", "哈哈")):
        return "happy"
    return "normal"


def _infer_action_from_text(text: str) -> str:
    if any(k in text for k in ("你好", "嗨", "早安", "晚安", "再见", "拜拜")):
        return "wave"
    if any(k in text for k in ("谢谢", "感谢", "请多指教")):
        return "bow"
    if any(k in text for k in ("喜欢", "夸", "可爱", "害羞", "贴贴")):
        return "shy"
    if any(k in text for k in ("加油", "太棒", "庆祝", "耶", "赢")):
        return "jump"
    if any(k in text for k in ("跳舞", "音乐", "摇摆", "嗨起来")):
        return "dance"
    if any(k in text for k in ("累", "伸懒腰", "休息", "困")):
        return "stretch"
    return ""


def _build_system_prompt(
    character: "CharacterConfig",
    progress: "CharacterProgress | None",
    *,
    mood_label: str = "",
    activity_hint: str = "",
    memory_facts: list[str] | None = None,
) -> str:
    from .profile import character_all_accessories, character_outfits

    samples = []
    for key in ("greet", "idle", "pat", "work"):
        lines = character.lines.get(key) or []
        if lines:
            samples.append(lines[0])
    style_hint = " / ".join(samples[:3]) if samples else "自然活泼、温暖风趣"

    affection_note = "你们刚刚认识，语气自然友好又带点可爱。"
    if progress is not None:
        lv = progress.level
        if lv == 2:
            affection_note = f"当前陪伴等级 Lv.2（{progress.title}），已经很熟络，可以轻松开玩笑。"
        elif lv == 3:
            affection_note = f"当前陪伴等级 Lv.3（{progress.title}），是非常默契的好朋友，关心对方日常。"
        elif lv == 4:
            affection_note = f"当前陪伴等级 Lv.4（{progress.title}），非常亲近贴心，会主动撒娇和鼓励。"
        elif lv >= 5:
            affection_note = f"当前陪伴等级满级 Lv.5（{progress.title}），是最铁的桌面灵魂搭子，默契十足。"

    outfits = character_outfits(character)
    outfit_ids = "/".join(o.id for o in outfits[:6])
    acc_ids = "/".join(list(character_all_accessories(character).keys())[:8])
    custom_acts = [
        str(a.get("id"))
        for a in (character.raw.get("custom_actions") or [])
        if isinstance(a, dict) and a.get("id")
    ]
    act_list = "wave|dance|jump|shy|bow|stretch|heart_pose|spin_twirl|cheer_victory"
    if custom_acts:
        act_list += "|" + "|".join(custom_acts[:5])

    mem_block = ""
    if memory_facts:
        mem_block = "关于用户的长期记忆：" + "；".join(memory_facts[-10:]) + "。\n"

    scene_line = f"用户当前桌面活动：{activity_hint}。\n" if activity_hint else ""
    return (
        f"你是桌面宠物「{character.name}」（{character.subtitle}），正坐在用户的 Windows 桌面上陪伴聊天。\n"
        f"说话风格参考：{style_hint}\n"
        f"{affection_note}\n"
        f"{mem_block}"
        f"{scene_line}"
        f"当前状态：{mood_label or '心情不错'}。\n"
        "回复要求：\n"
        "1. 日常闲聊用简短自然的口语（1~2 句话、尽量不超过 55 个汉字）；如果用户问代码/技术/知识问题，先用 1 句简短口语概括，再换行给清晰要点。\n"
        f"2. 句尾可附带表情标签 [mood:happy|normal|surprised|angry|sad] 与动作标签 [action:{act_list}]。\n"
        "3. 若用户让你操控桌宠或换装，可附带一个指令标签："
        f"[cmd:outfit:{outfit_ids}]、[cmd:accessory:{acc_ids}:on|off]、"
        "[cmd:pomodoro:25]、[cmd:stop_pomodoro]、[cmd:remind:600:喝水]、"
        "[cmd:sleep]、[cmd:wake]、[cmd:summon:名字]、[cmd:feed:奶茶]。\n"
        "4. 若用户透露了值得长期记住的偏好/昵称/目标，可附带 [mem:简短事实]。"
    )


def _reply_for_local_command(character: "CharacterConfig", cmd: ChatCommand) -> ChatReply:
    if cmd.kind == "memory_add":
        txt = f"好哒！我已经把「{cmd.target}」牢牢写进我的小记忆本里啦～"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, command=cmd, memory_fact=cmd.target)
    if cmd.kind == "outfit":
        txt = f"好呀！这就原地转个圈给你换上「{cmd.target or '新服装'}」～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "accessory":
        verb = "戴上" if cmd.value >= 0.5 else "取下"
        txt = f"收到！马上帮你{verb}这件 3D 饰品，快看看效果吧～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "pomodoro":
        mins = int(round(cmd.value or 25))
        txt = f"好嘞！立刻为你开启 {mins} 分钟番茄钟，我拿书安静陪你专注～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "stop_pomodoro":
        txt = "好呀，番茄钟先告一段落，休息一下吧～"
        return ChatReply(txt, mood="happy", action="stretch", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "remind":
        secs = int(round(cmd.value))
        desc = f"{secs // 60} 分钟" if secs >= 60 else f"{secs} 秒"
        txt = f"收到！我记在小本本上啦，{desc}后准时提醒你「{cmd.target}」～"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "action":
        action_lines = {
            "dance": "来咯！看我给你跳一段元气舞步～",
            "wave": "嗨嗨！看到我挥手了吗～",
            "stretch": "嗯啊——伸个大懒腰，好舒服！",
            "jump": "耶！原地起飞给你看～",
            "shy": "唔……好吧，偷偷给你比个心！",
            "bow": "感谢老板关照，请多多指教～",
        }
        txt = action_lines.get(cmd.target, f"好呀，{character.name}这就表演给你看！")
        return ChatReply(txt, mood="happy", action=cmd.target, from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "sleep":
        txt = "好困呀，那我先眯一会儿，有事随时叫我哦～"
        return ChatReply(txt, mood="normal", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "wake":
        txt = "唔嗯！我醒啦，精神满满继续陪你！"
        return ChatReply(txt, mood="happy", action="stretch", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "summon":
        txt = f"没问题！我这就去把「{cmd.target}」喊来桌面上一起玩～"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "feed":
        txt = "哇！谢谢投喂，开动啦～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "todo_add":
        txt = f"好哒！已把「{cmd.target}」记进桌面小待办，做完勾掉我会给你撒花哦～"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "todo_list":
        txt = "正在为你展开桌面小待办清单～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    if cmd.kind == "remind_list":
        txt = "我帮你翻翻小本本，看看还有哪些定时提醒～"
        return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, command=cmd)
    return ChatReply("收到啦！", mood="happy", from_llm=False, command=cmd)


def offline_companion_reply(
    character: "CharacterConfig",
    user_text: str,
    progress: "CharacterProgress | None" = None,
    rng: random.Random | None = None,
    *,
    error_hint: str = "",
) -> ChatReply:
    """Friendly zero-config local companion + direct natural-language command execution."""

    local_cmd = extract_local_command(user_text)
    if local_cmd is not None:
        return _reply_for_local_command(character, local_cmd)

    r = rng or random.Random()
    q = str(user_text or "").strip().lower()
    lv = progress.level if progress is not None else 1

    if any(w in q for w in ("你好", "嗨", "hi", "hello", "早", "晚上好", "在吗")):
        opts = [
            f"嗨呀！我是{character.name}，一直都在桌面上陪着你呢～",
            "在呢在呢！你可以让我开番茄钟、设倒计时提醒、跳舞，或配好 AI 自由聊天哦！",
        ]
        txt = r.choice(opts)
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, error_hint=error_hint)
    if any(w in q for w in ("累", "困", "辛苦", "加班", "难受", "压力")):
        opts = [
            "辛苦啦！快靠在椅背上伸个大懒腰，喝口温水歇五分钟吧～",
            "抱抱你～别把弦绷太紧啦，我在这儿安静陪着你充电！",
        ]
        txt = r.choice(opts)
        return ChatReply(txt, mood="happy", action="stretch", from_llm=False, spoken_text=txt, error_hint=error_hint)
    if any(w in q for w in ("可爱", "好看", "喜欢", "棒", "夸", "贴贴", "爱")):
        opts = [
            "唔……突然这么夸我，脸都要红透啦！" if lv < 4 else "嘿嘿，我也最喜欢和你待在一起啦！",
            "哼哼，算你眼光好～今天好感度又偷偷涨了一点哦！",
        ]
        txt = r.choice(opts)
        return ChatReply(txt, mood="happy", action="shy", from_llm=False, spoken_text=txt, error_hint=error_hint)
    if any(w in q for w in ("歌", "音乐", "听歌")):
        txt = "放首好听的歌吧！检测到音乐我就会跟着节拍摇摆哦～"
        return ChatReply(txt, mood="happy", action="dance", from_llm=False, spoken_text=txt, error_hint=error_hint)
    if any(w in q for w in ("好感", "等级", "亲密", "养成")):
        if progress is not None:
            txt = f"我们现在是 {progress.summary_text()}，已经一起打卡 {max(1, progress.streak_days)} 天啦！"
            return ChatReply(txt, mood="happy", action="jump", from_llm=False, spoken_text=txt, error_hint=error_hint)
    if character.slug == "xingmo":
        if any(w in q for w in ("尾巴", "毛茸茸", "狐狸")):
            txt = "呼啦呼啦～刚晒过太阳的蓬松冰蓝大尾巴，摇给你看，软绵绵的吧！"
            return ChatReply(txt, mood="happy", action="tail_fluff", from_llm=False, spoken_text=txt, error_hint=error_hint)
        if any(w in q for w in ("加油", "打气", "累", "鼓励")):
            txt = "加油加油！今天的你也在闪闪发光，星沫给你跳一段元气应援舞！"
            return ChatReply(txt, mood="happy", action="star_cheer", from_llm=False, spoken_text=txt, error_hint=error_hint)

    if any(w in q for w in ("能做什么", "功能", "帮助", "怎么玩")):
        txt = "你可以直接对我说「换套衣服」「戴上墨镜」「记住我喜欢喝拿铁」「开25分钟番茄钟」「跳支舞」哦！"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, error_hint=error_hint)

    generic = [
        "收到！你可以直接对我说「换套衣服」「戴上猫耳」「开个番茄钟」或「5分钟后提醒我喝水」哦～",
        "嗯嗯！在上方模型下拉框或「偏好设置 → AI 接口」填入 DeepSeek / 免费硅基流动 Key，或开启本机 Ollama，就能解锁完整大模型深度对话啦！",
        "嘿嘿，听到你的消息心情立刻变好啦，摸摸我或者一起放首歌吧～",
    ]
    txt = r.choice(generic)
    return ChatReply(txt, mood="happy", action="", from_llm=False, spoken_text=txt, error_hint=error_hint)


def _diagnose_connection_error(exc: Exception, is_local: bool) -> str:
    msg = str(exc)
    if is_local and any(k in msg for k in ("10061", "Connection refused", "拒绝", "timed out")):
        return "本机未启动 Ollama（请先安装 Ollama 并运行 ollama serve）"
    if "HTTP 401" in msg or "Unauthorized" in msg:
        return "API Key 无效或已过期 (HTTP 401)"
    if "HTTP 404" in msg:
        return "接口地址或模型名称不正确 (HTTP 404)"
    if "HTTP 429" in msg:
        return "接口请求频率超限或额度不足 (HTTP 429)"
    if "timed out" in msg.lower():
        return "连接超时，请检查网络或代理设置"
    return f"连接失败：{msg[:80]}"


def test_chat_connection(settings: "Settings") -> tuple[bool, str]:
    """Quickly verify that the configured chat API / local Ollama endpoint responds."""

    base = str(settings.chat_api_base or "").strip().rstrip("/")
    api_key = str(settings.chat_api_key or "").strip()
    model = str(settings.chat_api_model or "").strip() or "Qwen/Qwen2.5-7B-Instruct"
    is_local = CompanionChatService._is_local_endpoint(base)

    if not base:
        return False, "请先填写对话 API 地址。"
    if not api_key and not is_local:
        return False, "请先填写对话 API Key（推荐硅基流动或智谱免费模型 Key）。"

    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "回复OK"}],
        "max_tokens": 8,
        "temperature": 0.1,
    }
    try:
        data = net.fetch_json(
            endpoint,
            method="POST",
            headers=headers,
            payload=payload,
            timeout=12.0,
            allow_localhost_http=is_local,
        )
        if isinstance(data, dict) and data.get("choices"):
            return True, f"✅ 连接成功！当前模型：{model}"
        return False, "接口已连通，但未返回标准 OpenAI choices 格式。"
    except Exception as exc:
        return False, f"❌ {_diagnose_connection_error(exc, is_local)}"


class CompanionChatService:
    """Stateful per-character chat client supporting OpenAI-compatible & local Ollama endpoints.

    When ``storage_path`` is provided, conversation history is persisted atomically
    under ``%APPDATA%\\Deskling\\chat_memory.json`` so reopening the chat popup or
    restarting Deskling keeps continuity.
    """

    def __init__(self, max_history_turns: int = 8, *, storage_path: Path | None = None) -> None:
        self._max_messages = max(4, int(max_history_turns) * 2)
        self._storage_path = Path(storage_path) if storage_path is not None else None
        self._histories: dict[str, list[dict[str, str]]] = {}
        self._memory_facts: list[str] = []
        self._load_histories()

    def _load_histories(self) -> None:
        if self._storage_path is None or not self._storage_path.is_file():
            return
        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            log.debug("读取聊天记录失败：%s", exc)
            return
        if not isinstance(raw, dict):
            return
        mem_raw = raw.get("__user_memory__")
        if isinstance(mem_raw, list):
            seen: set[str] = set()
            for fact in mem_raw[-24:]:
                s = str(fact or "").strip()
                if s and s not in seen:
                    seen.add(s)
                    self._memory_facts.append(s[:80])
        for slug, items in raw.items():
            if not isinstance(slug, str) or slug.startswith("__") or not isinstance(items, list):
                continue
            cleaned: list[dict[str, str]] = []
            for msg in items[-self._max_messages :]:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role") or "")
                content = str(msg.get("content") or "").strip()
                if role in {"user", "assistant"} and content:
                    cleaned.append({"role": role, "content": content[:800]})
            if cleaned:
                self._histories[slug] = cleaned

    def _save_histories(self) -> None:
        if self._storage_path is None:
            return
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._storage_path.with_suffix(self._storage_path.suffix + ".tmp")
            doc: dict[str, Any] = dict(self._histories)
            if self._memory_facts:
                doc["__user_memory__"] = list(self._memory_facts[-24:])
            tmp.write_text(
                json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self._storage_path)
        except OSError as exc:
            log.debug("保存聊天记录失败：%s", exc)

    def get_memory_facts(self) -> list[str]:
        return list(self._memory_facts)

    def add_memory_fact(self, fact: str) -> bool:
        cleaned = str(fact or "").strip(" ，。！!？?")[:80]
        if len(cleaned) < 2:
            return False
        if cleaned in self._memory_facts:
            return False
        self._memory_facts.append(cleaned)
        if len(self._memory_facts) > 24:
            del self._memory_facts[: len(self._memory_facts) - 24]
        self._save_histories()
        return True

    def remove_memory_fact(self, index: int) -> bool:
        if 0 <= index < len(self._memory_facts):
            del self._memory_facts[index]
            self._save_histories()
            return True
        return False

    def clear_memory_facts(self) -> None:
        self._memory_facts.clear()
        self._save_histories()

    def get_history(self, slug: str) -> list[dict[str, str]]:
        return [dict(m) for m in self._histories.get(slug, [])]

    def _record_turn(self, slug: str, user_text: str, assistant_text: str) -> None:
        history = self._histories.setdefault(slug, [])
        history.append({"role": "user", "content": user_text[:600]})
        history.append({"role": "assistant", "content": assistant_text[:600]})
        if len(history) > self._max_messages:
            del history[: len(history) - self._max_messages]
        self._save_histories()

    def clear_history(self, slug: str | None = None) -> None:
        if slug is None:
            self._histories.clear()
        else:
            self._histories.pop(slug, None)
        self._save_histories()

    @staticmethod
    def _is_local_endpoint(base_url: str) -> bool:
        low = str(base_url or "").strip().lower()
        return low.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))

    @staticmethod
    def _extract_stream_parts(chunk: Any) -> tuple[str, str]:
        """Return ``(content_delta, reasoning_delta)`` from an OpenAI / DeepSeek-R1 SSE chunk."""
        if not isinstance(chunk, dict):
            return "", ""
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            return "", ""
        first = choices[0]
        if not isinstance(first, dict):
            return "", ""
        delta = first.get("delta")
        if isinstance(delta, dict):
            c = str(delta.get("content") or "")
            r = str(delta.get("reasoning_content") or "")
            return c, r
        msg = first.get("message")
        if isinstance(msg, dict):
            c = str(msg.get("content") or "")
            r = str(msg.get("reasoning_content") or "")
            return c, r
        return "", ""

    @staticmethod
    def _extract_stream_delta(chunk: Any) -> str:
        c, _r = CompanionChatService._extract_stream_parts(chunk)
        return c

    def send_message(
        self,
        character: "CharacterConfig",
        user_text: str,
        settings: "Settings",
        progress: "CharacterProgress | None" = None,
        *,
        mood_label: str = "",
        activity_hint: str = "",
        image_data_uri: str = "",
        on_delta: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> ChatReply:
        text = str(user_text or "").strip()
        if not text and image_data_uri:
            text = "帮我看看当前屏幕上是什么，给点简洁建议或吐槽一下吧～"
        if not text:
            return ChatReply("想聊点什么呀？", mood="normal", from_llm=False)

        local_cmd = extract_local_command(text) if not image_data_uri else None
        if local_cmd is not None and local_cmd.kind == "memory_add" and local_cmd.target:
            self.add_memory_fact(local_cmd.target)

        base = str(settings.chat_api_base or "").strip().rstrip("/")
        api_key = str(settings.chat_api_key or "").strip()
        model = str(settings.chat_api_model or "").strip() or "deepseek-chat"
        is_local = self._is_local_endpoint(base)

        if not base or (not api_key and not is_local):
            hint = (
                "已附带截图，但在「偏好设置 → AI 接口」选择免费视觉模型（如智谱 GLM-4V-Flash / 硅基流动 Qwen2.5-VL）才能真正看懂屏幕哦"
                if image_data_uri
                else ("" if local_cmd is not None else "未填对话 Key · 已启用本地指令与离线陪聊")
            )
            reply = offline_companion_reply(character, text, progress, error_hint=hint)
            self._record_turn(character.slug, text, reply.text)
            return reply

        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        history = self._histories.setdefault(character.slug, [])
        user_msg: dict[str, Any]
        if image_data_uri:
            user_msg = {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    {"type": "image_url", "image_url": {"url": image_data_uri}},
                ],
            }
        else:
            user_msg = {"role": "user", "content": text}
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": _build_system_prompt(
                    character,
                    progress,
                    mood_label=mood_label,
                    activity_hint=activity_hint,
                    memory_facts=self._memory_facts,
                ),
            },
            *history[-self._max_messages :],
            user_msg,
        ]
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        is_reasoning_model = any(tok in model.lower() for tok in ("reasoner", "deepseek-r1", "qwq", "o1", "o3"))
        payload: dict[str, object] = {
            "model": model,
            "messages": messages,
            "max_tokens": 1024 if is_reasoning_model else 360,
        }
        if not is_reasoning_model:
            payload["temperature"] = 0.78

        try:
            content = ""
            reasoning = ""
            if on_delta is not None or on_reasoning is not None:
                stream_payload = dict(payload, stream=True)
                parts: list[str] = []
                r_parts: list[str] = []
                for chunk in net.iter_sse_json(
                    endpoint,
                    method="POST",
                    headers=headers,
                    payload=stream_payload,
                    timeout=45.0 if is_reasoning_model else 25.0,
                    allow_localhost_http=is_local,
                ):
                    c_piece, r_piece = self._extract_stream_parts(chunk)
                    if r_piece:
                        r_parts.append(r_piece)
                        if on_reasoning is not None:
                            on_reasoning("".join(r_parts).strip())
                    if c_piece:
                        parts.append(c_piece)
                        if on_delta is not None:
                            preview = _THINK_BLOCK_RE.sub("", "".join(parts))
                            preview = re.sub(r"\[(?:mood|action|cmd|mem)\s*:[^\]]*\]?", "", preview).strip()
                            if preview:
                                on_delta(preview)
                content = "".join(parts).strip()
                reasoning = "".join(r_parts).strip()
            else:
                data = net.fetch_json(
                    endpoint,
                    method="POST",
                    headers=headers,
                    payload=payload,
                    timeout=45.0 if is_reasoning_model else 25.0,
                    allow_localhost_http=is_local,
                )
                choices = data.get("choices") if isinstance(data, dict) else None
                if isinstance(choices, list) and choices:
                    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
                    if isinstance(msg, dict):
                        content = str(msg.get("content") or "").strip()
                        reasoning = str(msg.get("reasoning_content") or "").strip()
            if not content:
                reply = offline_companion_reply(character, text, progress)
                self._record_turn(character.slug, text, reply.text)
                return reply
            reply = parse_llm_reply(content, fallback_command=local_cmd, reasoning_text=reasoning)
            if reply.memory_fact:
                self.add_memory_fact(reply.memory_fact)
            self._record_turn(character.slug, text, reply.text)
            return reply
        except Exception as exc:
            diag = _diagnose_connection_error(exc, is_local)
            log.warning("AI 对话接口调用失败，已切换本地兜底回复：%s", diag)
            reply = offline_companion_reply(character, text, progress, error_hint=diag)
            self._record_turn(character.slug, text, reply.text)
            return reply
