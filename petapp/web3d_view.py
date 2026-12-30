"""Embedded transparent Three.js + VRM 3D anime renderer for Deskling.

Serves allowlisted local resource mounts (``web3d``, ``assets``, ``characters``,
``user-animations``) over a loopback HTTP server protected by an unguessable
per-launch token, strict path-boundary enforcement, no directory listings,
no wildcard CORS, and ETag-based static caching.

The widget sets ``WA_TransparentForMouseEvents = True`` so the parent
``PetWindow`` keeps all native drag, click, wheel-pat, right-click menu, and
file-drop interactions untouched.
"""

from __future__ import annotations

import email.utils
import http.server
import json
import logging
import mimetypes
import os
import secrets
import threading
import urllib.parse
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QImage
from PyQt6.QtWidgets import QWidget

from . import live2d, paths, vision, win32

log = logging.getLogger(__name__)

WEB3D_DIR = paths.APP_ROOT / "petapp" / "web3d"
WEB3D_BUNDLE = WEB3D_DIR / "dist" / "pet3d.bundle.js"
WEB3D_INDEX = WEB3D_DIR / "index.html"

_EXTRA_MIME_TYPES: dict[str, str] = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".vrm": "model/gltf-binary",
    ".glb": "model/gltf-binary",
    ".vrma": "model/gltf-binary",
    ".fbx": "application/octet-stream",
    ".moc3": "application/octet-stream",
    ".wasm": "application/wasm",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}

#: Mapping from logical 3D action slot -> ordered filename candidates.
#: User overrides in ``USER_ANIMATIONS_DIR`` always take precedence over
#: read-only clips in ``BUNDLED_ANIMATIONS_DIR``.
CLIP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "idle": ("idle.fbx", "idle.vrma", "idle_loop.vrma"),
    "walk": ("walk.fbx", "walk.vrma"),
    "sit": ("sit.fbx", "sit.vrma"),
    "sleep": ("sleep.fbx", "sleep.vrma"),
    "drag": ("drag.fbx", "drag.vrma"),
    "eat": ("eat.fbx", "eat.vrma"),
    "wave": ("wave.fbx", "goodbye.vrma", "wave.vrma"),
    "shy": ("shy.fbx", "shy.vrma", "blush.vrma"),
    "jump": ("jump.fbx", "jump.vrma"),
    "dance": ("dance.fbx", "dance.vrma"),
    "stretch": ("stretch.fbx", "stretch.vrma"),
    "bow": ("bow.fbx", "bow.vrma"),
    "rage": ("rage.fbx", "rage.vrma"),
    "surprised": ("surprised.fbx", "surprised.vrma"),
    "study": ("study.fbx", "study.vrma"),
    "lookaround": ("lookaround.fbx", "lookaround.vrma"),
    "equip_headwear": ("equip_headwear.vrma",),
    "equip_eyewear": ("equip_eyewear.vrma",),
    "equip_aura": ("equip_aura.vrma",),
    "heart_pose": ("heart_pose.vrma",),
    "spin_twirl": ("spin_twirl.vrma",),
    "cheer_victory": ("cheer_victory.vrma",),
    "starlight_encore": ("starlight_encore.vrma",),
    "change_outfit": ("change_outfit.vrma",),
}


_LAST_UNAVAILABLE_REASON: str = ""


def web3d_unavailable_reason() -> str:
    """Return empty string if 3D WebEngine is ready, otherwise a human-readable diagnostic."""

    if os.environ.get("DESKLING_DISABLE_3D", "").strip().lower() in {"1", "true", "yes"}:
        return "DESKLING_DISABLE_3D 环境变量已禁用 3D 渲染"
    platform = (QGuiApplication.platformName() or "").lower()
    if platform in {"offscreen", "minimal", "minimalegl"}:
        return f"当前为无头 Qt 平台 ({platform})"
    if not WEB3D_INDEX.is_file():
        return f"缺少 3D 页面文件：{WEB3D_INDEX}"
    if not WEB3D_BUNDLE.is_file():
        return f"缺少 3D 前端打包文件：{WEB3D_BUNDLE}（请运行 npm run build 或确保完整解压）"
    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return ""
    except Exception as exc:
        return (
            f"PyQt6-WebEngine 不可用（{exc.__class__.__name__}: {exc}）；"
            "请确认已安装与 PyQt6 同版本的 PyQt6-WebEngine"
        )


