"""Multi-pet desktop social encounter detection and banter choreography."""

from __future__ import annotations

import math
import random
import time
import weakref
from typing import TYPE_CHECKING, Callable, Sequence

from .model import Activity, Expression

if TYPE_CHECKING:
    from .window import PetWindow

_ELIGIBLE_MODES = frozenset({Activity.IDLE.value, Activity.WALK.value, Activity.SIT.value})
_INITIATOR_ACTIONS = ("wave", "bow", "wave")
_REPLY_ACTIONS = ("wave", "shy", "jump")


class SocialCoordinator:
    """Detects nearby desktop pets and orchestrates natural mutual greetings."""

    def __init__(
        self,
        *,
        global_cooldown: float = 22.0,
        pair_cooldown: float = 55.0,
        rng: random.Random | None = None,
    ) -> None:
        self.global_cooldown = max(2.0, float(global_cooldown))
        self.pair_cooldown = max(5.0, float(pair_cooldown))
        self._rng = rng or random.Random()
        self._last_global = 0.0
        self._pair_last: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        self._last_global = 0.0
        self._pair_last.clear()

    @staticmethod
    def is_window_eligible(window: "PetWindow", now: float) -> bool:
        try:
            if not window.isVisible():
                return False
        except RuntimeError:
            return False
        if window.sleeping or window.mode not in _ELIGIBLE_MODES:
            return False
        if window._bubble is not None and now < window._bubble.hold_until:
            return False
        return True

    @staticmethod
    def are_windows_nearby(a: "PetWindow", b: "PetWindow") -> bool:
        ca = a.window_center()
        cb = b.window_center()
        dx = abs(ca.x() - cb.x())
        dy = abs(ca.y() - cb.y())
        max_dx = max(220.0, float(a._pet_w + b._pet_w) * 1.15)
        max_dy = max(140.0, float(max(a._pet_h, b._pet_h)) * 0.72)
        return dx <= max_dx and dy <= max_dy

    def find_encounter_pair(
        self,
        windows: Sequence["PetWindow"],
        now: float | None = None,
    ) -> tuple["PetWindow", "PetWindow"] | None:
        """Return an eligible nearby pair ``(initiator, partner)`` if cooldowns allow."""

        t = time.monotonic() if now is None else now
        if self._last_global > 0.0 and (t - self._last_global) < self.global_cooldown:
            return None

        eligible = [w for w in windows if self.is_window_eligible(w, t)]
        if len(eligible) < 2:
            return None

        candidates: list[tuple[float, PetWindow, PetWindow]] = []
        for i in range(len(eligible)):
            for j in range(i + 1, len(eligible)):
                a = eligible[i]
                b = eligible[j]
                if not self.are_windows_nearby(a, b):
                    continue
                pair_key = (min(a.config.slug, b.config.slug), max(a.config.slug, b.config.slug))
                last_pair = self._pair_last.get(pair_key, 0.0)
                if last_pair > 0.0 and (t - last_pair) < self.pair_cooldown:
                    continue
                ca = a.window_center()
                cb = b.window_center()
                dist = math.hypot(ca.x() - cb.x(), ca.y() - cb.y())
                candidates.append((dist, a, b))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0])
        _dist, first, second = candidates[0]
        if self._rng.random() < 0.5:
            return second, first
        return first, second

    def mark_encounter(self, a: "PetWindow", b: "PetWindow", now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        pair_key = (min(a.config.slug, b.config.slug), max(a.config.slug, b.config.slug))
        self._last_global = t
        self._pair_last[pair_key] = t

    @staticmethod
    def _format_line(template: str, other_name: str) -> str:
        try:
            return template.format(other=other_name)
        except Exception:
            return template

    def trigger_encounter(
        self,
        initiator: "PetWindow",
        partner: "PetWindow",
        schedule: Callable[[int, Callable[[], None]], None],
        now: float | None = None,
    ) -> None:
        """Choreograph a two-step mutual greeting between two nearby pets."""

        t = time.monotonic() if now is None else now
        self.mark_encounter(initiator, partner, t)

        init_center = initiator.window_center()
        part_center = partner.window_center()
        initiator.face_towards_x(float(part_center.x()))
        partner.face_towards_x(float(init_center.x()))

        if initiator.mode == Activity.WALK.value:
            initiator._set_mode(Activity.IDLE.value)
        initiator.model.pulse(Expression.HAPPY.value, 2.6)
        initiator.perform_action(self._rng.choice(_INITIATOR_ACTIONS), 2.4)
        initiator._spawn_sparkles(3)
        greet_tpl = initiator.config.pick_line("social_greet", fallback="greet", rng=self._rng)
        initiator.say(
            self._format_line(greet_tpl, partner.config.name),
            priority=1,
            duration=3.4,
            voice_kind="happy",
        )

        init_ref = weakref.ref(initiator)
        part_ref = weakref.ref(partner)

        def _reply() -> None:
            init_win = init_ref()
            part_win = part_ref()
            if init_win is None or part_win is None:
                return
            now_reply = time.monotonic()
            if not self.is_window_eligible(part_win, now_reply):
                return
            try:
                if not init_win.isVisible():
                    return
                part_win.face_towards_x(float(init_win.window_center().x()))
            except RuntimeError:
                return
            if part_win.mode == Activity.WALK.value:
                part_win._set_mode(Activity.IDLE.value)
            part_win.model.pulse(Expression.HAPPY.value, 2.8)
            part_win.perform_action(self._rng.choice(_REPLY_ACTIONS), 2.2)
            part_win._spawn_hearts(3)
            reply_tpl = part_win.config.pick_line("social_reply", fallback="pat", rng=self._rng)
            part_win.say(
                self._format_line(reply_tpl, init_win.config.name),
                priority=1,
                duration=3.4,
                voice_kind="happy",
            )

        schedule(1350, _reply)
