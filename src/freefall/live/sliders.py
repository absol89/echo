"""Echo: `drag @"the third slider handle" until 11`.

2026-12-22: three sliders without a name in Windows' list. The click model was asked for the handle before every drag
(1.8 s each), the handle stood at the end of its bar, four drags of 24 pixels changed nothing and Echo gave up. Here the
handle is found once, in the picture: a small box on a thin straight bar. One click on it gives it the keyboard, one arrow
key shows which number goes with it and by how much, the rest is sent in one go. Only what ignores the keys is dragged.
Every click, key and drag is an ordinary line through `_run_lines` and its gates."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, replace

from PIL import Image, ImageChops

from . import surface
from .results import quoted

_NTH = {w: i for i, ws in enumerate(("first 1st top", "second 2nd", "third 3rd", "fourth 4th", "fifth 5th", "sixth 6th", "seventh 7th", "eighth 8th")) for w in ws.split()}
_NTH |= {"last": -1, "bottom": -1}
_KIND = r"\b(?:slider|handle|knob|thumb|grip)s?\b"
_ORDER = re.compile(rf"^(?:the\s+)?({'|'.join(_NTH)})\s+(?:\w+\s+){{0,2}}?(?:slider|handle|knob|thumb|grip)\b(?:['\u2019]?s?\s+(?:slider|handle|knob|thumb|grip))?$", re.I)
_NUMBERED = re.compile(r"^(?:the\s+)?(?:slider|handle|knob)\s+(?:no\.?\s*|number\s+|#\s*)?([1-8])(?:\s+(?:handle|knob|thumb|grip))?$", re.I)  # "Slider 2"
_LONG, _THICK = 44, 18  # pixels: a bar is at least this long and at most this thick
_KEYS = 120  # more presses than this take longer than a drag
_RUN = re.compile(rb"\xff{8,}")
_TICKED = re.compile(rb"\xff+")


@dataclass(frozen=True)
class Track:
    """A bar with one handle on it, in frame pixels. `x`, `y`: the middle of the handle."""

    left: int
    top: int
    right: int
    bottom: int
    x: int
    y: int
    level: bool = True  # lies flat

    @property
    def long(self) -> int:
        return self.right - self.left if self.level else self.bottom - self.top

    def away(self, x: float, y: float) -> float:
        return max(self.left - x, x - self.right, 0) + max(self.top - y, y - self.bottom, 0)


def _bars(im: Image.Image) -> list[tuple[int, int, int, int]]:
    """What may be a thin straight bar that lies flat: left, right, first and last row. The thickest first: with a frame
    round the bar (it has the keyboard) the bar itself comes after the frame."""
    w, h = im.size
    edge = ImageChops.difference(im.crop((0, 1, w, h)), im.crop((0, 0, w, h - 1))).point(lambda v: 255 if v > 12 else 0).tobytes()
    lines = []
    for y in range(h - 1):
        here = [(m.start() - y * w, m.end() - y * w) for m in _RUN.finditer(edge, y * w, (y + 1) * w)]
        for i, (a, b) in enumerate(here):
            if b - a < 16 and i:  # a bar starts with a piece of itself, or with its handle
                continue
            sure, ends = b - a, [(b, b - a)]
            for c, d in here[i + 1:]:
                if c - b > 44:
                    break
                b, sure = d, sure + d - c  # the handle interrupts it, or it is something else beside it: both are tried
                ends.append((b, sure))
            lines += [(a, b, y) for b, sure in ends[:1] + ends[1:][-3:] if b - a >= _LONG and sure >= .55 * (b - a)]
    out = []
    for i, (a, b, y) in enumerate(lines[:900]):
        for c, d, z in lines[i + 1:900]:
            if z - y > _THICK:
                break
            # a handle at one end belongs to one of the two edges only
            if z > y and max(abs(a - c), abs(b - d)) <= (30 if min(abs(a - c), abs(b - d)) <= 5 else 16) and min(b, d) - max(a, c) >= _LONG:
                out.append((max(a, c), min(b, d), y, z))
    return sorted(set(out), key=lambda bar: (bar[2] - bar[3], bar[0] - bar[1], bar))


def _handle(im: Image.Image, bar) -> tuple[int, int] | None:
    """Where the one thing stands that sticks out of the bar above and below. A frame round a bar that has the keyboard
    crosses the same rows at both ends: first without those."""
    return _sticks_out(im, bar, True) or _sticks_out(im, bar, False)


def _sticks_out(im: Image.Image, bar, framed: bool) -> tuple[int, int] | None:
    a, b, y1, y2 = bar
    x0, x1 = max(0, a - 22), min(im.width, b + 22)
    both = []
    for y in (y1 - 1, y2 + 2):
        if not 0 <= y < im.height:
            return None
        row = im.crop((x0, y, x1, y + 1))
        paper = sorted(im.crop((a, y, b, y + 1)).tobytes())[(b - a) // 2]
        runs: list[list[int]] = []
        for m in _TICKED.finditer(row.point(lambda v: 255 if abs(v - paper) > 14 else 0).tobytes()):
            if m.start() == 0 or m.end() == x1 - x0 or x0 + m.start() >= b + 14 or x0 + m.end() <= a - 14:  # not on the bar: a frame or a panel beside it
                continue
            if framed and m.end() - m.start() <= 4 and min(abs(x0 + m.start() - a), abs(x0 + m.start() - b)) <= 8:
                continue
            if runs and m.end() - runs[-1][0] <= 44:
                runs[-1][1] = m.end()
            else:
                runs.append([m.start(), m.end()])
        both.append([r for r in runs if r[1] - r[0] >= 4 and x0 + r[0] <= b + 6 and x0 + r[1] >= a - 6])  # at an end most of it lies past the bar
    if len(both[0]) != 1 or len(both[1]) != 1:
        return None
    (a1, b1), (a2, b2) = both[0][0], both[1][0]
    if max(b1 - a1, b2 - a2) > 44 or abs(a1 + b1 - a2 - b2) > 8:
        return None
    return x0 + round((a1 + b1 + a2 + b2) / 4), (y1 + y2 + 1) // 2


def tracks(im: Image.Image | None) -> list[Track]:
    """Every slider in the picture, from top to bottom, those side by side from left to right."""
    if im is None:
        return []
    turned = im.transpose(Image.Transpose.TRANSPOSE)
    out: list[Track] = []
    for level, view in ((True, im), (False, turned)):
        for a, b, y1, y2 in _bars(view):
            if at := _handle(view, (a, b, y1, y2)):
                t = Track(a, y1, b, y2, *at) if level else Track(y1, a, y2, b, at[1], at[0], False)
                if not any(abs(t.x - u.x) + abs(t.y - u.y) <= _THICK for u in out):
                    out.append(t)
    out.sort(key=lambda t: t.top)
    rows: list[list[Track]] = []
    for t in out:
        if rows and min(t.bottom, rows[-1][0].bottom) - max(t.top, rows[-1][0].top) > min(t.bottom - t.top, rows[-1][0].bottom - rows[-1][0].top) / 2:
            rows[-1].append(t)
        else:
            rows.append([t])
    return [t for row in rows for t in sorted(row, key=lambda t: t.left)]


def front_box(agent, frame) -> tuple[int, int, int, int] | None:
    """The window in front, in the picture: a line in the program behind it was taken for the first slider and clicked
    (2026-12-22). None: not known."""
    from . import sight

    where = sight.place(frame, getattr(agent.s, "displays", None) or {}) if frame else None
    if not where or not where[1]:
        return None
    x, y, w, h = sight.in_frame(where[1], where[0], frame)
    return x, y, x + w, y + h


def page_box(agent, box, cands) -> tuple[int, int, int, int] | None:
    """Only the web page in a browser's window: "Slider 1" was taken for a line in the row of tabs, and dragging there moved
    the whole window away (2026-12-23)."""
    from .skills import BROWSERS

    if str(getattr(agent, "_app", lambda: "")() or "").lower() not in BROWSERS:
        return box
    pages = [c for c in cands or [] if (c.get("win_role") or c.get("role")) in ("document", "AXWebArea") and c.get("w", 0) > 200 and c.get("h", 0) > 100]
    if not pages:
        return box
    d = max(pages, key=lambda c: c["w"] * c["h"])
    x0, y0, x1, y1 = box or (d["x"], d["y"], d["x"] + d["w"], d["y"] + d["h"])
    inner = max(x0, int(d["x"])), max(y0, int(d["y"])), min(x1, int(d["x"] + d["w"])), min(y1, int(d["y"] + d["h"]))
    return inner if inner[2] - inner[0] > 100 and inner[3] - inner[1] > 60 else box


def tracks_in(im: Image.Image | None, box: tuple[int, int, int, int] | None) -> list[Track]:
    if im is None or box is None:
        return tracks(im)
    dx, dy = box[:2]
    return [replace(t, left=t.left + dx, right=t.right + dx, x=t.x + dx, top=t.top + dy, bottom=t.bottom + dy, y=t.y + dy) for t in tracks(im.crop(box))]


def pick(name: str, found: list[Track], at=None) -> Track | None:
    """The slider this name means: by its number in the row of them, as the only one, or the one at the place that was found."""
    if m := _ORDER.match(name.strip()):
        n = _NTH[m[1].lower()]
        return found[n] if -len(found) <= n < len(found) else None
    if at is None and (m := _NUMBERED.match(name.strip())):
        return found[int(m[1]) - 1] if int(m[1]) <= len(found) else None
    if at is not None:
        near = min(found, key=lambda t: t.away(*at), default=None)
        return near if near and near.away(*at) <= 30 else None
    return found[0] if len(found) == 1 and re.search(_KIND, name, re.I) else None


class Slider:
    def __init__(self, agent, name: str, goal: float, way: str | None):
        self.agent, self.name, self.goal, self.way = agent, name, goal, way
        self.asked = f"drag {name} until {goal:g}"
        self.done: list[str] = []
        self.cands: list[dict] = []
        self.found: list[Track] = []
        self.before: tuple[list, list] = [], []  # what was listed and seen before the last act
        self.track: Track | None = None
        self.at = self.hit = self.shown = self.value = None
        self.ends = None

    # -------------------------------------------------------------- looking

    async def look(self) -> None:
        """A fresh look: what Windows lists, and where the handle is now (the page may have shifted)."""
        from .drags import _look

        was, self.cands = self.cands, await _look(self.agent)
        if not self.cands:
            self.cands = was
        await self.see()

    async def see(self) -> None:
        frame = self.agent.s.ring.newest()
        im = await asyncio.to_thread(surface.gray, frame) if frame else None
        was, self.found = self.found, await asyncio.to_thread(tracks_in, im, page_box(self.agent, front_box(self.agent, frame), self.cands))
        if old := self.track:
            def off(t):  # across the bar: along it the handle hides a piece of an end
                return abs(t.y - old.y) if old.level else abs(t.x - old.x)

            same = [t for t in self.found if t.level == old.level and abs(t.long - old.long) <= 40 and off(t) <= 8]
            if not same and old in was and len(was) == len(self.found):  # the whole page shifted
                same = [self.found[was.index(old)]]
            if same:
                self.track = min(same, key=off)
                self.at = self.track.x, self.track.y

    def all_seen(self) -> bool:
        """Is every slider that Windows or the numbers beside them speak of in the picture? "The third" needs all of them."""
        from .drags import _number, _role, _says

        listed = [c for c in self.cands if _role(c) == "slider" and max(c.get("w", 0), c.get("h", 0)) >= _LONG]  # not the grip of a split view
        near = [c for c in self.cands if _role(c) == "text" and _number(c) is not None and len(_says(c)) <= 5 and self.found
                and min(t.away(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2) for t in self.found) < 60]
        return len(self.found) >= max(len(listed), len(near))

    def beside(self) -> dict | None:
        """The number that goes with our slider by its place: a first guess, the change of it decides."""
        from .drags import _TICKS, _number, _says

        def away(t, c):
            return t.away(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2)

        near = [c for c in self.cands if "x" in c and _number(c) is not None and len(_says(c)) <= 24 and not _TICKS.search(_says(c)) and min(away(t, c) for t in self.found) < 160]
        if len(near) == len(self.found):  # one each: in the same order, for a number that stands between two of them
            flat = all(t.level for t in self.found)
            return sorted(near, key=lambda c: c["y"] if flat else c["x"])[self.found.index(self.track)]
        return min(near, key=lambda c: away(self.track, c), default=None)

    def news(self) -> tuple[list, list]:
        """The numbers that became others: (ours, []), or ([], those) when it was another handle that moved."""
        from .drags import _number, changed

        x, y = self.at or (0, 0)
        was, stood = self.before
        hits = [(c, d) for c, d in changed(was, self.cands, x, y) if None not in (_number(c), _number(d)) and _number(c) != _number(d)]
        went = [u for t, u in zip(stood, self.found) if abs(t.x - u.x) + abs(t.y - u.y) > 1] if len(stood) == len(self.found) else []
        return ([], hits) if went and self.track and self.track not in went else (hits, [])

    def take(self, hits) -> float:
        """Our number is this one now. By how much it changed."""
        from .drags import _number

        self.shown, self.value = hits[0][1], _number(hits[0][1])
        return self.value - _number(hits[0][0])

    async def read(self, want: float | None = None) -> float | None:
        """Our number, once it has changed (or is the wanted one)."""
        from .drags import _number, _pairs

        for wait in (0, 0.12, 0.2):
            await asyncio.sleep(wait)
            await self.look()
            same = next((d for c, d in _pairs([self.shown], self.cands) if _number(d) is not None), None)
            if same is not None and (_number(same) != self.value if want is None else _number(same) == want):
                break
        if same is None:
            return None
        self.shown, self.value = same, _number(same)
        return self.value

    # -------------------------------------------------------------- acting

    def ref(self) -> str:
        from .pending import foreground
        from .resolve import Found

        a = self.agent
        return "@" + a._ref(Found(*self.at, "", "drag", 0, source=a.s.ring.newest(), job_id=a.job_id, foreground=foreground(a.s)))

    async def act(self, verb: str, rest: str = "") -> dict:
        self.before = self.cands, self.found
        for again in (False, True):
            at = self.ref() if self.at else self.name
            res = await self.agent._run_lines([f"{verb} {at} {rest}".strip()])
            if res.get("ok") or again or res.get("error") != "Live target changed":
                break
            await asyncio.sleep(0.2)  # the page shifted: nothing was sent
            await self.see()
        self.done += res.get("done") or []
        m = re.match(r"drag (\d+) (\d+) (\d+) (\d+)", self.done[-1]) if verb == "drag" and res.get("ok") and res.get("done") else None
        self.ends = tuple(map(int, m.groups())) if m else None
        return res

    async def press(self, key: str, times: int = 1) -> dict:
        self.before = self.cands, self.found
        return await self.agent._run_lines([f"press {key}"] * times)

    def right(self) -> dict:
        from .drags import _says

        return {"ok": True, "done": [f"{self.asked} -> it says {quoted(_says(self.shown), 30)}"]}

    def stop(self, said: str) -> dict:
        return {"ok": True, "done": [f"{self.asked} -> {said}"], "replan": True, "replan_note": said}

    # -------------------------------------------------------------- the whole of it

    async def find(self) -> dict | None:
        """The handle, once. None when it is found, else what to answer."""
        a = self.agent
        await self.look()
        if not self.cands:
            await self.look()  # Windows' list came too late
        plain = self.name[2:-1] if self.name.startswith('@"') else None
        listed = plain and any(str(c.get(k) or "").strip().lower() == plain.strip().lower() for c in self.cands for k in ("title", "label"))
        self.track = pick(plain, self.found) if plain and not listed and self.all_seen() else None
        if self.track is None and plain is not None and hasattr(a, "_find"):
            self.hit = await a._find(plain)
            if self.hit is None:
                seen = a.resolver.visible_labels()
                return {"ok": False, "done": [], "error": f"could not find {plain!r} on screen" + (f"; visible: {'; '.join(seen)}" if seen else "")}
            if why := a._gone(plain, self.hit):
                return {"ok": False, "done": [], "error": why}
        elif plain is None:
            self.hit = a.refs.get(self.name[1:])
            if self.hit is None:
                return {"ok": False, "done": [], "error": f"unknown ref {self.name[1:]}"}
        if self.hit is not None:
            self.track, self.at = pick(plain or "", self.found, (self.hit.x, self.hit.y)), (self.hit.x, self.hit.y)
        if self.track:
            self.at = self.track.x, self.track.y
        return None

    async def by_keys(self) -> dict | None:
        """Arrow keys. None: they do nothing here, or go somewhere else."""
        from .drags import _number

        self.shown = self.beside()
        self.value = _number(self.shown) if self.shown else None
        res = await self.act("click")
        if not res.get("ok"):
            return {**res, "done": self.done}
        await self.look()
        if hits := self.news()[0]:
            self.take(hits)
        more, less = ("right", "left") if self.track.level else ("up", "down")
        key = less if self.value is not None and self.goal < self.value else more
        step = 0.0
        for key in (key, less if key == more else more)[:2 if self.value in (None, self.goal) else 1]:
            res = await self.press(key)
            if not res.get("ok"):
                return {**res, "done": self.done}
            for wait in (0, 0.12, 0.2):
                await asyncio.sleep(wait)
                await self.look()
                ours, other = self.news()
                if ours or other:
                    break
            if ours:
                step = self.take(ours)
                break
            if other:  # the keys go to another slider: put it back
                await self.press(less if key == more else more)
                await self.look()
                return None
        if not step:
            return None
        for _ in range(4):
            if self.value == self.goal:
                return self.right()
            n = round((self.goal - self.value) / step)
            if not n or abs(n) > _KEYS:
                return None if n else self.near()
            res = await self.press(key if n > 0 else (less if key == more else more), abs(n))
            if not res.get("ok"):
                return {**res, "done": self.done}
            old = self.value
            if await self.read(self.goal) is None:
                return self.stop("the number beside it can no longer be read: look at the screen")
            if self.value == old:
                break
        return self.near() if self.value != self.goal else self.right()

    def near(self) -> dict:
        from .drags import _says

        return self.stop(f"it says {quoted(_says(self.shown), 30)}, {self.goal:g} could not be hit exactly")

    def probes(self) -> list[tuple[str, int]]:
        """Which way and how far to pull to see something change: at the end of its bar a handle goes only one way."""
        if self.way:
            return [(self.way, 24), (self.way, 60), (self.way, 120)]
        t = self.track
        if t is None:
            return [("right", 24), ("left", 24), ("right", 60), ("left", 60), ("up", 60), ("down", 60)]
        more, less = ("right", "left") if t.level else ("up", "down")
        part = ((t.x - t.left) if t.level else (t.bottom - t.y)) / max(1, t.long)
        ways = [less] if part > .93 else [more] if part < .07 else [more, less]
        if len(ways) > 1 and self.value is not None:
            ways = ways if self.goal > self.value else ways[::-1]
        unit = self.unit()
        return [(w, round(far)) for w in ways for far in (24, 60, max(80, t.long / 3 / unit))]

    def unit(self) -> float:
        from .drags import per_px

        return per_px(self.agent, self.agent.s.ring.newest())

    async def by_drags(self, tries: int) -> dict:
        from .drags import WAYS, words

        went = None
        for way, far in self.probes():
            sx, sy = WAYS[way]
            res = await self.act("drag", words(sx * far, sy * far))
            if not res.get("ok") or res.get("replan"):
                return {**res, "done": self.done}
            if self.ends is None:
                return self.stop("the drag could not be measured")
            self.at = self.ends[:2]
            await self.look()
            ours, _ = self.news()
            if ours:
                went = self.take(ours)
                break
        if went is None:
            return self.stop('no number near it changed. Look what the drag did, then use drag @"..." right 40 (or left, up, down)')
        home, sx, sy = self.ends[:2], abs(sx), abs(sy)
        along = (self.ends[2] - self.ends[0]) * sx + (self.ends[3] - self.ends[1]) * sy
        if self.track is None:
            self.at = self.ends[2:]
        for _ in range(tries):
            if self.value == self.goal:
                return self.right()
            px = round((self.goal - self.value) * along / went / self.unit())
            if not px:
                break
            old = self.value
            res = await self.act("drag", words(px * sx, px * sy))
            if not res.get("ok"):
                return {**res, "done": self.done}
            if self.ends is None or await self.read() is None:
                return self.stop("the number beside it can no longer be read: look at the screen")
            if self.value == old:
                if self.at == home or self.track:
                    break
                self.at = home  # a number that is dragged stays where it is
                continue
            moved = (self.ends[2] - self.ends[0]) * sx + (self.ends[3] - self.ends[1]) * sy
            if moved:  # always the newest measure: a first press on a slider's bar jumps, and says nothing about its scale
                went, along = self.value - old, moved
            if self.track is None and self.at != home:
                self.at = self.ends[2:]
        if self.value != self.goal:  # finer than a pixel
            more, less = ("right", "left") if sx else ("up", "down")
            key, old = more if self.goal > self.value else less, self.value
            res = await self.press(key)
            if res.get("ok") and await self.read() is not None and (step := self.value - old) and (self.goal - self.value) / step >= 0:
                n = round((self.goal - self.value) / step)
                if 0 < n <= 30 and abs(n * step - (self.goal - self.value)) < 1e-6 and (await self.press(key, n)).get("ok"):
                    await self.read(self.goal)
        return self.right() if self.value == self.goal else self.near()

    async def run(self, tries: int) -> dict:
        if (res := await self.find()) is not None:
            return res
        if self.track:  # only where a slider is seen: a click may open a number for typing
            if (res := await self.by_keys()) is not None:
                return res
        return await self.by_drags(tries)


async def until(agent, name: str, goal: float, way: str | None, tries: int) -> dict:
    return await Slider(agent, name, goal, way).run(tries)
