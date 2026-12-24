"""The map explorer's hands on a real Windows app: finds that app's own windows, reads their controls and uses them
through UI Automation (uimap_worker.ps1), and watches the user and the settings while it does. It never moves the
mouse and never types: Escape is posted to the app's own window, so it cannot land in another program.
"""
from __future__ import annotations

import ctypes
import dataclasses
import hashlib
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

from . import uimap_apps
from .uimap_explore import Halt, View, Win
from .uimap_rules import El

WORKER = Path(__file__).with_name("uimap_worker.ps1")
IDLE_S = 2.0  # the user's hands must be off for this long before it begins
WM_CLOSE, WM_KEYDOWN, WM_KEYUP, VK_ESCAPE, VK_PAUSE = 0x10, 0x100, 0x101, 0x1B, 0x13


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


class _GuiThread(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", wintypes.HWND), ("focus", wintypes.HWND), ("capture", wintypes.HWND),
                ("menu", wintypes.HWND), ("move", wintypes.HWND), ("caret", wintypes.HWND), ("rect", wintypes.RECT)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetWindow.restype = user32.GetAncestor.restype = wintypes.HWND
GA_ROOT, GW_OWNER = 2, 4


def last_input() -> int:
    i = _LastInput(ctypes.sizeof(_LastInput), 0)
    user32.GetLastInputInfo(ctypes.byref(i))
    return i.time


def idle_seconds() -> float:
    return ((kernel32.GetTickCount() - last_input()) & 0xFFFFFFFF) / 1000


def exe_of(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)  # limited information only
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        kernel32.CloseHandle(h)


@dataclasses.dataclass
class Snapshot:
    """Settings before and after: a fingerprint of each, never what they hold."""

    values: dict[str, str]
    unreadable: list[str]

    @classmethod
    def take(cls, app: uimap_apps.App) -> "Snapshot":
        values, unreadable = {}, []
        for p in uimap_apps.paths(app):
            try:
                values[f"file {p.name}"] = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                unreadable.append(f"file {p.name}")
        values.update(registry((*uimap_apps.WINDOWS_KEYS, *app.registry)))
        return cls(values, unreadable)

    def compare(self, after: "Snapshot") -> tuple[list[str], list[str]]:
        names = {k for k in {*self.values, *after.values} if self.values.get(k) != after.values.get(k)}
        lost = sorted({*self.unreadable, *after.unreadable})
        return sorted(names - set(lost)), lost


def registry(keys: tuple[str, ...]) -> dict[str, str]:
    out: dict[str, str] = {}

    def walk(path: str, depth: int) -> None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                subs, n, _ = winreg.QueryInfoKey(k)
                for i in range(n):
                    name, value, kind = winreg.EnumValue(k, i)
                    out[f"{path}\\{name}"] = hashlib.sha256(repr((kind, value)).encode()).hexdigest()
                below = [winreg.EnumKey(k, i) for i in range(subs)] if depth < 4 else []
        except OSError:
            return
        for sub in below:
            walk(f"{path}\\{sub}", depth + 1)

    for key in keys:
        walk(key, 0)
    return out


def app_version(app: uimap_apps.App) -> str:
    """The version of the program last explored: from its folder for a Store app, else from its file."""
    path = WindowsDriver.last_exe
    if m := re.search(r"WindowsApps[\\/][^\\/]+?_(\d+(?:\.\d+)+)_", path):
        return m[1]
    try:
        import win32api

        i = win32api.GetFileVersionInfo(path, "\\")
        return ".".join(str(x) for x in (i["FileVersionMS"] >> 16, i["FileVersionMS"] & 0xFFFF, i["FileVersionLS"] >> 16))
    except Exception:  # noqa: BLE001 - a map without a version is still a map
        return ""


class Worker:
    def __init__(self):
        self.p = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WORKER)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
        self.lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(ln) for ln in self.p.stdout], daemon=True).start()
        self._answer(30)

    def _answer(self, seconds: float) -> dict:
        try:
            out = json.loads(self.lines.get(timeout=seconds))
        except (queue.Empty, ValueError):
            self.stop()
            raise Halt("Windows did not answer about this app's controls") from None
        if out.get("error"):
            raise Halt("reading the app failed: " + out["error"][:200])
        return out

    def ask(self, seconds: float = 20, **q) -> dict:
        try:
            self.p.stdin.write(json.dumps(q) + "\n")
            self.p.stdin.flush()
        except OSError:
            raise Halt("the reader ended") from None
        return self._answer(seconds)

    def stop(self) -> None:
        if self.p.poll() is None:
            self.p.kill()


