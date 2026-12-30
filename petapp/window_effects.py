"""Extracted particle effects & companion celebration reactions for ``PetWindow``.

Keeping particle physics and high-level social/progression reactions in a
dedicated module keeps ``petapp/window.py`` focused on window lifecycle,
Qt input handling, and state coordination.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

from PyQt6.QtGui import QColor

from .model import Activity, Expression
from .overlays import MAX_PARTICLES, Particle

if TYPE_CHECKING:
    from .window import PetWindow


def add_particle(win: "PetWindow", particle: Particle) -> None:
    win._particles.append(particle)
    if len(win._particles) > MAX_PARTICLES:
        del win._particles[: len(win._particles) - MAX_PARTICLES]


def spawn_hearts(win: "PetWindow", count: int) -> None:
    hx, hy, hw, _hh = win.config.head_rect
    cx = win._side + (hx + hw / 2) * win._pet_w
    cy = win._top_space + max(0.0, hy) * win._pet_h
    for _ in range(count):
        add_particle(
            win,
            Particle(
                kind="heart",
                x=cx + win._rng.uniform(-win._pet_w * 0.28, win._pet_w * 0.28),
                y=cy + win._rng.uniform(-14, 10),
                vx=win._rng.uniform(-22, 22),
                vy=win._rng.uniform(-62, -32),
                life=win._rng.uniform(0.85, 1.35),
                max_life=1.35,
                size=win._rng.uniform(10, 15),
                colour=QColor(win._rng.choice(("#FF6B8B", "#FF8FA3", "#FFB3C1"))),
            ),
        )


def spawn_music_note(win: "PetWindow", *, symbol: str = "", count: int = 1) -> None:
    hx, hy, hw, _hh = win.config.head_rect
    cx = win._side + (hx + hw * 0.5) * win._pet_w
    cy = win._top_space + max(0.0, hy) * win._pet_h
    palette = ("#FF6B8B", "#7B68EE", "#38BDF8", "#F59E0B", "#34D399")
    for _ in range(max(1, count)):
        text = symbol or win._rng.choice(("🎵", "🎶"))
        add_particle(
            win,
            Particle(
                kind="note",
                x=cx + win._rng.uniform(-win._pet_w * 0.36, win._pet_w * 0.36),
                y=cy + win._rng.uniform(-12.0, 10.0),
                vx=win._rng.uniform(-18.0, 18.0),
                vy=win._rng.uniform(-44.0, -24.0),
                life=win._rng.uniform(1.1, 1.7),
                max_life=1.7,
                size=win._rng.uniform(13.0, 17.0),
                colour=QColor(win._rng.choice(palette)),
                text=text,
                phase=win._rng.uniform(0.0, math.tau),
            ),
        )


def spawn_confetti(win: "PetWindow", count: int = 28) -> None:
    """Burst festive fluttering confetti ribbons above the character."""

    hx, hy, hw, _hh = win.config.head_rect
    cx = win._side + (hx + hw * 0.5) * win._pet_w
    cy = win._top_space + max(0.0, hy) * win._pet_h
    palette = ("#FF6B8B", "#FFD166", "#56CFE1", "#80ED99", "#B388FF", "#FF9F1C")
    for _ in range(max(1, count)):
        add_particle(
            win,
            Particle(
                kind="confetti",
                x=cx + win._rng.uniform(-win._pet_w * 0.45, win._pet_w * 0.45),
                y=cy + win._rng.uniform(-24.0, 12.0),
                vx=win._rng.uniform(-110.0, 110.0),
                vy=win._rng.uniform(-185.0, -75.0),
                life=win._rng.uniform(1.4, 2.3),
                max_life=2.3,
                size=win._rng.uniform(7.5, 11.5),
                colour=QColor(win._rng.choice(palette)),
                gravity=220.0,
                phase=win._rng.uniform(0.0, math.tau),
            ),
        )


def spawn_sparkles(win: "PetWindow", count: int) -> None:
    hx, hy, hw, hh = win.config.head_rect
    cx = win._side + (hx + hw / 2) * win._pet_w
    cy = win._top_space + (hy + hh * 0.35) * win._pet_h
    for _ in range(count):
        add_particle(
            win,
            Particle(
                kind="sparkle",
                x=cx + win._rng.uniform(-win._pet_w * 0.34, win._pet_w * 0.34),
                y=cy + win._rng.uniform(-win._pet_h * 0.18, win._pet_h * 0.18),
                vx=win._rng.uniform(-15, 15),
                vy=win._rng.uniform(-35, -12),
                life=win._rng.uniform(0.55, 0.95),
                max_life=0.95,
                size=win._rng.uniform(5, 10),
                colour=QColor(win._rng.choice(("#FFD166", "#FFEBB0", "#FFF7DE"))),
            ),
        )


def spawn_crumbs(win: "PetWindow", count: int, dirty: bool = False) -> None:
    mx = win._side + win.config.mouth[0] * win._pet_w
    my = win._top_space + win.config.mouth[1] * win._pet_h
    colors = ("#D39A55", "#A56A3A", "#E4B57D") if not dirty else ("#6F8B4D", "#9EAD65", "#4B5D35")
    for _ in range(count):
        add_particle(
            win,
            Particle(
                kind="crumb",
                x=mx + win._rng.uniform(-10, 10),
                y=my + win._rng.uniform(-4, 8),
                vx=win._rng.uniform(-60, 60),
                vy=win._rng.uniform(-90, -20),
                life=win._rng.uniform(0.35, 0.7),
                max_life=0.7,
                size=win._rng.uniform(2.5, 5.0),
                colour=QColor(win._rng.choice(colors)),
                gravity=420.0,
            ),
        )


def spawn_dust(win: "PetWindow") -> None:
    cx = win._side + win._pet_w / 2
    cy = win._top_space + win._pet_h - 5
    for _ in range(7):
        add_particle(
            win,
            Particle(
                kind="dust",
                x=cx + win._rng.uniform(-win._pet_w * 0.3, win._pet_w * 0.3),
                y=cy + win._rng.uniform(-3, 3),
                vx=win._rng.uniform(-42, 42),
                vy=win._rng.uniform(-36, -8),
                life=win._rng.uniform(0.3, 0.55),
                max_life=0.55,
                size=win._rng.uniform(5, 12),
                colour=QColor(121, 103, 92, 95),
            ),
        )


def spawn_zzz(win: "PetWindow", count: int = 1) -> None:
    """Float sleeping 💤 puffs just above the head."""

    hx, hy, hw, _hh = win.config.head_rect
    cx = win._side + (hx + hw * 0.88) * win._pet_w
    cy = win._top_space + (hy - 0.015) * win._pet_h
    base_size = max(14.0, win._pet_w * 0.10)
    for i in range(count):
        size = base_size * win._rng.uniform(0.86, 1.12)
        add_particle(
            win,
            Particle(
                kind="zzz",
                x=cx + i * size * 0.5,
                y=cy - i * size * 0.35,
                vx=win._rng.uniform(4, 11),
                vy=win._rng.uniform(-18, -11),
                life=win._rng.uniform(1.7, 2.5),
                max_life=2.5,
                size=size,
                colour=QColor(126, 150, 205),
                text="💤",
                phase=win._rng.uniform(0.0, math.tau),
            ),
        )


def track_head_mouse_shake(win: "PetWindow", now: float, look_x: float, look_y: float) -> None:
    """Detect rapid cursor back-and-forth shaking near the pet's head -> dizzy easter egg."""

    if (
        win._mode not in {Activity.IDLE.value, Activity.SIT.value}
        or now < win._dizzy_cooldown
        or abs(look_y) > 0.65
    ):
        win._shake_flips = 0
        return
    dx = look_x - win._shake_last_x
    win._shake_last_x = look_x
    if abs(dx) < 0.14:
        if now - win._shake_window_start > 1.25:
            win._shake_flips = 0
        return
    direction = 1 if dx > 0 else -1
    if win._shake_flips == 0:
        win._shake_window_start = now
        win._shake_last_dir = direction
        win._shake_flips = 1
    elif direction != win._shake_last_dir:
        win._shake_last_dir = direction
        if now - win._shake_window_start <= 1.25:
            win._shake_flips += 1
            if win._shake_flips >= 6:
                win._shake_flips = 0
                trigger_dizzy(win)
        else:
            win._shake_window_start = now
            win._shake_flips = 1


