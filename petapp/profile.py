"""Cross-version persistent companion progression & affection profile.

Design guarantees for version-independent sync:
1. Stored in ``paths.PROFILE_FILE`` (``%APPDATA%\\Deskling\\profile.json`` on Windows),
   shared identically across source runs, ``start.bat``, and any future PyInstaller
   folder/onefile release so upgrades NEVER reset user progression.
2. Forward- & backward-compatible schema (``schema_version`` + ``extra`` passthrough):
   unknown fields written by future Deskling versions are preserved intact, and older
   schemas are migrated losslessly on load.
3. Conflict-free merge (``merge_into``): automatically detects and merges any legacy
   ``data/profile.json`` or user-imported backup by taking monotonic maxima / unions,
   never losing affection XP, streak days, or unlocked milestones.
4. Atomic writes (``.tmp`` -> ``replace``) plus rolling ``profile.backup.json`` recovery.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__

log = logging.getLogger(__name__)

PROFILE_SCHEMA_VERSION = 1

#: Gentle, non-grindy affection level milestones: (level, min_xp, title, badge).
AFFECTION_LEVELS: tuple[tuple[int, int, str, str], ...] = (
    (1, 0, "初遇室友", "🌱"),
    (2, 40, "熟络同桌", "✨"),
    (3, 120, "默契好友", "💛"),
    (4, 260, "贴心挚友", "💖"),
    (5, 500, "灵魂搭子", "👑"),
)


@dataclass(frozen=True)
class AffectionAccessory:
    """Sculpted Blender 3D accessory wearable immediately by any compatible character."""

    id: str
    label: str
    unlock_level: int
    slot: str  # "headwear" | "eyewear" | "aura" | "back" | "neck"
    description: str
    exclusive: bool = False
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: float = 1.0


@dataclass(frozen=True)
class AffectionAction:
    """Signature celebration / showcase motion freely playable at any level."""

    id: str
    label: str
    unlock_level: int
    duration: float
    line: str
    particles: str  # "heart" | "sparkle" | "confetti"


@dataclass(frozen=True)
class MeshToggleSpec:
    """Optional character built-in 3D mesh toggle exposed in the non-modal wardrobe (e.g. silk shawl)."""

    id: str
    label: str
    description: str = ""


@dataclass(frozen=True)
class OutfitSpec:
    """Declarative 3D outfit/costume preset (texture/material restyle + mesh toggles + 3D prop)."""

    id: str
    label: str
    description: str = ""
    materials: tuple[dict[str, Any], ...] = ()
    hide_meshes: tuple[str, ...] = ()
    equip_prop: str = ""
    prop_slot: str = "neck"

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "materials": [dict(m) for m in self.materials],
            "hideMeshes": list(self.hide_meshes),
            "equipProp": self.equip_prop,
            "propSlot": self.prop_slot,
        }


#: Universal Blender PBR 3D accessories — ALL unlocked immediately from Lv.1!
AFFECTION_ACCESSORIES: tuple[AffectionAccessory, ...] = (
    AffectionAccessory(
        "cat_ears",
        "🎀 萌系猫耳发箍",
        1,
        "headwear",
        "Blender 精雕绒毛双耳发箍 + 绯红丝带与金铃铛，摸头和听歌时会轻抖",
    ),
    AffectionAccessory(
        "sunglasses",
        "🕶️ 酷炫霓虹墨镜",
        1,
        "eyewear",
        "钛金反光双梁墨镜 + 听歌律动霓虹眉条",
    ),
    AffectionAccessory(
        "crown",
        "👑 鎏金星耀皇冠",
        1,
        "headwear",
        "七峰巴洛克皇家金冠镶嵌彩色宝石与珍珠",
    ),
    AffectionAccessory(
        "star_halo",
        "👼 圣洁星光光环",
        1,
        "aura",
        "头顶悬浮鎏金双环光环 + 6 颗绕轨旋转六芒星晶",
    ),
)

#: Signature showcase actions — ALL unlocked immediately from Lv.1!
AFFECTION_HIDDEN_ACTIONS: tuple[AffectionAction, ...] = (
    AffectionAction(
        "heart_pose",
        "💞 比心飞吻",
        1,
        3.0,
        "给你比一个大大的心～今天也要元气满满哦！",
        "heart",
    ),
    AffectionAction(
        "spin_twirl",
        "🌀 元气转圈圈",
        1,
        3.2,
        "转个漂亮的圆圈给你看，发丝都随风飞起来啦！",
        "sparkle",
    ),
    AffectionAction(
        "cheer_victory",
        "🏆 胜利欢呼撒花",
        1,
        3.2,
        "耶——！我们是最强拍档，撒花庆祝一下！",
        "confetti",
    ),
    AffectionAction(
        "starlight_encore",
        "🌟 星光升空安可",
        1,
        4.0,
        "星光为我们点亮！专属安可舞台开启～",
        "confetti",
    ),
)

#: Default 3D outfit presets automatically available to any character without custom outfits.
DEFAULT_HUMAN_OUTFITS: tuple[OutfitSpec, ...] = (
    OutfitSpec("default", "✨ 经典默认服装", "角色原本的经典造型"),
    OutfitSpec(
        "sakura_bloom",
        "🌸 樱粉春旅装",
        "温柔樱花粉与奶白点缀的春日配色",
        materials=(
            {
                "match": "CLOTH|Tops|Dress|Skirt|Shoes|Coat|Robe|Body_Cloth",
                "mode": "recolor",
                "targetHue": 342,
                "satScale": 0.85,
                "lightBias": 0.14,
                "preserveGold": True,
                "preserveWhite": True,
            },
        ),
    ),
    OutfitSpec(
        "gothic_noir",
        "🖤 暗夜星纱礼服",
        "丝绒曜黑与绯红金边的哥特礼服风格",
        materials=(
            {
                "match": "CLOTH|Tops|Dress|Skirt|Shoes|Coat|Robe|Body_Cloth",
                "mode": "darken",
                "targetHue": 270,
                "satScale": 0.55,
                "lightScale": 0.34,
                "preserveGold": True,
            },
        ),
    ),
    OutfitSpec(
        "ocean_breeze",
        "🩵 海盐薄荷夏装",
        "清爽海盐青蓝与珍珠白的夏日造型",
        materials=(
            {
                "match": "CLOTH|Tops|Dress|Skirt|Shoes|Coat|Robe|Body_Cloth",
                "mode": "recolor",
                "targetHue": 192,
                "satScale": 0.90,
                "lightBias": 0.10,
                "preserveGold": True,
                "preserveWhite": True,
            },
        ),
    ),
)

_ACCESSORY_MAP: dict[str, AffectionAccessory] = {a.id: a for a in AFFECTION_ACCESSORIES}
_HIDDEN_ACTION_MAP: dict[str, AffectionAction] = {a.id: a for a in AFFECTION_HIDDEN_ACTIONS}


def character_exclusive_accessories(character: Any) -> tuple[AffectionAccessory, ...]:
    """Return character-specific exclusive 3D accessories declared in ``config.json``."""

    raw = getattr(character, "raw", None)
    if not isinstance(raw, dict):
        return ()
    entries = raw.get("exclusive_accessories")
    if not isinstance(entries, list):
        return ()
    result: list[AffectionAccessory] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("id") or "").strip()
        lbl = str(item.get("label") or aid).strip()
        slot = str(item.get("slot") or "headwear").strip().lower()
        if slot not in {"headwear", "eyewear", "aura", "back", "neck"}:
            slot = "headwear"
        desc = str(item.get("description") or "角色专属 Blender 精雕 3D 饰品").strip()
        off_raw = item.get("offset")
        offset = (0.0, 0.0, 0.0)
        if isinstance(off_raw, (list, tuple)) and len(off_raw) == 3:
            try:
                offset = (float(off_raw[0]), float(off_raw[1]), float(off_raw[2]))
            except (TypeError, ValueError):
                offset = (0.0, 0.0, 0.0)
        try:
            scale = max(0.3, min(2.5, float(item.get("scale", 1.0))))
        except (TypeError, ValueError):
            scale = 1.0
        if aid and lbl:
            result.append(
                AffectionAccessory(
                    id=aid,
                    label=lbl,
                    unlock_level=1,
                    slot=slot,
                    description=desc,
                    exclusive=True,
                    offset=offset,
                    scale=scale,
                )
            )
    return tuple(result)


def character_all_accessories(character: Any | None = None) -> dict[str, AffectionAccessory]:
    """Return merged accessory catalog (universal + character-exclusive) keyed by id."""

    merged: dict[str, AffectionAccessory] = dict(_ACCESSORY_MAP)
    if character is not None:
        for item in character_exclusive_accessories(character):
            merged[item.id] = item
    return merged


def character_mesh_toggles(character: Any | None = None) -> tuple[MeshToggleSpec, ...]:
    """Return optional built-in mesh toggle switches declared in ``config.json``."""

    raw = getattr(character, "raw", None)
    if not isinstance(raw, dict):
        return ()
    entries = raw.get("mesh_toggles")
    if not isinstance(entries, list):
        return ()
    result: list[MeshToggleSpec] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        lbl = str(item.get("label") or mid).strip()
        desc = str(item.get("description") or "").strip()
        if mid and lbl:
            result.append(MeshToggleSpec(id=mid, label=lbl, description=desc))
    return tuple(result)


def character_outfits(character: Any | None = None) -> tuple[OutfitSpec, ...]:
    """Return 3D outfit presets for ``character`` (from config.json or tasteful defaults)."""

    raw = getattr(character, "raw", None)
    if isinstance(raw, dict) and isinstance(raw.get("outfits"), list) and raw["outfits"]:
        parsed: list[OutfitSpec] = []
        for entry in raw["outfits"]:
            if not isinstance(entry, dict):
                continue
            oid = str(entry.get("id") or "").strip()
            lbl = str(entry.get("label") or oid).strip()
            if not oid or not lbl:
                continue
            mats_raw = entry.get("materials")
            mats = tuple(dict(m) for m in mats_raw if isinstance(m, dict)) if isinstance(mats_raw, list) else ()
            hides_raw = entry.get("hide_meshes")
            hides = (
                tuple(str(x).strip() for x in hides_raw if isinstance(x, str) and x.strip())
                if isinstance(hides_raw, list)
                else ()
            )
            parsed.append(
                OutfitSpec(
                    id=oid,
                    label=lbl,
                    description=str(entry.get("description") or "").strip(),
                    materials=mats,
                    hide_meshes=hides,
                    equip_prop=str(entry.get("equip_prop") or "").strip(),
                    prop_slot=str(entry.get("prop_slot") or "neck").strip().lower() or "neck",
                )
            )
        if parsed:
            return tuple(parsed)
    return DEFAULT_HUMAN_OUTFITS


def outfit_by_id(character: Any | None, outfit_id: str) -> OutfitSpec:
    target = str(outfit_id or "default").strip()
    outfits = character_outfits(character)
    for item in outfits:
        if item.id == target:
            return item
    return outfits[0]


def accessory_by_id(acc_id: str, character: Any | None = None) -> AffectionAccessory | None:
    key = str(acc_id or "").strip()
    if character is not None:
        for item in character_exclusive_accessories(character):
            if item.id == key:
                return item
    return _ACCESSORY_MAP.get(key)


def hidden_action_by_id(action_id: str) -> AffectionAction | None:
    return _HIDDEN_ACTION_MAP.get(str(action_id or "").strip())


def unlocked_accessories(level: int = 1) -> tuple[AffectionAccessory, ...]:
    """All universal 3D accessories are freely available immediately (no level grind)."""

    _ = level
    return AFFECTION_ACCESSORIES


def unlocked_hidden_actions(level: int = 1) -> tuple[AffectionAction, ...]:
    """All showcase actions are freely available immediately (no level grind)."""

    _ = level
    return AFFECTION_HIDDEN_ACTIONS


def rewards_unlocked_at(level: int) -> tuple[tuple[AffectionAccessory, ...], tuple[AffectionAction, ...]]:
    """Kept for API compatibility; accessories & actions no longer require level unlocking."""

    _ = level
    return (), ()


def affection_level_info(xp: int) -> tuple[int, str, str, int, int]:
    """Return ``(level, title, badge, current_floor_xp, next_level_xp)`` for ``xp``."""

    val = max(0, int(xp))
    current = AFFECTION_LEVELS[0]
    next_xp = AFFECTION_LEVELS[-1][1]
    for idx, entry in enumerate(AFFECTION_LEVELS):
        if val >= entry[1]:
            current = entry
            next_xp = AFFECTION_LEVELS[idx + 1][1] if idx + 1 < len(AFFECTION_LEVELS) else entry[1]
        else:
            break
    return current[0], current[2], current[3], current[1], next_xp


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


@dataclass
class CharacterProgress:
    """Persistent companionship stats for a single character slug."""

    slug: str
    affection_xp: int = 0
    pats: int = 0
    feeds: int = 0
    chats: int = 0
    pomodoros: int = 0
    dances: int = 0
    companion_minutes: float = 0.0
    last_seen_date: str = ""
    streak_days: int = 0
    unlocked_milestones: list[str] = field(default_factory=list)
    #: Active Blender 3D accessories (universal + character-exclusive) equipped on this character.
    equipped_accessories: list[str] = field(default_factory=list)
    #: Active 3D outfit preset ID for this character.
    equipped_outfit: str = "default"
    #: Optional manual visibility overrides for built-in character meshes (e.g. shawl toggle).
    mesh_toggles: dict[str, bool] = field(default_factory=dict)
    #: Preserve unknown keys written by newer Deskling versions on round-trip.
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def level(self) -> int:
        return affection_level_info(self.affection_xp)[0]

    @property
    def title(self) -> str:
        return affection_level_info(self.affection_xp)[1]

    @property
    def badge(self) -> str:
        return affection_level_info(self.affection_xp)[2]

    def active_accessories(
        self,
        catalog_map: dict[str, AffectionAccessory] | None = None,
    ) -> list[str]:
        """Return valid 3D accessory IDs equipped on this character (no level lock!)."""

        cmap = catalog_map if catalog_map is not None else _ACCESSORY_MAP
        result: list[str] = []
        used_slots: set[str] = set()
        for acc_id in self.equipped_accessories:
            item = cmap.get(acc_id)
            if item is None:
                # Keep unknown/exclusive IDs intact if catalog_map wasn't passed
                if catalog_map is None and acc_id:
                    result.append(acc_id)
                continue
            if item.slot in used_slots:
                continue
            used_slots.add(item.slot)
            result.append(item.id)
        return result

    def set_accessory_equipped(
        self,
        acc_id: str,
        equipped: bool,
        *,
        catalog_map: dict[str, AffectionAccessory] | None = None,
    ) -> tuple[bool, str]:
        """Equip or remove a universal or character-exclusive 3D accessory (zero level gating)."""

        cmap = catalog_map if catalog_map is not None else _ACCESSORY_MAP
        item = cmap.get(str(acc_id or "").strip())
        if item is None:
            return False, "未知的 3D 饰品"
        cleaned = [x for x in self.active_accessories(cmap) if x != item.id]
        if equipped:
            # Replace any other accessory occupying the same slot (e.g. cat_ears <-> crown)
            cleaned = [x for x in cleaned if (cmap[x].slot != item.slot if x in cmap else True)]
            cleaned.append(item.id)
            self.equipped_accessories = cleaned
            return True, f"已佩戴 {item.label}"
        self.equipped_accessories = cleaned
        return True, f"已取下 {item.label}"

    def toggle_accessory(
        self,
        acc_id: str,
        *,
        catalog_map: dict[str, AffectionAccessory] | None = None,
    ) -> tuple[bool, str]:
        is_on = acc_id in self.active_accessories(catalog_map)
        return self.set_accessory_equipped(acc_id, not is_on, catalog_map=catalog_map)

    def auto_equip_new_level(self, new_level: int) -> list[AffectionAccessory]:
        _ = new_level
        return []

    def summary_text(self) -> str:
        lv, title, badge, floor_xp, next_xp = affection_level_info(self.affection_xp)
        if lv >= AFFECTION_LEVELS[-1][0]:
            return f"{badge} Lv.{lv} {title} · MAX ({self.affection_xp} XP)"
        return f"{badge} Lv.{lv} {title} · {self.affection_xp - floor_xp}/{next_xp - floor_xp} XP"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.extra)
        payload.update(
            {
                "affection_xp": int(self.affection_xp),
                "pats": int(self.pats),
                "feeds": int(self.feeds),
                "chats": int(self.chats),
                "pomodoros": int(self.pomodoros),
                "dances": int(self.dances),
                "companion_minutes": round(float(self.companion_minutes), 2),
                "last_seen_date": str(self.last_seen_date or ""),
                "streak_days": int(self.streak_days),
                "unlocked_milestones": sorted(set(str(x) for x in self.unlocked_milestones if x)),
                "equipped_accessories": list(dict.fromkeys(str(x).strip() for x in self.equipped_accessories if str(x).strip())),
                "equipped_outfit": str(self.equipped_outfit or "default"),
                "mesh_toggles": {str(k).strip(): bool(v) for k, v in self.mesh_toggles.items() if str(k).strip()},
            }
        )
        return payload

    @classmethod
    def from_dict(cls, slug: str, raw: dict[str, Any]) -> "CharacterProgress":
        known = {
            "affection_xp",
            "pats",
            "feeds",
            "chats",
            "pomodoros",
            "dances",
            "companion_minutes",
            "last_seen_date",
            "streak_days",
            "unlocked_milestones",
            "equipped_accessories",
            "equipped_outfit",
            "mesh_toggles",
        }
        extra = {k: v for k, v in raw.items() if k not in known}
        milestones_raw = raw.get("unlocked_milestones")
        milestones = (
            [str(x) for x in milestones_raw if isinstance(x, str) and x.strip()]
            if isinstance(milestones_raw, list)
            else []
        )
        equipped_raw = raw.get("equipped_accessories")
        equipped = (
            [str(x).strip() for x in equipped_raw if isinstance(x, str) and x.strip()]
            if isinstance(equipped_raw, list)
            else []
        )
        outfit = str(raw.get("equipped_outfit") or "default").strip() or "default"
        toggles_raw = raw.get("mesh_toggles")
        mesh_toggles = (
            {str(k).strip(): bool(v) for k, v in toggles_raw.items() if str(k).strip()}
            if isinstance(toggles_raw, dict)
            else {}
        )
        return cls(
            slug=slug,
            affection_xp=_safe_int(raw.get("affection_xp")),
            pats=_safe_int(raw.get("pats")),
            feeds=_safe_int(raw.get("feeds")),
            chats=_safe_int(raw.get("chats")),
            pomodoros=_safe_int(raw.get("pomodoros")),
            dances=_safe_int(raw.get("dances")),
            companion_minutes=_safe_float(raw.get("companion_minutes")),
            last_seen_date=str(raw.get("last_seen_date") or ""),
            streak_days=_safe_int(raw.get("streak_days")),
            unlocked_milestones=sorted(set(milestones)),
            equipped_accessories=equipped,
            equipped_outfit=outfit,
            mesh_toggles=mesh_toggles,
            extra=extra,
        )

    def merge_from(self, other: "CharacterProgress") -> None:
        """Lossless monotonic merge so version upgrades or sync imports never lose progress."""

        self.affection_xp = max(self.affection_xp, other.affection_xp)
        self.pats = max(self.pats, other.pats)
        self.feeds = max(self.feeds, other.feeds)
        self.chats = max(self.chats, other.chats)
        self.pomodoros = max(self.pomodoros, other.pomodoros)
        self.dances = max(self.dances, other.dances)
        self.companion_minutes = max(self.companion_minutes, other.companion_minutes)
        self.streak_days = max(self.streak_days, other.streak_days)
        if other.last_seen_date > self.last_seen_date:
            self.last_seen_date = other.last_seen_date
        self.unlocked_milestones = sorted(set(self.unlocked_milestones) | set(other.unlocked_milestones))
        if not self.equipped_accessories and other.equipped_accessories:
            self.equipped_accessories = list(other.equipped_accessories)
        else:
            seen_ids = set(self.equipped_accessories)
            seen_slots = {_ACCESSORY_MAP[x].slot for x in self.equipped_accessories if x in _ACCESSORY_MAP}
            for acc_id in other.equipped_accessories:
                if acc_id in seen_ids:
                    continue
                item = _ACCESSORY_MAP.get(acc_id)
                if item is None or item.slot not in seen_slots:
                    self.equipped_accessories.append(acc_id)
                    seen_ids.add(acc_id)
                    if item is not None:
                        seen_slots.add(item.slot)
        if self.equipped_outfit == "default" and other.equipped_outfit and other.equipped_outfit != "default":
            self.equipped_outfit = other.equipped_outfit
        for k, v in other.extra.items():
            self.extra.setdefault(k, v)


@dataclass
class CompanionProfile:
    """Unified user-level companion progression profile synced across all versions."""

    schema_version: int = PROFILE_SCHEMA_VERSION
    last_app_version: str = __version__
    updated_at: str = field(default_factory=_utc_now_iso)
    total_pomodoros: int = 0
    total_health_breaks: int = 0
    characters: dict[str, CharacterProgress] = field(default_factory=dict)
    #: Preserve top-level keys written by future Deskling releases.
    extra: dict[str, Any] = field(default_factory=dict)
    _dirty: bool = field(default=False, repr=False, compare=False)

    def for_character(self, slug: str) -> CharacterProgress:
        key = str(slug or "").strip() or "default"
        prog = self.characters.get(key)
        if prog is None:
            prog = CharacterProgress(slug=key)
            self.characters[key] = prog
        return prog

    def check_in_today(self, slug: str, today: str | None = None) -> tuple[bool, int, int | None]:
        """Record daily check-in for ``slug``.

        Returns ``(is_first_today, streak_days, new_level_if_leveled_up)``.
        """

        day_str = today or date.today().isoformat()
        prog = self.for_character(slug)
        if prog.last_seen_date == day_str:
            return False, prog.streak_days, None
        prev_day = prog.last_seen_date
        try:
            if prev_day and (date.fromisoformat(day_str) - date.fromisoformat(prev_day)).days == 1:
                prog.streak_days = max(1, prog.streak_days + 1)
            else:
                prog.streak_days = 1
        except ValueError:
            prog.streak_days = 1
        prog.last_seen_date = day_str
        leveled = self.record_interaction(slug, "checkin", xp=10)
        return True, prog.streak_days, leveled

    def record_interaction(self, slug: str, kind: str, *, xp: int = 0) -> int | None:
        """Award affection XP & increment activity counters; returns new level if leveled up."""

        prog = self.for_character(slug)
        old_level = prog.level
        if kind == "pat":
            prog.pats += 1
        elif kind == "feed":
            prog.feeds += 1
        elif kind == "chat":
            prog.chats += 1
        elif kind == "pomodoro":
            prog.pomodoros += 1
            self.total_pomodoros += 1
        elif kind == "dance":
            prog.dances += 1
        elif kind == "health_break":
            self.total_health_breaks += 1
        prog.affection_xp += max(0, int(xp))
        new_level = prog.level
        if new_level > old_level:
            for lv in range(old_level + 1, new_level + 1):
                milestone = f"lv{lv}"
                if milestone not in prog.unlocked_milestones:
                    prog.unlocked_milestones.append(milestone)
                prog.auto_equip_new_level(lv)
        self.updated_at = _utc_now_iso()
        self.last_app_version = __version__
        self._dirty = True
        return new_level if new_level > old_level else None

    def add_companion_minutes(self, slug: str, minutes: float) -> int | None:
        if minutes <= 0:
            return None
        prog = self.for_character(slug)
        old_whole = int(prog.companion_minutes)
        prog.companion_minutes += float(minutes)
        new_whole = int(prog.companion_minutes)
        self._dirty = True
        # Award +1 gentle XP every 5 minutes of active desktop companionship
        bonus = (new_whole // 5) - (old_whole // 5)
        if bonus > 0:
            return self.record_interaction(slug, "companion", xp=bonus)
        return None

    def merge_from(self, other: "CompanionProfile") -> None:
        """Conflict-free merge of another profile (migration, multi-install sync, or import)."""

        self.schema_version = max(self.schema_version, other.schema_version, PROFILE_SCHEMA_VERSION)
        self.total_pomodoros = max(self.total_pomodoros, other.total_pomodoros)
        self.total_health_breaks = max(self.total_health_breaks, other.total_health_breaks)
        for slug, oprog in other.characters.items():
            if slug in self.characters:
                self.characters[slug].merge_from(oprog)
            else:
                self.characters[slug] = CharacterProgress.from_dict(slug, oprog.to_dict())
        for k, v in other.extra.items():
            self.extra.setdefault(k, v)
        self.updated_at = _utc_now_iso()
        self.last_app_version = __version__
        self._dirty = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.extra)
        payload.update(
            {
                "schema_version": max(self.schema_version, PROFILE_SCHEMA_VERSION),
                "last_app_version": __version__,
                "updated_at": self.updated_at or _utc_now_iso(),
                "total_pomodoros": int(self.total_pomodoros),
                "total_health_breaks": int(self.total_health_breaks),
                "characters": {
                    slug: prog.to_dict() for slug, prog in sorted(self.characters.items())
                },
            }
        )
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "CompanionProfile":
        known = {
            "schema_version",
            "last_app_version",
            "updated_at",
            "total_pomodoros",
            "total_health_breaks",
            "characters",
        }
        extra = {k: v for k, v in raw.items() if k not in known}
        chars_raw = raw.get("characters")
        chars: dict[str, CharacterProgress] = {}
        if isinstance(chars_raw, dict):
            for slug, item in chars_raw.items():
                if isinstance(slug, str) and isinstance(item, dict):
                    chars[slug] = CharacterProgress.from_dict(slug, item)
        return cls(
            schema_version=max(1, _safe_int(raw.get("schema_version"), PROFILE_SCHEMA_VERSION)),
            last_app_version=str(raw.get("last_app_version") or __version__),
            updated_at=str(raw.get("updated_at") or _utc_now_iso()),
            total_pomodoros=_safe_int(raw.get("total_pomodoros")),
            total_health_breaks=_safe_int(raw.get("total_health_breaks")),
            characters=chars,
            extra=extra,
        )

    @classmethod
    def _read_one(cls, path: Path) -> "CompanionProfile | None":
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                return cls.from_dict(raw)
        except Exception as exc:
            log.warning("读取养成档案失败 (%s): %s", path, exc)
        return None

    @classmethod
    def load_synced(
        cls,
        primary_path: Path,
        *,
        backup_path: Path | None = None,
        legacy_paths: tuple[Path, ...] = (),
    ) -> "CompanionProfile":
        """Load the unified profile, auto-recovering from backup and merging legacy files."""

        profile = cls._read_one(primary_path)
        recovered = False
        if profile is None and backup_path is not None:
            profile = cls._read_one(backup_path)
            if profile is not None:
                log.info("已从备份恢复跨版本养成档案：%s", backup_path)
                recovered = True
        if profile is None:
            profile = cls()

        merged_legacy = False
        for legacy in legacy_paths:
            try:
                if legacy.resolve() == primary_path.resolve():
                    continue
            except OSError:
                pass
            other = cls._read_one(legacy)
            if other is not None:
                profile.merge_from(other)
                merged_legacy = True

        # Upgrade schema/version metadata immediately on cross-version launch
        if recovered or merged_legacy or profile.last_app_version != __version__:
            profile.last_app_version = __version__
            try:
                profile.save(primary_path, backup_path=backup_path)
            except Exception:
                log.debug("自动同步养成档案失败", exc_info=True)
        return profile

    def save(self, path: Path, *, backup_path: Path | None = None) -> None:
        """Atomically save profile and keep a rolling backup for crash resilience."""

        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"
        if backup_path is not None and path.is_file():
            try:
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_bak = backup_path.with_suffix(".json.tmp")
                tmp_bak.write_bytes(path.read_bytes())
                tmp_bak.replace(backup_path)
            except OSError:
                pass
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        self._dirty = False
