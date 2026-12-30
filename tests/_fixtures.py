"""Shared synthetic character fixtures for tests that need 2D/rigged/legacy folders
independent of which curated 3D models live under ``characters/``."""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtGui import QColor, QImage, QPainter

from petapp.config import RIG_PART_NAMES


def save_synthetic_rgba(
    path: Path,
    width: int = 360,
    height: int = 540,
    *,
    draw_head: bool = True,
    draw_body: bool = True,
    color: tuple[int, int, int] = (120, 140, 230),
) -> Path:
    """Create a clean RGBA character/layer PNG with visible opaque pixels."""

    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    painter = QPainter(img)
    painter.setPen(QColor(0, 0, 0, 0))
    if draw_head:
        # Hair + face in head_rect region
        painter.setBrush(QColor(72, 58, 114, 255))
        painter.drawEllipse(int(width * 0.24), int(height * 0.06), int(width * 0.52), int(height * 0.34))
        painter.setBrush(QColor(250, 224, 206, 255))
        painter.drawEllipse(int(width * 0.30), int(height * 0.12), int(width * 0.40), int(height * 0.26))
        # Dark eyes + smile so OpenCV/color detectors have distinct features
        painter.setBrush(QColor(34, 28, 42, 255))
        painter.drawEllipse(int(width * 0.38), int(height * 0.21), int(width * 0.06), int(height * 0.04))
        painter.drawEllipse(int(width * 0.56), int(height * 0.21), int(width * 0.06), int(height * 0.04))
        painter.setBrush(QColor(220, 118, 128, 255))
        painter.drawEllipse(int(width * 0.46), int(height * 0.30), int(width * 0.08), int(height * 0.025))
    if draw_body:
        painter.setBrush(QColor(*color, 255))
        painter.drawRoundedRect(
            int(width * 0.24),
            int(height * 0.46),
            int(width * 0.52),
            int(height * 0.48),
            24,
            24,
        )
    painter.end()
    img.save(str(path), "PNG")
    return path


def create_synthetic_character(
    folder: Path,
    *,
    name: str = "测试同学",
    rigged: bool = False,
    with_heads: bool = True,
    with_costumes: bool = False,
    face_static: bool = False,
    head_rect: list[float] | None = None,
    body_rect: list[float] | None = None,
    canvas: list[int] | None = None,
) -> Path:
    """Populate a self-contained 2D character directory for deterministic testing."""

    folder.mkdir(parents=True, exist_ok=True)
    cw, ch = (canvas[0], canvas[1]) if canvas else (360, 540)
    save_synthetic_rgba(folder / "body.png", cw, ch, draw_head=not with_heads, draw_body=True)
    save_synthetic_rgba(folder / "body_walk.png", cw, ch, draw_head=False, draw_body=True, color=(130, 150, 240))
    save_synthetic_rgba(folder / "body_dangle.png", cw, ch, draw_head=False, draw_body=True, color=(110, 130, 220))

    raw: dict[str, object] = {
        "name": name,
        "slug": folder.name,
        "subtitle": "测试用 2D 角色",
        "canvas": [cw, ch],
        "head_rect": head_rect or [0.14, 0.025, 0.72, 0.46],
        "body_rect": body_rect or [0.15, 0.48, 0.70, 0.50],
        "mouth": [0.5, 0.34],
        "face_static": face_static,
        "layers": {
            "body": "body.png",
            "walk": "body_walk.png",
            "dangle": "body_dangle.png",
        },
    }

    if with_heads:
        heads_dir = folder / "heads"
        heads_dir.mkdir(exist_ok=True)
        save_synthetic_rgba(heads_dir / "normal.png", cw, ch, draw_head=True, draw_body=False)
        if not face_static:
            save_synthetic_rgba(heads_dir / "happy.png", cw, ch, draw_head=True, draw_body=False)
            save_synthetic_rgba(heads_dir / "blink.png", cw, ch, draw_head=True, draw_body=False)
        raw["expressions"] = {"normal": "heads/normal.png"}

    if rigged:
        parts_dir = folder / "parts"
        parts_dir.mkdir(exist_ok=True)
        for part in RIG_PART_NAMES:
            save_synthetic_rgba(parts_dir / f"{part}.png", cw, ch, draw_head=False, draw_body=True)

    if with_costumes:
        (folder / "costumes").mkdir(exist_ok=True)

    (folder / "config.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return folder