def trigger_dizzy(win: "PetWindow") -> None:
    """Playful dizzy reaction when user shakes the cursor rapidly across the pet's face."""

    now = time.monotonic()
    win._dizzy_cooldown = now + 12.0
    win._trigger_zone_feedback("dizzy", 1)
    win.model.pulse(Expression.HIT.value, 1.9)
    spawn_music_note(win, symbol="💫", count=3)
    win.say(win.config.pick_line("dizzy", fallback="poke"), priority=1, duration=3.0, voice_kind="poke")
    win._play_sfx("pop")


def apply_chat_reply(win: "PetWindow", reply: Any) -> None:
    """Express an AI chat reply via bubble, expression, optional action, and TTS."""

    mood = str(getattr(reply, "mood", "happy") or "happy").lower()
    expr_map = {
        "happy": Expression.HAPPY.value,
        "angry": Expression.ANGRY.value,
        "sad": Expression.SAD.value,
        "surprised": Expression.HIT.value,
        "smug": Expression.SMUG.value,
    }
    if mood in expr_map:
        win.model.pulse(expr_map[mood], 3.0)
    action = str(getattr(reply, "action", "") or "").strip().lower()
    valid_actions = {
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
    if action in valid_actions and win._mode in {
        Activity.IDLE.value,
        Activity.SIT.value,
        Activity.WALK.value,
    }:
        win.perform_action(action, 2.6)
    spawn_hearts(win, 2) if mood == "happy" else spawn_sparkles(win, 2)
    voice_kind = "angry" if mood == "angry" else "happy"
    bubble_line = getattr(reply, "bubble_text", "") or str(getattr(reply, "text", ""))
    win.say(bubble_line, priority=2, duration=5.0, voice_kind=voice_kind)


def celebrate_level_up(win: "PetWindow", new_level: int, title: str, badge: str) -> None:
    """Festive celebration when companion affection reaches a new milestone."""

    win.model.pulse(Expression.HAPPY.value, 4.2)
    spawn_confetti(win, 36)
    spawn_hearts(win, 5)
    win._play_sfx("sparkle")
    if win._mode in {Activity.IDLE.value, Activity.SIT.value, Activity.WALK.value}:
        win.perform_action("cheer_victory" if new_level >= 4 else "jump", 2.8 if new_level >= 4 else 2.2)
    line = win.config.pick_line("level_up", fallback="pat")
    win.say(
        f"{badge} 陪伴羁绊升至 Lv.{new_level}「{title}」！{line}",
        priority=2,
        duration=5.8,
        voice_kind="happy",
    )


def trigger_health_reminder(win: "PetWindow") -> bool:
    """Gentle stretch + water break reminder when idle/available."""

    if win._mode not in {Activity.IDLE.value, Activity.SIT.value, Activity.WALK.value}:
        return False
    win.perform_action("stretch", 2.8)
    spawn_sparkles(win, 4)
    win._play_sfx("sparkle")
    win.say(
        win.config.pick_line("health_break", fallback="work"),
        priority=1,
        duration=5.5,
        voice_kind="happy",
    )
    return True
