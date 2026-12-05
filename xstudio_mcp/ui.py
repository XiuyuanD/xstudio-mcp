# -*- coding: utf-8 -*-
"""Thin, defensive UIA driver for NetEase Cloud Music X Studio (Qt6 native app).

Design notes
------------
* The app is a Qt6 Widgets binary. Qt exposes ``objectName`` values through the
  Windows UIA bridge as ``AutomationId``; those ids are stable across sessions
  (e.g. ``create_main_window.top_bar...export_btn_``) and are the primary
  selector here. Visible text (``Name``) is used only as a fallback because most
  labels are custom-painted and expose an empty Name.
* Menu commands are triggered with the UIA Invoke pattern (no mouse
  coordinates), which is far more reliable than synthetic clicks on QMenu
  popups.
* Every public helper is exception-safe: a probe failure returns ``None``
  instead of killing the MCP server.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from typing import Any, Iterable

from pywinauto import Application
from pywinauto.controls.uiawrapper import UIAWrapper
from pywinauto.keyboard import send_keys
from pywinauto.uia_element_info import UIAElementInfo

from .paths import ENV_VAR as EXE_ENV_VAR, find_exe

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _win32_windows(pid: int) -> list[dict[str, Any]]:
    """Fast top-level window enumeration (UIA tree walks block on modal loops)."""
    found: list[dict[str, Any]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value != pid:
            return True
        cls = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(wintypes.HWND(hwnd), cls, 256)
        title = ctypes.create_unicode_buffer(512)
        _user32.GetWindowTextW(wintypes.HWND(hwnd), title, 512)
        found.append(
            {
                "hwnd": hwnd,
                "class": cls.value,
                "title": title.value,
                "visible": bool(_user32.IsWindowVisible(wintypes.HWND(hwnd))),
            }
        )
        return True

    _user32.EnumWindows(_EnumWindowsProc(_cb), 0)
    return found


EXE_NAME = "netease cloud music xstudio.exe"


def _candidate_pids() -> list[int]:
    """Pids whose image is the X Studio executable (no psutil dependency)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    buf = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(buf, ctypes.sizeof(buf), ctypes.byref(needed)):
        return []
    pids: list[int] = []
    for i in range(needed.value // ctypes.sizeof(wintypes.DWORD)):
        pid = buf[i]
        if not pid:
            continue
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue
        try:
            size = wintypes.DWORD(1024)
            path = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                if path.value.lower().endswith(EXE_NAME):
                    pids.append(pid)
        finally:
            kernel32.CloseHandle(handle)
    return pids

MAIN_WINDOW_CLASS = "xstudio::CreateMainWindow"
MAIN_WINDOW_ID = "create_main_window"
# Every Qt top-level window in this build has the Win32 class "Qt622QWindowIcon";
# the xstudio::* names are only reported through UIA. The title is the stable
# Win32-side discriminator.
MAIN_WINDOW_TITLE_PREFIX = "网易云音乐·X Studio"

# Frequently used AutomationIds (verified against the running build).
ID = {
    "export_btn": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_right_widget_.widget_3.export_btn_",
    "play_pause": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.play_container.play_or_pause_btn_",
    "stop_btn": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.play_container.stop_btn_",
    "loop_btn": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.play_container.loop_btn_",
    "record_btn": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.play_container.record_midi_btn_",
    "undo": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.undo_container.undo_btn_",
    "redo": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.undo_container.redo_btn_",
    "bpm_edit": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.info_container.bpm_container.bpm_edit",
    "beat_edit": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.info_container.beat_container.beat_edit",
    "tone_edit": "create_main_window.top_bar.xstudio__TopToolBar.tool_container.tool_center_wdiget_.info_container.tone_container.tone_edit",
    "add_singer": "create_main_window.xstudio__TrackArea.xstudio__TrackSingerWidget.widget.add_singer_",
    "sing_track_area": "create_main_window.xstudio__TrackArea.xstudio__TrackSingerWidget",
    "singer_search": "create_main_window.dock_singer.xstudio__SingerListWidget.widget.singer_list_frame_.widget_2.search_singer_widget_.search_frame_.search_singer_",
    "singer_list": "create_main_window.dock_singer.xstudio__SingerListWidget.widget.singer_list_frame_.widget_3.singer_list_widget_",
    "piano_widget": "create_main_window.dock_piano.xstudio__PianoArea.piano_widget",
    "params_area": "create_main_window.dock_piano.xstudio__PianoArea.params_area",
    "tool_pen": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.tool.mouse_tool.tool_pen",
    "tool_mouse": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.tool.mouse_tool.tool_mouse",
    "adsorb_btn": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.beat_container.beat.adsorb_btn",
    "adsorb_label": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.beat_container.beat.adsorb_label",
    "render_loading": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.control.render_loading",
    "solo_btn": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.solo_btn_",
    "view_pitch": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.tool.view_tool.pitch_btn_",
    "view_phone": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.tool.view_tool.phone_btn_",
    "view_params": "create_main_window.dock_piano.xstudio__PianoToolBar.tool_bar.tool.view_tool.params_btn_",
}


class XStudioError(RuntimeError):
    """Raised when the app cannot be reached or a command did not take effect."""


class XStudio:
    """A live handle to the running X Studio main window."""

    def __init__(self, pid: int | None = None, connect: bool = True):
        self.pid = pid
        self.app: Application | None = None
        self.win: UIAWrapper | None = None
        self.main_hwnd: int | None = None
        if connect:
            self.connect(pid)

    # ---------------------------------------------------------------- connect
    def connect(self, pid: int | None = None, timeout: float = 15.0) -> UIAWrapper:
        """Attach to a running X Studio instance (by pid, or the first one)."""
        deadline = time.time() + timeout
        last: Exception | None = None
        while time.time() < deadline:
            try:
                pids = [pid] if pid is not None else _candidate_pids()
                for cand in pids:
                    for w in _win32_windows(cand):
                        if w["visible"] and w["title"].startswith(MAIN_WINDOW_TITLE_PREFIX):
                            win = UIAWrapper(UIAElementInfo(w["hwnd"]))
                            self.pid = win.process_id()
                            self.main_hwnd = w["hwnd"]
                            self.app = Application(backend="uia").connect(process=self.pid)
                            self.win = win
                            return win
            except Exception as exc:  # noqa: BLE001 - probe, keep retrying
                last = exc
            time.sleep(0.5)
        raise XStudioError(
            "NetEase Cloud Music X Studio main window not found. "
            "Start the app first (or pass its pid)."
            + (f" Last error: {last!r}" if last else "")
        )

    # ------------------------------------------------------------- selectors
    def _main(self) -> UIAWrapper:
        if self.win is None or not self._alive(self.win):
            self.connect(self.pid)
        assert self.win is not None
        return self.win

    @staticmethod
    def _alive(el: UIAWrapper) -> bool:
        try:
            el.element_info  # noqa: B018 - touches the element
            return True
        except Exception:
            return False

    def _walk(self, el: UIAWrapper, max_depth: int = 16) -> Iterable[UIAWrapper]:
        """Depth-first walk without pywinauto condition support.

        pywinauto 0.6.9 exposes neither ``child_window`` on UIA wrappers nor an
        ``automation_id`` condition, so element lookup is done here.
        """
        stack: list[tuple[UIAWrapper, int]] = [(el, 0)]
        while stack:
            node, depth = stack.pop()
            yield node
            if depth >= max_depth:
                continue
            try:
                kids = node.children()
            except Exception:
                continue
            for kid in reversed(kids):
                stack.append((kid, depth + 1))

    @staticmethod
    def _info(el: UIAWrapper) -> tuple[str, str, str]:
        try:
            info = el.element_info
            return (
                getattr(info, "automation_id", "") or "",
                getattr(info, "control_type", "") or "",
                getattr(info, "name", "") or "",
            )
        except Exception:
            return "", "", ""

    def find(self, key_or_id: str, timeout: float = 3.0) -> UIAWrapper | None:
        """Find a descendant by AutomationId (short key in :data:`ID` or full id)."""
        aid = ID.get(key_or_id, key_or_id)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                for node in self._walk(self._main()):
                    if self._info(node)[0] == aid:
                        return node
            except Exception:
                pass
            time.sleep(0.15)
        return None

    def find_by(self, control_type: str, name: str | None = None,
                timeout: float = 3.0) -> UIAWrapper | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                for node in self._walk(self._main()):
                    _, ctype, cname = self._info(node)
                    if ctype != control_type:
                        continue
                    if name is not None and cname != name:
                        continue
                    return node
            except Exception:
                pass
            time.sleep(0.15)
        return None

    # ------------------------------------------------------------- top windows
    def windows(self) -> list[dict[str, Any]]:
        """Visible top-level windows owned by the app (Win32 enumeration)."""
        pid = self.pid or self._main().process_id()
        skip = {"Qt622QWindowPopupDropShadowSaveBits", "Qt622QWindowToolTipSaveBits",
                "Qt622QWindowToolSaveBits", "MSCTFIME UI", "IME", "SysShadow"}
        return [
            w for w in _win32_windows(pid)
            if w["visible"] and w["class"] not in skip
        ]

    def top_windows(self) -> list[UIAWrapper]:
        out: list[UIAWrapper] = []
        for w in self.windows():
            try:
                out.append(UIAWrapper(UIAElementInfo(w["hwnd"])))
            except Exception:
                continue
        return out

    def dialogs(self) -> list[dict[str, Any]]:
        """Blocking top-level windows other than the main window (UIA-free)."""
        return [w for w in self.windows() if w["hwnd"] != self.main_hwnd]

    def wait_window(self, class_name: str | None = None, title: str | None = None,
                    exclude: Iterable[str] = (),
                    timeout: float = 8.0) -> UIAWrapper | None:
        """Wait for a new dialog window (by Win32 class or title substring)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for w in self.windows():
                if class_name and w["class"] != class_name:
                    continue
                if title is not None and title not in (w["title"] or ""):
                    continue
                if w["hwnd"] == self.main_hwnd:
                    continue
                try:
                    return UIAWrapper(UIAElementInfo(w["hwnd"]))
                except Exception:
                    continue
            time.sleep(0.15)
        return None

    def close_dialogs(self) -> list[str]:
        """WM_CLOSE every blocking dialog and report what was closed.

        Qt runs a nested event loop while a modal dialog is open, so every UIA
        query against the main window can block indefinitely. Callers close
        stray dialogs before driving the app.
        """
        closed: list[str] = []
        WM_CLOSE = 0x0010
        for w in self.dialogs():
            try:
                _user32.PostMessageW(wintypes.HWND(w["hwnd"]), WM_CLOSE, 0, 0)
                closed.append(w["title"] or w["class"])
            except Exception:
                continue
        if closed:
            time.sleep(0.4)
        return closed

    # ---------------------------------------------------------------- actions
    def click(self, key_or_id: str) -> bool:
        el = self.find(key_or_id)
        if el is None:
            return False
        return self.invoke_el(el)

    @staticmethod
    def invoke_el(el: UIAWrapper) -> bool:
        """Invoke/click/toggle an element, preferring UIA patterns."""
        for meth in ("invoke", "toggle", "select", "check"):
            fn = getattr(el, meth, None)
            if fn is None:
                continue
            try:
                fn()
                return True
            except Exception:
                continue
        try:
            el.click_input()
            return True
        except Exception:
            return False

    def menu(self, top: str, item: str, timeout: float = 6.0) -> bool:
        """Run a menu command (e.g. ``menu('文件', '另存为')``)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                mb = self._main().children(control_type="MenuBar")[-1]
                top_item = next(i for i in mb.children() if i.window_text() == top)
                top_item.expand()
                time.sleep(0.25)
                subs = top_item.children()
                menu = subs[0] if subs and subs[0].element_info.control_type == "Menu" else None
                items = menu.children() if menu is not None else subs
                for it in items:
                    if it.window_text() == item:
                        ok = self.invoke_el(it)
                        time.sleep(0.2)
                        return ok
                try:
                    top_item.collapse()
                except Exception:
                    pass
            except Exception:
                pass
            time.sleep(0.3)
        return False

    # ------------------------------------------------------------------ reads
    def value(self, key_or_id: str) -> str | None:
        el = self.find(key_or_id)
        if el is None:
            return None
        for getter in ("get_value", "window_text"):
            try:
                v = getattr(el, getter)()
                if v is not None:
                    return str(v)
            except Exception:
                continue
        return None

    def set_text(self, key_or_id: str, text: str) -> bool:
        el = self.find(key_or_id)
        if el is None:
            return False
        try:
            el.set_edit_text(text)
            return True
        except Exception:
            pass
        try:
            el.click_input()
            el.type_keys("^a{BACKSPACE}", set_foreground=False)
            el.type_keys(text, with_spaces=True, set_foreground=False)
            return True
        except Exception:
            return False

    def title(self) -> str:
        """Window caption, read from Win32 first.

        Qt reuses one accessible name ("X Studio3") for the main window across
        document loads, so the UIA Name stops tracking the caption once a project
        is opened through single-instance forwarding. ``GetWindowTextW`` always
        carries the real caption, and every project-name decision depends on it.
        """
        if self.main_hwnd:
            buf = ctypes.create_unicode_buffer(512)
            _user32.GetWindowTextW(wintypes.HWND(self.main_hwnd), buf, 512)
            if buf.value:
                return buf.value
        try:
            return self._main().window_text()
        except Exception:
            return ""

    def ensure_visible(self) -> bool:
        """Restore and focus the main window; screenshots need real pixels.

        A minimized Qt window reports a 237x39 client rect, which makes every
        coordinate- or capture-based operation meaningless.
        """
        hwnd = self.main_hwnd
        if not hwnd:
            return False
        SW_RESTORE = 9
        changed = False
        try:
            if _user32.IsIconic(wintypes.HWND(hwnd)):
                _user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
                changed = True
            _user32.SetForegroundWindow(wintypes.HWND(hwnd))
        except Exception:
            return False
        if changed:
            time.sleep(0.6)
            rect = wintypes.RECT()
            _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
            if rect.right - rect.left < 400:  # still collapsed
                return False
        return True

    def window_rect(self) -> tuple[int, int, int, int]:
        """(left, top, width, height) of the main window in screen coordinates."""
        try:
            rect = self._main().rectangle()
            return rect.left, rect.top, rect.width(), rect.height()
        except Exception:
            return 0, 0, 0, 0

    # -------------------------------------------------------------- commands
    def open_project(self, path: str, discard_unsaved: bool = True,
                     timeout: float = 40.0) -> str:
        """Open a project file through the app's single-instance forwarding.

        Launching the executable with a path is forwarded to the running
        instance (Qt local socket), which keeps one editor window and avoids the
        native file dialog that blocks UIA.
        """
        exe = find_exe()
        if exe is None:
            raise XStudioError(
                "NetEase Cloud Music X Studio was not found. Install it, or set "
                f"{EXE_ENV_VAR} to the executable path."
            )
        before = self.title()
        subprocess.Popen([exe, os.path.abspath(path)], cwd=os.path.dirname(exe))
        deadline = time.time() + timeout
        while time.time() < deadline:
            for w in self.windows():
                if "SaveTips" in (w["title"] or "") and discard_unsaved:
                    self._click_in_window(w["hwnd"],
                                          "create_main_window.xstudio__SaveTipsDialog.widget_2.widget_4.not_save_bt")
                    time.sleep(0.6)
            now = self.title()
            stem = os.path.basename(path)
            if stem and stem in now:
                return now
            if now and now != before and "未命名" not in now:
                return now
            time.sleep(0.5)
        return self.title()

    def _click_in_window(self, hwnd: int, auto_id: str,
                         name: str | None = None, timeout: float = 4.0) -> bool:
        """Find an element by AutomationId inside an arbitrary top-level window."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                root = UIAWrapper(UIAElementInfo(hwnd))
                for node in self._walk(root):
                    aid, ctype, cname = self._info(node)
                    if aid == auto_id or (name and ctype == "Button" and cname == name):
                        if self.invoke_el(node):
                            return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    def save(self, timeout: float = 12.0) -> bool:
        """Save the current project in place (File > Save)."""
        ok = self.menu("文件", "保存")
        time.sleep(0.8)
        return ok

    def save_as(self, path: str, timeout: float = 15.0) -> bool:
        """File > Save As using keyboard entry for the native file dialog."""
        self.menu("文件", "另存为")
        dlg = self.wait_window(class_name="#32770", timeout=6)
        if dlg is None:
            return False
        hwnd = dlg.element_info.handle
        _user32.SetForegroundWindow(wintypes.HWND(hwnd))
        time.sleep(0.4)
        send_keys("^a", pause=0.02)
        send_keys(os.path.abspath(path), with_spaces=True, pause=0.004)
        time.sleep(0.2)
        send_keys("{ENTER}", pause=0.02)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not [w for w in self.dialogs() if w["class"] == "#32770"]:
                return True
            time.sleep(0.3)
        return False

    def play(self) -> bool:
        return self.click("play_pause")

    def stop(self) -> bool:
        return self.click("stop_btn")

    def export(self) -> bool:
        return self.click("export_btn") or self.menu("文件", "导出")

    def toast_text(self) -> str:
        """Latest transient status message (XsToast window), if any."""
        pid = self.pid or 0
        for w in _win32_windows(pid):
            if (w["title"] or "") == "XsToast":
                try:
                    el = UIAWrapper(UIAElementInfo(w["hwnd"]))
                    texts = [c.window_text() for c in el.descendants(control_type="Text")]
                    return " | ".join(t for t in texts if t)
                except Exception:
                    return ""
        return ""

    def select_singer(self, name: str, timeout: float = 12.0) -> bool:
        """Pick a singer in the 歌手库 sidebar by searching for its name."""
        if not self.set_text("singer_search", name):
            return False
        time.sleep(1.0)
        lst = self.find("singer_list")
        if lst is None:
            return False
        try:
            items = lst.children()
        except Exception:
            items = []
        if not items:
            return False
        for it in items:
            try:
                it.click_input(double=True)
                return True
            except Exception:
                continue
        return False


    def dump(self, el: UIAWrapper | None = None, max_depth: int = 8) -> list[str]:
        """Human readable control outline (used by the ``xstudio_ui_tree`` tool)."""
        el = el or self._main()
        out: list[str] = []

        def walk(node: UIAWrapper, depth: int) -> None:
            if depth > max_depth:
                return
            try:
                info = node.element_info
                name = node.window_text()
                out.append(
                    "  " * depth
                    + f"[{info.control_type}] {name!r} id={info.automation_id!r} cls={info.class_name!r}"
                )
            except Exception:
                out.append("  " * depth + "<inaccessible>")
                return
            try:
                for child in node.children():
                    walk(child, depth + 1)
            except Exception:
                pass

        walk(el, 0)
        return out


def try_connect(pid: int | None = None) -> XStudio | None:
    """Best-effort connect used by read-only tools."""
    try:
        return XStudio(pid=pid)
    except XStudioError:
        return None


# ------------------------------------------------------------------ screenshot
def capture_window(hwnd: int, path: str) -> tuple[int, int]:
    """Grab a window bitmap (works for occluded windows) as PNG.

    Uses ``PrintWindow`` with ``PW_RENDERFULLCONTENT`` because the app composites
    its own Qt content; a plain screen grab would miss covered windows.
    """
    from PIL import Image

    _gdi = ctypes.WinDLL("gdi32", use_last_error=True)

    class _BIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _BI(ctypes.Structure):
        _fields_ = [("bmiHeader", _BIH), ("bmiColors", wintypes.DWORD * 3)]

    rect = wintypes.RECT()
    _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)

    screen = _user32.GetDC(0)
    mem = _gdi.CreateCompatibleDC(screen)
    bmp = _gdi.CreateCompatibleBitmap(screen, w, h)
    _gdi.SelectObject(mem, bmp)
    _user32.PrintWindow(wintypes.HWND(hwnd), mem, 2)

    bi = _BI()
    bi.bmiHeader.biSize = ctypes.sizeof(_BIH)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    _gdi.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    img.save(path)

    _gdi.DeleteObject(bmp)
    _gdi.DeleteDC(mem)
    _user32.ReleaseDC(0, screen)
    return w, h
