"""Lightweight AI companion chat engine with natural-language pet control.

Supports:
- OpenAI-compatible cloud APIs (SiliconFlow free tier, Zhipu GLM-4-Flash, DeepSeek, etc.)
- Zero-cost local Ollama (``http://localhost:11434/v1``)
- Offline smart companion fallback + natural-language command execution even without any API key
- Short/long output splitting: full answers stay readable in the chat dialog while the
  overhead speech bubble & neural TTS stay concise (<= 56 chars, never reads a wall of text).
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import net

if TYPE_CHECKING:
    from .config import CharacterConfig, Settings
    from .profile import CharacterProgress

log = logging.getLogger(__name__)

_TAG_MOOD_RE = re.compile(r"\[mood\s*:\s*([a-zA-Z_]+)\]", re.IGNORECASE)
_TAG_ACT_RE = re.compile(r"\[action\s*:\s*([a-zA-Z_]+)\]", re.IGNORECASE)
_TAG_CMD_RE = re.compile(r"\[cmd\s*:\s*([^\]]+)\]", re.IGNORECASE)

_VALID_MOODS = frozenset({"normal", "happy", "angry", "sad", "surprised", "smug"})
_VALID_ACTIONS = frozenset({"wave", "dance", "stretch", "jump", "shy", "bow"})

#: One-click chat API presets shown in Settings -> AI interface.
CHAT_API_PRESETS: tuple[tuple[str, str, str, str], ...] = (
    (
        "siliconflow",
        "🎁 硅基流动（Qwen2.5-7B 免费）",
        "https://api.siliconflow.cn/v1",
        "Qwen/Qwen2.5-7B-Instruct",
    ),
    (
        "zhipu",
        "🎁 智谱清言（GLM-4-Flash 免费）",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-4-flash",
    ),
    (
        "deepseek",
        "🧠 DeepSeek（deepseek-chat）",
        "https://api.deepseek.com/v1",
        "deepseek-chat",
    ),
    (
        "ollama",
        "🦙 本机离线 Ollama（免 Key）",
        "http://localhost:11434/v1",
        "qwen2.5:7b",
    ),
)


@dataclass(frozen=True)
class ChatCommand:
    """Actionable desktop-pet command extracted from user intent or LLM tags."""

    kind: str  # pomodoro | stop_pomodoro | remind | action | sleep | wake | summon | feed
    value: float = 0.0  # minutes for pomodoro, seconds for remind
    target: str = ""  # action name / character name / food keyword / reminder text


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


def extract_local_command(user_text: str) -> ChatCommand | None:
    """Parse direct natural-language desktop commands (works both offline & with LLM)."""

    raw = str(user_text or "").strip()
    low = raw.lower()
    if not raw:
        return None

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

    # 3. Direct performance actions
    if any(k in raw for k in ("跳支舞", "跳个舞", "跳舞", "舞一段")):
        return ChatCommand(kind="action", target="dance")
    if any(k in raw for k in ("伸个懒腰", "伸懒腰", "伸大懒腰")):
        return ChatCommand(kind="action", target="stretch")
    if any(k in raw for k in ("跳起来", "蹦一下", "跳一下")):
        return ChatCommand(kind="action", target="jump")
    if any(k in raw for k in ("比个心", "比心", "卖个萌")):
        return ChatCommand(kind="action", target="shy")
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
    return None


def parse_llm_reply(raw_text: str, *, fallback_command: ChatCommand | None = None) -> ChatReply:
    """Extract full readable reply, concise spoken summary, mood, action, and optional command."""

    text = str(raw_text or "").strip()
    mood = ""
    action = ""
    cmd = fallback_command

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

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > 600:
        text = text[:598].rstrip() + "…"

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
) -> str:
    samples = []
    for key in ("greet", "idle", "pat", "work"):
        lines = character.lines.get(key) or []
        if lines:
            samples.append(lines[0])
    style_hint = " / ".join(samples[:3]) if samples else "自然活泼、温暖风趣"

    affection_note = "你们刚刚认识，语气礼貌又带点可爱。"
    if progress is not None:
        lv = progress.level
        if lv == 2:
            affection_note = f"当前好感度 Lv.2（{progress.title}），已经很熟络，可以轻松开玩笑。"
        elif lv == 3:
            affection_note = f"当前好感度 Lv.3（{progress.title}），是非常默契的好朋友，关心对方日常。"
        elif lv == 4:
            affection_note = f"当前好感度 Lv.4（{progress.title}），非常亲近贴心，会主动撒娇和鼓励。"
        elif lv >= 5:
            affection_note = f"当前好感度满级 Lv.5（{progress.title}），是最铁的桌面灵魂搭子，默契十足。"

    scene_line = f"用户当前桌面活动：{activity_hint}。\n" if activity_hint else ""
    return (
        f"你是桌面宠物「{character.name}」（{character.subtitle}），正坐在用户的 Windows 桌面上陪伴聊天。\n"
        f"说话风格参考：{style_hint}\n"
        f"{affection_note}\n"
        f"{scene_line}"
        f"当前状态：{mood_label or '心情不错'}。\n"
        "回复要求：\n"
        "1. 日常闲聊用简短自然的口语（1~2 句话、尽量不超过 50 个汉字）；如果用户问专业/知识问题，先用 1 句简短口语概括，再换行给清晰要点。\n"
        "2. 句尾可附带表情标签 [mood:happy|normal|surprised|angry|sad] 与动作标签 [action:wave|dance|jump|shy|bow|stretch]。\n"
        "3. 若用户明确让你操控桌宠，可附带一个指令标签："
        "[cmd:pomodoro:25]、[cmd:stop_pomodoro]、[cmd:remind:600:喝水]、"
        "[cmd:sleep]、[cmd:wake]、[cmd:summon:名字]、[cmd:feed:奶茶]。"
    )


def _reply_for_local_command(character: "CharacterConfig", cmd: ChatCommand) -> ChatReply:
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
    if any(w in q for w in ("能做什么", "功能", "帮助", "怎么玩")):
        txt = "你可以直接对我说「开25分钟番茄钟」「10分钟后提醒我喝水」「跳支舞」「把小满叫出来」哦！"
        return ChatReply(txt, mood="happy", action="wave", from_llm=False, spoken_text=txt, error_hint=error_hint)

    generic = [
        "收到！你可以直接对我说「开个番茄钟」「5分钟后提醒我喝水」或「跳支舞」哦～",
        "嗯嗯！在「偏好设置 → AI 接口」填入免费硅基流动/智谱 Key 或启动本机 Ollama，就能解锁自由大模型对话啦！",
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
    """Stateful per-character chat client supporting OpenAI-compatible & local Ollama endpoints."""

    def __init__(self, max_history_turns: int = 8) -> None:
        self._max_messages = max(4, int(max_history_turns) * 2)
        self._histories: dict[str, list[dict[str, str]]] = {}

    def clear_history(self, slug: str | None = None) -> None:
        if slug is None:
            self._histories.clear()
        else:
            self._histories.pop(slug, None)

    @staticmethod
    def _is_local_endpoint(base_url: str) -> bool:
        low = str(base_url or "").strip().lower()
        return low.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))

    def send_message(
        self,
        character: "CharacterConfig",
        user_text: str,
        settings: "Settings",
        progress: "CharacterProgress | None" = None,
        *,
        mood_label: str = "",
        activity_hint: str = "",
    ) -> ChatReply:
        text = str(user_text or "").strip()
        if not text:
            return ChatReply("想聊点什么呀？", mood="normal", from_llm=False)

        local_cmd = extract_local_command(text)
        base = str(settings.chat_api_base or "").strip().rstrip("/")
        api_key = str(settings.chat_api_key or "").strip()
        model = str(settings.chat_api_model or "").strip() or "Qwen/Qwen2.5-7B-Instruct"
        is_local = self._is_local_endpoint(base)

        if not base or (not api_key and not is_local):
            hint = "" if local_cmd is not None else "未填对话 Key · 已启用本地指令与离线陪聊"
            return offline_companion_reply(character, text, progress, error_hint=hint)

        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        history = self._histories.setdefault(character.slug, [])
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": _build_system_prompt(
                    character,
                    progress,
                    mood_label=mood_label,
                    activity_hint=activity_hint,
                ),
            },
            *history[-self._max_messages :],
            {"role": "user", "content": text},
        ]
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.78,
            "max_tokens": 240,
        }
        try:
            data = net.fetch_json(
                endpoint,
                method="POST",
                headers=headers,
                payload=payload,
                timeout=25.0,
                allow_localhost_http=is_local,
            )
            choices = data.get("choices") if isinstance(data, dict) else None
            content = ""
            if isinstance(choices, list) and choices:
                msg = choices[0].get("message") if isinstance(choices[0], dict) else None
                if isinstance(msg, dict):
                    content = str(msg.get("content") or "").strip()
            if not content:
                return offline_companion_reply(character, text, progress)
            reply = parse_llm_reply(content, fallback_command=local_cmd)
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": reply.text})
            if len(history) > self._max_messages:
                del history[: len(history) - self._max_messages]
            return reply
        except Exception as exc:
            diag = _diagnose_connection_error(exc, is_local)
            log.warning("AI 对话接口调用失败，已切换本地兜底回复：%s", diag)
            return offline_companion_reply(character, text, progress, error_hint=diag)
