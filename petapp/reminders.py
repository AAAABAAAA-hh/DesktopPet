"""Cross-version persistent scheduled reminders and lightweight desktop todo list.

Stored under ``%APPDATA%\\Deskling\\`` (via ``paths.REMINDERS_FILE`` and
``paths.TODOS_FILE``) using atomic writes so reminders and todos survive app
restarts and version upgrades cleanly.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


@dataclass
class ReminderItem:
    """A persisted one-shot timed desktop reminder."""

    id: str
    slug: str
    label: str
    due_ts: float
    created_ts: float

    def remaining_seconds(self, now: float | None = None) -> float:
        cur = time.time() if now is None else float(now)
        return self.due_ts - cur


class ReminderStore:
    """Atomic JSON store for upcoming timed reminders."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._items: list[ReminderItem] = []
        self.load()

    def load(self) -> None:
        self._items = []
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            log.warning("读取提醒列表失败，将使用空列表：%s", exc)
            return
        if not isinstance(raw, list):
            return
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            rid = str(entry.get("id") or "").strip()
            label = str(entry.get("label") or "").strip()
            if not rid or not label:
                continue
            try:
                due_ts = float(entry["due_ts"])
                created_ts = float(entry.get("created_ts") or due_ts)
            except (KeyError, TypeError, ValueError):
                continue
            slug = str(entry.get("slug") or "").strip()
            self._items.append(
                ReminderItem(id=rid, slug=slug, label=label[:60], due_ts=due_ts, created_ts=created_ts)
            )
        self._items.sort(key=lambda it: it.due_ts)

    def save(self) -> None:
        try:
            _atomic_write_json(self.path, [asdict(it) for it in self._items])
        except OSError as exc:
            log.warning("保存提醒列表失败：%s", exc)

    def list_items(self) -> list[ReminderItem]:
        return list(self._items)

    def add(
        self,
        label: str,
        delay_seconds: float,
        *,
        slug: str = "",
        now: float | None = None,
    ) -> ReminderItem:
        cur = time.time() if now is None else float(now)
        delay = max(5.0, min(86400.0, float(delay_seconds)))
        item = ReminderItem(
            id=uuid.uuid4().hex[:10],
            slug=str(slug or "").strip(),
            label=str(label or "时间到啦！").strip()[:60] or "时间到啦！",
            due_ts=cur + delay,
            created_ts=cur,
        )
        self._items.append(item)
        self._items.sort(key=lambda it: it.due_ts)
        if len(self._items) > 32:
            self._items = self._items[:32]
        self.save()
        return item

    def remove(self, reminder_id: str) -> bool:
        before = len(self._items)
        self._items = [it for it in self._items if it.id != reminder_id]
        if len(self._items) != before:
            self.save()
            return True
        return False

    def pop_due(self, now: float | None = None, *, grace_expired_seconds: float = 3600.0) -> tuple[list[ReminderItem], list[ReminderItem]]:
        """Partition due reminders into ``(fire_now, discarded_stale)`` and persist.

        Reminders overdue within ``grace_expired_seconds`` are returned to fire
        gently after restart; very old ones are silently dropped.
        """

        cur = time.time() if now is None else float(now)
        fire: list[ReminderItem] = []
        stale: list[ReminderItem] = []
        keep: list[ReminderItem] = []
        for it in self._items:
            if it.due_ts <= cur:
                if cur - it.due_ts <= grace_expired_seconds:
                    fire.append(it)
                else:
                    stale.append(it)
            else:
                keep.append(it)
        if fire or stale:
            self._items = keep
            self.save()
        return fire, stale


@dataclass
class TodoItem:
    """A lightweight desktop todo item paired with celebratory pet reactions."""

    id: str
    text: str
    done: bool = False
    created_ts: float = 0.0


class TodoStore:
    """Atomic JSON store for lightweight desktop companion todos."""

    def __init__(self, path: Path, *, max_items: int = 40) -> None:
        self.path = Path(path)
        self.max_items = max(5, int(max_items))
        self._items: list[TodoItem] = []
        self.load()

    def load(self) -> None:
        self._items = []
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            log.warning("读取待办清单失败，将使用空列表：%s", exc)
            return
        if not isinstance(raw, list):
            return
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            tid = str(entry.get("id") or "").strip()
            text = str(entry.get("text") or "").strip()
            if not tid or not text:
                continue
            self._items.append(
                TodoItem(
                    id=tid,
                    text=text[:80],
                    done=bool(entry.get("done", False)),
                    created_ts=float(entry.get("created_ts") or 0.0),
                )
            )

    def save(self) -> None:
        try:
            _atomic_write_json(self.path, [asdict(it) for it in self._items])
        except OSError as exc:
            log.warning("保存待办清单失败：%s", exc)

    def list_items(self) -> list[TodoItem]:
        return list(self._items)

    def pending_items(self) -> list[TodoItem]:
        return [it for it in self._items if not it.done]

    def add(self, text: str) -> TodoItem | None:
        cleaned = str(text or "").strip()[:80]
        if not cleaned:
            return None
        item = TodoItem(id=uuid.uuid4().hex[:10], text=cleaned, done=False, created_ts=time.time())
        self._items.insert(0, item)
        if len(self._items) > self.max_items:
            self._items = self._items[: self.max_items]
        self.save()
        return item

    def set_done(self, item_id: str, done: bool) -> TodoItem | None:
        for it in self._items:
            if it.id == item_id:
                it.done = bool(done)
                self.save()
                return it
        return None

    def remove(self, item_id: str) -> bool:
        before = len(self._items)
        self._items = [it for it in self._items if it.id != item_id]
        if len(self._items) != before:
            self.save()
            return True
        return False

    def clear_completed(self) -> int:
        before = len(self._items)
        self._items = [it for it in self._items if not it.done]
        removed = before - len(self._items)
        if removed:
            self.save()
        return removed
