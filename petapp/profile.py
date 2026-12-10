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
        }
        extra = {k: v for k, v in raw.items() if k not in known}
        milestones_raw = raw.get("unlocked_milestones")
        milestones = (
            [str(x) for x in milestones_raw if isinstance(x, str) and x.strip()]
            if isinstance(milestones_raw, list)
            else []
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
            milestone = f"lv{new_level}"
            if milestone not in prog.unlocked_milestones:
                prog.unlocked_milestones.append(milestone)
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
