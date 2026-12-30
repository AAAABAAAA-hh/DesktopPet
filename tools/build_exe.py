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
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Deskling"
DISPLAY_NAME = "桌面宠物"

#: Curated official characters included in release builds so developer-local or
#: user-imported characters under ``characters/`` are never leaked into releases.
BUNDLED_RELEASE_CHARACTERS: tuple[str, ...] = (
    "xingmo",
    "yume_3d",
    "moli",
)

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
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
from petapp import __version__ as APP_VERSION  # noqa: E402


_README_USER_GUIDE = """============================================================
  桌面宠物 Deskling v{version}（绿色免安装版）
============================================================

【快速启动】
  1. 请先将整个压缩包【完整解压】到本地文件夹（不要在压缩软件里直接双击运行！）
  2. 双击解压目录中的 Deskling.exe 即可运行（无需安装 Python 或任何环境）。
  3. 首次启动会自动在 Windows 用户目录创建数据目录，不会污染本文件夹。

【核心玩法一览】
  1. 部位互动：轻点摸头顶、戳脸颊、戳肚子、滚轮摸头、头顶快速晃鼠标触发「晕乎乎」
  2. 拎起、停靠与边缘偷看：拖到任意窗口顶部自动垂腿坐下；拖到屏幕左右边缘会「探头偷看」
  3. ⌨️ 打字陪敲 & 🎵 听歌律动：写作业/写代码自动同步敲键盘陪伴；放歌自动佩戴耳机踩点起舞
  4. 🍅 番茄钟陪学：右键「番茄钟陪学」或托盘「全员番茄钟」（15/25/45分钟），完成自动撒花庆祝
  5. 🧊 单图真 3D 建模 & 🎭 Live2D 原生支持：支持导入任意立绘/萌宠照片离线重构真 3D，也支持直接导入
     Live2D (.model3.json / .zip) 模型，并可在设置中微调头/脊柱/风力物理强度
  6. 💬 多模态 AI 对话、DeepSeek-R1 思维链与长期记忆：按 Ctrl+Alt+K 快捷聊天（支持 👁️ 看一眼屏幕 + 🎙️ 语音输入
     + 🧠 跨会话记忆本 + 一键切换 DeepSeek-V3/R1/Ollama），支持自然语言直接控桌宠换装/戴饰品/番茄钟/提醒
  7. 🗣️ 真人神经语音：内置角色自带真人配音，设置可开启全局朗读与 6 种音色切换
  8. 🎁 分享与热键：支持导出/拖入 .deskling 安全角色包；Ctrl+Alt+H 老板键一键隐身/唤回
  9. 👗 免解锁 3D 衣橱、角色专属饰品与多套服装：右键「换装与 3D 饰品」即刻自由切换每角色 4 套 3D 服装、
     原创 3D 饰品（奶油星光贝雷帽/棉花糖星云环/猫耳耳机/梦境光羽翅膀/招财瓜皮帽/小鱼干围巾等）与全套表演动作

【常见问题排查】
  - 3D 渲染提示：内置硬件 WebGL + SwiftShader 软渲染双引擎，老笔记本/无独显电脑也能正常渲染 3D。
    如偶发白屏，请确认已完整解压压缩包（路径建议不含特殊符号）并重新双击 Deskling.exe。
  - 杀毒软件误报：由于个人开源项目未购买商业数字签名，如被拦截请选择放行 Deskling.exe。
  - 完全退出：右键桌宠或右下角托盘图标 → 「完全退出程序」。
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
    parser.add_argument(
        "--include-all-characters",
        action="store_true",
        help="包含本地 characters/ 下所有角色（默认仅打包官方白名单内置角色，防止泄露本地测试角色）",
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
    staged_tmp: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.include_all_characters:
            characters_source = ROOT / "characters"
        else:
            staged_tmp = tempfile.TemporaryDirectory(prefix="deskling_chars_")
            characters_source = stage_release_characters(
                ROOT / "characters",
                Path(staged_tmp.name) / "characters",
            )
            included = sorted(p.name for p in characters_source.iterdir() if p.is_dir())
            print(f"已按白名单筛选内置角色 ({len(included)}): {', '.join(included)}")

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
            f"{characters_source}{separator}characters",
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
    finally:
        if staged_tmp is not None:
            staged_tmp.cleanup()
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
            sha_path = _write_sha256_file(zip_path)
            zip_mb = zip_path.stat().st_size / 1024 / 1024
            print(f"绿色压缩包已生成：{zip_path} ({zip_mb:.1f} MB)")
            print(f"SHA256 校验文件：{sha_path}")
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


def stage_release_characters(
    source_root: Path,
    dest_root: Path,
    allowlist: tuple[str, ...] = BUNDLED_RELEASE_CHARACTERS,
) -> Path:
    """Copy only allowlisted official character directories into ``dest_root``."""

    dest_root.mkdir(parents=True, exist_ok=True)
    for slug in allowlist:
        src = source_root / slug
        if src.is_dir():
            shutil.copytree(src, dest_root / slug, dirs_exist_ok=True)
    return dest_root


def _write_sha256_file(archive_path: Path) -> Path:
    """Write ``<archive>.sha256`` alongside a built release zip."""

    h = hashlib.sha256()
    with archive_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    sha_path = archive_path.with_name(f"{archive_path.name}.sha256")
    sha_path.write_text(f"{h.hexdigest()}  {archive_path.name}\n", encoding="utf-8")
    return sha_path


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
    if not any(dist_dir.rglob("Qt6WebEngineCore.dll")):
        missing.append("Qt6WebEngineCore.dll")
    if not any(dist_dir.rglob("icudtl.dat")):
        missing.append("icudtl.dat")
    if not any(dist_dir.rglob("qtwebengine_resources.pak")):
        missing.append("qtwebengine_resources.pak")
    if not any(dist_dir.rglob("en-US.pak")):
        missing.append("qtwebengine_locales/en-US.pak")
    if not any(dist_dir.rglob("model.vrm")):
        missing.append("characters/*/model.vrm")
    if not any(dist_dir.rglob("idle_loop.vrma")):
        missing.append("assets/animations/idle_loop.vrma")
    if not any(dist_dir.rglob("shibainu.glb")):
        missing.append("assets/templates/shibainu.glb")
    if not any(dist_dir.rglob("fox.glb")):
        missing.append("assets/templates/fox.glb")
    if not any(dist_dir.rglob("husky.glb")):
        missing.append("assets/templates/husky.glb")
    if not any(dist_dir.rglob("mobilenetv2-12.onnx")):
        missing.append("assets/models/mobilenetv2-12.onnx")
    if not any(dist_dir.rglob("haarcascade_frontalface_default.xml")):
        missing.append("cv2/data/haarcascade_frontalface_default.xml")
    return missing


if __name__ == "__main__":
    raise SystemExit(main())
