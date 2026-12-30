"""Deskling · 桌面宠物 — launcher.

Double-click start.bat, or run:
    python main.py
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import traceback
from pathlib import Path

# Ensure embedded Three.js / VRM WebEngineView can load Qt6 DLLs under Anaconda
# or PyInstaller frozen builds on Windows, bypasses system proxy for 127.0.0.1
# assets, and supports both hardware GPU WebGL and SwiftShader fallback on older
# integrated GPUs / VMs.
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --no-proxy-server --enable-webgl --ignore-gpu-blocklist --enable-unsafe-swiftshader",
)


def _configure_frozen_webengine_env() -> None:
    """Point QtWebEngine explicitly at bundled helper/resources inside a frozen exe.

    Conda-based PyInstaller builds can place ``QtWebEngineProcess.exe`` under
    ``_internal/PyQt6/Qt6/lib/qt6/`` while ``resources/`` and ``translations/``
    live under ``_internal/PyQt6/Qt6/``.  Setting the official QtWebEngine env
    variables guarantees another machine never looks for the build machine's
    original Anaconda directory.
    """

    if not getattr(sys, "frozen", False):
        return
    meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    # Prepend bundled Qt6/PyInstaller DLL directories to PATH so child
    # QtWebEngineProcess.exe always resolves Qt6WebEngineCore.dll / ICU / MSVC
    # DLLs on clean machines without Anaconda or system Qt installed.
    dll_dirs = [
        meipass / "PyQt6" / "Qt6" / "bin",
        meipass / "PyQt6" / "Qt6" / "lib" / "qt6",
        meipass,
    ]
    existing_dirs = [str(d) for d in dll_dirs if d.is_dir()]
    if existing_dirs:
        cur_path = os.environ.get("PATH", "")
        os.environ["PATH"] = os.pathsep.join(existing_dirs) + (os.pathsep + cur_path if cur_path else "")
        add_dll_dir = getattr(os, "add_dll_directory", None)
        if callable(add_dll_dir):
            for d in existing_dirs:
                try:
                    add_dll_dir(d)
                except OSError:
                    pass

    roots = [meipass / "PyQt6" / "Qt6", meipass]
    if "QTWEBENGINEPROCESS_PATH" not in os.environ:
        for base in roots:
            for rel in (
                Path("lib") / "qt6" / "QtWebEngineProcess.exe",
                Path("bin") / "QtWebEngineProcess.exe",
                Path("QtWebEngineProcess.exe"),
            ):
                candidate = base / rel
                if candidate.is_file():
                    os.environ["QTWEBENGINEPROCESS_PATH"] = str(candidate)
                    break
            if "QTWEBENGINEPROCESS_PATH" in os.environ:
                break
    if "QTWEBENGINE_RESOURCES_PATH" not in os.environ:
        for base in roots:
            candidate = base / "resources"
            if (candidate / "icudtl.dat").is_file() or (candidate / "qtwebengine_resources.pak").is_file():
                os.environ["QTWEBENGINE_RESOURCES_PATH"] = str(candidate)
                break
    if "QTWEBENGINE_LOCALES_PATH" not in os.environ:
        for base in roots:
            candidate = base / "translations" / "qtwebengine_locales"
            if candidate.is_dir():
                os.environ["QTWEBENGINE_LOCALES_PATH"] = str(candidate)
                break


_configure_frozen_webengine_env()

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

_WEBENGINE_IMPORT_ERROR: str = ""
try:
    from PyQt6.QtCore import QCoreApplication, QLockFile, Qt
    from PyQt6.QtGui import QGuiApplication, QIcon
    from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    try:
        from PyQt6 import QtWebEngineWidgets as _QtWebEngineWidgets  # noqa: F401
    except Exception as _we_exc:
        _WEBENGINE_IMPORT_ERROR = f"{_we_exc.__class__.__name__}: {_we_exc}"
except ImportError as exc:  # pragma: no cover - friendly first-run error
    print("缺少 PyQt6，请先运行：python -m pip install -r requirements.txt", file=sys.stderr)
    print(f"详细错误：{exc}", file=sys.stderr)
    raise SystemExit(1) from exc

from petapp import __app_name__, __version__, desktop_app
from petapp.config import Catalog, Settings, load_characters
from petapp.dialogs.welcome_dialog import FirstRunSetupDialog
from petapp.manager import PetManager
from petapp.paths import (
    CATALOG_FILE,
    CHARACTERS_DIR,
    ICON_FILE,
    ITEMS_DIR,
    LOCK_FILE,
    LOG_FILE,
    PRIVATE_CHARACTERS_DIR,
    SETTINGS_FILE,
    ensure_characters_dir,
    ensure_data_dir,
)
from petapp.theme import apply_app_style
from petapp.single_instance import SingleInstanceServer, notify_running_instance
from petapp.tray import TrayController
from petapp import win32

log = logging.getLogger("deskling")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="桌面宠物 Deskling")
    parser.add_argument("--debug", action="store_true", help="在控制台输出调试日志")
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        help="允许同时启动多个程序实例（默认只允许一个）",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument(
        "--quit-after",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(argv)


def configure_logging(debug: bool) -> None:
    ensure_data_dir()
    handlers: list[logging.Handler] = []
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_FILE,
        maxBytes=1_000_000,
        backupCount=2,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    handlers.append(file_handler)
    if debug and sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter("%(levelname)-7s %(name)s: %(message)s"))
        handlers.append(console)
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=handlers)


def install_excepthook(app: QApplication) -> None:
    original = sys.excepthook

    def hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            original(exc_type, exc_value, exc_tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log.critical("未捕获异常\n%s", text)
        try:
            QMessageBox.critical(
                None,
                "桌面宠物出现了一点问题",
                "程序遇到一个未预料的错误，但可能还在运行。\n\n"
                f"{exc_type.__name__}: {exc_value}\n\n"
                f"完整日志：{LOG_FILE}",
            )
        except Exception:
            pass

    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    configure_logging(args.debug)
    log.info("启动 %s %s", __app_name__, __version__)
    if _WEBENGINE_IMPORT_ERROR:
        log.warning("PyQt6-WebEngine 预加载失败，将退回 2D 渲染：%s", _WEBENGINE_IMPORT_ERROR)

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv[:1] + list(argv or []))
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Deskling")
    app.setApplicationDisplayName("桌面宠物")
    app.setOrganizationName("Deskling")
    apply_app_style(app)
    win32.set_app_user_model_id()
    if ICON_FILE.is_file():
        app.setWindowIcon(QIcon(str(ICON_FILE)))
    install_excepthook(app)

    lock: QLockFile | None = None
    instance_server: SingleInstanceServer | None = None
    if not args.allow_multiple:
        lock = QLockFile(str(LOCK_FILE))
        lock.setStaleLockTime(30_000)
        if not lock.tryLock(120):
            log.info("已有实例正在运行，尝试唤醒现有桌宠")
            if notify_running_instance():
                return 0
            QMessageBox.information(
                None,
                "桌面宠物已经在桌面上了",
                "它已经在运行啦。\n\n看看屏幕右下角的系统托盘，或者桌面上有没有你的桌面宠物。",
            )
            return 0

    try:
        if not CATALOG_FILE.is_file():
            QMessageBox.critical(
                None,
                "素材不完整",
                f"没有找到素材目录：\n{CATALOG_FILE}\n\n"
                "请确认整个 DesktopPet 文件夹被完整解压，或运行 "
                "python tools/generate_assets.py 重新生成占位素材。",
            )
            return 1
        try:
            catalog = Catalog.load(ITEMS_DIR)
        except Exception as exc:
            log.exception("素材目录加载失败")
            QMessageBox.critical(None, "素材加载失败", f"{exc}\n\n素材目录：{ITEMS_DIR}")
            return 1
        characters = load_characters(ensure_characters_dir())
        if PRIVATE_CHARACTERS_DIR.is_dir():
            seen_slugs = {c.slug for c in characters}
            for priv_char in load_characters(PRIVATE_CHARACTERS_DIR):
                if priv_char.slug not in seen_slugs:
                    characters.append(priv_char)
                    seen_slugs.add(priv_char.slug)
            characters.sort(key=lambda c: (c.order, c.name))
        if not characters:
            QMessageBox.critical(
                None,
                "没有找到可用同学",
                f"characters 文件夹里没有可用的角色。\n\n"
                f"请检查：{CHARACTERS_DIR}\n"
                "每个角色至少需要 config.json 和 body.png。",
            )
            return 1

        settings = Settings.load(SETTINGS_FILE)
        first_run = settings.first_run
        platform_name = (QGuiApplication.platformName() or "").lower()
        if first_run and args.quit_after <= 0 and platform_name not in {"offscreen", "minimal", "minimalegl"}:
            wizard = FirstRunSetupDialog(characters, settings, app.windowIcon())
            if wizard.exec() == FirstRunSetupDialog.DialogCode.Accepted:
                chosen = wizard.choices()
                if chosen.starter_slug:
                    settings.last_character = chosen.starter_slug
                settings.tts_enabled = chosen.tts_enabled
                settings.music_dance_enabled = chosen.music_dance_enabled
                settings.social_enabled = chosen.social_enabled
                settings.health_reminder_enabled = chosen.health_reminder_enabled
                if chosen.create_shortcuts:
                    desktop_app.create_app_shortcuts(desktop=True, start_menu=True)
                desktop_app.set_autostart_enabled(chosen.autostart)
            settings.first_run = False
            settings.save(SETTINGS_FILE)
        manager = PetManager(app, characters, catalog, settings, SETTINGS_FILE)
        if not args.allow_multiple:
            instance_server = SingleInstanceServer(manager.wake_from_second_launch, parent=app)
            instance_server.start()
        tray = TrayController(manager)
        manager.attach_tray(tray)
        tray.show()
        window = manager.start()
        if window is None:
            QMessageBox.warning(
                None,
                "桌宠没有出现",
                "角色加载成功，但桌宠窗口没有创建出来。\n"
                f"请查看日志：{LOG_FILE}",
            )
        elif first_run and tray.icon.isVisible():
            tray.icon.showMessage(
                "桌面宠物已上线",
                "左键点托盘图标可以显示/收起，右键有更多玩法。\n"
                "右键桌宠可以投喂、换装，拖一个文件给它也行。",
                QSystemTrayIcon.MessageIcon.Information,
                6500,
            )
        app.aboutToQuit.connect(manager.shutdown)
        if args.quit_after > 0:
            from PyQt6.QtCore import QTimer

            QTimer.singleShot(int(args.quit_after * 1000), app.quit)
        code = app.exec()
        log.info("退出，代码 %s", code)
        return int(code)
    finally:
        if instance_server is not None:
            instance_server.close()
        if lock is not None:
            lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