def web3d_supported() -> bool:
    """True when QtWebEngineWidgets and the local 3D bundle are ready.

    Disabled automatically under Qt offscreen/minimal test platforms so unit
    tests stay fast and headless-safe.  Logs the exact reason once whenever
    3D rendering cannot start so fallback to 2D is never silent.
    """

    global _LAST_UNAVAILABLE_REASON
    reason = web3d_unavailable_reason()
    if not reason:
        return True
    if reason != _LAST_UNAVAILABLE_REASON and "无头 Qt 平台" not in reason:
        _LAST_UNAVAILABLE_REASON = reason
        log.warning("3D 渲染未启用，已自动回退 2D：%s", reason)
    return False


def _guess_content_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _allowlisted_mounts() -> dict[str, Path]:
    """Return the explicit allowlisted root directories served over loopback."""

    return {
        "web3d": WEB3D_DIR,
        "assets": paths.ASSETS_DIR,
        "characters": paths.CHARACTERS_DIR,
        "private-characters": paths.PRIVATE_CHARACTERS_DIR,
        "user-animations": paths.USER_ANIMATIONS_DIR,
        "live2d-runtime": paths.LIVE2D_RUNTIME_DIR,
    }


def _resolve_mount_file(
    raw_path: str,
    token: str,
    mounts: dict[str, Path],
) -> tuple[int, Path | None]:
    """Validate token + allowlisted mount and resolve a real file safely.

    Returns ``(http_status, resolved_file_or_none)``.  Prevents directory
    listing, path traversal (``..``), symlink escapes, and access to any file
    outside the four explicit mounts (such as ``data/settings.json`` or ``.git``).
    """

    parsed = urllib.parse.urlsplit(raw_path).path
    if "\x00" in parsed or "\\" in parsed:
        return 403, None

    segments = [seg for seg in parsed.split("/") if seg]
    if len(segments) < 4 or segments[0] != "t":
        return 403, None
    if not secrets.compare_digest(segments[1], token):
        return 403, None

    mount_name = segments[2]
    root = mounts.get(mount_name)
    if root is None:
        return 404, None

    rel_parts: list[str] = []
    for seg in segments[3:]:
        decoded = urllib.parse.unquote(seg)
        if not decoded or decoded in {".", ".."} or "/" in decoded or "\\" in decoded or "\x00" in decoded:
            return 403, None
        rel_parts.append(decoded)

    try:
        root_resolved = root.resolve()
        candidate = root_resolved.joinpath(*rel_parts).resolve()
    except OSError:
        return 404, None

    if not candidate.is_relative_to(root_resolved):
        return 403, None
    if not candidate.exists():
        return 404, None
    if not candidate.is_file():
        return 403, None
    return 200, candidate


class _AssetHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[http.server.BaseHTTPRequestHandler], token: str) -> None:
        self.auth_token = token
        super().__init__(server_address, handler_cls)


