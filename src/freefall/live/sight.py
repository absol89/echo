"""Echo: a sharp picture of the part that matters: for the click model's second look, and for the planner after a miss.

A 2560x1440 screen reaches the brain at half size. The second look of a click was meant to be sharp, but in the game of
2026-12-22 all five whose size tells were cut out of the small picture and showed nothing the first look had not: it was
asked for by the number of an older frame, and the PC keeps only its newest. `place` tells where the window in front is,
in real pixels, which the sizes of the second look were measured in.

`look` gives the planner the window in front with its dialogs, menus and popups at full resolution (capture.crop), and
tells in words what else is open. On every step since 2026-12-23 (ECHO_PLAN_WINDOW: 0 never, miss only after a step that came
to nothing): small web tasks 53 of 65 with it and 54 without, but the numbers on small icons need it. A planner on this PC
gets it after a miss only: a larger picture costs it seconds. The whole screen is sent when the window fills it, when the request or the last
step is about something outside the window, and whenever anything is unclear. The picture never costs more than the whole
screen did. Element positions and clicks stay in frame pixels."""

from __future__ import annotations

import asyncio
import math
import os
import re
import sys
import time
from dataclasses import dataclass, replace
from io import BytesIO

from ..types import Frame

WORTH = 1.2  # the window must come out this much sharper than on the whole screen
SMALLEST = (640, 400)  # a tiny dialog is shown with what is around it
WAIT_S = 0.4  # for the close-up; without it the whole screen is sent
STALE_S = 1.2  # for the picture of a page that has changed for certain
FRESH_S = 0.32  # the PC looks at its screen every 0.25 s, and sends nothing when it did not change
QUALITY = 80

Rect = tuple[int, int, int, int]  # left, top, right, bottom, in pixels of the whole desktop

_STAMP = re.compile(r"(\d+):(\d+):\d+:\[(-?\d+), (-?\d+), (-?\d+), (-?\d+)\]")
# The desktop, the taskbar and what opens from it: about the whole screen, whatever their size.
_SHELL = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow", "NotifyIconOverflowWindow",
                    "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "ForegroundStaging"})
_MENUS = frozenset({"#32768", "ComboLBox", "Xaml_WindowedPopupClass", "DropDown", "Auto-Suggest Dropdown"})
_ALL_OF_IT = re.compile(
    r"\b(?:desktop|task ?bar|(?:system )?tray|wallpaper|start menu|notifications?|screen ?shot|screen|monitor|side by side|snap|"
    r"both (?:windows|apps|programs)|(?:other|another|second|two|all|every|each|between|behind)(?: \w+)? windows?|"
    r"escritorio|barra de tareas|bandeja|fondo de|notificaci\w+|pantalla|ventanas|otra ventana)\b", re.I)
_OURS = frozenset({"echo", "freefall", "freefall-windows"})
_NO_NAME = frozenset({"applicationframehost"})  # the frame around a Store app, not the app


@dataclass(frozen=True)
class Win:
    hwnd: int
    pid: int
    owner: int
    cls: str
    rect: Rect
    title: str = ""
    app: str = ""


@dataclass(frozen=True)
class View:
    rect: tuple[int, int, int, int]  # x, y, w, h in frame pixels: what is asked for
    size: tuple[int, int]  # of the picture that is sent, at most
    others: tuple[Win, ...] = ()


EDGE = 1568  # what a planner in the cloud sees without shrinking it


def on(missed: bool, small: bool = False) -> bool:
    said = os.environ.get("ECHO_PLAN_WINDOW", "")
    return said != "0" and (missed or said == "1" or said != "miss" and not small)


# ------------------------------------------------------------------ which part of the screen (no Windows calls)

def stamp(frame) -> tuple[int, int, Rect] | None:
    """(window, process, its place) of the window that was in front when the frame was taken."""
    m = _STAMP.fullmatch(str(frame.meta.get("window") or "")) if frame is not None else None
    return (int(m[1]), int(m[2]), tuple(int(v) for v in m.groups()[2:])) if m else None


