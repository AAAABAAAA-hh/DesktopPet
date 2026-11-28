"""Embedded transparent Three.js + VRM 3D anime renderer for Deskling.

Serves ``petapp/web3d/`` and ``characters/`` over a local loopback HTTP server
(127.0.0.1 on an ephemeral port) so ``QWebEngineView`` can load ``.vrm`` models
and local JS bundles cleanly with zero CORS issues and 100% offline operation.

The widget sets ``WA_TransparentForMouseEvents = True`` so the parent
``PetWindow`` keeps all native drag, click, wheel-pat, right-click menu, and
file-drop interactions untouched.
"""

from __future__ import annotations

import functools
import http.server
import json
import logging
import os
import threading
import urllib.parse
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtWidgets import QWidget

from .paths import CHARACTERS_DIR

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB3D_DIR = PROJECT_ROOT / "petapp" / "web3d"
WEB3D_BUNDLE = WEB3D_DIR / "dist" / "pet3d.bundle.js"
WEB3D_INDEX = WEB3D_DIR / "index.html"


def web3d_supported() -> bool:
    """True when QtWebEngineWidgets and the local 3D bundle are ready.

    Disabled automatically under Qt offscreen/minimal test platforms so unit
    tests stay fast and headless-safe.
    """

    if os.environ.get("DESKLING_DISABLE_3D", "").strip().lower() in {"1", "true", "yes"}:
        return False
    platform = (QGuiApplication.platformName() or "").lower()
    if platform in {"offscreen", "minimal", "minimalegl"}:
        return False
    if not WEB3D_INDEX.is_file() or not WEB3D_BUNDLE.is_file():
        return False
    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return True
    except Exception:
        return False


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class _LocalAssetServer:
    """Singleton loopback server exposing ``PROJECT_ROOT`` to QWebEngineView."""

    _instance: "_LocalAssetServer | None" = None
    _lock = threading.Lock()

    def __init__(self, root: Path) -> None:
        handler = functools.partial(_QuietHandler, directory=str(root))
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port: int = int(self._server.server_address[1])
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="deskling-web3d-http",
            daemon=True,
        )
        self._thread.start()
        log.info("3D 本地资源服务已启动: http://127.0.0.1:%d", self.port)

    @classmethod
    def get(cls) -> "_LocalAssetServer":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(PROJECT_ROOT)
            return cls._instance

    def url_for(self, path: Path) -> str:
        rel = Path(path).resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        encoded = urllib.parse.quote(rel, safe="/")
        return f"http://127.0.0.1:{self.port}/{encoded}"


def character_has_3d(character_dir: Path) -> bool:
    """True if a character folder provides a VRM, GLB, or anime25d model."""

    return (
        (character_dir / "model.vrm").is_file()
        or (character_dir / "model.glb").is_file()
        or (character_dir / "anime25d.json").is_file()
    )


def anime25d_image_path(character_dir: Path) -> Path | None:
    if not (character_dir / "anime25d.json").is_file():
        return None
    for name in ("body_full.png", "body.png"):
        candidate = character_dir / name
        if candidate.is_file():
            return candidate
    return None


class Web3DPetView(QWidget):
    """Transparent QWebEngineView host rendering a VRM or Chibi3D character."""

    def __init__(self, character_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._character_dir = Path(character_dir)
        self._ready = False
        self._pending_state: dict[str, Any] | None = None
        self._view = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        from PyQt6.QtWebEngineCore import QWebEngineSettings
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        view = QWebEngineView(self)
        view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        view.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        view.setStyleSheet("background: transparent;")
        view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        page = view.page()
        page.setBackgroundColor(QColor(0, 0, 0, 0))
        settings = page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)

        self._view = view
        view.loadFinished.connect(self._on_loaded)

        server = _LocalAssetServer.get()
        view.setUrl(QUrl(server.url_for(WEB3D_INDEX)))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._view is not None:
            self._view.setGeometry(self.rect())

    def _on_loaded(self, ok: bool) -> None:
        if not ok or self._view is None:
            log.warning("3D 渲染页面加载失败")
            return
        self._ready = True
        self._load_character_model()
        if self._pending_state is not None:
            self.push_state(self._pending_state)

    def _load_character_model(self) -> None:
        if self._view is None or not self._ready:
            return
        vrm_path = self._character_dir / "model.vrm"
        if vrm_path.is_file():
            server = _LocalAssetServer.get()
            vrm_url = server.url_for(vrm_path)
            anim_dir = PROJECT_ROOT / "assets" / "animations"
            vrma_map: dict[str, str] = {}
            clip_files = {
                "idle": "idle_loop.vrma",
                "wave": "goodbye.vrma",
                "shy": "blush.vrma",
                "jump": "jump.vrma",
                "dance": "clapping.vrma",
                "stretch": "sleepy.vrma",
                "bow": "relax.vrma",
                "rage": "angry.vrma",
                "surprised": "surprised.vrma",
                "study": "thinking.vrma",
                "lookaround": "lookaround.vrma",
            }
            for key, fname in clip_files.items():
                fp = anim_dir / fname
                if fp.is_file():
                    vrma_map[key] = server.url_for(fp)
            idle_js = ""
            if "idle" in vrma_map:
                idle_js += f"window.deskling3d.setIdleVRMA({json.dumps(vrma_map['idle'])});"
            if vrma_map:
                idle_js += f"window.deskling3d.setVRMALibrary({json.dumps(vrma_map)});"
            js = (
                "if (window.deskling3d) {"
                f"  {idle_js}"
                f"  window.deskling3d.loadVRM({json.dumps(vrm_url)})"
                "    .catch(e => console.error('VRM load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)
            return

        glb_path = self._character_dir / "model.glb"
        if glb_path.is_file():
            server = _LocalAssetServer.get()
            glb_url = server.url_for(glb_path)
            js = (
                "if (window.deskling3d) {"
                f"  window.deskling3d.loadGLB({json.dumps(glb_url)})"
                "    .catch(e => console.error('GLB load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)
            return

        img_path = anime25d_image_path(self._character_dir)
        if img_path is not None:
            server = _LocalAssetServer.get()
            img_url = server.url_for(img_path)
            js = (
                "if (window.deskling3d) {"
                f"  window.deskling3d.loadAnime25D({json.dumps(img_url)})"
                "    .catch(e => console.error('Anime25D load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)

    def asset_url(self, path: Path) -> str:
        """Return a loopback HTTP URL for any local file inside PROJECT_ROOT."""
        return _LocalAssetServer.get().url_for(path)

    def set_character_dir(self, character_dir: Path) -> None:
        self._character_dir = Path(character_dir)
        if self._ready:
            self._load_character_model()

    def push_state(self, state: dict[str, Any]) -> None:
        self._pending_state = state
        if not self._ready or self._view is None:
            return
        payload = json.dumps(state, separators=(",", ":"))
        self._view.page().runJavaScript(
            f"if (window.deskling3d) window.deskling3d.update({payload});"
        )

    def trigger_action(self, action_name: str, duration: float = 2.6) -> None:
        if not self._ready or self._view is None:
            return
        js = (
            "if (window.deskling3d) "
            f"window.deskling3d.triggerAction({json.dumps(action_name)}, {float(duration):.2f});"
        )
        self._view.page().runJavaScript(js)

    def dispose(self) -> None:
        self._ready = False
        if self._view is not None:
            try:
                self._view.setUrl(QUrl("about:blank"))
                self._view.deleteLater()
            except Exception:
                pass
            self._view = None