class WindowsDriver:
    last_exe = ""

    def __init__(self, app: uimap_apps.App, *, start: bool = False, include_hidden: bool = False):
        self.app, self.start_it, self.hidden = app, start, include_hidden  # include_hidden: only for a test's own hidden window
        self.main = self.pid = 0
        self.frame = 0  # the process that owns a Store app's frame
        self.leave_open = False
        self.front0 = self._pid(user32.GetForegroundWindow())
        self.tmp: tempfile.TemporaryDirectory | None = None
        self.worker: Worker | None = None

    # ------------------------------------------------------------ start and end

    def __enter__(self) -> "WindowsDriver":
        self.worker = Worker()
        try:
            self._begin()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _begin(self) -> None:
        end = time.monotonic() + 30
        while idle_seconds() < IDLE_S:
            if time.monotonic() > end:
                raise SystemExit("The mouse or keyboard is in use: not started. Run it again when nobody uses the PC.")
            time.sleep(0.2)
        self.input = last_input()
        self.settings0 = registry(uimap_apps.WINDOWS_KEYS)
        self.others = {h for h, _ in self._windows()}
        if self.start_it:
            self._start()
        else:
            mine = [(h, p) for h, p in self._windows() if self._is_app(h, p)]
            if not mine:
                raise SystemExit("The app is not open: open it first, or use --start.")
            self.main, _ = max(mine, key=lambda x: self._area(x[0]))
            self.others.discard(self.main)
        self.pid = self._app_pid(self.main)
        self.frame = self._pid(self.main) if self._pid(self.main) != self.pid else 0
        WindowsDriver.last_exe = exe_of(self.pid)

    def _start(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="echo-map-", ignore_cleanup_errors=True)
        cmd = [os.path.expandvars(x.replace("{tmp}", self.tmp.name)) for x in self.app.start]
        if cmd[0].endswith(":"):
            os.startfile(cmd[0])
        else:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        end = time.monotonic() + 25
        while time.monotonic() < end:
            time.sleep(0.4)
            if not self._fresh():
                continue
            time.sleep(2.5)  # it is still building its controls
            new = self._fresh()
            if len(new) > 1:
                raise SystemExit("Two new windows of the app came up and it is not known which one is the explorer's: not started. Nothing was closed.")
            if new:
                self.main = new[0]
                self.others = {h for h, _ in self._windows()} - {self.main}
                return
        raise SystemExit("No new window of the app came up. If it only allows one window, close it first.")

    def _fresh(self) -> list[int]:
        """The app's windows that came up since the start. One that was asked to show the empty folder has its name in the title."""
        new = [h for h, p in self._windows() if h not in self.others and self._is_app(h, p) and self._area(h) > 40_000]
        return [h for h in new if Path(self.tmp.name).name in self._title(h)] if "{tmp}" in self.app.start else new

    def __exit__(self, *_exc) -> None:
        if self.start_it and self.main and not self.leave_open and user32.IsWindow(self.main):
            user32.PostMessageW(self.main, WM_CLOSE, 0, 0)
            end = time.monotonic() + 6
            while user32.IsWindow(self.main) and user32.IsWindowVisible(self.main) and time.monotonic() < end:
                time.sleep(0.2)
        if self.worker:
            self.worker.stop()
        if self.tmp and not self.leave_open:
            self.tmp.cleanup()

    # ------------------------------------------------------------ windows

    @staticmethod
    def _pid(hwnd) -> int:
        n = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(n))
        return n.value

    @staticmethod
    def _class(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
        return buf.value

    @staticmethod
    def _title(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 512)
        return buf.value

    @staticmethod
    def _area(hwnd) -> int:
        r = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
        return max(0, r.right - r.left) * max(0, r.bottom - r.top)

    def _windows(self) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []

        def one(h, _):
            cloaked = wintypes.DWORD()
            if self.hidden or user32.IsWindowVisible(h):
                ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(cloaked), 4)
                if not cloaked.value and self._class(h) not in uimap_apps.NEVER:
                    out.append((h, self._pid(h)))
            return True

        user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(one), 0)
        return out

    def _app_pid(self, hwnd: int) -> int:
        """The app's process. A Store app's window belongs to a frame program; the app itself is in a child window."""
        own = self._pid(hwnd)
        if self._class(hwnd) != "ApplicationFrameWindow":
            return own
        kids: list[int] = []
        user32.EnumChildWindows(wintypes.HWND(hwnd), ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(lambda h, _: kids.append(self._pid(h)) or True), 0)
        return next((p for p in kids if p != own), own)

    def _is_app(self, hwnd: int, pid: int) -> bool:
        if self.app.windows and self._class(hwnd) not in self.app.windows:
            return False
        return Path(exe_of(self._app_pid(hwnd))).name.lower() == self.app.exe

    # ------------------------------------------------------------ what the explorer asks for

    def guard(self) -> str:
        if last_input() != self.input:
            keys = [n for n, k in (("Escape", VK_ESCAPE), ("Pause", VK_PAUSE)) if user32.GetAsyncKeyState(k) & 0x8000]
            return f"stop key {keys[0]}" if keys else "the user touched the mouse or keyboard"
        if not user32.IsWindow(self.main):
            return "the app closed"
        for _ in range(10):  # while one window gives way to the next there is none for a moment
            if front := self._pid(user32.GetForegroundWindow() or 0):
                break
            time.sleep(0.05)
        else:
            return "no window is in front: a question of Windows or the lock screen may be open"
        if front not in (self.pid, self.frame, self.front0, os.getpid()):
            return f"another program came to the front: {Path(exe_of(front)).name or 'unknown'}"
        return ""

    def _owned(self, hwnd: int) -> bool:
        """Is this the explorer's window, a part of it, or a window that belongs to it, however many windows down?"""
        h = hwnd
        for _ in range(10):
            h = user32.GetAncestor(wintypes.HWND(h), GA_ROOT) or h
            if h == self.main:
                return True
            h = user32.GetWindow(wintypes.HWND(h), GW_OWNER)
            if not h:
                return False
        return False

    def _menu_of_main(self, hwnd: int) -> bool:
        """A classic menu has no owner of its own: Windows says which window it was opened from."""
        info = _GuiThread(size=ctypes.sizeof(_GuiThread))
        thread = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
        return self._class(hwnd) == "#32768" and bool(user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.menu and self._owned(info.menu))

    def _mine(self) -> list[int]:
        """The explorer's window and those that belong to it. The same process can have windows of the user (a folder, a
        copy that asks something): when one of those comes up, nothing is certain any more."""
        new = [h for h, p in self._windows() if h != self.main and h not in self.others and p == self.pid]
        if any(not self._owned(h) and not self._menu_of_main(h) for h in new):
            raise Halt("a window of this program came up that does not belong to the explorer's own")
        return [self.main, *new]

    def read(self) -> View:
        wins = self._mine()
        got = self.worker.ask(cmd="read", wins=[str(h) for h in wins], pids=[str(self.pid)], web=self.app.web_ui)
        els = []
        for e in got["els"]:
            flags = e.pop("flags").split()
            els.append(El(**{**e, "path": tuple(e["path"]), "patterns": frozenset(e["patterns"].split())}, enabled="disabled" not in flags,
                          offscreen="offscreen" in flags and not self.hidden, password="password" in flags, in_document="document" in flags, selected="selected" in flags))
        return View([Win(h, self._title(h), self._class(h), h == self.main) for h in wins], els)

    def act(self, el: El, how: str) -> bool:
        said = self.worker.ask(cmd="act", ref=el.ref, how=how, input=self.input, role=el.role, name=el.name, id=el.id)["said"]
        if said == "user":
            raise Halt("the user touched the mouse or keyboard")
        return said == "ok"

    def close(self, win: Win) -> None:
        if win.id != self.main and self._pid(win.id) == self.pid and self._owned(win.id):
            user32.PostMessageW(win.id, WM_CLOSE, 0, 0)

    def escape(self, win: int) -> None:
        """Escape, posted to where the keyboard is inside this app and nowhere else."""
        h = win if user32.IsWindow(win) and self._owned(win) else self.main
        info = _GuiThread(size=ctypes.sizeof(_GuiThread))
        thread = user32.GetWindowThreadProcessId(wintypes.HWND(h), None)
        if user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.focus and self._pid(info.focus) == self.pid and self._owned(info.focus):
            h = info.focus
        if self._pid(h) in (self.pid, self.frame):
            user32.PostMessageW(wintypes.HWND(h), WM_KEYDOWN, VK_ESCAPE, 0x00010001)
            user32.PostMessageW(wintypes.HWND(h), WM_KEYUP, VK_ESCAPE, 0xC0010001 - (1 << 32))

    def changed(self) -> list[str]:
        now = registry(uimap_apps.WINDOWS_KEYS)
        return sorted(k.replace("Software\\Microsoft\\Windows\\CurrentVersion\\", "") for k in {*now, *self.settings0} if now.get(k) != self.settings0.get(k))

    def wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            time.sleep(min(0.05, left))
            if last_input() != self.input:
                return  # the caller asks guard() next