def _root(w: Win, by: dict[int, Win]) -> int:
    seen = set()
    while w.owner in by and w.hwnd not in seen:
        seen.add(w.hwnd)
        w = by[w.owner]
    return w.hwnd


def _touch(a: Rect, b: Rect, by: int = 8) -> bool:
    return a[0] < b[2] + by and b[0] < a[2] + by and a[1] < b[3] + by and b[1] < a[3] + by


def together(hwnd: int, rect: Rect, wins: list[Win]) -> list[Win]:
    """The window in front, the one it belongs to, their dialogs and tool windows, and the menus and lists that are open
    over it. `wins`: from top to bottom. []: the window is not there."""
    by = {w.hwnd: w for w in wins}
    if hwnd not in by:
        return []
    front = replace(by[hwnd], rect=rect)
    root, out, above = _root(front, by), [], True
    for w in wins:
        if w.hwnd == hwnd:
            out.append(front)
            above = False
        elif _root(w, by) == root or above and _touch(w.rect, rect) and (w.pid == front.pid or w.cls in _MENUS):
            out.append(w)
    return out


def _covered(a: Rect, by: list[Rect]) -> bool:
    return any(b[0] <= a[0] and b[1] <= a[1] and b[2] >= a[2] and b[3] >= a[3] for b in by)


def _named(goal: str, app: str, others) -> bool:
    """The request speaks of another window that is on the screen now."""
    low = goal.lower()
    others = [w for w in others if w.app not in _OURS]  # a folder called "Echo tests" is not Echo's cloud (2026-12-23)
    return any((len(w.app) > 3 and w.app != app and re.search(rf"\b{re.escape(w.app)}\b", low))
               or (len(t := re.split(r" [-–—] ", w.title.lower())[0].strip()) > 3 and re.search(rf"(?<!\w){re.escape(t)}(?!\w)", low)) for w in others)


def outside(words: str) -> bool:
    """It is about the desktop, the taskbar or another window."""
    return bool(_ALL_OF_IT.search(words))


