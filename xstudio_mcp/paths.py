# -*- coding: utf-8 -*-
"""Locate the installed X Studio executable.

The app has no documented install location, so discovery tries, in order:

1. ``$XSTUDIO_EXE`` — explicit override, always wins.
2. The Windows uninstall registry entries (both hives, 64- and 32-bit views).
3. A handful of conventional install directories.

Nothing here imports pywinauto, so the model layer can use it without pulling in
the UI stack.
"""
from __future__ import annotations

import os
import sys

APP_EXE_NAME = "NetEase Cloud Music XStudio.exe"
APP_TITLE_PREFIX = "网易云音乐·X Studio"
ENV_VAR = "XSTUDIO_EXE"

_EXTRA_DIRS = (
    r"C:\Program Files\NetEase",
    r"C:\Program Files (x86)\NetEase",
    r"D:\NetEase",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
)


def _from_registry() -> list[str]:
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover - non-Windows
        return []

    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    views = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
    found: list[str] = []
    for root in roots:
        for view in views:
            key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
            try:
                with winreg.OpenKey(root, key_path, 0, winreg.KEY_READ | view) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            name = winreg.EnumKey(parent, index)
                            with winreg.OpenKey(parent, name) as entry:
                                display = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                                if "x studio" not in display.lower():
                                    continue
                                location = str(winreg.QueryValueEx(entry, "InstallLocation")[0])
                                if location:
                                    found.append(os.path.join(location, APP_EXE_NAME))
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def candidates() -> list[str]:
    """Every plausible executable path, most specific first."""
    out: list[str] = []
    env = os.environ.get(ENV_VAR)
    if env:
        out.append(env)
    out.extend(_from_registry())
    for base in _EXTRA_DIRS:
        if not base:
            continue
        out.append(os.path.join(base, "XStudio", APP_EXE_NAME))
        out.append(os.path.join(base, "NetEase Cloud Music XStudio", APP_EXE_NAME))
    seen: set[str] = set()
    unique = []
    for path in out:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def find_exe() -> str | None:
    """First existing candidate, or ``None`` when the app is not installed."""
    for path in candidates():
        if os.path.isfile(path):
            return os.path.abspath(path)
    return None


def require_exe() -> str:
    exe = find_exe()
    if exe is None:
        tried = "\n  ".join(candidates())
        raise FileNotFoundError(
            "NetEase Cloud Music X Studio was not found. Install the app, or point "
            f"{ENV_VAR} at its executable. Tried:\n  {tried}"
        )
    return exe
