"""Echo: did a step achieve anything, and is Echo going round in circles?

2026-12-22, a game on a page with a running timer: five dead clicks were told as `ok New on screen: "45 / 65sec"`, two of
them, asked for in other words, landed on the very same pixel, and ten drags came back as a bare "ok".

Three small things, all from pictures and lists Echo has anyway:
- what changes while Echo does nothing (timers, videos, spinners, a caret) is learned from the frames that come in while the
  planner thinks, and is then no sign that a click worked;
- each click and drag is kept with the place it really landed on, so a repeat is known by its place and effect, not its words;
- what was measured is told, never more: "nothing changed near it" is only said when the place itself was compared."""

from __future__ import annotations

import asyncio
import re
from collections import deque
from io import BytesIO
from statistics import median

from PIL import Image, ImageChops, ImageFilter

from ..commands import Command, parse_line
from ..elements import _clean_text
from .results import quoted

CELL = 8  # a square of the quarter size picture (32 screen pixels)
NOISE = 20  # luminance steps that are only JPEG (as in agent.pointer_effect)
QUIET_S = 0.6  # after an input its own effect may still be coming: frames before that are not "nothing done"
SAME = 12 / 1280  # two clicks this near (share of the picture's width) are the same place
KEPT = 12
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_NO_PLACE = {"window", "document", "pane", "group", "list", "table", "tree", "toolbar", "titlebar", "menubar", "tabgroup", "webarea"}


