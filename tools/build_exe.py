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
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Deskling"
DISPLAY_NAME = "桌面宠物"

#: Heavy Anaconda/scientific/dev packages never needed by Deskling runtime.
#: Excluding them prevents PyInstaller from pulling 600+ MB of unrelated libs.
_EXCLUDED_MODULES: tuple[str, ...] = (
    "scipy",
    "pandas",
    "matplotlib",
    "IPython",
    "jupyter",
    "notebook",
    "ipykernel",
    "ipywidgets",
    "botocore",
    "boto3",
    "openpyxl",
    "xlrd",
    "lxml",
    "torch",
    "torchvision",
    "tensorflow",
    "keras",
    "sklearn",
    "scikit-learn",
    "sympy",
    "nltk",
    "bokeh",
    "dask",
    "numba",
    "llvmlite",
    "pyarrow",
    "sqlalchemy",
    "pytest",
    "mypy",
    "ruff",
    "tkinter",
    "PyQt5",
    "PySide6",
    "wx",
    "rembg",
    "onnxruntime",
)

sys.path.insert(0, str(ROOT))
from petapp import __version__ as APP_VERSION  # noqa: E402


_README_USER_GUIDE = """============================================================
  桌面宠物 Deskling v{version}（绿色免安装版）
============================================================

【快速启动】
  直接双击本目录中的 Deskling.exe 即可运行（无需安装 Python）。
  首次启动会自动在 Windows 用户目录创建独立数据目录，不会污染本文件夹。

【核心玩法一览】
  1. 部位互动：轻点摸头顶、戳脸颊、戳肚子、滚轮摸头、头顶快速晃鼠标触发「晕乎乎」
  2. 拎起与停靠：按住拖起桌宠可自由移动，松手放在任意窗口标题栏顶部会自动垂腿坐下
  3. 🍅 番茄钟陪学：右键「番茄钟陪学」或托盘「全员番茄钟」（15/25/45分钟），完成自动撒花庆祝
  4. 🎵 听歌律动：打开音乐播放器放歌，桌宠自动跟着节拍点头摇摆并飘音符
  5. 🤝 多宠同屏：右键/托盘可同时召唤多位同学，走近会自动互相挥手打招呼
  6. 💬 聊天与指令：右键「和它聊天…」直接打字聊天，也可直接下指令：
     - 「开25分钟番茄钟」「10分钟后提醒我喝水」「跳支舞」「把小满叫出来」
     - 在「偏好设置 → AI 接口」填入免费硅基流动/智谱 Key 或启动本机 Ollama 可解锁完整大模型对话
  7. 🗣️ 真人语音：内置角色自带真人神经配音，托盘/设置可开启全局真人语音朗读与 6 种音色切换
  8. 💖 跨版本养成同步：亲密度等级、打卡天数与陪伴时长统一保存在
     %APPDATA%\\Deskling\\profile.json
     以后升级新版 exe 解压到任意位置都会自动无缝继承，永不丢档！

【常见问题】
  - 如果杀毒软件误报：由于未购买商业数字签名，请放行 Deskling.exe。
  - 想完全退出：右键桌宠或右下角托盘图标 → 「完全退出程序」。
============================================================
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包桌面宠物 Deskling")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="打成单个 exe（需要可写的 %%TEMP%%，启动更慢）",
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        help="文件夹版构建完成后自动打包为 dist/Deskling-v<version>-win64.zip",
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
        "--collect-data",
        "certifi",
        "--collect-all",
        "edge_tts",
        "--collect-all",
        "miniaudio",
        "--hidden-import",
        "win32com.client",
        "--hidden-import",
        "pythoncom",
        *(item for mod in _EXCLUDED_MODULES for item in ("--exclude-module", mod)),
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
        _prune_conflicting_os_crt(result)
        (result / "使用说明.txt").write_text(
            _README_USER_GUIDE.format(version=APP_VERSION),
            encoding="utf-8",
        )
        missing = _verify_frozen_3d_bundle(result)
        if missing:
            print("警告：打包结果缺少以下 3D/2.5D 运行必需文件：")
            for item in missing:
                print(f"  - {item}")
            return 1
        if args.zip:
            zip_path = _create_release_zip(result, ROOT / "dist" / f"{APP_NAME}-v{APP_VERSION}-win64.zip")
            zip_mb = zip_path.stat().st_size / 1024 / 1024
            print(f"绿色压缩包已生成：{zip_path} ({zip_mb:.1f} MB)")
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


def _prune_conflicting_os_crt(dist_dir: Path) -> int:
    """Remove Conda-bundled Universal CRT shims that can conflict with Windows 10/11 System32."""

    internal = dist_dir / "_internal"
    if not internal.is_dir():
        return 0
    removed = 0
    for pattern in ("ucrtbase.dll", "api-ms-win-*.dll", "ext-ms-win-*.dll"):
        for dll in internal.glob(pattern):
            try:
                dll.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _create_release_zip(dist_dir: Path, zip_path: Path) -> Path:
    """Create a clean, portable zip archive containing the ``Deskling/`` folder."""

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    root_name = dist_dir.name
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(dist_dir.rglob("*")):
            if not file_path.is_file():
                continue
            arcname = f"{root_name}/{file_path.relative_to(dist_dir).as_posix()}"
            zf.write(file_path, arcname)
    tmp_zip.replace(zip_path)
    return zip_path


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
