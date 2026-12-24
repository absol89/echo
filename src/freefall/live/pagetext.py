"""Echo: `read`, the text of the page or document in front (live/pagetext.ps1).

A research step reads a whole review page in ~1 s instead of scrolling it
screenshot by screenshot."""

from __future__ import annotations

import asyncio
import atexit
import base64
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

SCRIPT = Path(__file__).with_name("pagetext.ps1")
MAX_CHARS = 7000


def clean(raw: str, limit: int | None = MAX_CHARS) -> tuple[str, str]:
    """(window title, readable text): icon glyphs, blank and repeated lines dropped."""
    lines = raw.replace("\r", "").split("\n")
    title = ""
    if lines and lines[0].startswith("TITLE: "):
        title = lines.pop(0)[7:].strip()
        title = re.sub(r"\s+and \d+ more pages? - .*$|\s+- Personal - Microsoft.*$", "", title)
    out: list[str] = []
    for ln in lines:
        ln = re.sub(r"[\ue000-\uf8ff\u200b-\u200f\ufeff]", "", ln).strip()
        if not re.search(r"\w", ln) or (out and out[-1] == ln):
            continue
        out.append(re.sub(r"\s{2,}", " ", ln))
    if out and "FORM_FIELDS" in out:
        i = out.index("FORM_FIELDS")
        # With a date picker open Edge listed the same six fields fourteen times over (2026-12-22).
        rows = Counter(out[i + 1:])
        out[i:] = ["Fields and choices on the page:", *(r if k == 1 else f"{r} (x{k})" for r, k in rows.items())] if rows else []
    text = "\n".join(out)
    if limit is not None and len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n[... more below; scroll down and read again for the rest]"
    return title, text


def part(text: str, start: int, limit: int = MAX_CHARS) -> tuple[str, int]:
    """The piece of a page's whole text from `start` (cut at a line end), and
    where the next `read` goes on. Scrolling does not change what UI Automation
    returns (always the whole page from the top), so a second read continues
    instead (real test 2026-12-21: 15 steps paging through a spec page for the
    weight while every read returned the same top part)."""
    if start >= len(text):
        start = 0
    piece = text[start:start + limit]
    if start + limit < len(text):
        piece = piece.rsplit("\n", 1)[0] if "\n" in piece else piece
    end = start + len(piece)
    head = f"[part from character {start} of {len(text)}]\n" if start else ""
    tail = (f"\n[... {len(text) - end} more characters: read again for the next part, "
            f'or read "word" for just the passages with that word]') if end < len(text) else "\n[end of page]"
    return head + piece + tail, (end if end < len(text) else 0)


