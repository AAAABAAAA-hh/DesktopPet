"""Build a Windows executable for Deskling with PyInstaller.

Usage (from the project folder):

    python -m pip install pyinstaller
    python tools/build_exe.py            # folder build (recommended)
    python tools/build_exe.py --onefile  # single-file build

A folder build (``dist/Deskling/``) is recommended: it starts faster and does
not need to unpack anything into ``%TEMP%``, which some machines block for
unsigned executables.  Send the whole ``dist/Deskling`` folder (zipped).

Writable state always goes to ``%APPDATA%\\Deskling`` (see ``petapp/paths.py``),
and the bundled ``characters`` folder is copied there on first run, so the
exe folder can stay read-only.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Deskling"
DISPLAY_NAME = "桌面宠物"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包桌面宠物 Deskling")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="打成单个 exe（需要可写的 %%TEMP%%，启动更慢）",
    )
    args = parser.parse_args(argv)

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller，请先运行：python -m pip install pyinstaller")
        return 1

    bundle_js = ROOT / "petapp" / "web3d" / "dist" / "pet3d.bundle.js"
    if not bundle_js.is_file():
        print(f"缺少 3D 渲染包：{bundle_js}")
        print("请先在 petapp/web3d 目录下运行：npm run build")
        return 1

    icon = ROOT / "assets" / "deskling.ico"
    if not icon.is_file():
        icon = ROOT / "assets" / "icon.png"
    separator = os.pathsep
    mode = "--onefile" if args.onefile else "--onedir"
    args_list = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        mode,
        "--windowed",
        "--noupx",
        "--name",
        APP_NAME,
        "--icon",
        str(icon),
        "--collect-all",
        "PyQt6.QtWebEngineWidgets",
        "--collect-all",
        "PyQt6.QtWebEngineCore",
        "--collect-data",
        "cv2",
        "--hidden-import",
        "win32com.client",
        "--hidden-import",
        "pythoncom",
        "--hidden-import",
        "edge_tts",
        "--hidden-import",
        "miniaudio",
        "--add-data",
        f"{ROOT / 'assets'}{separator}assets",
        "--add-data",
        f"{ROOT / 'characters'}{separator}characters",
        "--add-data",
        f"{ROOT / 'petapp' / 'web3d' / 'index.html'}{separator}petapp/web3d",
        "--add-data",
        f"{bundle_js}{separator}petapp/web3d/dist",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
        str(ROOT / "main.py"),
    ]
    print("PyInstaller:", " ".join(args_list))
    completed = subprocess.run(args_list, cwd=ROOT)
    if completed.returncode != 0:
        print(f"打包失败，返回码 {completed.returncode}")
        return completed.returncode

    if args.onefile:
        exe = ROOT / "dist" / f"{APP_NAME}.exe"
        result = exe
    else:
        exe = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
        result = exe.parent
    if not exe.is_file():
        print(f"没有找到打包结果：{exe}")
        return 1
    if not args.onefile:
        _patch_qtwebengine_conf(result)
        missing = _verify_frozen_3d_bundle(result)
        if missing:
            print("警告：打包结果缺少以下 3D/2.5D 运行必需文件：")
            for item in missing:
                print(f"  - {item}")
            return 1
    if args.onefile:
        friendly = exe.with_name(f"{DISPLAY_NAME}.exe")
        try:
            shutil.copy2(exe, friendly)
            result = friendly
        except OSError:
            pass
    size = (
        result.stat().st_size
        if result.is_file()
        else sum(p.stat().st_size for p in result.rglob("*") if p.is_file())
    )
    print(f"完成：{result} ({size / 1024 / 1024:.1f} MB)")
    print("文件夹版请把整个 dist/Deskling 目录打成 zip 再发给别人。")
    return 0


def _patch_qtwebengine_conf(dist_dir: Path) -> None:
    """Fix PyInstaller's Conda Qt6 qt.conf so QtWebEngineProcess finds resources on any PC.

    Under Anaconda Qt6, PyInstaller copies ``QtWebEngineProcess.exe`` into
    ``_internal/PyQt6/Qt6/lib/qt6/`` alongside a ``qt.conf`` containing
    ``Prefix = ..`` (which points to ``lib/`` instead of ``PyQt6/Qt6/`` where
    ``resources/icudtl.dat`` and ``translations/qtwebengine_locales`` live).
    Rewriting ``qt.conf`` with the exact relative ``Prefix`` ensures 3D works
    on machines without the build PC's Anaconda installation.
    """

    qt6_root = dist_dir / "_internal" / "PyQt6" / "Qt6"
    if not qt6_root.is_dir():
        qt6_root = dist_dir / "PyQt6" / "Qt6"
    if not qt6_root.is_dir():
        return
    for proc in qt6_root.rglob("QtWebEngineProcess.exe"):
        rel_prefix = os.path.relpath(qt6_root, proc.parent).replace("\\", "/")
        conf_path = proc.parent / "qt.conf"
        conf_text = (
            "[Paths]\n"
            f"Prefix = {rel_prefix}\n"
            "Data = .\n"
            "Translations = translations\n"
        )
        conf_path.write_text(conf_text, encoding="utf-8")


def _verify_frozen_3d_bundle(dist_dir: Path) -> list[str]:
    """Verify every asset needed for 3D VRM / 2.5D rendering exists in the folder build."""

    missing: list[str] = []
    if not any(dist_dir.rglob("pet3d.bundle.js")):
        missing.append("petapp/web3d/dist/pet3d.bundle.js")
    if not any(dist_dir.rglob("index.html")):
        missing.append("petapp/web3d/index.html")
    if not any(dist_dir.rglob("QtWebEngineProcess.exe")):
        missing.append("QtWebEngineProcess.exe")
    if not any(dist_dir.rglob("icudtl.dat")):
        missing.append("icudtl.dat")
    if not any(dist_dir.rglob("qtwebengine_resources.pak")):
        missing.append("qtwebengine_resources.pak")
    if not any(dist_dir.rglob("model.vrm")):
        missing.append("characters/*/model.vrm")
    if not any(dist_dir.rglob("haarcascade_frontalface_default.xml")):
        missing.append("cv2/data/haarcascade_frontalface_default.xml")
    return missing


if __name__ == "__main__":
    raise SystemExit(main())
