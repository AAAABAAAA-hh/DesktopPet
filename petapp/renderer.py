"""Unified rendering backend abstraction for 2D QPainter and 3D WebEngineView."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QWidget

from .overlays import paint_2d_character
from .web3d_view import Web3DPetView, character_has_3d, web3d_supported

if TYPE_CHECKING:
    from .window import PetWindow

log = logging.getLogger(__name__)

#: Transparent extra rendering margins around the logical 3D pet box
#: (expressed as fractions of logical ``pet_w`` / ``pet_h``).
#: These give jumping, overhead stretching, wide dancing/waving arms, and
#: perched dangling legs plenty of unclipped headroom while keeping visual
#: character scale and click hitboxes 100% identical to the logical pet box.
VIEW3D_PAD_X_RATIO = 0.50
VIEW3D_PAD_TOP_RATIO = 0.42
VIEW3D_PAD_BOTTOM_RATIO = 0.14


def compute_3d_viewport_padding(pet_w: int, pet_h: int) -> tuple[int, int, int]:
    """Return ``(pad_x, pad_top, pad_bottom)`` pixel padding around the logical 3D pet box."""

    pw = max(1, int(pet_w))
    ph = max(1, int(pet_h))
    pad_x = max(26, round(pw * VIEW3D_PAD_X_RATIO))
    pad_top = max(32, round(ph * VIEW3D_PAD_TOP_RATIO))
    pad_bottom = max(8, round(ph * VIEW3D_PAD_BOTTOM_RATIO))
    return pad_x, pad_top, pad_bottom


class PetRenderer(Protocol):
    @property
    def is_3d(self) -> bool: ...

    @property
    def web3d_view(self) -> Web3DPetView | None: ...

    def set_geometry(self, x: int, y: int, width: int, height: int) -> None: ...

    def set_viewport_padding(
        self, left: float, top: float, right: float, bottom: float
    ) -> None: ...

    def set_paused(self, paused: bool) -> None: ...

    def push_state(self, state: dict[str, Any]) -> None: ...

    def trigger_action(self, action_name: str, duration: float = 2.6) -> None: ...

    def reload_animations(self) -> None: ...

    def set_face_rig(self, face_rig: dict[str, Any] | None) -> None: ...

    def set_outfit(
        self, outfit_payload: dict[str, Any] | None, *, animate: bool = False
    ) -> None: ...

    def asset_url(self, path: Path) -> str: ...

    def paint_2d(self, painter: QPainter, window: "PetWindow", now: float) -> None: ...

    def dispose(self) -> None: ...


class Qt2DRenderer:
    """Native PyQt6 2D layered / ragdoll renderer."""

    @property
    def is_3d(self) -> bool:
        return False

    @property
    def web3d_view(self) -> Web3DPetView | None:
        return None

    def set_geometry(self, x: int, y: int, width: int, height: int) -> None:
        return

    def set_viewport_padding(
        self, left: float, top: float, right: float, bottom: float
    ) -> None:
        return

    def set_paused(self, paused: bool) -> None:
        return

    def push_state(self, state: dict[str, Any]) -> None:
        return

    def trigger_action(self, action_name: str, duration: float = 2.6) -> None:
        return

    def reload_animations(self) -> None:
        return

    def set_face_rig(self, face_rig: dict[str, Any] | None) -> None:
        return

    def set_outfit(
        self, outfit_payload: dict[str, Any] | None, *, animate: bool = False
    ) -> None:
        return

    def asset_url(self, path: Path) -> str:
        return ""

    def paint_2d(self, painter: QPainter, window: "PetWindow", now: float) -> None:
        paint_2d_character(painter, window, now)

    def dispose(self) -> None:
        return


class Web3DRenderer:
    """Three.js + VRM / GLB / Anime25D renderer backed by ``Web3DPetView``."""

    def __init__(self, view: Web3DPetView) -> None:
        self._view: Web3DPetView | None = view
        self._asset_url_cache: dict[Path, str] = {}

    @property
    def is_3d(self) -> bool:
        return self._view is not None

    @property
    def web3d_view(self) -> Web3DPetView | None:
        return self._view

    def set_geometry(self, x: int, y: int, width: int, height: int) -> None:
        if self._view is not None:
            self._view.setGeometry(x, y, width, height)

    def set_viewport_padding(
        self, left: float, top: float, right: float, bottom: float
    ) -> None:
        if self._view is not None:
            self._view.set_viewport_padding(left, top, right, bottom)

    def set_paused(self, paused: bool) -> None:
        if self._view is not None:
            self._view.set_paused(paused)

    def push_state(self, state: dict[str, Any]) -> None:
        if self._view is not None:
            self._view.push_state(state)

    def trigger_action(self, action_name: str, duration: float = 2.6) -> None:
        if self._view is not None:
            self._view.trigger_action(action_name, duration)

    def reload_animations(self) -> None:
        if self._view is not None:
            self._view.reload_animations()

    def set_face_rig(self, face_rig: dict[str, Any] | None) -> None:
        if self._view is not None:
            self._view.set_face_rig(face_rig)

    def set_outfit(
        self, outfit_payload: dict[str, Any] | None, *, animate: bool = False
    ) -> None:
        if self._view is not None:
            self._view.set_outfit(outfit_payload, animate=animate)

    def asset_url(self, path: Path) -> str:
        if self._view is None:
            return ""
        cached = self._asset_url_cache.get(path)
        if cached is not None:
            return cached
        if not path.is_file():
            return ""
        try:
            url = self._view.asset_url(path)
        except Exception:
            url = ""
        self._asset_url_cache[path] = url
        return url

    def paint_2d(self, painter: QPainter, window: "PetWindow", now: float) -> None:
        # 3D canvas renders directly inside the child QWebEngineView.
        return

    def dispose(self) -> None:
        self._asset_url_cache.clear()
        if self._view is not None:
            try:
                self._view.dispose()
            except Exception:
                log.debug("Web3D renderer shutdown failed", exc_info=True)
            self._view = None


def create_renderer(
    character_folder: Path,
    parent: QWidget,
    x: int,
    y: int,
    width: int,
    height: int,
) -> PetRenderer:
    """Create the appropriate 3D WebEngine or 2D QPainter renderer for a character."""

    if web3d_supported() and character_has_3d(character_folder):
        try:
            view = Web3DPetView(character_folder, parent)
            view.setGeometry(x, y, width, height)
            view.show()
            return Web3DRenderer(view)
        except Exception as exc:
            log.warning("3D 渲染视图初始化失败，回退 2D 渲染: %s", exc)
    return Qt2DRenderer()