def display_of(frame, displays: dict) -> Rect | None:
    """The monitor the frame shows. None when it is not certain (another resolution since the start, only a part of it)."""
    d = displays.get(frame.meta.get("display"))
    if not d or frame.meta.get("region"):
        return None
    try:
        x, y = (int(v) for v in d["origin"][:2])
        w, h = int(d["width_pt"]), int(d["height_pt"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    scale = frame.meta.get("scale")
    if w <= 0 or h <= 0 or not isinstance(scale, (int, float)) or abs(scale - frame.width / w) > 0.002 or abs(frame.height - h * frame.width / w) > 2:
        return None
    return x, y, x + w, y + h


def place(frame, displays: dict) -> tuple[tuple[int, int], Rect | None] | None:
    """(size of the monitor in real pixels, the window in front on it), for the click model. None: not known."""
    screen, front = display_of(frame, displays), stamp(frame)
    if screen is None:
        return None
    size, win = (screen[2] - screen[0], screen[3] - screen[1]), None
    if front is not None:
        l, t, r, b = (v - screen[i % 2] for i, v in enumerate(front[2]))
        l, t, r, b = max(0, l), max(0, t), min(size[0], r), min(size[1], b)
        win = (l, t, r, b) if r - l > 8 and b - t > 8 else None
    return size, win


def in_frame(rect: Rect, size: tuple[int, int], frame) -> tuple[int, int, int, int]:
    """Real pixels of the monitor -> x, y, w, h in frame pixels, rounded outward."""
    kx, ky = frame.width / size[0], frame.height / size[1]
    x0, y0 = max(0, math.floor(rect[0] * kx)), max(0, math.floor(rect[1] * ky))
    return x0, y0, min(frame.width, math.ceil(rect[2] * kx)) - x0, min(frame.height, math.ceil(rect[3] * ky)) - y0


def fit(w: int, h: int, edge: int, area: float) -> float:
    """How much a picture of w x h is scaled so that it is within the budget."""
    return min(1.0, edge / w, edge / h, math.sqrt(area / (w * h)))


def view(frame, displays: dict, wins: list[Win], goal: str = "", width: int = 1280, most: int = 0) -> View | None:
    """The part of the frame to send, or None for the whole screen."""
    front, screen = stamp(frame), display_of(frame, displays)
    if front is None or screen is None or outside(goal):
        return None
    group = together(front[0], front[2], wins)
    if not group or any(w.cls in _SHELL for w in group):
        return None
    hwnd = front[0]
    l, t, r, b = (f(w.rect[i] for w in group) for i, f in enumerate((min, min, max, max)))
    l, t, r, b = max(l, screen[0]), max(t, screen[1]), min(r, screen[2]), min(b, screen[3])
    if r - l < 8 or b - t < 8:
        return None  # on another monitor, or minimized
    for need, lo, hi in ((SMALLEST[0], 0, 2), (SMALLEST[1], 1, 3)):
        have = (r - l) if lo == 0 else (b - t)
        if have < need:
            a = max(screen[lo], min((l if lo == 0 else t) - (need - have) // 2, screen[hi] - need))
            z = min(screen[hi], a + need)
            if lo == 0:
                l, r = a, z
            else:
                t, b = a, z
    full = screen[2] - screen[0], screen[3] - screen[1]
    whole = min(width, frame.width) / full[0]
    edge = max(min(width, frame.width), int(os.environ.get("ECHO_PLAN_EDGE") or most))
    k = fit(r - l, b - t, edge, edge * edge * full[1] / full[0])
    if k < WORTH * whole:
        return None
    ids, rects, others = {w.hwnd for w in group}, [], []
    for w in wins:
        if w.hwnd not in ids and w.title and not w.owner and w.cls not in _SHELL:
            others.append((w, _touch(w.rect, screen, 0) and not _covered(w.rect, rects)))
        rects.append(w.rect)
    if _named(goal, next(w.app for w in group if w.hwnd == hwnd), [w for w, seen in others if seen]):
        return None
    return View(in_frame((l - screen[0], t - screen[1], r - screen[0], b - screen[1]), full, frame), (round((r - l) * k), round((b - t) * k)), tuple(w for w, _ in others))


def words(others) -> str:
    """Said after "In front: ...": what the picture shows, and what it does not."""
    names = []
    for w in others:
        title = " ".join(w.title.split())[:30].replace("<<<", "").replace(">>>", "").replace('"', "'")
        name = f'{w.app} "{title}"'.strip()
        if name not in names:
            names.append(name)
    more = f" and {len(names) - 4} more" if len(names) > 4 else ""
    return ". The picture shows only this window" + (f"; also open: {', '.join(names[:4])}{more}" if names else "")


# ------------------------------------------------------------------ what is open (Windows)

_api = None


def _windows_api():
    global _api
    if _api is None:
        import ctypes
        from ctypes import wintypes as wt

        u, d, k = (ctypes.WinDLL(n) for n in ("user32", "dwmapi", "kernel32"))
        proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = [proc, wt.LPARAM]
        for f, args, res in ((u.IsWindowVisible, [wt.HWND], wt.BOOL), (u.IsIconic, [wt.HWND], wt.BOOL), (u.GetForegroundWindow, [], wt.HWND),
                             (u.GetWindow, [wt.HWND, wt.UINT], wt.HWND), (u.GetWindowLongW, [wt.HWND, ctypes.c_int], ctypes.c_long),
                             (u.GetClassNameW, [wt.HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
                             (u.GetWindowTextW, [wt.HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
                             (u.GetWindowThreadProcessId, [wt.HWND, ctypes.POINTER(wt.DWORD)], wt.DWORD),
                             (d.DwmGetWindowAttribute, [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD], ctypes.c_long),
                             (k.OpenProcess, [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE), (k.CloseHandle, [wt.HANDLE], wt.BOOL),
                             (k.QueryFullProcessImageNameW, [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)], wt.BOOL)):
            f.argtypes, f.restype = args, res
        _api = ctypes, wt, proc, u, d, k
    return _api


def _app(pid: int) -> str:
    from .skills import program

    ctypes, wt, _, _, _, k = _windows_api()
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(520), wt.DWORD(520)
        name = program(buf.value.rsplit("\\", 1)[-1]) if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        return "" if name in _NO_NAME else name
    finally:
        k.CloseHandle(h)


def windows() -> list[Win]:
    """The windows on the desktop, from top to bottom. Places in real pixels on any display scale: DWM does not adjust them."""
    if sys.platform != "win32":
        return []
    ctypes, wt, proc, u, d, _ = _windows_api()
    out: list[Win] = []
    apps: dict[int, str] = {}
    buf, r, n, pid = ctypes.create_unicode_buffer(256), wt.RECT(), wt.DWORD(), wt.DWORD()

    def one(h, _):
        if not u.IsWindowVisible(h) or u.IsIconic(h):
            return True
        style = u.GetWindowLongW(h, -20)
        if style & 0x20 and style & 0x8080000:  # clicks go through it: an overlay, a hint of the app
            return True
        if d.DwmGetWindowAttribute(h, 14, ctypes.byref(n), 4) == 0 and n.value:  # cloaked
            return True
        if d.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) or r.right - r.left < 2 or r.bottom - r.top < 2:
            return True
        rect = (r.left, r.top, r.right, r.bottom)
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        cls = buf.value if u.GetClassNameW(h, buf, 256) else ""
        title = buf.value if u.GetWindowTextW(h, buf, 256) else ""
        if title and pid.value not in apps:
            apps[pid.value] = _app(pid.value)
        out.append(Win(h, pid.value, u.GetWindow(h, 4) or 0, cls, rect, title, apps.get(pid.value, "")))
        return True

    u.EnumWindows(proc(one), 0)
    return out


def front_now(frame) -> tuple[str, str] | None:
    """(title, program) of the window in front right now, when it is the one the frame shows: what the PC last told of
    its title can be a second old ("about:blank" over a page that had come up, 2026-12-22)."""
    seen = stamp(frame)
    if seen is None or sys.platform != "win32":
        return None
    try:
        ctypes, wt, _, u, _, _ = _windows_api()
        h = u.GetForegroundWindow()
        if h != seen[0]:
            return None
        buf, pid = ctypes.create_unicode_buffer(256), wt.DWORD()
        u.GetWindowTextW(h, buf, 256)
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return "".join(c for c in buf.value if c.isprintable())[:120], _app(pid.value)
    except Exception:  # noqa: BLE001 - what the PC told is used then
        return None




def past_its_window(frame, displays: dict, x: float, y: float, wins: list[Win] | None = None, words: str | None = None) -> bool:
    """A thing of the window in front, and its place lies in another program's window: the last row of a calendar was
    listed three pixels under the edge of its window, and the click went into the one behind (2026-12-22).
    `words`: for a place found by the look of it, what was asked for and the request. The click model points at something in
    any case: with the page gone, "ls" was clicked in the Claude window behind (2026-12-22). Only a window they name is meant."""
    screen, front = display_of(frame, displays), stamp(frame)
    if screen is None or front is None:
        return False
    rx = screen[0] + (x + 0.5) * (screen[2] - screen[0]) / frame.width
    ry = screen[1] + (y + 0.5) * (screen[3] - screen[1]) / frame.height

    def holds(r: Rect) -> bool:
        return r[0] <= rx < r[2] and r[1] <= ry < r[3]

    if holds(front[2]):
        return False
    under = next((w for w in (windows() if wins is None else wins) if holds(w.rect)), None)
    if under is None or under.pid == front[1] or under.cls in _SHELL or under.cls in _MENUS:
        return False
    if words is None:
        return True
    ahead = next((w for w in (windows() if wins is None else wins) if w.hwnd == front[0]), None)
    return not (_ALL_OF_IT.search(words) or _speaks_of(under, ahead, words))


def _speaks_of(win: Win, front: Win | None, words: str) -> bool:
    """ "in Excel", "the Notes window": the other window is named, by something the one in front is not called too."""
    called = lambda w: {t for t in re.findall(r"[^\W\d_]{3,}", f"{w.app} {w.title}".lower())} if w else set()
    return any(re.search(rf"\b(?:in|on|onto|to|into|from|of)\s+(?:the\s+|my\s+)?{re.escape(n)}\b|\b{re.escape(n)}(?:['\u2019]s)?\s+(?:window|app|program|tab)\b", words, re.I)
               for n in called(win) - called(front))


def plan_window(frame) -> tuple[int, int] | None:
    """(window, process) the picture shows, kept with the plan made from it."""
    seen = stamp(frame)
    if seen is None or sys.platform != "win32":
        return None
    try:
        ctypes, wt, _, u, _, _ = _windows_api()
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(seen[0], ctypes.byref(pid))
        return (seen[0], pid.value) if pid.value else None
    except Exception:  # noqa: BLE001
        return None


def window_lost(planned: tuple[int, int] | None) -> bool:
    """The window a plan was made for is gone and another program is in front. Its lines would land in that one: with the
    test browser closed, two of them were clicked in the window behind it (2026-12-22). A dialog that closed is not
    this: what is behind it belongs to the same program."""
    if planned is None or sys.platform != "win32":
        return False
    try:
        ctypes, wt, _, u, _, _ = _windows_api()
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(planned[0], ctypes.byref(pid))
        if pid.value == planned[1]:
            return False
        front = wt.DWORD()
        u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(front))
        return front.value != planned[1]
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ in a step

async def fresh(agent, frame):
    """The first picture of a task from after it was asked for. A screen that did not change sends nothing, so it is
    waited for only as long as a change would take; most of that has passed while the element list was read."""
    ring, asked = agent.s.ring, getattr(agent, "user_t", None)
    newest = ring.newest() or frame
    if asked is None:
        return newest
    age = time.monotonic() - asked
    since = agent.s.clock.now() - age
    if newest.t <= since and age < FRESH_S:
        await ring.wait_for(lambda f: f.t > since, timeout=FRESH_S - age)
    now = ring.newest() or newest
    if now.t <= since:
        # The window has another title than the PC last told: its page just changed, and this picture is of the one before.
        # The planner counted blocks on a page that was gone (1 of 65 first pictures, 2026-12-22).
        was, real = str((getattr(agent.s, "state", None) or {}).get("front_title") or "").strip(), front_now(now)
        if was and real and real[0].strip() and real[0].strip() != was[:120]:
            await ring.wait_for(lambda f: f.t > since, timeout=STALE_S)
    return ring.newest() or newest


def _smaller(part, size: tuple[int, int]) -> tuple[bytes, int, int]:
    from PIL import Image

    im = part.image
    if im.width > size[0] or im.height > size[1]:
        im = im.resize(size, Image.Resampling.LANCZOS)
    buf = BytesIO()
    im.save(buf, "JPEG", quality=QUALITY)
    return buf.getvalue(), im.width, im.height


async def look(agent, frame, goal: str, width: int = 1280, *, whole: bool = False, missed: bool = True) -> tuple[Frame, str]:
    """(the picture for the planner, what to say about it). The frame itself and "" for the whole screen."""
    s, agent._sharp = agent.s, None
    small = getattr(agent, "_small_planner", False) is True
    if whole or not on(missed, small) or sys.platform != "win32" or "capture.crop" not in getattr(s, "capabilities", ()):
        return frame, ""
    try:
        for _ in range(2):  # a new frame in between makes the PC refuse the old one
            now = s.ring.newest() or frame
            if "window" not in now.meta:  # it follows its picture
                await s.ring.wait_for(lambda f, n=now: f.seq >= n.seq and "window" in f.meta, 0.05)
                now = s.ring.newest() or now
            v = view(now, s.displays, windows(), goal, width, 0 if small else EDGE)
            if v is None:
                return frame, ""
            async with asyncio.timeout(WAIT_S):
                part = await s.capture_crop(now, v.rect)
            if part is not None:
                agent._sharp = part.image  # in real pixels, for the enlarged icons (marks.py)
                jpeg, w, h = await asyncio.to_thread(_smaller, part, v.size)
                return Frame(jpeg, w, h, now.t, seq=now.seq, changed=now.changed, meta={**now.meta, "sight": list(v.rect)}), words(v.others)
            if s.ring.newest() is now:
                break
    except Exception:  # noqa: BLE001 - a sharper picture is never worth a step (a timeout too)
        pass
    return frame, ""
