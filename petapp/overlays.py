"""Speech bubbles, floating particles, ambient overlays, and 2D sprite painting."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap

from .model import Activity
from .theme import emoji_font, font

if TYPE_CHECKING:
    from .rig import RigPose
    from .window import PetWindow

MAX_PARTICLES = 80
BUBBLE_HOLD = 2.5
BUBBLE_FADE = 0.4


@dataclass
class Bubble:
    text: str
    born: float
    hold_until: float
    expires: float
    priority: int = 1
    voice: str = ""

    def alpha(self, now: float) -> float:
        if now <= self.hold_until:
            return 1.0
        remaining = self.expires - now
        if remaining <= 0:
            return 0.0
        return max(0.0, min(1.0, remaining / BUBBLE_FADE))


@dataclass
class Particle:
    kind: str
    x: float
    y: float
    vx: float
    vy: float
    life: float
    max_life: float
    size: float
    colour: QColor
    gravity: float = 0.0
    text: str = ""
    phase: float = 0.0


@dataclass(frozen=True)
class _CachedBubbleLayout:
    lines: tuple[str, ...]
    bfont: QFont
    ascent: float
    line_spacing: float
    bubble_w: float
    bubble_h: float
    bx: float
    top: float
    tail_x: float
    tail_length: float
    comic_path: QPainterPath


class OverlayPainter:
    """Paints speech bubbles (with cached text layout/paths), particles, and badges."""

    def __init__(self) -> None:
        self._bubble_cache_key: tuple[str, int, int, int, int] | None = None
        self._bubble_cache_val: _CachedBubbleLayout | None = None

    def invalidate(self) -> None:
        self._bubble_cache_key = None
        self._bubble_cache_val = None

    @staticmethod
    def wrap_bubble_text(text: str, fm: QFontMetricsF, max_width: float) -> list[str]:
        """Greedy character wrap that behaves for both CJK and Latin text."""

        lines: list[str] = []
        for paragraph in str(text).splitlines() or [""]:
            paragraph = paragraph.rstrip()
            if not paragraph:
                lines.append("")
                continue
            current = ""
            for ch in paragraph:
                candidate = current + ch
                if current and fm.horizontalAdvance(candidate) > max_width:
                    cut = current.rfind(" ")
                    if cut >= max(1, len(current) // 3):
                        lines.append(current[:cut].rstrip())
                        current = current[cut + 1 :] + ch
                    else:
                        lines.append(current.rstrip())
                        current = ch.lstrip()
                else:
                    current = candidate
            if current:
                lines.append(current)
        if not lines:
            return [""]
        if len(lines) > 5:
            lines = lines[:5]
            last = lines[-1]
            while last and fm.horizontalAdvance(last + "…") > max_width:
                last = last[:-1]
            lines[-1] = last.rstrip() + "…"
        return lines

    def bubble_metrics(
        self, text: str, win_width: int, top_space: int
    ) -> tuple[list[str], QFont, float, float]:
        max_text_width = max(118.0, min(282.0, win_width - 66.0))
        chosen_lines: list[str] = [text]
        chosen_font = font(10.6, QFont.Weight.Medium)
        chosen_fm = QFontMetricsF(chosen_font)
        for size in (10.6, 10.0, 9.4, 8.8):
            candidate = font(size, QFont.Weight.Medium)
            metrics = QFontMetricsF(candidate)
            lines = self.wrap_bubble_text(text, metrics, max_text_width)
            height = metrics.lineSpacing() * len(lines) + 26.0
            chosen_lines, chosen_font, chosen_fm = lines, candidate, metrics
            if height <= top_space - 20:
                break
        content_width = max((chosen_fm.horizontalAdvance(line) for line in chosen_lines), default=52.0)
        bubble_w = min(win_width - 24.0, max(112.0, content_width + 42.0))
        bubble_h = chosen_fm.lineSpacing() * len(chosen_lines) + 26.0
        return chosen_lines, chosen_font, bubble_w, bubble_h

    def _get_bubble_layout(
        self, text: str, win_width: int, top_space: int, side: int, pet_w: int
    ) -> _CachedBubbleLayout:
        key = (text, win_width, top_space, side, pet_w)
        if self._bubble_cache_key == key and self._bubble_cache_val is not None:
            return self._bubble_cache_val
        lines, bfont, bubble_w, bubble_h = self.bubble_metrics(text, win_width, top_space)
        fm = QFontMetricsF(bfont)
        bx = (win_width - bubble_w) / 2.0
        by = max(5.0, top_space - 17.0 - bubble_h)
        tail_x = max(bx + 27.0, min(bx + bubble_w - 27.0, side + pet_w / 2.0 + 2.0))
        top = max(4.0, by)
        tail_length = max(9.0, min(20.0, top_space - 4.0 - (top + bubble_h)))
        body = QPainterPath()
        body.addRoundedRect(QRectF(bx, top, bubble_w, bubble_h), 15, 15)
        tail = QPainterPath()
        tail.moveTo(tail_x - 9.0, top + bubble_h - 1.5)
        tail.lineTo(tail_x, top + bubble_h + tail_length)
        tail.lineTo(tail_x + 9.0, top + bubble_h - 1.5)
        tail.closeSubpath()
        comic = body.united(tail)
        layout = _CachedBubbleLayout(
            lines=tuple(lines),
            bfont=bfont,
            ascent=fm.ascent(),
            line_spacing=fm.lineSpacing(),
            bubble_w=bubble_w,
            bubble_h=bubble_h,
            bx=bx,
            top=top,
            tail_x=tail_x,
            tail_length=tail_length,
            comic_path=comic,
        )
        self._bubble_cache_key = key
        self._bubble_cache_val = layout
        return layout

    def paint_bubble(self, painter: QPainter, win: "PetWindow", now: float) -> None:
        bubble = win._bubble
        if not bubble:
            return
        alpha = bubble.alpha(now)
        if alpha <= 0.01:
            return
        elapsed = now - bubble.born
        layout = self._get_bubble_layout(
            bubble.text, win.width(), win._top_space, win._side, win._pet_w
        )
        intro = min(1.0, elapsed / 0.16)
        scale = 0.86 + 0.14 * intro
        anchor_x = layout.tail_x
        anchor_y = layout.top + layout.bubble_h + layout.tail_length

        painter.save()
        painter.setOpacity(alpha)
        painter.translate(anchor_x, anchor_y)
        painter.scale(scale, scale)
        painter.translate(-anchor_x, -anchor_y)

        painter.setPen(
            QPen(
                QColor(57, 47, 58, 255),
                2.2,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        painter.setBrush(QColor(255, 253, 247, 248))
        painter.drawPath(layout.comic_path)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(win.config.accent))
        painter.drawRoundedRect(
            QRectF(layout.bx + 12.0, layout.top + 13.0, 4.0, max(12.0, layout.bubble_h - 26.0)),
            2,
            2,
        )
        painter.setFont(layout.bfont)
        painter.setPen(QColor(56, 48, 59))
        text_x = layout.bx + 25.0
        baseline = layout.top + 13.0 + layout.ascent
        for line in layout.lines:
            painter.drawText(QPointF(text_x, baseline), line)
            baseline += layout.line_spacing
        painter.restore()

    @staticmethod
    def paint_sweat_drop(painter: QPainter, win: "PetWindow", now: float) -> None:
        if win._sweat_alpha <= 0.01:
            return
        pixmap = win.common.pixmap(win.catalog.sweat_file)
        if pixmap.isNull():
            return
        hx, hy, hw, _hh = win.config.head_rect
        x = win._side + (hx + hw * 0.94) * win._pet_w
        y = win._top_space + (hy - 0.035) * win._pet_h
        bob = math.sin(now * 5.4) * 2.2
        size = max(12.0, win._pet_w * 0.105)
        painter.save()
        painter.setOpacity(win._sweat_alpha)
        painter.translate(x, y + bob)
        painter.rotate(12.0 + math.sin(now * 3.1) * 3.0)
        painter.drawPixmap(
            QRectF(-size / 2.0, -size / 2.0, size, size),
            pixmap,
            QRectF(pixmap.rect()),
        )
        painter.restore()

    @staticmethod
    def paint_combo_mark(painter: QPainter, win: "PetWindow", now: float) -> None:
        if now >= win._combo_mark_until:
            return
        elapsed = max(0.0, now - win._combo_mark_born)
        life = elapsed / win.config.motion.combo_mark_seconds
        if life >= 1.0:
            return
        hx, hy, hw, hh = win.config.head_rect
        base_x = win._side + (hx + hw * 0.86) * win._pet_w
        base_y = win._top_space + (hy + hh * 0.03) * win._pet_h
        jump = -abs(math.sin(elapsed * 9.5)) * win._pet_h * 0.035 * (1.0 - life)
        x = base_x + math.sin(elapsed * 13.0) * win._pet_w * 0.012
        y = base_y + jump
        size = max(15, int(win._pet_w * 0.13))
        mark_font = emoji_font(size)
        opacity = 1.0 if life < 0.72 else max(0.0, (1.0 - life) / 0.28)
        pop = min(1.0, elapsed / 0.10)
        scale = 0.72 + 0.28 * (1.0 - (1.0 - pop) ** 2) + 0.04 * math.sin(elapsed * 19.0)
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(x, y)
        painter.rotate(math.sin(elapsed * 11.0) * 9.0)
        painter.scale(scale, scale)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 92, 102, 46))
        halo = size * 0.62
        painter.drawEllipse(QPointF(0, 0), halo, halo)
        painter.setFont(mark_font)
        painter.setPen(QColor(70, 26, 36))
        painter.drawText(
            QRectF(-size * 0.95, -size * 0.62, size * 1.9, size * 1.3),
            Qt.AlignmentFlag.AlignCenter,
            "💢",
        )
        painter.restore()

    @staticmethod
    def paint_rage_mark(painter: QPainter, win: "PetWindow", now: float) -> None:
        if win._mode != Activity.RAGE.value:
            return
        hx, hy, hw, _hh = win.config.head_rect
        size = max(18, int(win._pet_w * 0.16))
        x = win._side + (hx + hw / 2.0) * win._pet_w
        y = win._top_space + (hy - 0.025) * win._pet_h
        bob = math.sin((now - win._rage_started) * 7.0) * 3.0
        painter.save()
        painter.setFont(emoji_font(size))
        painter.setPen(QColor(120, 28, 38))
        painter.drawText(
            QRectF(x - size, y - size + bob, size * 2, size * 2),
            Qt.AlignmentFlag.AlignCenter,
            "💢",
        )
        painter.restore()

    @staticmethod
    def paint_pomodoro_badge(painter: QPainter, win: "PetWindow", now: float) -> None:
        if win._mode != Activity.STUDY.value or win._study_total <= 0.0:
            return
        remaining = max(0.0, win._study_end - now)
        total = max(1.0, win._study_total)
        progress = max(0.0, min(1.0, 1.0 - remaining / total))
        secs = int(math.ceil(remaining))
        mins, rem_s = divmod(secs, 60)
        icon = "🍅" if win._study_is_pomodoro else "📖"
        label = f"{icon} {mins:02d}:{rem_s:02d}"

        badge_font = font(9.4, QFont.Weight.DemiBold)
        fm = QFontMetricsF(badge_font)
        text_w = fm.horizontalAdvance(label)
        pill_w = max(78.0, text_w + 22.0)
        pill_h = 24.0
        center_x = win._side + win._pet_w * 0.5
        px = max(6.0, min(win.width() - pill_w - 6.0, center_x - pill_w * 0.5))
        if win._bubble is not None and now < win._bubble.expires:
            py = min(win.height() - pill_h - 4.0, win._top_space + win._pet_h - pill_h + 2.0)
        else:
            py = max(6.0, win._top_space - pill_h - 8.0)

        rect = QRectF(px, py, pill_w, pill_h)
        accent = QColor(win.config.accent)
        painter.save()
        painter.setPen(QPen(QColor(57, 47, 58, 185), 1.4))
        painter.setBrush(QColor(255, 253, 248, 236))
        painter.drawRoundedRect(rect, 12.0, 12.0)

        # Progress bar tucked cleanly along the bottom inside the pill
        bar_margin = 9.0
        bar_w = max(8.0, pill_w - bar_margin * 2.0)
        bar_y = py + pill_h - 4.6
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(228, 224, 234, 210))
        painter.drawRoundedRect(QRectF(px + bar_margin, bar_y, bar_w, 2.6), 1.3, 1.3)
        if progress > 0.005:
            painter.setBrush(accent)
            painter.drawRoundedRect(
                QRectF(px + bar_margin, bar_y, bar_w * progress, 2.6),
                1.3,
                1.3,
            )

        painter.setFont(badge_font)
        painter.setPen(QColor(52, 43, 56))
        painter.drawText(
            QRectF(px, py - 1.5, pill_w, pill_h - 3.0),
            Qt.AlignmentFlag.AlignCenter,
            label,
        )
        painter.restore()

    @classmethod
    def paint_particles(cls, painter: QPainter, particles: list[Particle]) -> None:
        for particle in particles:
            opacity = max(0.0, min(1.0, particle.life / max(0.01, particle.max_life)))
            painter.save()
            painter.setOpacity(opacity)
            painter.setPen(Qt.PenStyle.NoPen)
            if particle.kind == "heart":
                cls._draw_heart(painter, particle.x, particle.y, particle.size, particle.colour)
            elif particle.kind == "sparkle":
                cls._draw_sparkle(painter, particle.x, particle.y, particle.size, particle.colour)
            elif particle.kind == "zzz":
                painter.setFont(emoji_font(max(10, int(particle.size))))
                painter.setPen(particle.colour)
                painter.drawText(
                    QRectF(
                        particle.x - particle.size * 0.9,
                        particle.y - particle.size * 0.9,
                        particle.size * 1.8,
                        particle.size * 1.8,
                    ),
                    Qt.AlignmentFlag.AlignCenter,
                    particle.text or "💤",
                )
            elif particle.kind == "note":
                painter.setFont(emoji_font(max(11, int(particle.size))))
                painter.setPen(particle.colour)
                painter.drawText(
                    QRectF(
                        particle.x - particle.size * 0.95,
                        particle.y - particle.size * 0.95,
                        particle.size * 1.9,
                        particle.size * 1.9,
                    ),
                    Qt.AlignmentFlag.AlignCenter,
                    particle.text or "🎵",
                )
            elif particle.kind == "crumb":
                painter.setBrush(particle.colour)
                painter.drawEllipse(QPointF(particle.x, particle.y), particle.size, particle.size * 0.82)
            elif particle.kind == "dust":
                painter.setBrush(particle.colour)
                painter.drawEllipse(QPointF(particle.x, particle.y), particle.size, particle.size * 0.6)
            elif particle.kind == "confetti":
                painter.translate(particle.x, particle.y)
                painter.rotate((particle.phase * 57.3) % 360.0)
                flutter = 0.35 + 0.65 * abs(math.cos(particle.phase * 2.1))
                painter.scale(1.0, flutter)
                painter.setBrush(particle.colour)
                w = particle.size
                h = particle.size * 0.56
                painter.drawRoundedRect(QRectF(-w * 0.5, -h * 0.5, w, h), 1.5, 1.5)
            painter.restore()

    @staticmethod
    def _draw_heart(painter: QPainter, cx: float, cy: float, size: float, colour: QColor) -> None:
        path = QPainterPath()
        for i in range(49):
            t = math.tau * i / 48
            x = 16 * math.sin(t) ** 3
            y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
            px = cx + x * size / 32
            py = cy + y * size / 32
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.closeSubpath()
        painter.setBrush(colour)
        painter.drawPath(path)

    @staticmethod
    def _draw_sparkle(painter: QPainter, cx: float, cy: float, size: float, colour: QColor) -> None:
        path = QPainterPath()
        path.moveTo(cx, cy - size)
        path.quadTo(cx + size * 0.18, cy - size * 0.18, cx + size, cy)
        path.quadTo(cx + size * 0.18, cy + size * 0.18, cx, cy + size)
        path.quadTo(cx - size * 0.18, cy + size * 0.18, cx - size, cy)
        path.quadTo(cx - size * 0.18, cy - size * 0.18, cx, cy - size)
        painter.setBrush(colour)
        painter.drawPath(path)

    @staticmethod
    def paint_drop_hint(painter: QPainter, win: "PetWindow") -> None:
        cx = win._side + win._pet_w / 2
        cy = win._top_space + win._pet_h * 0.44
        radius = win._pet_w * 0.38
        painter.save()
        pen = QPen(QColor(win.config.accent), 3.0, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
        pen.setDashPattern([5.0, 5.0])
        painter.setPen(pen)
        painter.setBrush(QColor(255, 255, 255, 16))
        painter.drawEllipse(QPointF(cx, cy), radius, radius * 0.85)
        label_rect = QRectF(cx - 66, cy - 14, 132, 28)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(55, 45, 56, 205))
        painter.drawRoundedRect(label_rect, 14, 14)
        painter.setPen(QColor(255, 250, 241))
        painter.setFont(font(10, QFont.Weight.DemiBold))
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, "松手投喂")
        painter.restore()


def draw_pivoted_part(
    painter: QPainter,
    win: "PetWindow",
    pixmap: QPixmap,
    pivot_name: str,
    angle: float,
    scale_y: float = 1.0,
) -> None:
    if pixmap.isNull():
        return
    px, py = win.config.pivot(pivot_name)
    px *= win._cw
    py *= win._ch
    painter.save()
    painter.translate(px, py)
    painter.rotate(angle)
    if abs(scale_y - 1.0) > 0.0005:
        painter.scale(1.0, scale_y)
    painter.translate(-px, -py)
    painter.drawPixmap(0, 0, pixmap)
    painter.restore()


def paint_rig_body(painter: QPainter, win: "PetWindow", pose: "RigPose") -> None:
    breath = 1.0 + pose.breath * 0.012
    draw_pivoted_part(painter, win, win.assets.part_pixmap("leg_left"), "leg_left", pose.leg_left)
    draw_pivoted_part(painter, win, win.assets.part_pixmap("leg_right"), "leg_right", pose.leg_right)
    draw_pivoted_part(painter, win, win.assets.part_pixmap("arm_left"), "arm_left", pose.arm_left)
    draw_pivoted_part(painter, win, win.assets.part_pixmap("arm_right"), "arm_right", pose.arm_right)
    draw_pivoted_part(
        painter,
        win,
        win.assets.part_pixmap("torso"),
        "torso",
        pose.torso_twist,
        scale_y=breath,
    )
    win.assets.draw_body_accessories(painter, win._accessories)


def paint_2d_character(painter: QPainter, win: "PetWindow", now: float) -> None:
    """Paint the 2D layered or single-sprite character onto ``painter``."""

    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    pose = win._rig_pose
    pose_name = win._current_pose()
    use_pose_texture = win._uses_pose_texture(pose_name)
    expression = win._current_expression()
    head = win.assets.compose_head(expression, win._accessories)

    gait_angle = 0.0
    gait_x = 0.0
    gait_y = 0.0
    if win._mode == Activity.WALK.value and use_pose_texture:
        gait = (now - win._mode_started) * 7.2
        gait_angle = math.sin(gait) * 1.6
        gait_x = math.sin(gait) * 1.2
        gait_y = -abs(math.sin(gait)) * 1.0
    body_angle = pose.body_angle + gait_angle

    tap_x, tap_y = win._tap_bounce.scales(now)
    breath_x, breath_y = win._sprite_breath(now)
    scale_x = win._scale * pose.scale_x * tap_x * breath_x * win._hop_scale_x
    scale_y = win._scale * pose.scale_y * tap_y * breath_y * win._hop_scale_y

    feet_x = win._side + win._pet_w / 2
    feet_y = (
        win._top_space
        + win._pet_h
        + (pose.bob + win._anchor_bob(now)) * win._scale
        + win._hop_y
    )

    painter.save()
    painter.translate(feet_x, feet_y)
    painter.scale(scale_x, scale_y)
    painter.translate(-win._cw / 2, -win._ch)
    if abs(gait_x) > 0.001 or abs(gait_y) > 0.001:
        painter.translate(gait_x, gait_y)
    anchor_x, anchor_y = win._rotation_anchor()
    if abs(body_angle) > 0.001:
        painter.translate(anchor_x, anchor_y)
        painter.rotate(body_angle)
        painter.translate(-anchor_x, -anchor_y)
    if win._facing < 0:
        painter.translate(win._cw, 0.0)
        painter.scale(-1.0, 1.0)

    hx, hy = win.config.pivot("head")
    nx = hx * win._cw
    ny = hy * win._ch

    if use_pose_texture:
        body = win.assets.compose_body(pose_name, win._accessories)
        painter.drawPixmap(0, 0, body)
    else:
        paint_rig_body(painter, win, pose)
    if win._mode == Activity.STUDY.value:
        if not win.assets.prop("book").isNull():
            sway = math.sin(time.monotonic() * 2.3) * 1.5
            win.assets.draw_prop(painter, "book", rotation=-3 + sway)

    idle_tilt = win._idle_tilt_angle if now < win._idle_tilt_until else 0.0
    head_angle = pose.head_tilt + idle_tilt + win._head_inertia
    painter.save()
    painter.translate(nx, ny + pose.head_bob)
    painter.rotate(head_angle)
    painter.translate(-nx, -ny)
    painter.drawPixmap(0, 0, head)
    painter.restore()

    if win._mode == Activity.EAT.value and win._food_pixmap is not None:
        progress = min(
            1.0,
            max(0.0, (time.monotonic() - win._eat_started) / max(0.1, win._eat_end - win._eat_started)),
        )
        if progress < 0.78 and not win._food_pixmap.isNull():
            wobble = math.sin(progress * math.tau * 4) * 3.0
            angle = -12 + progress * 20 + wobble
            scale = 1.0 + 0.04 * math.sin(progress * math.tau * 3) - 0.30 * progress
            win.assets.draw_food(
                painter,
                win._food_pixmap,
                win._food_item,
                scale=scale,
                rotation=angle,
            )
    painter.restore()
