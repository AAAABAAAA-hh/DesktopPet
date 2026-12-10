"""Native Windows desktop software integration (shortcuts, Start Menu, autostart)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from . import paths, win32

log = logging.getLogger(__name__)

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "Deskling"
SHORTCUT_DISPLAY_NAME = "桌面宠物 Deskling"


def resolve_launch_command() -> tuple[str, str, str]:
    """Return ``(executable, arguments, working_dir)`` for launching Deskling silently."""

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), "", str(exe.parent)

    py_exe = Path(sys.executable).resolve()
    pyw = py_exe.with_name("pythonw.exe")
    target = pyw if pyw.is_file() else py_exe
    main_py = (paths.APP_ROOT / "main.py").resolve()
    return str(target), f'"{main_py}"', str(paths.APP_ROOT.resolve())


def build_autostart_command() -> str:
    target, args, _cwd = resolve_launch_command()
    if args:
        return f'"{target}" {args}'
    return f'"{target}"'


def is_autostart_enabled() -> bool:
    """True when Deskling is registered under the current user's Windows Run key."""

    if not win32.IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _rtype = winreg.QueryValueEx(key, _RUN_VALUE_NAME)
            return bool(str(val or "").strip())
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable or disable current-user Windows autostart (no UAC / admin required)."""

    if not win32.IS_WINDOWS:
        return False, "仅 Windows 支持开机自启。"
    try:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                cmd = build_autostart_command()
                winreg.SetValueEx(key, _RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "已开启开机自动启动。"
            try:
                winreg.DeleteValue(key, _RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
            return True, "已关闭开机自动启动。"
    except OSError as exc:
        log.warning("设置开机自启失败：%s", exc)
        return False, f"设置开机自启失败：{exc}"


def _windows_special_folders() -> tuple[Path | None, Path | None]:
    """Return ``(desktop_dir, start_menu_programs_dir)`` for the current Windows user."""

    desktop: Path | None = None
    start_programs: Path | None = None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            raw_desk, _ = winreg.QueryValueEx(key, "Desktop")
            expanded = os.path.expandvars(str(raw_desk))
            if expanded:
                desktop = Path(expanded)
    except OSError:
        pass
    if desktop is None:
        cand = Path.home() / "Desktop"
        if cand.is_dir():
            desktop = cand

    appdata = os.environ.get("APPDATA")
    if appdata:
        sm = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if sm.is_dir():
            start_programs = sm
    return desktop, start_programs


def _write_lnk_com(
    lnk_path: Path,
    target: str,
    arguments: str,
    working_dir: str,
    icon_path: str,
    description: str,
) -> bool:
    try:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client  # type: ignore[import-untyped]

        pythoncom.CoInitialize()
        try:
            shell = win32com.client.Dispatch("WScript.Shell")
            sc = shell.CreateShortCut(str(lnk_path))
            sc.Targetpath = target
            sc.Arguments = arguments
            sc.WorkingDirectory = working_dir
            if icon_path:
                sc.IconLocation = f"{icon_path},0"
            sc.Description = description
            sc.save()
            return lnk_path.is_file()
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return False


def _write_lnk_powershell(
    lnk_path: Path,
    target: str,
    arguments: str,
    working_dir: str,
    icon_path: str,
    description: str,
) -> bool:
    def _esc(val: str) -> str:
        return val.replace("'", "''")

    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{_esc(str(lnk_path))}'); "
        f"$s.TargetPath = '{_esc(target)}'; "
        f"$s.Arguments = '{_esc(arguments)}'; "
        f"$s.WorkingDirectory = '{_esc(working_dir)}'; "
        + (f"$s.IconLocation = '{_esc(icon_path)},0'; " if icon_path else "")
        + f"$s.Description = '{_esc(description)}'; "
        "$s.Save()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            timeout=10,
            check=False,
        )
        return res.returncode == 0 and lnk_path.is_file()
    except Exception:
        return False


def create_app_shortcuts(
    *,
    desktop: bool = True,
    start_menu: bool = True,
) -> tuple[bool, str]:
    """Create native Windows Desktop and Start Menu shortcuts for Deskling."""

    if not win32.IS_WINDOWS:
        return False, "仅 Windows 支持创建软件快捷方式。"

    target, arguments, working_dir = resolve_launch_command()
    ico = paths.ASSETS_DIR / "deskling.ico"
    icon_path = str(ico.resolve()) if ico.is_file() else (target if target.lower().endswith(".exe") else "")
    description = "桌面宠物 Deskling · 3D/2.5D 二次元陪伴桌宠"

    desk_dir, sm_dir = _windows_special_folders()
    targets: list[tuple[str, Path]] = []
    if desktop and desk_dir is not None and desk_dir.is_dir():
        targets.append(("桌面", desk_dir / f"{SHORTCUT_DISPLAY_NAME}.lnk"))
    if start_menu and sm_dir is not None and sm_dir.is_dir():
        targets.append(("开始菜单", sm_dir / f"{SHORTCUT_DISPLAY_NAME}.lnk"))

    if not targets:
        return False, "未找到可用的桌面或开始菜单目录。"

    created: list[str] = []
    for label, lnk in targets:
        ok = _write_lnk_com(lnk, target, arguments, working_dir, icon_path, description)
        if not ok:
            ok = _write_lnk_powershell(lnk, target, arguments, working_dir, icon_path, description)
        if ok:
            created.append(label)

    if not created:
        return False, "创建软件快捷方式失败，请检查权限或安全软件拦截。"
    return True, f"已创建{'与'.join(created)}图标（{SHORTCUT_DISPLAY_NAME}）"