class _ScopedAssetHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _serve(self, send_body: bool) -> None:
        server: _AssetHTTPServer = self.server  # type: ignore[assignment]
        status, file_path = _resolve_mount_file(
            self.path, server.auth_token, _allowlisted_mounts()
        )
        if status != 200 or file_path is None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return

        try:
            st = file_path.stat()
        except OSError:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
        last_mod = email.utils.formatdate(st.st_mtime, usegmt=True)
        cache_ctrl = "private, max-age=300, must-revalidate"

        if_none_match = (self.headers.get("If-None-Match") or "").strip()
        if if_none_match and if_none_match == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", last_mod)
            self.send_header("Cache-Control", cache_ctrl)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            return

        content_type = _guess_content_type(file_path)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(st.st_size))
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", last_mod)
        self.send_header("Cache-Control", cache_ctrl)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()

        if not send_body:
            return
        try:
            with file_path.open("rb") as fh:
                while True:
                    chunk = fh.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        self._serve(send_body=True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve(send_body=False)


class _LocalAssetServer:
    """Singleton loopback server exposing ONLY allowlisted Deskling asset mounts."""

    _instance: "_LocalAssetServer | None" = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.token: str = secrets.token_urlsafe(18)
        self._server = _AssetHTTPServer(("127.0.0.1", 0), _ScopedAssetHandler, self.token)
        self.port: int = int(self._server.server_address[1])
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="deskling-web3d-http",
            daemon=True,
        )
        self._thread.start()
        log.info("3D 本地资源服务已启动: http://127.0.0.1:%d (受限白名单路由)", self.port)

    def stop(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass

    @classmethod
    def get(cls) -> "_LocalAssetServer":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def url_for(self, path: Path) -> str:
        resolved = Path(path).resolve()
        # Check most-specific mounts first (e.g. user-animations before assets)
        mounts = _allowlisted_mounts()
        ordered = sorted(
            ((name, root.resolve()) for name, root in mounts.items()),
            key=lambda pair: len(pair[1].parts),
            reverse=True,
        )
        for mount_name, root_resolved in ordered:
            if resolved.is_relative_to(root_resolved):
                rel = resolved.relative_to(root_resolved).as_posix()
                encoded = urllib.parse.quote(rel, safe="/")
                return f"http://127.0.0.1:{self.port}/t/{self.token}/{mount_name}/{encoded}"
        raise ValueError(f"路径不在允许的 3D 资源挂载目录内：{path}")

    def shutdown(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass


def character_has_3d(character_dir: Path) -> bool:
    """True if a character folder provides a VRM, GLB, Live2D (.model3.json), or anime25d model."""

    return (
        (character_dir / "model.vrm").is_file()
        or (character_dir / "model.glb").is_file()
        or live2d.discover_live2d_model(character_dir) is not None
        or (character_dir / "anime25d.json").is_file()
    )


_SHARED_WEBENGINE_PROFILE: Any = None
_SHARED_WEBENGINE_LOCK = threading.Lock()
#: Bounded 48 MB memory/HTTP cache shared across all pet QWebEngineView instances.
SHARED_WEBENGINE_HTTP_CACHE_BYTES = 48 * 1024 * 1024


def get_shared_webengine_profile() -> Any:
    """Return a single shared, memory-capped ``QWebEngineProfile`` for all pets.

    Sharing one profile across multi-pet ``QWebEngineView`` instances lets Chromium
    reuse compiled V8 bytecode for ``pet3d.bundle.js``, HTTP static ETag caches,
    and GPU shader caches instead of duplicating them per pet window.
    """

    global _SHARED_WEBENGINE_PROFILE
    with _SHARED_WEBENGINE_LOCK:
        if _SHARED_WEBENGINE_PROFILE is not None:
            return _SHARED_WEBENGINE_PROFILE
        from PyQt6.QtCore import QCoreApplication
        from PyQt6.QtWebEngineCore import QWebEngineProfile

        # Parent to QCoreApplication so Chromium tears down cleanly before app exit
        app_inst = QCoreApplication.instance()
        profile = QWebEngineProfile(app_inst) if app_inst is not None else QWebEngineProfile()
        if app_inst is not None:
            def _clear_shared_profile() -> None:
                global _SHARED_WEBENGINE_PROFILE
                _SHARED_WEBENGINE_PROFILE = None
            profile.destroyed.connect(_clear_shared_profile)
        try:
            profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
            profile.setHttpCacheMaximumSize(SHARED_WEBENGINE_HTTP_CACHE_BYTES)
            profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
            )
            profile.setSpellCheckEnabled(False)
        except Exception:
            log.debug("配置共享 QWebEngineProfile 缓存选项时忽略非关键差异", exc_info=True)
        _SHARED_WEBENGINE_PROFILE = profile
        log.info(
            "已初始化共享 QWebEngineProfile 缓存池（上限 %d MB，多宠复用 V8/静态资源缓存）",
            SHARED_WEBENGINE_HTTP_CACHE_BYTES // (1024 * 1024),
        )
        return profile


_FACE_RIG_CACHE: dict[tuple[Path, int], dict[str, Any] | None] = {}


def anime25d_face_rig(character_dir: Path, image_path: Path | None = None) -> dict[str, Any] | None:
    """Return cached or freshly detected OpenCV face/eye landmarks for a 2.5D character."""

    meta_path = character_dir / "anime25d.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
            if isinstance(meta, dict) and isinstance(meta.get("face_rig"), dict):
                return meta["face_rig"]
        except Exception:
            pass
    img_path = image_path or anime25d_image_path(character_dir)
    if img_path is None or not img_path.is_file():
        return None
    try:
        resolved = img_path.resolve()
        key = (resolved, int(resolved.stat().st_mtime_ns))
    except OSError:
        return None
    if key in _FACE_RIG_CACHE:
        return _FACE_RIG_CACHE[key]
    qimg = QImage(str(resolved))
    rig = vision.detect_face_landmarks(qimg) if not qimg.isNull() else None
    _FACE_RIG_CACHE[key] = rig
    return rig


def save_anime25d_face_rig(character_dir: Path, face_rig: dict[str, Any] | None) -> bool:
    """Persist calibrated ``face_rig`` into ``anime25d.json`` (or clear when ``None``)."""

    meta_path = Path(character_dir) / "anime25d.json"
    if not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    if face_rig is None:
        meta.pop("face_rig", None)
    else:
        meta["face_rig"] = face_rig
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(meta_path)
    img_path = anime25d_image_path(character_dir)
    if img_path is not None:
        try:
            key = (img_path.resolve(), int(img_path.stat().st_mtime_ns))
            _FACE_RIG_CACHE.pop(key, None)
        except OSError:
            pass
    return True


def anime25d_image_path(character_dir: Path) -> Path | None:
    if not (character_dir / "anime25d.json").is_file():
        return None
    for name in ("body_full.png", "body.png"):
        candidate = character_dir / name
        if candidate.is_file():
            return candidate
    return None


def discover_affection_accessories(
    server: _LocalAssetServer | None = None,
    character_dir: Path | None = None,
) -> dict[str, str]:
    """Discover sculpted Blender PBR 3D accessory GLBs (universal + character-exclusive)."""

    srv = server or _LocalAssetServer.get()
    result: dict[str, str] = {}
    acc_dir = paths.ASSETS_DIR / "accessories"
    if acc_dir.is_dir():
        for fp in sorted(acc_dir.glob("*.glb")):
            if fp.is_file():
                try:
                    result[fp.stem.lower()] = srv.url_for(fp)
                except Exception:
                    continue
    if character_dir is not None:
        char_acc_dir = Path(character_dir) / "accessories"
        if char_acc_dir.is_dir():
            for fp in sorted(char_acc_dir.glob("*.glb")):
                if fp.is_file():
                    try:
                        result[fp.stem.lower()] = srv.url_for(fp)
                    except Exception:
                        continue
    return result


def discover_accessory_catalog(
    server: _LocalAssetServer | None = None,
    character_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Build full JS accessory catalog (universal + character-exclusive + outfit props) with slot/offset metadata."""

    from .profile import AFFECTION_ACCESSORIES

    srv = server or _LocalAssetServer.get()
    meta_by_id: dict[str, dict[str, Any]] = {
        item.id: {
            "slot": item.slot,
            "offset": list(item.offset),
            "scale": float(item.scale),
        }
        for item in AFFECTION_ACCESSORIES
    }

    if character_dir is not None:
        cfg_path = Path(character_dir) / "config.json"
        if cfg_path.is_file():
            try:
                raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw_cfg, dict):
                    for entry in raw_cfg.get("exclusive_accessories") or ():
                        if not isinstance(entry, dict):
                            continue
                        aid = str(entry.get("id") or "").strip().lower()
                        if not aid:
                            continue
                        off = entry.get("offset")
                        offset_list = (
                            [float(off[0]), float(off[1]), float(off[2])]
                            if isinstance(off, list) and len(off) == 3
                            else [0.0, 0.0, 0.0]
                        )
                        meta_by_id[aid] = {
                            "slot": str(entry.get("slot") or "headwear").strip().lower(),
                            "offset": offset_list,
                            "scale": float(entry.get("scale", 1.0)),
                        }
                    for outfit in raw_cfg.get("outfits") or ():
                        if not isinstance(outfit, dict):
                            continue
                        prop_id = str(outfit.get("equip_prop") or "").strip().lower()
                        if prop_id and prop_id not in meta_by_id:
                            meta_by_id[prop_id] = {
                                "slot": str(outfit.get("prop_slot") or "neck").strip().lower(),
                                "offset": [0.0, 0.0, 0.0],
                                "scale": 1.0,
                            }
            except Exception:
                log.debug("读取角色专属饰品配置失败: %s", cfg_path, exc_info=True)

    urls = discover_affection_accessories(srv, character_dir=character_dir)
    catalog: list[dict[str, Any]] = []
    for aid, url in urls.items():
        meta = meta_by_id.get(aid, {})
        catalog.append(
            {
                "id": aid,
                "url": url,
                "slot": meta.get("slot", "headwear"),
                "offset": meta.get("offset", [0.0, 0.0, 0.0]),
                "scale": meta.get("scale", 1.0),
            }
        )
    return catalog


def discover_character_props(
    server: _LocalAssetServer | None = None,
    character_dir: Path | None = None,
) -> dict[str, str]:
    """Discover per-character 3D performance prop GLBs under ``<character>/props/*.glb``."""

    if character_dir is None:
        return {}
    props_dir = Path(character_dir) / "props"
    if not props_dir.is_dir():
        return {}
    srv = server or _LocalAssetServer.get()
    props_map: dict[str, str] = {}
    for fp in sorted(props_dir.glob("*.glb")):
        if fp.is_file():
            try:
                props_map[fp.stem.lower()] = srv.url_for(fp)
            except Exception:
                continue
    return props_map


def discover_vrma_library(
    server: _LocalAssetServer | None = None,
    character_dir: Path | None = None,
) -> tuple[str | None, dict[str, str]]:
    """Discover active motion clip URLs, preferring per-character clips, then user overrides, then bundled clips."""

    srv = server or _LocalAssetServer.get()
    char_anim_dir = (Path(character_dir) / "animations") if character_dir is not None else None
    user_dir = paths.USER_ANIMATIONS_DIR
    bundled_dir = paths.BUNDLED_ANIMATIONS_DIR
    vrma_map: dict[str, str] = {}

    for key, names in CLIP_CANDIDATES.items():
        chosen: Path | None = None
        # 0. Highest priority: character-exclusive animations (characters/<slug>/animations/)
        if char_anim_dir is not None and char_anim_dir.is_dir():
            for cname in (f"{key}.vrma", f"{key}.fbx", *names):
                fp = char_anim_dir / cname
                if fp.is_file():
                    chosen = fp
                    break
        # 1. Check writable user override directory next ({key}.fbx / {key}.vrma)
        if chosen is None:
            for user_name in (f"{key}.fbx", f"{key}.vrma"):
                fp = user_dir / user_name
                if fp.is_file():
                    chosen = fp
                    break
        # 2. Fall back to read-only bundled animations
        if chosen is None:
            for fname in names:
                fp = bundled_dir / fname
                if fp.is_file():
                    chosen = fp
                    break
        if chosen is not None:
            try:
                vrma_map[key] = srv.url_for(chosen)
            except ValueError:
                log.debug("跳过未挂载目录的动画文件：%s", chosen)

    # 3. Also expose any character-exclusive custom clip stems (e.g. sing.vrma, idol_dance.vrma, greet.vrma, baozi.vrma)
    if char_anim_dir is not None and char_anim_dir.is_dir():
        for fp in sorted(char_anim_dir.iterdir()):
            if not fp.is_file() or fp.suffix.lower() not in {".vrma", ".fbx"}:
                continue
            stem = fp.stem.strip()
            if not stem or stem in vrma_map:
                continue
            try:
                vrma_map[stem] = srv.url_for(fp)
            except ValueError:
                log.debug("跳过未挂载目录的角色专属动画：%s", fp)
        # Convenient aliases when a character provides idol_dance / greet
        if "idol_dance" in vrma_map and (char_anim_dir / "dance.vrma").is_file() is False:
            vrma_map["dance"] = vrma_map["idol_dance"]
        if "greet" in vrma_map and (char_anim_dir / "wave.vrma").is_file() is False:
            vrma_map["wave"] = vrma_map["greet"]

    return vrma_map.get("idle"), vrma_map


class Web3DPetView(QWidget):
    """Transparent QWebEngineView host rendering a VRM, GLB, or Anime25D character."""

    render_failed = pyqtSignal(str)

    def __init__(self, character_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._character_dir = Path(character_dir)
        self._ready = False
        self._pending_state: dict[str, Any] | None = None
        self._pending_outfit: tuple[dict[str, Any], bool] | None = None
        self._last_pushed_payload: str | None = None
        self._viewport_padding: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._render_quality: tuple[str, int] = ("auto", 1)
        self._crash_reloads = 0
        self._view: Any = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        class _LoggingPage(QWebEnginePage):
            def javaScriptConsoleMessage(  # noqa: N802
                self,
                level: Any,
                message: str | None,
                lineNumber: int,  # noqa: N803
                sourceID: str | None,  # noqa: N803
            ) -> None:
                msg = str(message or "")
                if level in (
                    QWebEnginePage.JavaScriptConsoleMessageLevel.WarningMessageLevel,
                    QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel,
                ):
                    log.warning("Web3D JS [%s:%d]: %s", sourceID or "", lineNumber, msg)

        view = QWebEngineView(self)
        profile = get_shared_webengine_profile()
        page = _LoggingPage(profile, view)
        view.setPage(page)
        view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        view.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        view.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        view.setAutoFillBackground(False)
        view.setStyleSheet("background: transparent; border: none; margin: 0px; padding: 0px;")
        view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        page.setBackgroundColor(QColor(0, 0, 0, 0))
        # Hide WebEngine child until first transparent WebGL stage commits (prevents white boxes/borders on startup!)
        view.hide()
        settings = page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        # Strict sandbox: all assets come over our token-scoped loopback HTTP server.
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)

        self._view = view
        view.loadFinished.connect(self._on_loaded)
        if hasattr(page, "renderProcessTerminated"):
            page.renderProcessTerminated.connect(self._on_render_process_terminated)

        server = _LocalAssetServer.get()
        view.setUrl(QUrl(server.url_for(WEB3D_INDEX)))

    def _on_render_process_terminated(self, status: Any, exit_code: int) -> None:
        """Auto-recover from GPU driver TDR / Chromium renderer crash, or fall back to 2D."""

        if self._view is None:
            return
        self._ready = False
        self._last_pushed_payload = None
        self._crash_reloads += 1
        log.warning(
            "Web3D 渲染进程异常终止 (status=%s, code=%s, 第 %d 次)",
            status,
            exit_code,
            self._crash_reloads,
        )
        if self._crash_reloads <= 2:
            try:
                self._view.hide()
                server = _LocalAssetServer.get()
                self._view.setUrl(QUrl(server.url_for(WEB3D_INDEX)))
                return
            except Exception:
                pass
        self.render_failed.emit("3D 渲染进程多次异常退出，已自动切换 2D 稳定模式")

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001
        super().resizeEvent(event)
        if self._view is not None:
            self._view.setGeometry(self.rect())

    def _on_loaded(self, ok: bool) -> None:
        if not ok or self._view is None:
            log.warning("3D 渲染页面加载失败，自动回退 2D 渲染")
            self.render_failed.emit("3D 渲染页面加载失败")
            return
        self._view.page().runJavaScript(
            "Boolean(window.deskling3d && window.deskling3d.ready)",
            self._on_js_ready_checked,
        )

    def _on_js_ready_checked(self, ready: Any) -> None:
        if self._view is None:
            return
        if not ready:
            log.warning("3D WebGL 舞台初始化失败（window.deskling3d.ready=false），自动回退 2D 渲染")
            self.render_failed.emit("WebGL 渲染上下文初始化失败")
            return
        self._ready = True
        self._last_pushed_payload = None
        self._push_viewport_padding()
        self._push_render_quality()
        self._push_accessory_assets()
        if self._pending_outfit is not None:
            outfit_spec, _anim = self._pending_outfit
            self._push_outfit_js(outfit_spec, animate=False)
        self._load_character_model()
        if self._pending_state is not None:
            self.push_state(self._pending_state)
        QTimer.singleShot(120, self._reveal_view)

    def _push_accessory_assets(self) -> None:
        if not self._ready or self._view is None:
            return
        catalog = discover_accessory_catalog(character_dir=self._character_dir)
        if not catalog:
            return
        self._view.page().runJavaScript(
            "if (window.deskling3d && window.deskling3d.setAccessoryCatalog) "
            f"window.deskling3d.setAccessoryCatalog({json.dumps(catalog)});"
        )

    def _push_outfit_js(self, outfit_payload: dict[str, Any], *, animate: bool = False) -> None:
        if not self._ready or self._view is None:
            return
        anim_flag = "true" if animate else "false"
        self._view.page().runJavaScript(
            "if (window.deskling3d && window.deskling3d.setOutfit) "
            f"window.deskling3d.setOutfit({json.dumps(outfit_payload)}, {anim_flag});"
        )

    def set_outfit(self, outfit_payload: dict[str, Any] | None, *, animate: bool = False) -> None:
        """Apply a 3D outfit/costume preset (texture restyle + mesh toggle + optional 3D prop)."""

        spec = dict(outfit_payload) if isinstance(outfit_payload, dict) else {"id": "default"}
        self._pending_outfit = (spec, bool(animate))
        if self._ready and self._view is not None:
            self._push_outfit_js(spec, animate=bool(animate))

    def _reveal_view(self) -> None:
        if self._view is None or not self._ready:
            return
        if not self._view.isVisible():
            self._view.show()
        try:
            top = self.window()
            if top is not None:
                hwnd = win32.pet_window_handle(top)
                if hwnd:
                    win32.strip_window_frame(hwnd)
        except Exception:
            pass

    def _push_render_quality(self) -> None:
        if not self._ready or self._view is None:
            return
        mode, pet_count = self._render_quality
        self._view.page().runJavaScript(
            "if (window.deskling3d && window.deskling3d.setRenderQuality) "
            f"window.deskling3d.setRenderQuality({json.dumps(mode)}, {int(pet_count)});"
        )

    def set_render_quality(self, mode: str, pet_count: int = 1) -> None:
        """Configure adaptive WebGL supersampling and frame throttling."""

        norm_mode = str(mode or "auto").strip().lower()
        if norm_mode not in {"auto", "ultra", "balanced", "eco"}:
            norm_mode = "auto"
        spec = (norm_mode, max(1, int(pet_count)))
        if spec == self._render_quality:
            return
        self._render_quality = spec
        self._push_render_quality()

    def _push_viewport_padding(self) -> None:
        if not self._ready or self._view is None:
            return
        left, top, right, bottom = self._viewport_padding
        payload = json.dumps(
            {"left": left, "top": top, "right": right, "bottom": bottom},
            separators=(",", ":"),
        )
        self._view.page().runJavaScript(
            f"if (window.deskling3d && window.deskling3d.setViewportPadding) "
            f"window.deskling3d.setViewportPadding({payload});"
        )

    def set_viewport_padding(
        self, left: float, top: float, right: float, bottom: float
    ) -> None:
        """Configure normalized transparent padding around the logical pet box."""

        pad = (
            max(0.0, round(float(left), 4)),
            max(0.0, round(float(top), 4)),
            max(0.0, round(float(right), 4)),
            max(0.0, round(float(bottom), 4)),
        )
        if pad == self._viewport_padding:
            return
        self._viewport_padding = pad
        self._push_viewport_padding()

    def _load_character_model(self) -> None:
        if self._view is None or not self._ready:
            return
        server = _LocalAssetServer.get()
        vrm_path = self._character_dir / "model.vrm"
        if vrm_path.is_file():
            vrm_url = server.url_for(vrm_path)
            idle_url, vrma_map = discover_vrma_library(server, character_dir=self._character_dir)
            props_map = discover_character_props(server, character_dir=self._character_dir)
            idle_js = ""
            if idle_url:
                idle_js += f"window.deskling3d.setIdleVRMA({json.dumps(idle_url)});"
            idle_js += f"window.deskling3d.setVRMALibrary({json.dumps(vrma_map)});"
            idle_js += f"if (window.deskling3d.setCharacterProps) window.deskling3d.setCharacterProps({json.dumps(props_map)});"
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
            glb_url = server.url_for(glb_path)
            props_map = discover_character_props(server, character_dir=self._character_dir)
            js = (
                "if (window.deskling3d) {"
                f"  if (window.deskling3d.setCharacterProps) window.deskling3d.setCharacterProps({json.dumps(props_map)});"
                f"  window.deskling3d.loadGLB({json.dumps(glb_url)})"
                "    .catch(e => console.error('GLB load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)
            return

        l2d_model = live2d.discover_live2d_model(self._character_dir)
        if l2d_model is not None:
            model3_url = server.url_for(l2d_model)
            core_path = live2d.find_cubism_core()
            core_url = server.url_for(core_path) if core_path is not None else ""
            fallback_img = self._character_dir / "body.png"
            fallback_url = server.url_for(fallback_img) if fallback_img.is_file() else ""
            opts = {
                "cubismCoreUrl": core_url,
                "fallbackImageUrl": fallback_url,
            }
            js = (
                "if (window.deskling3d && window.deskling3d.loadLive2D) {"
                f"  window.deskling3d.loadLive2D({json.dumps(model3_url)}, {json.dumps(opts)})"
                "    .catch(e => console.error('Live2D load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)
            return

        img_path = anime25d_image_path(self._character_dir)
        if img_path is not None:
            img_url = server.url_for(img_path)
            face_rig = anime25d_face_rig(self._character_dir, img_path)
            js = (
                "if (window.deskling3d) {"
                f"  window.deskling3d.loadAnime25D({json.dumps(img_url)}, {json.dumps(face_rig)})"
                "    .catch(e => console.error('Anime25D load error:', e));"
                "}"
            )
            self._view.page().runJavaScript(js)

    def asset_url(self, path: Path) -> str:
        """Return a token-scoped loopback HTTP URL for an allowlisted local asset."""

        return _LocalAssetServer.get().url_for(path)

    def set_character_dir(self, character_dir: Path) -> None:
        self._character_dir = Path(character_dir)
        if self._ready:
            self._push_accessory_assets()
            self._load_character_model()

    def push_state(self, state: dict[str, Any]) -> None:
        self._pending_state = state
        if not self._ready or self._view is None:
            return
        payload = json.dumps(state, separators=(",", ":"), sort_keys=True)
        if payload == self._last_pushed_payload:
            return
        self._last_pushed_payload = payload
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

    def set_face_rig(self, face_rig: dict[str, Any] | None) -> None:
        """Hot-update 2.5D face landmarks on the active Anime25D canvas without reloading."""

        if not self._ready or self._view is None:
            return
        js = (
            "if (window.deskling3d && window.deskling3d.setAnime25DFaceRig) {"
            f"  window.deskling3d.setAnime25DFaceRig({json.dumps(face_rig)});"
            "}"
        )
        self._view.page().runJavaScript(js)

    def reload_animations(self) -> None:
        """Hot-reload user & bundled motion clips onto the active VRM without reloading the mesh."""

        if not self._ready or self._view is None:
            return
        if not (self._character_dir / "model.vrm").is_file():
            return
        idle_url, vrma_map = discover_vrma_library()
        js = (
            "if (window.deskling3d && window.deskling3d.reloadVRMALibrary) {"
            f"  window.deskling3d.reloadVRMALibrary({json.dumps(idle_url)}, {json.dumps(vrma_map)});"
            "}"
        )
        self._view.page().runJavaScript(js)

    def set_paused(self, paused: bool) -> None:
        """Pause or resume the WebGL animation loop when the pet is hidden/shown."""

        if not self._ready or self._view is None:
            return
        flag = "true" if paused else "false"
        self._view.page().runJavaScript(
            f"if (window.deskling3d && window.deskling3d.setPaused) window.deskling3d.setPaused({flag});"
        )

    def dispose(self) -> None:
        self._ready = False
        self._last_pushed_payload = None
        view = self._view
        self._view = None
        if view is not None:
            try:
                view.loadFinished.disconnect(self._on_loaded)
            except Exception:
                pass
            try:
                page = view.page()
                if page is not None:
                    try:
                        if hasattr(page, "renderProcessTerminated"):
                            page.renderProcessTerminated.disconnect(self._on_render_process_terminated)
                    except Exception:
                        pass
                    try:
                        page.runJavaScript(
                            "if (window.deskling3d && window.deskling3d.dispose) window.deskling3d.dispose();"
                        )
                    except Exception:
                        pass
                view.stop()
                view.setUrl(QUrl("about:blank"))
                view.deleteLater()
            except Exception:
                pass
