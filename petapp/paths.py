"""Filesystem locations used by Deskling.

Two very different kinds of files are involved:

* **Bundled resources** (``assets/``, ``characters/``) are read-only and, in a
  PyInstaller build, live inside the exe bundle.  They are only ever read.
* **Writable state** (settings, logs, user-imported animations, an editable
  copy of the characters) must live in a normal user folder.  In a frozen build
  that is ``%APPDATA%\\Deskling`` (with fallbacks), never the exe folder or the
  temporary extraction directory.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

#: True inside a PyInstaller build: read-only resources live in the bundle,
#: writable state must go somewhere that survives restarts.
FROZEN = bool(getattr(sys, "frozen", False))


def _resource_root() -> Path:
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


APP_ROOT = _resource_root()
ASSETS_DIR = APP_ROOT / "assets"
ITEMS_DIR = ASSETS_DIR / "items"
SOUNDS_DIR = ASSETS_DIR / "sounds"
#: Read-only bundled VRMA motion clips shipped with the application.
BUNDLED_ANIMATIONS_DIR = ASSETS_DIR / "animations"
SCREENSHOTS_DIR = APP_ROOT / "screenshots"
#: Characters shipped inside the exe / repository.
BUNDLED_CHARACTERS_DIR = APP_ROOT / "characters"

WRITE_PROBE = ".deskling_write_test"


def _is_writable(directory: Path) -> bool:
    """Create the folder and prove it accepts a file, then clean up."""

    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / WRITE_PROBE
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _user_data_dir() -> Path:
    """Pick a writable per-user folder, in order of preference."""

    candidates: list[Path] = []
    for variable in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / "Deskling")
    documents = Path.home() / "Documents"
    if documents.is_dir():
        candidates.append(documents / "Deskling")
    candidates.append(Path(sys.executable).resolve().parent / "DesklingData")
    candidates.append(Path(tempfile.gettempdir()) / "Deskling")
    candidates.append(Path.home() / "Deskling")

    for candidate in candidates:
        if _is_writable(candidate):
            return candidate
    # Last resort: the working directory; better than crashing on startup.
    return Path.cwd()


#: Persistent per-user shared directory across all versions and install folders
#: (always %APPDATA%\\Deskling on Windows, never isolated per version/exe folder).
SHARED_USER_DATA_DIR = _user_data_dir()
#: Cross-version companion affection & progression profile (auto-migrated & synced).
PROFILE_FILE = SHARED_USER_DATA_DIR / "profile.json"
PROFILE_BACKUP_FILE = SHARED_USER_DATA_DIR / "profile.backup.json"
#: Cross-version persisted AI chat history, scheduled reminders, and mini todo list.
CHAT_MEMORY_FILE = SHARED_USER_DATA_DIR / "chat_memory.json"
REMINDERS_FILE = SHARED_USER_DATA_DIR / "reminders.json"
TODOS_FILE = SHARED_USER_DATA_DIR / "todos.json"
#: Cross-version optional Live2D Cubism Core JS runtime directory.
LIVE2D_RUNTIME_DIR = SHARED_USER_DATA_DIR / "live2d"
BUNDLED_LIVE2D_DIR = APP_ROOT / "petapp" / "web3d" / "vendor"

if FROZEN:
    DATA_DIR = SHARED_USER_DATA_DIR
    #: Editable copy of the characters, seeded from the bundle on first run.
    CHARACTERS_DIR = DATA_DIR / "characters"
    PRIVATE_CHARACTERS_DIR = DATA_DIR / "private_characters"
else:
    DATA_DIR = APP_ROOT / "data"
    CHARACTERS_DIR = BUNDLED_CHARACTERS_DIR
    #: Gitignored local directory for private / copyrighted third-party IP characters.
    PRIVATE_CHARACTERS_DIR = APP_ROOT / "private_characters"

#: Writable directory for user-downloaded / user-imported custom animations and labels.
USER_ANIMATIONS_DIR = DATA_DIR / "animations"
#: Writable local disk caches (e.g., CC0 model store thumbnails, offline TTS clips).
CACHE_DIR = DATA_DIR / "cache"
CC0_THUMBS_CACHE_DIR = CACHE_DIR / "cc0_thumbs"
TTS_CACHE_DIR = CACHE_DIR / "tts"

ICON_FILE = ASSETS_DIR / "icon.png"
CATALOG_FILE = ITEMS_DIR / "catalog.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
LOG_FILE = DATA_DIR / "deskling.log"
LOCK_FILE = DATA_DIR / "deskling.lock"


def ensure_data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def ensure_user_animations_dir() -> Path:
    """Return the writable user animations directory, creating it if needed."""

    USER_ANIMATIONS_DIR.mkdir(parents=True, exist_ok=True)
    return USER_ANIMATIONS_DIR


def ensure_cc0_thumbs_cache_dir() -> Path:
    """Return the writable CC0 thumbnail disk cache directory, creating it if needed."""

    CC0_THUMBS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CC0_THUMBS_CACHE_DIR


def ensure_live2d_runtime_dir() -> Path:
    """Return the writable cross-version Live2D Cubism Core runtime directory."""

    LIVE2D_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    return LIVE2D_RUNTIME_DIR


_MODEL_3D_FILES: tuple[str, ...] = ("model.vrm", "model.glb", "anime25d.json")


def _folder_has_3d_asset(folder: Path) -> bool:
    if any((folder / name).is_file() for name in _MODEL_3D_FILES):
        return True
    if any(folder.glob("*.model3.json")):
        return True
    l2d = folder / "live2d"
    return l2d.is_dir() and any(l2d.rglob("*.model3.json"))


def ensure_characters_dir() -> Path:
    """Return the editable characters folder, seeding it on first run.

    Inside an exe the bundled characters are read-only (and, for a one-file
    build, disappear when the app exits), so they are copied once into the
    user data folder.  Everything afterwards — adding a classmate, replacing
    PNGs, importing a face — happens in that writable copy.

    When upgrading from an older 2D build whose ``%APPDATA%\\Deskling\\characters``
    already exists without 3D/2.5D model files, missing bundled ``model.vrm``,
    ``model.glb``, ``anime25d.json`` (and ``body_full.png``) files are synced in
    non-destructively so bundled classmates upgrade to 3D automatically.
    """

    directory = CHARACTERS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    if not FROZEN or not BUNDLED_CHARACTERS_DIR.is_dir():
        return directory
    try:
        entries = list(BUNDLED_CHARACTERS_DIR.iterdir())
    except OSError:
        return directory
    for source in entries:
        if not source.is_dir():
            continue
        target = directory / source.name
        if target.exists():
            # Non-destructive upgrade from legacy 2D character copies
            if _folder_has_3d_asset(source) and not _folder_has_3d_asset(target):
                for fname in (*_MODEL_3D_FILES, "body_full.png"):
                    src_file = source / fname
                    dst_file = target / fname
                    if src_file.is_file() and not dst_file.exists():
                        try:
                            shutil.copy2(src_file, dst_file)
                        except OSError:
                            log.warning("补齐 3D 角色模型失败：%s", src_file, exc_info=True)
            continue
        try:
            shutil.copytree(source, target)
        except OSError:
            log.warning("复制角色素材失败：%s", source, exc_info=True)
    return directory