def _gray(frame) -> Image.Image | None:
    try:
        with Image.open(BytesIO(frame.jpeg)) as im:
            im.draft("L", (frame.width // 4, frame.height // 4))
            return im.convert("L")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _cells(mask: Image.Image) -> list[int]:
    return [i for i, v in enumerate(mask.reduce(CELL).tobytes()) if v]


def _count(diff: Image.Image) -> int:
    return sum(diff.histogram()[NOISE:])


def shape(text: str) -> str:
    """The text without its numbers: "56 / 65sec" and "55 / 65sec" are one text that counts."""
    return _NUMBER.sub("#", text)


def _value(number: str) -> float:
    """12:31 in seconds (or minutes), anything else as it is."""
    out = 0.0
    for part in number.replace(",", ".").split(":"):
        out = out * 60 + float(part if part.count(".") < 2 else part.replace(".", ""))
    return out


def keeps_time(old: str, new: str, seconds: float) -> bool:
    """Did just one number move, and as far as a clock would have in that time? One step says nothing: a counter moves by one."""
    a, b = _NUMBER.findall(old), _NUMBER.findall(new)
    moved = [(x, y) for x, y in zip(a, b) if x != y]
    if shape(old) != shape(new) or len(moved) != 1 or seconds <= 0:
        return False
    by = abs(_value(moved[0][1]) - _value(moved[0][0]))
    return by >= 2 and abs(by - seconds) <= 1.5 + seconds * 0.15


def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def landed(cands, x: int, y: int, width: int, height: int) -> str:
    """What is at that place by Windows' list, in the words the planner reads there: `on button "Save"`,
    `just below image "Map"`. "" when nothing named is near."""
    near = None
    for c in cands or []:
        name = _clean_text(c.get("title") or c.get("label"))
        try:
            cx, cy, w, h = (int(c[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            continue
        if not name or w <= 0 or h <= 0 or _role(c).lower().removeprefix("ax") in _NO_PLACE or w * h > width * height * 0.25:
            continue
        dx, dy = max(cx - x, 0, x - (cx + w - 1)), max(cy - y, 0, y - (cy + h - 1))
        key = (dx * dx + dy * dy, w * h)
        if near is None or key < near[0]:
            side = "right of" if x >= cx + w else "left of"
            near = key, "on" if not dx and not dy else (("just below" if y > cy else "just above") if dy >= dx else side), c, name
    if near is None or near[0][0] > (width * 0.05) ** 2:
        return ""
    return f"{near[1]} {_role(near[2])} {quoted(near[3], 40)}"


class Try:
    """One line that ran: what was asked, where it went, and what came of it."""

    __slots__ = ("asked", "kind", "points", "scale", "effect", "where", "before", "after", "box", "ends", "step", "guessed", "near")

    def __init__(self, asked, kind, points=(), scale=1280, effect="unknown", before=None, step=0):
        self.asked, self.kind, self.points, self.scale, self.effect, self.before = asked, kind, tuple(points), scale, effect, before
        self.where, self.after, self.box, self.ends, self.step = "", None, None, (True, True), step
        self.guessed, self.near = False, True  # found by its look, not by a name Windows lists; something changed right there

    def same_place(self, other) -> bool:
        if self.kind != other.kind or len(self.points) != len(other.points) or self.scale != other.scale:
            return False
        if not self.points:
            return self.asked == other.asked
        r = self.scale * SAME
        return all(abs(a - c) <= r and abs(b - d) <= r for (a, b), (c, d) in zip(self.points, other.points))

    @property
    def fruitless(self) -> bool:
        return self.effect in ("dead", "by itself")

    def words(self) -> str:
        m = re.search(r'@?"([^"]*)"', self.asked)
        return quoted(m[1], 60) if m and self.kind != "drag" else self.asked[:90]


_MOVES_ON = re.compile(r"press\s+(?:left|right|up|down|page\s?up|page\s?down)$", re.I)
_LOOKS = re.compile(r"\s*(?:wait|read|remember|plan|check|note\.|screen\.|inspect|file\.(?:list|read|find)|web\.read|pc\.info)\b", re.I)


class Progress:
    def __init__(self):
        self.tries: deque[Try] = deque(maxlen=KEPT)
        self.step = 0
        self.said = ""  # what was added to the last note, to take it back
        self._harder = False
        self._told = 0
        self._forget()

    # ---------------------------------------------------- what changes by itself

    def _forget(self, page: str = "", size=None):
        self._page, self._size = page, size
        self._clock = 0.0  # seconds watched with nothing done
        self._ticks: dict[int, list[tuple[int, float]]] = {}  # square -> (which watch, when)
        self._watch = 0
        self._seen = 0  # the last frame that was looked at
        self._paced: set[str] = set()
        self._cache: dict[int, Image.Image] = {}

    def _look(self, frame) -> Image.Image | None:
        key = id(frame.jpeg)
        if key not in self._cache:
            if len(self._cache) > 9:
                self._cache.clear()
            self._cache[key] = (frame.jpeg, _gray(frame))  # the bytes too: an id is only unique while they live
        return self._cache[key][1]

    @staticmethod
    def idle(ring, since: float | None) -> list:
        """The frames that came in since the last input had shown its effect. Only references: free."""
        frames = ring.latest(16)
        if since is None:
            return frames
        k = next((i for i, f in enumerate(frames) if f.t > since + QUIET_S), len(frames))
        return frames[max(0, k - 1):]  # the one before is what was there when the watch began

    def watch(self, frames, now: float, page: str = "") -> None:
        """Learn what changed in `frames`, in which Echo did nothing. A page that is another one starts anew."""
        frames = [f for f in frames if f.seq >= self._seen]
        if not frames:
            return
        size = (frames[-1].width, frames[-1].height)
        page = shape(page)
        if size != self._size or page != self._page:
            self._forget(page, size)
        frames = [f for f in frames if (f.width, f.height) == size]
        start, last = self._clock, None
        self._watch += 1
        for f in frames:
            if last is not None and f.jpeg != last.jpeg:
                a, b = self._look(last), self._look(f)
                if a is not None and b is not None and a.size == b.size:
                    at = start + max(0.0, f.t - frames[0].t)
                    for i in _cells(ImageChops.difference(a, b).point(lambda v: 255 if v >= NOISE else 0)):
                        self._ticks.setdefault(i, []).append((self._watch, at))
            last = f
        self._clock = start + min(30.0, max(0.0, now - frames[0].t))
        self._seen = frames[-1].seq
        self._ticks = {i: kept for i, t in self._ticks.items() if (kept := [x for x in t if self._clock - x[1] <= 60][-8:])}

    def _going(self) -> list[int]:
        """The squares that still change: twice or more in one watch, and not quiet for longer than their own beat. A page
        that was loading and stopped is not one of them, nor one that is slow to show each result (once in each watch)."""
        out = []
        for i, t in self._ticks.items():
            beats = [b - a for (n, a), (m, b) in zip(t, t[1:]) if n == m]
            if beats and self._clock - t[-1][1] <= 0.3 + 2.5 * median(beats):
                out.append(i)
        return out

    def _mask(self, size) -> Image.Image | None:
        """White where it changes by itself, and one square around."""
        going = self._going()
        if not going:
            return None
        w, h = -(-size[0] // CELL), -(-size[1] // CELL)
        cells = bytearray(w * h)
        for i in going:
            if i < len(cells):
                cells[i] = 255
        small = Image.frombytes("L", (w, h), bytes(cells)).filter(ImageFilter.MaxFilter(3))
        return small.resize((w * CELL, h * CELL), Image.Resampling.NEAREST).crop((0, 0, *size))

    def goes_by_itself(self, c: dict) -> bool:
        """Is this element's place one that keeps changing with nothing done?"""
        if not self._size or not self._ticks:
            return False
        going, w = set(self._going()), -(-(self._size[0] // 4) // CELL)
        try:
            x0, y0, x1, y1 = (int(v) // 4 // CELL for v in (c["x"], c["y"], c["x"] + c["w"] - 1, c["y"] + c["h"] - 1))
        except (KeyError, TypeError, ValueError):
            return False
        return any(y * w + x in going for y in range(y0, y1 + 1) for x in range(x0, x1 + 1))

    def by_itself(self, texts: list[str], was, now, seconds: float) -> set[str]:
        """Those of the new `texts` that would have come anyway: a number in a text that was there before, and that keeps
        time or whose place changes with nothing done. A counter that jumps against the clock is a result."""
        out = set()
        for t in texts:
            old = [o for c in was or [] if (o := _clean_text(c.get("title") or c.get("label"))) and o != t and shape(o) == shape(t)]
            if any(keeps_time(o, t, seconds) for o in old):
                self._paced.add(shape(t))
                out.add(t)
            elif any(self._small_step(o, t, seconds) for o in old) and (shape(t) in self._paced or any(
                    self.goes_by_itself(c) for c in now or [] if _clean_text(c.get("title") or c.get("label")) == t)):
                out.add(t)
        return out

    @staticmethod
    def _small_step(old: str, new: str, seconds: float) -> bool:
        """Not further than a clock goes in that time (a timer set back to 0 is a result)."""
        a, b = _NUMBER.findall(old), _NUMBER.findall(new)
        return len(a) == len(b) and all(abs(_value(y) - _value(x)) <= 2 + seconds * 1.2 for x, y in zip(a, b))

    # ---------------------------------------------------- what a click or drag did

    def ran(self, asked: str, resolved: str, before, after, effect: dict | None, guessed: bool = False) -> str:
        """Keep one line that ran. Returns "dead" (nothing changed), "by itself" (only what changes anyway did), "moved" or
        "unknown". Costs a picture comparison only when something moves by itself here, or for a drag."""
        if _LOOKS.match(asked):
            return "unknown"
        cmd = parse_line(resolved)
        a = cmd.args if isinstance(cmd, Command) else {}
        kind = cmd.verb if isinstance(cmd, Command) else "other"
        if kind == "drag":
            points = [(a["x1"], a["y1"]), (a["x2"], a["y2"])]
        elif "x" in a and "y" in a:
            points = [(a["x"], a["y"])]
        else:
            points = []
        if kind in ("click", "double"):
            kind = "click" if a.get("button", "left") == "left" else str(a["button"])
        t = Try(asked.strip(), kind, points, before.width if before is not None else 1280, before=before, step=self.step)
        t.after, t.guessed = after, guessed
        self.tries.append(t)
        if effect is None or not points:
            return t.effect
        t.effect = "moved" if effect.get("changed") else "dead"
        t.near = effect.get("near_point") is not False
        if t.effect == "moved" and after is not None and not any(map(effect.get, ("state", "text", "colour"))):
            self._measure(t, before, after)
        return t.effect

    async def look(self, waiting, idle, now: float, page: str):
        """The effect that is waited for, and meanwhile what the idle frames tell: they cost no time of their own."""
        learn = asyncio.create_task(asyncio.to_thread(self.watch, idle, now, page)) if len(idle) > 1 else self.watch(idle, now, page)
        effect = await waiting
        if learn is not None:
            await learn
        return effect

    def _measure(self, t: Try, before, after) -> None:
        going = bool(self._ticks) and self._going()
        if t.kind != "drag" and not going and (t.near or not t.guessed):
            return
        a, b = self._look(before), self._look(after)
        if a is None or b is None or a.size != b.size:
            return
        diff = ImageChops.difference(a, b)
        near = [diff.crop((x * a.width // before.width - 24, y * a.height // before.height - 24,
                           x * a.width // before.width + 25, y * a.height // before.height + 25)) for x, y in t.points]
        t.ends = tuple(_count(n) >= 4 for n in near) if len(near) == 2 else (True, True)
        if mask := self._mask(a.size) if going else None:
            diff.paste(0, mask=mask)
        if t.kind != "drag" and any(_count(n) >= 4 for n in near):
            return  # something changed at the place itself: maybe its own doing, so never called dead
        left = _count(diff)
        if left < 16 and not any(t.ends if len(near) == 2 else ()):
            t.effect = "by itself"
        elif (t.kind == "drag" or t.guessed) and (box := diff.point(lambda v: 255 if v >= NOISE else 0).getbbox()):
            t.box = tuple(v * before.width // a.width for v in box)

    def note(self, cands, frame) -> str:
        """What the last step's note gets: where a click that did nothing went, or what a drag changed. One short line."""
        out, seen = [], set()
        for t in self.tries:
            if t.step != self.step or not t.points or frame is None or t.kind == "scroll":
                continue
            t.where = t.where or landed(cands, *t.points[0], frame.width, frame.height)
            if t.kind == "drag":
                if t.fruitless:
                    out.append((" But the drag changed nothing where it began or ended." if t.effect == "by itself" else "")
                               + (f" It began {t.where}." if t.where else ""))
                elif t.box:
                    out.append(self._drag_words(t, cands, frame))
            elif t.fruitless and t.asked not in seen:
                seen.add(t.asked)
                if t.effect == "by itself":
                    out.append(f" But nothing changed near {t.words()}: only what keeps changing by itself did.")
                if t.where and t.words() not in t.where:  # else the note says it already
                    out.append(f" It landed {t.where}.")
        self.said = "".join(out)[-260:] if len(out) <= 1 else "".join(out[-2:])[:260]
        return self.said

    def where_it_went(self, cands, frame) -> str:
        """For the next look: a click that changed something, on a place found by its look only, is told with what stands
        there now. 2026-12-22: "top right corner of the board" marked the top middle cell and was a plain "ok"."""
        last = next((t for t in reversed(self.tries) if t.points), None)
        if last is None or frame is None or last.step != self.step or last.kind != "click" or last.effect != "moved" or not last.guessed:
            return ""
        last.where = landed(cands, *last.points[0], frame.width, frame.height)
        name = re.search(r'"(.*)"$', last.where)
        if not name or name[1].lower() in last.asked.lower():
            return ""  # where it was meant to go, or nobody knows
        if last.near:
            return f" It landed {last.where}: is that the place you meant?"
        around = self._names_in(last.box, cands, frame)
        return f" It landed {last.where}; nothing changed near it" + (f", what changed is around {around}." if around else ", but elsewhere.")

    @staticmethod
    def _names_in(box, cands, frame) -> str:
        """Up to three names inside the part that changed ("" when it is most of the screen, or nothing there has a name)."""
        x0, y0, x1, y1 = box or (0, 0, frame.width, frame.height)
        if (x1 - x0) * (y1 - y0) > frame.width * frame.height * 0.4:
            return ""
        names = []
        for c in cands or []:
            n = _clean_text(c.get("title") or c.get("label"))
            try:
                x, y = c["x"] + c["w"] // 2, c["y"] + c["h"] // 2
            except (KeyError, TypeError):
                continue
            if n and x0 <= x <= x1 and y0 <= y <= y1 and _role(c).lower() not in _NO_PLACE and quoted(n, 24) not in names:
                names.append(quoted(n, 24))
        return ", ".join(names[:3])

    def _drag_words(self, t: Try, cands, frame) -> str:
        around = self._names_in(t.box, cands, frame)
        if not around:
            return "" if t.ends[0] else f" Nothing changed where it began ({t.where})." if t.where else ""
        changed = f"what changed is around {around}"
        return f" {changed[:1].upper()}{changed[1:]}." if t.ends[0] else f" Nothing changed where it began{f' ({t.where})' if t.where else ''}; {changed}."

    def again(self, asked: str, resolved: str, frame) -> str:
        """The same place as the click before, which did nothing: not sent, but it is one more try. Says why."""
        last = next((t for t in reversed(self.tries) if t.points), None)
        self.ran(asked, resolved, frame, None, {"changed": False})
        if last is None or not last.where or last.words() == self.tries[-1].words():
            return ""
        self.tries[-1].where = last.where
        return f"This is the place {last.words()} landed ({last.where}): nothing changed there"

    def not_run_again(self) -> bool:
        """The planner wrote the lines of the last step once more and they were kept back. True when they had done nothing:
        then it is one more try of the same."""
        last = [t for t in self.tries if t.step == self.step - 1]
        if not last or not last[-1].fruitless:
            return False
        t = Try(last[-1].asked, last[-1].kind, last[-1].points, last[-1].scale, "dead", last[-1].before, self.step)
        t.where = last[-1].where
        self.tries.append(t)
        return True

    def it_worked(self) -> None:
        """Another check knows that the last line did its work."""
        if self.tries:
            self.tries[-1].effect = "worked"

    def worked_after_all(self) -> str:
        """The next look shows a result: the last step's clicks did work. Returns what to take out of its note."""
        said, self.said = self.said, ""
        for t in self.tries:
            if t.step == self.step and t.fruitless:
                t.effect = "moved"
        return said

    # ---------------------------------------------------- going round in circles

    def _spent(self) -> list[Try]:
        """The last tries that did nothing: those at one place, or else those in a row."""
        real = [t for t in self.tries if t.kind != "scroll"]
        if not real or not (last := next((t for t in reversed(real) if t.points), None)) or not last.fruitless or last.step < self.step - 2:
            return []
        same = []
        for t in reversed(real):
            if t.effect in ("moved", "worked") or t.kind == "open":
                break
            if t.fruitless and t.same_place(last):
                same.append(t)
        if len(same) >= 2:
            return same[::-1]
        row = []
        for t in reversed(real):
            if not t.fruitless:
                break
            row.append(t)
        return row[::-1] if len(row) >= 2 else []

    def used_up(self) -> str:
        """One line for the planner when a way has been tried twice for nothing, or a round of steps came back to where it
        began. "" when there is nothing to say."""
        spent = self._spent()
        if spent:
            last = spent[-1]
            asked = " and ".join(dict.fromkeys(t.words() for t in spent[-3:]))
            if all(t.same_place(last) for t in spent):
                at = last.where or f"at {last.points[0][0]} {last.points[0][1]}"
                said = (f"{len(spent)} tries at one place: {asked} landed {at}. Other words for it may land there again. "
                        "This way is used up: use the keyboard, another control or another next step.")
            else:
                each = "; ".join(f"{t.words()}{f' landed {t.where}' if t.where else ''}" for t in spent[-3:])
                said = (f"{len(spent)} tries in a row: {each}. Do not try them again in other words: "
                        "use the keyboard, another control or another next step.")
            if len(spent) > self._told:
                self._harder = len(spent) in (2, 4)
            self._told = len(spent)
            return said
        self._told = 0
        if k := self._round():
            return f"taken together: {', '.join(t.words() for t in list(self.tries)[-k:])} ran twice and the screen is as it was before. Go another way."
        return ""

    def _alike(self, a, b) -> bool:
        if a is None or b is None or (a.width, a.height) != (b.width, b.height):
            return False
        if a.jpeg == b.jpeg:
            return True
        x, y = self._look(a), self._look(b)
        if x is None or y is None or x.size != y.size:
            return False
        diff = ImageChops.difference(x, y)
        if mask := self._mask(x.size):
            diff.paste(0, mask=mask)
        return _count(diff) < 16

    def _round(self) -> int:
        """How many steps the round has that was gone twice and led back to where it began (0: none)."""
        t = list(self.tries)
        for k in (1, 2, 3):
            if len(t) >= 2 * k and all(x.same_place(y) and x.points and x.kind != "scroll" for x, y in zip(t[-2 * k:-k], t[-k:])):
                if any(x.effect != "moved" for x in t[-2 * k:]):
                    continue
                if not all(self._alike(x.after, y.before) for x, y in zip(t[-2 * k:], t[-2 * k + 1:])):
                    continue  # something else was done in between (a form was filled in): no round
                first = t[-2 * k].before
                if self._number_moved(first, t[-1]):
                    continue
                if (k > 1 or t[-1].kind == "click") and self._alike(first, t[-1].after) and (k == 1 or self._alike(first, t[-k].before)):
                    return k
        return 0

    @staticmethod
    def _number_moved(before, last) -> bool:
        """60 that became 70 beside the button is a few pixels: two clicks on "more" were told as "the screen is as it was
        before", and the planner went another way (2026-12-23)."""
        now = last.after
        if before is None or now is None or not last.points or (before.width, before.height) != (now.width, now.height):
            return False
        x, y = last.points[0]
        box = max(0, x - 120), max(0, y - 40), min(now.width, x + 121), min(now.height, y + 41)
        try:
            with Image.open(BytesIO(before.jpeg)) as a, Image.open(BytesIO(now.jpeg)) as b:
                diff = ImageChops.difference(a.convert("L").crop(box), b.convert("L").crop(box)).point(lambda v: 255 if v >= 50 else 0)
        except (OSError, ValueError, Image.DecompressionBombError):
            return False
        diff.paste(0, (x - box[0] - 16, y - box[1] - 16, x - box[0] + 17, y - box[1] + 17))  # the button itself, under the pointer
        at = diff.getbbox()
        return bool(at) and at[2] - at[0] >= 4 and at[3] - at[1] >= 4 and diff.histogram()[255] >= 8

    def may_repeat(self, lines, once=lambda text: False, then=None, now=None) -> bool:
        """The same lines once more: fine when each click of them changed something at its last run and did not just undo the
        one before (next month, +, scrolling). `once` knows by its words what must not happen twice: the asked ones and those
        of what is really there; a click on something without a name is not repeated either."""
        last = [t for t in self.tries if t.step == self.step - 1]
        asked = [ln.strip() for ln in lines if not _LOOKS.match(ln)]
        if asked and all(map(_MOVES_ON.match, asked)):  # the next picture, one row further: fine as long as it gets somewhere
            return bool(last) and [t.asked for t in last] == asked and None not in (then, now) and not self._alike(then, now)
        return (bool(asked) and [t.asked for t in last] == asked and all(t.effect == "moved" for t in last)
                and not any(once(t.asked) or once(t.where) or (t.guessed and not t.where) for t in last)
                and not self._round())

    def moved(self) -> bool:
        """Did every click of this step change something?"""
        now = [t for t in self.tries if t.step == self.step]
        return bool(now) and all(t.effect == "moved" for t in now)

    def harder(self) -> bool:
        """Think more in this one step (said once for each time Echo got stuck)."""
        now, self._harder = self._harder, False
        return now

    def next_step(self) -> None:
        self.step += 1
