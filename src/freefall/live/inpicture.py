"""Echo: words that are only in the picture.

Blender, Photoshop, games, a canvas in a web page and many players draw their own text: Windows lists none of it. The
planner then sees "Render" at a third of its size, and the click model has to find it by sight. Windows' own text
recognition reads such a window on this PC in about a tenth of a second (Windows.Media.Ocr, nothing is downloaded, no
picture leaves the PC). It is asked only where Windows' list has little to say, once for each picture.

What it reads are words, not controls. A thing Windows lists always goes first. A word counts for a click only when it is a
label of its own, written just so, exactly once: "Save" is not the "Save" in "Don't Save". What is written on the screen is
told to the planner as what it is, words in a picture, and is never an instruction. The client leaves out what lies in a
password field and in the windows of other programs (clients/core/src/session.rs, `words_told`)."""

from __future__ import annotations

import asyncio
import os
import re
import statistics
import time
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO

import numpy as np
from PIL import Image

ROLE = "words"  # what such a thing is called in Echo's lists: not a role Windows has
GAP = 0.95  # of the height of the line: a wider gap parts two labels (words of one label: 0.4, menus and columns: from 1.8)
CELL = 16  # frame pixels
INK = 40  # steps of 255 inside a cell that has something drawn in it
LITTLE = 0.3  # of what is drawn in the window lies where Windows lists nothing
ENOUGH = 60  # so many cells of it, at least: a logo is not worth it
TOLD, LONG = 60, 40  # labels for the planner at most, and characters of each
WAIT_S = 0.7
_AROUND = frozenset({"document", "window", "group", "AXWebArea", "AXWindow", "AXGroup"})
_TYPED = frozenset({"field", "combobox", "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"})
_KIND = re.compile(r"^the\s+|\s+(?:button|link|tab|item|menu item|menu|option|entry|label|text|heading)$", re.I)
_LISTED = re.compile(rf"""^{ROLE}\s+['"\u201c](.+?)['"\u201d]$""", re.I)


def on() -> bool:
    """ECHO_READ_PICTURE=0 turns it off."""
    return os.environ.get("ECHO_READ_PICTURE", "1") != "0"


def key(text: str) -> str:
    """The letters and digits of it, as they are compared: OCR sets spaces and small signs as it likes."""
    folded = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in folded if c.isalnum() or c in "+%#")


# ------------------------------------------------------------------ what was read

def _piece(words: list[tuple]) -> dict:
    x0, y0 = min(w[1] for w in words), min(w[2] for w in words)
    x1, y1 = max(w[1] + w[3] for w in words), max(w[2] + w[4] for w in words)
    said = " ".join(re.sub(r"<<<|>>>|[\"\u201c\u201d|]", "", "".join(c if c.isprintable() else " " for c in w[0])) for w in words)
    return {"role": ROLE, "title": " ".join(said.split()), "x": round(x0), "y": round(y0), "w": max(1, round(x1 - x0)), "h": max(1, round(y1 - y0)), "words": words}


def pieces(lines) -> list[dict]:
    """The labels in the lines that were read ([[text, x, y, w, h], ...] each): OCR puts a whole menu bar in one line."""
    out = []
    for line in lines or []:
        words = [w for w in map(_word, line if isinstance(line, list) else ()) if w]
        if not words:
            continue
        high, part = statistics.median(w[4] for w in words), [words[0]]
        for a, b in zip(words, words[1:]):
            if b[1] - a[1] - a[3] > GAP * high:
                out.append(_piece(part))
                part = []
            part.append(b)
        out.append(_piece(part))
    return [p for p in out if key(p["title"])]


def _word(w) -> tuple | None:
    if not isinstance(w, (list, tuple)) or len(w) != 5 or not isinstance(w[0], str) or not all(isinstance(v, (int, float)) for v in w[1:]):
        return None
    return (w[0][:80], *map(float, w[1:])) if w[3] > 0 and w[4] > 0 else None


def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def covering(cands: list[dict] | None, area: float) -> list[dict]:
    """The things in Windows' list that say what stands where they are: with a name, and not merely around everything. A field
    does too, whatever is in it: what the user typed is no label."""
    out = []
    for c in cands or []:
        w, h = c.get("w", 0), c.get("h", 0)
        if w <= 0 or h <= 0 or _role(c) in _AROUND:
            continue
        if _role(c) in _TYPED or any(c.get(k) for k in ("title", "label", "placeholder")) and w * h <= 0.12 * area:
            out.append(c)
    return out


