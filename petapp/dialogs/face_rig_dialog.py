"""Interactive 2.5D face landmark calibration dialog (eyes, cheeks, mouth)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import vision, web3d_view
from ..theme import font


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _ensure_mouth(rig: dict[str, Any]) -> dict[str, Any]:
    """Ensure a v1 or v2 face rig contains a valid ``mouth`` dict."""

    out = copy.deepcopy(rig)
    le = out.get("leftEye") or {"x": 0.42, "y": 0.24, "rx": 0.04, "ry": 0.025}
    re = out.get("rightEye") or {"x": 0.58, "y": 0.24, "rx": 0.04, "ry": 0.025}
    lc = out.get("leftCheek") or {"x": 0.38, "y": 0.30, "rx": 0.045, "ry": 0.02}
    rc = out.get("rightCheek") or {"x": 0.62, "y": 0.30, "rx": 0.045, "ry": 0.02}
    out["leftEye"] = le
    out["rightEye"] = re
    out["leftCheek"] = lc
    out["rightCheek"] = rc
    if not isinstance(out.get("mouth"), dict):
        eye_mid_x = (float(le["x"]) + float(re["x"])) * 0.5
        eye_sep = max(0.03, abs(float(re["x"]) - float(le["x"])))
        cheek_y = (float(lc["y"]) + float(rc["y"])) * 0.5
        out["mouth"] = {
            "x": round(eye_mid_x, 4),
            "y": round(_clamp(cheek_y + max(float(lc["ry"]), float(rc["ry"])) * 0.65, 0.05, 0.95), 4),
            "rx": round(_clamp(eye_sep * 0.24, 0.010, 0.055), 4),
            "ry": round(_clamp(eye_sep * 0.15, 0.006, 0.036), 4),
        }
    out.setdefault("skinColor", [250, 226, 212])
    out.setdefault("lashColor", [54, 42, 50])
    out.setdefault("lipColor", [214, 118, 128])
    out["confidence"] = max(0.85, float(out.get("confidence", 0.85)))
    out["version"] = 2
    return out


def apply_calibration_offsets(
    base_rig: dict[str, Any],
    *,
    eye_dy: float = 0.0,
    eye_dx: float = 0.0,
    eye_scale: float = 1.0,
    mouth_dy: float = 0.0,
    mouth_scale: float = 1.0,
    cheek_dy: float = 0.0,
) -> dict[str, Any]:
    """Return a calibrated copy of ``base_rig`` with clamped normalized coordinates."""

    rig = _ensure_mouth(base_rig)
    le = rig["leftEye"]
    re = rig["rightEye"]
    lc = rig["leftCheek"]
    rc = rig["rightCheek"]
    mouth = rig["mouth"]

    mid_x = (float(le["x"]) + float(re["x"])) * 0.5
    half_sep = max(0.015, abs(float(re["x"]) - float(le["x"])) * 0.5 + eye_dx)
    le["x"] = round(_clamp(mid_x - half_sep, 0.05, 0.95), 4)
    re["x"] = round(_clamp(mid_x + half_sep, 0.05, 0.95), 4)
    le["y"] = round(_clamp(float(le["y"]) + eye_dy, 0.04, 0.92), 4)
    re["y"] = round(_clamp(float(re["y"]) + eye_dy, 0.04, 0.92), 4)
    le["rx"] = round(_clamp(float(le["rx"]) * eye_scale, 0.006, 0.14), 4)
    le["ry"] = round(_clamp(float(le["ry"]) * eye_scale, 0.004, 0.10), 4)
    re["rx"] = round(_clamp(float(re["rx"]) * eye_scale, 0.006, 0.14), 4)
    re["ry"] = round(_clamp(float(re["ry"]) * eye_scale, 0.004, 0.10), 4)

    lc["y"] = round(_clamp(float(lc["y"]) + cheek_dy, 0.05, 0.95), 4)
    rc["y"] = round(_clamp(float(rc["y"]) + cheek_dy, 0.05, 0.95), 4)

    mouth["x"] = round(_clamp(mid_x, 0.05, 0.95), 4)
    mouth["y"] = round(_clamp(float(mouth["y"]) + mouth_dy, 0.06, 0.96), 4)
    mouth["rx"] = round(_clamp(float(mouth["rx"]) * mouth_scale, 0.006, 0.09), 4)
    mouth["ry"] = round(_clamp(float(mouth["ry"]) * mouth_scale, 0.004, 0.06), 4)
    rig["method"] = "calibrated"
    return rig


class _FacePreviewWidget(QWidget):
    """Cropped upper-body preview painting live eye/cheek/mouth calibration guides."""

    def __init__(self, image_path: Path, rig: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(260, 290)
        self._pixmap = QPixmap(str(image_path))
        self._rig = rig

    def set_rig(self, rig: dict[str, Any]) -> None:
        self._rig = rig
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802, ANN001
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        painter.fillRect(self.rect(), QColor(246, 244, 250))
        if self._pixmap.isNull():
            painter.end()
            return

        pw = float(self._pixmap.width())
        ph = float(self._pixmap.height())
        # Crop cleanly around the upper head/face area
        le = self._rig["leftEye"]
        re = self._rig["rightEye"]
        mouth = self._rig["mouth"]
        cx = (float(le["x"]) + float(re["x"])) * 0.5
        cy = (float(le["y"]) + float(mouth["y"])) * 0.5
        crop_h = _clamp(max(0.36, abs(float(mouth["y"]) - float(le["y"])) * 4.6), 0.34, 0.65)
        crop_w = _clamp(crop_h * (self.width() / float(self.height())) * (ph / max(1.0, pw)), 0.36, 1.0)
        x0 = _clamp(cx - crop_w * 0.5, 0.0, max(0.0, 1.0 - crop_w))
        y0 = _clamp(cy - crop_h * 0.48, 0.0, max(0.0, 1.0 - crop_h))

        src = QRectF(x0 * pw, y0 * ph, crop_w * pw, crop_h * ph)
        dst = QRectF(6, 6, self.width() - 12, self.height() - 12)
        painter.drawPixmap(dst, self._pixmap, src)

        def _map_pt(nx: float, ny: float) -> QPointF:
            rx = (nx - x0) / max(1e-4, crop_w)
            ry = (ny - y0) / max(1e-4, crop_h)
            return QPointF(dst.left() + rx * dst.width(), dst.top() + ry * dst.height())

        def _draw_oval(part: dict[str, Any], stroke: QColor, fill: QColor) -> None:
            pt = _map_pt(float(part["x"]), float(part["y"]))
            rad_x = (float(part["rx"]) / max(1e-4, crop_w)) * dst.width()
            rad_y = (float(part["ry"]) / max(1e-4, crop_h)) * dst.height()
            painter.setPen(QPen(stroke, 1.8))
            painter.setBrush(fill)
            painter.drawEllipse(pt, max(3.0, rad_x), max(2.5, rad_y))

        _draw_oval(self._rig["leftCheek"], QColor(242, 108, 146, 180), QColor(255, 132, 166, 64))
        _draw_oval(self._rig["rightCheek"], QColor(242, 108, 146, 180), QColor(255, 132, 166, 64))
        _draw_oval(self._rig["leftEye"], QColor(42, 168, 224, 225), QColor(64, 196, 255, 58))
        _draw_oval(self._rig["rightEye"], QColor(42, 168, 224, 225), QColor(64, 196, 255, 58))
        _draw_oval(self._rig["mouth"], QColor(236, 86, 102, 235), QColor(244, 114, 128, 72))

        painter.setPen(QPen(QColor(210, 204, 222), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(dst, 8, 8)
        painter.end()


class FaceRigCalibrationDialog(QDialog):
    """Visual slider dialog for fine-tuning 2.5D eye, cheek, and mouth landmarks."""

    def __init__(
        self,
        character_name: str,
        character_dir: Path,
        *,
        on_live_preview: Callable[[dict[str, Any]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.character_dir = Path(character_dir)
        self._on_live_preview = on_live_preview
        self._image_path = web3d_view.anime25d_image_path(self.character_dir)
        raw_rig = (
            web3d_view.anime25d_face_rig(self.character_dir, self._image_path)
            if self._image_path is not None
            else None
        )
        self._initial_rig = _ensure_mouth(raw_rig or {})
        self._base_rig = copy.deepcopy(self._initial_rig)
        self._current_rig = copy.deepcopy(self._initial_rig)

        self.setWindowTitle(f"🎭 校准 2.5D 面部关键点 · {character_name}")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(620)
        self._build()

    @property
    def calibrated_rig(self) -> dict[str, Any]:
        return copy.deepcopy(self._current_rig)

    def _make_slider(self, lo: int, hi: int, val: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        s.valueChanged.connect(self._on_slider_changed)
        return s

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        tip = QLabel(
            "蓝色框 = 眨眼眼睑 · 粉色框 = 害羞腮红 · 珊瑚红框 = 说话嘴型。"
            "拖动滑块可实时微调位置与大小，立即作用于当前 2.5D 桌宠。"
        )
        tip.setObjectName("muted")
        tip.setFont(font(9))
        tip.setWordWrap(True)
        root.addWidget(tip)

        body = QHBoxLayout()
        body.setSpacing(16)
        img = self._image_path or (self.character_dir / "body.png")
        self._preview = _FacePreviewWidget(img, self._current_rig, self)
        body.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignTop)

        controls = QGridLayout()
        controls.setHorizontalSpacing(10)
        controls.setVerticalSpacing(10)
        controls.setColumnStretch(1, 1)

        self._eye_dy = self._make_slider(-60, 60, 0)
        self._eye_dx = self._make_slider(-40, 40, 0)
        self._eye_scale = self._make_slider(60, 160, 100)
        self._mouth_dy = self._make_slider(-60, 60, 0)
        self._mouth_scale = self._make_slider(60, 170, 100)
        self._cheek_dy = self._make_slider(-60, 60, 0)

        rows = (
            ("眼部上下微调", self._eye_dy),
            ("眼距宽窄微调", self._eye_dx),
            ("眼睑范围大小", self._eye_scale),
            ("嘴部上下微调", self._mouth_dy),
            ("嘴型开口大小", self._mouth_scale),
            ("脸颊腮红高度", self._cheek_dy),
        )
        for row_idx, (label_text, slider) in enumerate(rows):
            lbl = QLabel(label_text)
            lbl.setFont(font(9.5, QFont.Weight.DemiBold))
            controls.addWidget(lbl, row_idx, 0)
            controls.addWidget(slider, row_idx, 1)
        body.addLayout(controls, 1)
        root.addLayout(body)

        buttons = QHBoxLayout()
        reset_btn = QPushButton("🔄 恢复自动检测")
        reset_btn.clicked.connect(self._reset_auto)
        buttons.addWidget(reset_btn)
        buttons.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并立即生效")
        save_btn.setObjectName("primary")
        save_btn.clicked.connect(self._save_and_accept)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        root.addLayout(buttons)

    def _on_slider_changed(self) -> None:
        self._current_rig = apply_calibration_offsets(
            self._base_rig,
            eye_dy=self._eye_dy.value() * 0.001,
            eye_dx=self._eye_dx.value() * 0.001,
            eye_scale=self._eye_scale.value() / 100.0,
            mouth_dy=self._mouth_dy.value() * 0.001,
            mouth_scale=self._mouth_scale.value() / 100.0,
            cheek_dy=self._cheek_dy.value() * 0.001,
        )
        self._preview.set_rig(self._current_rig)
        if self._on_live_preview is not None:
            self._on_live_preview(self._current_rig)

    def _reset_auto(self) -> None:
        detected: dict[str, Any] | None = None
        if self._image_path is not None and self._image_path.is_file():
            qimg = QImage(str(self._image_path))
            if not qimg.isNull():
                detected = vision.detect_face_landmarks(qimg)
        self._base_rig = _ensure_mouth(detected or self._initial_rig)
        for slider, val in (
            (self._eye_dy, 0),
            (self._eye_dx, 0),
            (self._eye_scale, 100),
            (self._mouth_dy, 0),
            (self._mouth_scale, 100),
            (self._cheek_dy, 0),
        ):
            slider.blockSignals(True)
            slider.setValue(val)
            slider.blockSignals(False)
        self._on_slider_changed()

    def _save_and_accept(self) -> None:
        web3d_view.save_anime25d_face_rig(self.character_dir, self._current_rig)
        if self._on_live_preview is not None:
            self._on_live_preview(self._current_rig)
        self.accept()

    def reject(self) -> None:
        if self._on_live_preview is not None:
            self._on_live_preview(self._initial_rig)
        super().reject()