def find(text: str, query: str, limit: int = MAX_CHARS, around: int = 350) -> str:
    """The passages of a page's whole text around each place `query` appears
    (case-insensitive; several words: places with any of them)."""
    words = [w for w in re.split(r"\s*\|\s*|\s*,\s*", query.strip()) if w] or [query.strip()]
    spans: list[list[int]] = []
    for w in words:
        for m in re.finditer(re.escape(w), text, re.I):
            a, b = max(0, m.start() - around), min(len(text), m.end() + around)
            if spans and a <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], b)
            else:
                spans.append([a, b])
        spans.sort()
    if not spans:
        return f'"{query}" is not on this page (it has {len(text)} characters of text)'
    merged: list[list[int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, used = [], 0
    for a, b in merged:
        chunk = text[a:b].strip()
        if used + len(chunk) > limit:
            out.append(f"[... {len(merged) - len(out)} more places]")
            break
        out.append(("…" if a else "") + chunk + ("…" if b < len(text) else ""))
        used += len(chunk)
    return f'[{len(merged)} place(s) with "{query}"]\n' + "\n---\n".join(out)


_POWERSHELL = ("powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT))


def _front_window() -> int:
    import ctypes

    get = ctypes.WinDLL("user32").GetForegroundWindow
    get.restype = ctypes.c_void_p
    return (get() or 0) & 0xFFFFFFFF


def _ends_with_echo(proc: subprocess.Popen):
    """Windows ends the process when the handle returned here is closed, also when Echo is killed."""
    import win32job

    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    win32job.AssignProcessToJobObject(job, int(proc._handle))
    return job


class _Odd(Exception):
    pass


class PageWorker:
    """One PowerShell that stays and reads the page in front when asked: starting one for each look cost 0.4 s, twice for
    each `read` (2026-12-22). It starts with the first read, never with Echo. `read` gives None whenever anything is
    not as it should be, and the page is then read by a PowerShell of its own, as before."""

    START_S, ANSWER_S, REST_S = 5.0, 3.0, 300.0

    def __init__(self, *, popen=subprocess.Popen, bind=_ends_with_echo, front=_front_window, clock=time.monotonic):
        self._popen, self._bind, self._front, self._clock = popen, bind, front, clock
        self._lock = threading.Lock()  # one look at a time
        self._proc = self._job = None
        self._lines: queue.Queue = queue.Queue()
        self._id = self._failed = 0
        self._rest_until = float("-inf")
        self.why = ""  # why the last read was not answered here; never page text

    def read(self) -> bytes | None:
        if os.environ.get("ECHO_PAGE_WORKER", "1") == "0" or self._clock() < self._rest_until:
            self.why = "off"
            return None
        if not self._lock.acquire(timeout=self.ANSWER_S):
            self.why = "busy"
            return None
        try:
            if not self._front():
                self.why = "no window in front"
                return None
            window, raw = self._ask(self.ANSWER_S)
            self._failed, self.why = 0, ""
            if window != self._front():  # another window came up meanwhile
                self.why = "another window"
                return None
            return raw
        except Exception as e:  # noqa: BLE001 - the old way always works
            self.why = str(e) if isinstance(e, _Odd) else type(e).__name__
            self.stop()
            self._failed += 1
            if self._failed >= 3:  # not on this PC, or not on this page: do not lose time on every look
                self._failed, self._rest_until = 0, self._clock() + self.REST_S
            return None
        finally:
            self._lock.release()

    def warm(self) -> None:
        """Start it now, so that the first look does not wait for a PowerShell."""
        if os.environ.get("ECHO_PAGE_WORKER", "1") == "0" or self._clock() < self._rest_until or not self._lock.acquire(blocking=False):
            return
        try:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
        except Exception:  # noqa: BLE001 - the first look tries again
            self.stop()
        finally:
            self._lock.release()

    def act(self, job: dict, seconds: float) -> list[str] | None:
        """What pageact.ps1 did in the window in front: ["ok" or "no", ...]. None when there is no answer; then it is not
        known whether it was done."""
        if os.environ.get("ECHO_PAGE_WORKER", "1") == "0" or self._clock() < self._rest_until or not self._lock.acquire(timeout=seconds):
            return None
        try:
            if not (window := self._front()):
                return None
            asked = base64.b64encode(json.dumps({**job, "window": window}).encode())
            return self._ask(seconds, b" " + asked)[1].decode("utf-8", "replace").strip().split("\t")
        except Exception as e:  # noqa: BLE001
            self.why = str(e) if isinstance(e, _Odd) else type(e).__name__
            self.stop()
            return None
        finally:
            self._lock.release()

    def _ask(self, seconds: float, job: bytes = b"") -> tuple[int, bytes]:
        if self._proc is None or self._proc.poll() is not None:
            self._start()
        self._id += 1
        self._proc.stdin.write(b"%d%s\n" % (self._id, job))
        self._proc.stdin.flush()
        got = self._line(seconds).split(b" ")
        if len(got) != 4 or int(got[0]) != self._id:
            raise _Odd("another answer")
        if got[2] != b"0":
            raise _Odd("errors while reading")
        return int(got[1]) & 0xFFFFFFFF, base64.b64decode(got[3], validate=True)

    def _start(self) -> None:
        self.stop()
        self._proc = p = self._popen([*_POWERSHELL, "-Serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._job = self._bind(p)
        self._lines = lines = queue.Queue()

        def listen():
            try:
                for line in p.stdout:
                    lines.put(line)
            except (OSError, ValueError):
                pass
            lines.put(None)

        threading.Thread(target=listen, name="page-worker", daemon=True).start()
        if self._line(self.START_S) != b"ready":
            raise _Odd("it did not start")

    def _line(self, seconds: float) -> bytes:
        try:
            line = self._lines.get(timeout=seconds)
        except queue.Empty:
            raise _Odd("too slow") from None
        if line is None:
            raise _Odd("it ended")
        return line.strip()

    def stop(self) -> None:
        p, self._proc, self._job = self._proc, None, None  # closing the job ends it too
        if p is not None:
            try:
                p.kill()
                p.stdin.close()
            except OSError:
                pass


_WORKER = PageWorker()
atexit.register(_WORKER.stop)


async def read_front(timeout_s: float = 8.0, limit: int | None = MAX_CHARS) -> tuple[str, str]:
    if sys.platform != "win32":
        return "", "read works on Windows only"
    raw = await asyncio.to_thread(_WORKER.read)
    if raw is not None:
        return _told(raw, limit)
    return await read_front_once(timeout_s, limit)


async def read_front_once(timeout_s: float = 8.0, limit: int | None = MAX_CHARS) -> tuple[str, str]:
    """The same with a PowerShell of its own."""
    proc = await asyncio.create_subprocess_exec(
        *_POWERSHELL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        async with asyncio.timeout(timeout_s):
            raw, _ = await proc.communicate()
    except TimeoutError:
        proc.kill()
        return "", "the page took too long to read"
    return _told(raw, limit)


def _told(raw: bytes, limit: int | None) -> tuple[str, str]:
    title, text = clean(raw.decode("utf-8", "replace"), limit)
    if text in ("NO_DOCUMENT", ""):
        return title, "no readable page or document in front (bring the browser tab forward first)"
    if text == "NO_TEXT":
        return title, "this window does not share its text; read it from the screen instead"
    return title, text


# "Fetching results, 26%", "Checking prices from multiple sources...", "Cargando..."
_LOADING = re.compile(r"^\W*(?:fetching|loading|checking|searching|finding|looking for|updating|refreshing|please wait|"
                      r"cargando|buscando|comprobando|obteniendo|actualizando|espera)\b.{0,80}(?:\.\.\.|…|\d ?%)\W*$", re.I | re.M)


_last_read = ""  # the page text the last read_settled gave


def _only_ticks(a: str, b: str) -> bool:
    """Is a running clock all that changed between two looks? "61 / 65sec", then "60 / 65sec": one line, one number, one
    step. Such a page never rests, and every read of it took 3 s (2026-12-22)."""
    la, lb = a.split("\n"), b.split("\n")
    changed = [(x, y) for x, y in zip(la, lb) if x != y] if len(la) == len(lb) else []
    if len(changed) != 1:
        return False
    na, nb = (re.findall(r"\d+", t) for t in changed[0])
    if re.sub(r"\d+", "#", changed[0][0]) != re.sub(r"\d+", "#", changed[0][1]) or len(na) != len(nb):
        return False
    steps = [abs(int(x) - int(y)) for x, y in zip(na, nb) if x != y]
    return steps == [1] or len(steps) == 2 and set(steps) == {1, 59}


async def read_settled(read=None, *, quiet_s: float = 0.4, sleep=asyncio.sleep, clock=time.monotonic) -> tuple[str, str]:
    """The front page once it stopped changing. A list read right after a click is still the old one: Echo
    answered 526 euros while the page was "Fetching results, 26%" and ended at 415 (2026-12-22).
    A page that never rests is taken after 3 s, one that keeps saying it loads after 9 s, or when
    nothing moved for 4 s (the word is just there).
    Two looks used to be 0.9 s apart, most of it the start of a PowerShell. PageWorker answers at once, so that time is
    asked for here: 0.8 s without a change, and 1.2 s when it is still the text of the last read (the click may only be landing)."""
    global _last_read
    read = read or (lambda: read_front(limit=None))
    t0 = still = clock()
    title, text = await read()
    while True:
        busy = bool(_LOADING.search(text))
        await sleep(quiet_s)
        title, new = await read()
        now = clock()
        if new != text:
            text, still = new, still if not busy and _only_ticks(text, new) else now
        elif now - still >= (4 if busy else 1.2 if text == _last_read else 0.8):
            break
        if now - t0 >= (9 if _LOADING.search(text) else 3):
            break
    _last_read = text
    return title, text