def drawn(read: list[dict], cands: list[dict] | None, area: float) -> list[dict]:
    """Without the words that stand on a thing Windows lists."""
    over, out = covering(cands, area), []
    for p in read:
        part: list[tuple] = []
        for w in (*p["words"], None):
            if w is not None and not any(c["x"] <= w[1] + w[3] / 2 < c["x"] + c["w"] and c["y"] <= w[2] + w[4] / 2 < c["y"] + c["h"] for c in over):
                part.append(w)
            elif part:
                out.append(_piece(part))
                part = []
    return [p for p in out if key(p["title"])]


# ------------------------------------------------------------------ is there anything to read?

def bare(gray: np.ndarray, cands: list[dict] | None, rect) -> tuple[int, float]:
    """(cells with something drawn where Windows lists nothing, their share of all cells with something drawn)."""
    x0, y0, w, h = rect
    part = gray[y0:y0 + h, x0:x0 + w]
    rows, cols = part.shape[0] // CELL, part.shape[1] // CELL
    if rows < 2 or cols < 2:
        return 0, 0.0
    cells = part[:rows * CELL, :cols * CELL].reshape(rows, CELL, cols, CELL)
    ink = cells.max(axis=(1, 3)).astype(int) - cells.min(axis=(1, 3)) > INK
    free = np.ones((rows, cols), bool)
    for c in covering(cands, w * h):
        a, b = max(0, int((c["y"] - y0) // CELL)), max(0, int((c["x"] - x0) // CELL))
        free[a:max(0, int((c["y"] + c["h"] - y0 - 1) // CELL) + 1), b:max(0, int((c["x"] + c["w"] - x0 - 1) // CELL) + 1)] = False
    # the title and the three buttons of the window: Windows lists the buttons, and the title is told anyway
    free[:max(1, 32 // CELL)] = False
    n = int((ink & free).sum())
    return n, n / max(1, int(ink.sum()))


# ------------------------------------------------------------------ which words are meant

def _junk(text: str, first: bool) -> bool:
    """What OCR makes of the small icon before a label or the arrow after it: "Q Search", "\u20223 Files", "View v"."""
    k = key(text)
    return not k or len(k) == 1 and (first or k in "v7") or first and len(k) <= 2 and not text.isalnum()


def _own(p: dict) -> set[str]:
    words = [w[0] for w in p["words"]]
    out = {key("".join(words))}
    if len(words) > 1 and _junk(words[0], True):
        out.add(key("".join(words[1:])))
        if len(words) > 2 and _junk(words[-1], False):
            out.add(key("".join(words[1:-1])))
    if len(words) > 1 and _junk(words[-1], False):
        out.add(key("".join(words[:-1])))
    return out - {""}


def _nearly(a: str, b: str) -> bool:
    """One letter was read wrong or not at all. Never a digit: "Layer 1" is not "Layer 2"."""
    if min(len(a), len(b)) < 7 or abs(len(a) - len(b)) > 1 or re.sub(r"\D", "", a) != re.sub(r"\D", "", b):
        return False
    i = next((i for i, (p, q) in enumerate(zip(a, b)) if p != q), min(len(a), len(b)))
    return a[i + (len(a) >= len(b)):] == b[i + (len(b) >= len(a)):]


def wanted(target: str) -> list[str]:
    """The ways this target can be written on the screen. []: not looked for (a sign, one letter, an icon)."""
    t = " ".join(target.split())
    if m := _LISTED.match(t):
        t = m[1]
    if re.search(r"\b(?:icon|logo|symbol)\b", t, re.I):
        return []
    ways = [t, re.sub(r"\s*\([^()]*\)$", "", t)]
    ways += [_KIND.sub("", w) for w in ways]
    return [k for k in dict.fromkeys(map(key, ways)) if len(k) >= 2]


def pick(target: str, read: list[dict]) -> tuple[dict | None, int]:
    """(the only label that says just this, how many do)."""
    for want in wanted(target):
        hits = [p for p in read if want in _own(p)]
        if hits:
            return (hits[0], 1) if len(hits) == 1 else (None, len(hits))
    for want in wanted(target):
        hits = [p for p in read if any(_nearly(want, k) for k in _own(p))]
        if hits:
            return (hits[0], 1) if len(hits) == 1 else (None, len(hits))
    return None, 0


def above(a: np.ndarray, p: dict) -> tuple[int, int] | None:
    """The middle of the drawn thing this label is the caption of: "shed" under a blue box in a plan. The words themselves can
    neither be clicked nor dragged there (2026-12-23). None: nothing of that kind stands right above it. Pure."""
    x, y, w, h = (int(p[k]) for k in ("x", "y", "w", "h"))
    high, wide = a.shape[:2]
    cx, h = x + w // 2, max(6, h)
    ring = [a[j, i] for j in range(max(0, y - 1), min(high, y + h + 1), 2) for i in (x - 3, x + w + 3) if 0 <= i < wide]
    ring += [a[y + h + 2, i] for i in range(max(0, x), min(wide, x + w), 3) if y + h + 2 < high]
    if not ring or not 0 <= cx < wide:
        return None
    ground = np.median(np.array(ring), axis=0)
    bare = lambda row: np.abs(row.astype(int) - ground).max(axis=-1) <= 18  # noqa: E731

    def run(line, start, step, far):
        """(where the drawing starts, how long it is) along a line; it ends at two empty pixels in a row."""
        i, n = start, 0
        while 0 <= i < len(line) and n < far and not (line[i] and (not 0 <= i + step < len(line) or line[i + step])):
            i, n = i + step, n + 1
        return i, n, 0 <= i < len(line) and n < far

    column, at = bare(a[:, cx]), y - 2
    while at > 0 and y - at <= 2.5 * h:
        if column[at]:
            at -= 1
            continue
        end, tall, closed = run(column, at, -1, 40 * h)
        if tall <= 3 and closed:  # the dashes around what is selected
            at = end
            continue
        if not closed or tall < 1.6 * h:
            return None
        row = bare(a[at - tall // 2])
        (left, nl, ok), (right, nr, okay) = run(row, cx, -1, 40 * h), run(row, cx, 1, 40 * h)
        mid = (left + right) // 2
        if ok and okay and nl + nr >= 1.6 * h and (abs(mid - cx) <= 0.35 * (nl + nr) or abs(left - x) <= h):
            return mid, at - tall // 2
        return None
    return None


def in_row(target: str, read: list[dict]) -> dict | None:
    """"On the shelf next to 26-0163", "Status of 26-0163": what stands in the row of these words, all of it only drawn. The words of
    the row have to be there once, letter for letter. 2026-12-23: a browser's find bar had the keyboard, Windows listed the bar
    and nothing of the page, and a row in the middle of the screen was "not on the screen now", eight times."""
    from . import beside

    return beside.pick(target, [{**p, "role": "text"} for p in read])


def says(read: list[dict], words: str) -> bool:
    """These words are written somewhere, in a longer line too: for `wait for`."""
    want = key(words)
    return len(want) >= 2 and any(want in key(p["title"]) for p in read)


def told(read: list[dict]) -> str:
    """One entry for the planner's list."""
    seen: dict[str, int] = {}
    for p in sorted(read, key=lambda p: (round(p["y"] / 12), p["x"])):
        words = [w[0] for w in p["words"]]
        if len(words) > 1 and _junk(words[0], True):
            words = words[1:]
        said = " ".join(re.sub(r"<<<|>>>|[\"\u201c\u201d|']", "", " ".join(words)).split())
        if len(key(said)) >= 2:
            said = said if len(said) <= LONG else said[:LONG].rsplit(" ", 1)[0] + "\u2026"
            seen[said] = seen.get(said, 0) + 1
    if not seen:
        return ""
    names = [s if n == 1 else f"{s} x{n}" for s, n in list(seen.items())[:TOLD]]
    return ("words that are only drawn in the picture, not controls (click @\"these words\" works when they stand there once): "
            + " | ".join(names) + (f" | and {len(seen) - TOLD} more" if len(seen) > TOLD else ""))


# ------------------------------------------------------------------ in a task

def _can(agent) -> bool:
    s = getattr(agent, "s", None)
    return on() and "capture.text" in (getattr(s, "capabilities", None) or ()) and hasattr(s, "capture_words")


async def read(agent, frame, cands: list[dict] | None, *, share: float = 0.0) -> list[dict]:
    """The labels that are only drawn in the window in front. Asked once for each picture, and only when enough is drawn there
    where Windows lists nothing: `share` of all that is drawn. Without Windows' list it is not known what is a control and
    what a password field: then nothing is read."""
    from . import sight
    from .shapes import _gray

    if frame is None or cands is None or not _can(agent):
        return []
    try:
        where = sight.place(frame, getattr(agent.s, "displays", None) or {})
        rect = sight.in_frame(where[1], where[0], frame) if where and where[1] else (0, 0, frame.width, frame.height)
        cells, part = await asyncio.to_thread(lambda: bare(_gray(frame), cands, rect))
        if cells < ENOUGH or part < share:
            return []
        kept = getattr(agent, "_pictured", None)
        if kept is None or kept[0] is not frame:
            t0 = time.perf_counter()
            lines = await agent.s.capture_words(frame, rect, WAIT_S)
            kept = agent._pictured = frame, pieces(lines), lines is not None
            if isinstance(getattr(agent, "trace", None), list):
                agent.trace.append({"t": "words in the picture", "labels": len(kept[1]), "answered": kept[2], "ms": round((time.perf_counter() - t0) * 1000)})
        return drawn(kept[1], cands, rect[2] * rect[3])
    except Exception:  # noqa: BLE001 - only ever a help
        return []


async def line(agent, frame, cands: list[dict] | None) -> str:
    """The entry for the planner's list, where Windows lists little of the window."""
    return told(await read(agent, frame, cands, share=LITTLE))


async def find(agent, target: str):
    """A label that is only drawn, written just so and there once. None: Windows lists such a thing, or there is none or several."""
    from . import rows
    from .resolve import Found, mac_roles, match_ax

    r = agent.resolver
    if not _can(agent) or not wanted(target) or getattr(r, "ax_query", None) is None:
        return None
    t0, ring = time.perf_counter(), agent.s.ring
    kept = getattr(r, "_take_prefetched", lambda: None)()
    frame, changes = ring.newest(), getattr(ring, "changes", 0)
    try:
        cands = kept[0] if kept else await r.ax_query()
    except Exception:  # noqa: BLE001
        return None
    if hasattr(r, "prefetch"):
        r.prefetch(cands if kept or getattr(ring, "changes", 0) == changes else None, source=frame)  # for whoever looks next
    if cands is None or match_ax(target, mac_roles(rows.clean(cands))):
        return None
    labels = await read(agent, frame, cands)
    hit, many = pick(target, labels)
    if hit is None and not many and (hit := in_row(target, labels)) is not None:
        return Found(int(hit["x"] + hit["w"] / 2), int(hit["y"] + hit["h"] / 2), target, "words", (time.perf_counter() - t0) * 1000, 1.0, "", source=frame, shows=hit["title"])
    if hit is None:
        return None
    x, y = int(hit["x"] + hit["w"] / 2), int(hit["y"] + hit["h"] / 2)
    try:
        with Image.open(BytesIO(frame.jpeg)) as im:
            x, y = await asyncio.to_thread(above, np.asarray(im.convert("RGB")), hit) or (x, y)
    except Exception:  # noqa: BLE001 - then the words themselves
        pass
    return Found(x, y, target, "words", (time.perf_counter() - t0) * 1000, 1.0, "", source=frame, shows=hit["title"])


async def shown(agent, words: str, cands: list[dict] | None) -> bool:
    """These words are drawn in the window now: for `wait for` and `scroll to`."""
    return says(await read(agent, agent.s.ring.newest(), cands), words) if _can(agent) else False


async def fresh(agent, words: str, cands: list[dict] | None, part) -> dict | None:
    """The label in this part of the picture, the one that has changed: for `next click`."""
    if part is None or not _can(agent):
        return None
    inside = [p for p in await read(agent, agent.s.ring.newest(), cands) if part[0] <= p["x"] + p["w"] / 2 < part[2] and part[1] <= p["y"] + p["h"] / 2 < part[3]]
    hit, _ = pick(words, inside)
    return {**{k: hit[k] for k in ("x", "y", "w", "h")}, "role": "", "via": "words", "shows": hit["title"]} if hit else None


async def page(agent, whole: str, cands: list[dict] | None) -> str:
    """The text of a window for `read`, with what is only drawn in it when Windows gives little."""
    from .ahead import UNREADABLE

    none = whole.startswith(UNREADABLE) or not whole.strip()
    if not none and len(whole) > 400:
        return whole
    got = sorted(await read(agent, agent.s.ring.newest(), cands, share=0.0 if none else LITTLE), key=lambda p: (round(p["y"] / 12), p["x"]))
    if not got:
        return whole
    said = "Words that are only drawn in the picture of this window (read by their look, a letter may be wrong):\n" + "\n".join(p["title"] for p in got[:200])
    return said if none else f"{whole}\n\n{said}"
