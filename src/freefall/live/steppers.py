"""Echo: `click @"More minutes" until "50"`, and every other run of clicks on one button with a number beside it.

2026-12-23, a page for a garden's watering: "20 minutes more" became `click @"More minutes" x20`. One click was five minutes,
so 30 went to 120; nothing told the planner what a click had done to the number. It clicked its way back, saved, looked
again, no longer knew that the 30 had been the start, and added 20 to what it had set itself.

Here the number beside the button is read before and after the first click. That gives the step, and the rest is clicked as
far as the number that was asked for. What a number was before Echo touched it stands in the planner's notes for the whole
task. Every click is an ordinary line, with all that is checked there."""

from __future__ import annotations

import asyncio
import re
import time

from . import dates, pageact, seek
from .progress import _value
from .results import quoted
from .uimap import fold

_Q, _E = seek._Q, seek._E
_NUM = r"[-\u2212]?\d+(?:[.,:]\d+)*"
LINE = re.compile(rf"\s*click\s+@(?:{_Q}(.+?){_E}|(t\d+))\s+until\s+(?:it\s+(?:says|shows|is)\s+)?@?(?:{_Q}(.+?){_E}|({_NUM}\s*%?))(?:\s+(?:shows|appears))?\s*$", re.I)
_NUMBER = re.compile(r"(?:(?<![\w.,:])[-\u2212])?\d+(?:[.,:]\d+)*")
_PLAIN = re.compile(rf"\W{{0,2}}?({_NUM})\s*[%\u00b0]?\s*([^\W\d_]{{0,10}})\W{{0,2}}")  # "50", "50 min", "20 °C": a number and at most its unit
_MONEY = re.compile(r"[$\u20ac\u00a3\u00a5\u20b9]|\b(?:usd|eur|gbp|chf)\b", re.I)  # the price that goes with a number of things
_LESS = re.compile(r"\b(?:less|fewer|minus|decreas\w*|decrement\w*|reduc\w*|lower|subtract|menos|disminuir|weniger|moins|diminu\w*|meno|minder)\b|^\W*[-\u2212\u2013\u2014]\W*$", re.I)
_MORE = re.compile(r"\b(?:more|plus|increas\w*|increment\w*|rais\w*|higher|m\u00e1s|aumentar|mehr|erh\u00f6hen|augmenter|pi\u00f9|aumenta|mais|meer)\b|^\W*[+\uff0b]\W*$", re.I)
_BUTTONS = ("button", "AXButton", "link", "AXLink", "image", "AXImage")
_TEXTS = ("text", "AXStaticText", "cell")
_HOLDS = ("field", "combobox", "slider", "spinbutton", "AXTextField", "AXComboBox", "AXSlider")
REACH = 200  # pixels of a screen 1280 wide: farther away it is not the button's own number
MOST, LIMIT_S = 100, 45.0
KEPT = "already changed by you: "


class Run(str):
    """`click @"+" x5`: the same click several times in a row, watched as one."""

    times: int


def is_until(line) -> bool:
    return isinstance(line, str) and bool(LINE.match(line))


def is_run(line) -> bool:
    return isinstance(line, Run)


def group(a, lines) -> list:
    """The lines, with a click that is written several times in a row as one Run."""
    if getattr(a, "_stepping", False) or getattr(a, "_replay_uia_only", False):
        return lines
    out: list = []
    for ln in lines:
        if isinstance(ln, pageact.Again) and out and str(out[-1]) == str(ln):
            run = Run(ln)
            run.times = getattr(out[-1], "times", 1) + 1
            out[-1] = run
        else:
            out.append(ln)
    return out


# ------------------------------------------------------------------ what the list says (pure)

def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def _name(c: dict) -> str:
    return " ".join(str(c.get("title") or c.get("label") or "").split())


def _says(c: dict) -> str:
    return " ".join(str(c.get("value") or "").split()) if _role(c) in _HOLDS else _name(c)


def shape(text: str) -> str:
    """The text without its numbers."""
    return _NUMBER.sub("#", text)


def number(text: str) -> float:
    """5:30 counts in minutes, 1,200 is a thousand and more."""
    minus, text = text[:1] in "-\u2212", text.lstrip("-\u2212")
    if re.fullmatch(r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*", text):
        text = re.sub(r"[.,]", "", text)
    return -_value(text) if minus else _value(text)


def goal_number(words: str) -> float | None:
    """The number of "50", "50 min" or "6:20". None: these are words to look for ("3 June", "Page 5", "May 2027")."""
    m = _PLAIN.fullmatch(words.strip())
    return number(m[1]) if m and not dates._word_months(m[2]) else None


def _box(c: dict) -> tuple[float, float, float, float]:
    return c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]


def _away(c: dict, x: float, y: float) -> float:
    x0, y0, x1, y1 = _box(c)
    return max(x0 - x, x - x1, 0) + max(y0 - y, y - y1, 0)


def _stands_at(a: dict, b: dict) -> bool:
    """The same place: a number that gets longer grows to the left, to the right or to both sides."""
    (ax, ay, ar, _), (bx, by, br, _) = _box(a), _box(b)
    return abs(ay - by) <= 6 and min(abs(ax - bx), abs(ar - br), abs(ax + ar - bx - br) / 2) <= 6


def _usable(table) -> list[dict]:
    return [c for c in table or [] if all(isinstance(c.get(k), (int, float)) for k in "xywh") and _NUMBER.search(_says(c))]


def again(c: dict, table) -> dict | None:
    """The same thing in a newer list, whatever its number is now."""
    same = [d for d in _usable(table) if _role(d) == _role(c) and shape(_says(d)) == shape(_says(c))]
    there = [d for d in same if _stands_at(c, d)] or same
    return there[0] if len(there) == 1 else None


def one_number(old: str, new: str) -> tuple[str, str] | None:
    """The one number in which two texts differ."""
    a, b = _NUMBER.findall(old), _NUMBER.findall(new)
    moved = [(x, y) for x, y in zip(a, b) if x != y]
    return moved[0] if len(a) == len(b) and len(moved) == 1 and shape(old) == shape(new) else None


def changes(before, after) -> list[tuple[dict, dict, float, float]]:
    """(it before, it now, its number before, its number now) of everything in which one number is another one now."""
    out, there = [], {(_role(c), _says(c), c["x"], c["y"]) for c in _usable(after)}
    for c in _usable(before):
        if (_role(c), _says(c), c["x"], c["y"]) in there or (d := again(c, after)) is None:
            continue
        if moved := one_number(_says(c), _says(d)):
            out.append((c, d, number(moved[0]), number(moved[1])))
    return out


def _own(says: str) -> bool:
    """Not a price, and not the day over a calendar, which goes by seven with "next week"."""
    return len(says) <= 24 and not _MONEY.search(says) and not dates._word_months(says) and not any(w in dates._DAYS for w in fold(says).split())


def beside(found, x: float, y: float, reach: float = REACH):
    """Which of the changes is the number that goes with the button at this place: a plain number near it. Three things for
    3 x 12.50 are counted by the 3."""
    near = sorted((f for f in found if _own(_says(f[0])) and _away(f[0], x, y) <= reach), key=lambda f: (not _PLAIN.fullmatch(_says(f[0])), _away(f[0], x, y)))
    return next((f for f in near if abs(f[3] - f[2]) == 1), near[0] if near else None)


def _level(a: dict, b: dict) -> bool:
    return min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]) > 0.5 * min(a["h"], b["h"])


def steppers(table) -> list[tuple[dict, dict, dict]]:
    """(the number, the button for less, the button for more): a plain number with a small button close to it on both sides,
    or two beside it whose names say which is which."""
    table = [c for c in table or [] if all(isinstance(c.get(k), (int, float)) for k in "xywh")]
    buttons = [c for c in table if _role(c) in _BUTTONS and _name(c) and 0 < c["w"] <= 140 and c["h"] <= 90 and not _NUMBER.search(_name(c))]
    out = []
    for n in table:
        if _role(n) not in _TEXTS or not _PLAIN.fullmatch(_says(n)):
            continue
        row = [b for b in buttons if _level(n, b)]
        left = [b for b in row if -4 <= n["x"] - b["x"] - b["w"] <= 60]
        right = [b for b in row if -4 <= b["x"] - n["x"] - n["w"] <= 60]
        two = [min(left, key=lambda b: n["x"] - b["x"]), min(right, key=lambda b: b["x"])] if left and right else []
        if two and _LESS.search(_name(two[1])) and _MORE.search(_name(two[0])):
            two.reverse()
        if not two:
            near = [b for b in buttons if _away(b, n["x"] + n["w"] / 2, n["y"] + n["h"] / 2) <= n["w"] / 2 + 90 and abs(b["y"] + b["h"] / 2 - n["y"] - n["h"] / 2) <= 40]
            less, more = [b for b in near if _LESS.search(_name(b))], [b for b in near if _MORE.search(_name(b))]
            two = [less[0], more[0]] if len(less) == len(more) == 1 and less[0] is not more[0] else []
        if two:
            out.append((n, two[0], two[1]))
    return out


def label(c: dict, table) -> str:
    """The words a number goes by: over it, or before it in its row."""
    x0, y0, x1, _ = _box(c)
    best = None
    for t in table or []:
        if _role(t) not in (*_TEXTS, "header", "heading") or not (says := _name(t)) or _NUMBER.search(says) or len(says) > 40 or not re.search(r"[^\W\d_]", says):
            continue
        tx0, ty0, tx1, ty1 = _box(t)
        over = y0 - ty1 if -4 <= y0 - ty1 <= 40 and tx0 - 60 <= x1 and x0 - 80 <= tx1 else None
        before = (x0 - tx1) / 4 if _level(t, c) and -4 <= x0 - tx1 <= 400 else None
        for far in (over, before):
            if far is not None and (best is None or far < best[0]):
                best = far, says
    return best[1] if best else ""


def as_line(table, name: str, text: str) -> str:
    """For a "field" that is a number between two buttons: what it is, and the line that sets it. "" when it is not one."""
    want = name.strip().lower()
    found = [s for s in steppers(table) if want in (label(s[0], table).lower(), _says(s[0]).lower())]
    if len(found) != 1:
        return ""
    n, less, more = found[0]
    goal, has = goal_number(text), number(_PLAIN.fullmatch(_says(n))[1])
    said = f"{quoted(name, 40)} is no field: it is the number {quoted(_says(n), 20)} with the buttons {quoted(_name(less), 40)} and {quoted(_name(more), 40)}"
    return said + (f'. Write click @"{_name(more if goal > has else less)}" until "{text}"' if goal is not None and goal != has else "")


def no_box(table, target: str, x: float, y: float) -> str:
    """The box to type in was looked for by its look, and the place that came back is a plus or a minus: "the box next to
    Minutes" pressed the minus, and the number that was typed went nowhere (2026-12-23). Says so, "" when it is not that."""
    if not re.search(r"\b(?:box|field|input)\b", target, re.I) or re.search(r"\b(?:check|tick|combo|list|drop\S*)\s*(?:box|field)\b", target, re.I):
        return ""
    for n, less, more in steppers(table):
        if any(_away(b, x, y) == 0 for b in (less, more)):
            return (f"{quoted(target, 60)} was not clicked: there is no box to type in, only the number {quoted(_says(n), 20)} with the buttons {quoted(_name(less), 40)} and "
                    f'{quoted(_name(more), 40)}. Set it with click @"{_name(more)}" until "<number>" (or the other button)')
    return ""


# ------------------------------------------------------------------ what it was at the start

def keep(a, thing: str, old: str, new: str) -> None:
    """In the planner's notes, for the whole task: what this was before Echo first changed it. One note for each thing."""
    facts, thing = getattr(a, "_facts_sink", None), " ".join(thing.split())[:60]
    if not isinstance(facts, list) or not thing or old == new:
        return
    kept = a.__dict__.setdefault("_kept_numbers", {})
    if kept.get("job") != getattr(a, "job_t", None):
        kept.clear()
        kept["job"] = getattr(a, "job_t", None)
    key = shape(thing.lower())
    was = kept.get(key)
    if was and was["note"] not in facts:
        was = None
    # "Minutes" of another row has the same words and another number: a thing of its own.
    if was and "#" not in key and number_in(was["now"]) != number_in(old):
        was = None
    note = {"thing": was["thing"] if was else thing, "start": was["start"] if was else old, "now": new}
    note["note"] = f"{KEPT}{quoted(note['thing'], 60)} was {quoted(note['start'], 20)} at the start, you set it to {quoted(new, 20)}"
    if was:
        facts[facts.index(was["note"])] = note["note"]
    else:
        facts.append(note["note"])
        mine = [f for f in facts if f.startswith(KEPT)]
        if len(mine) > 8:
            facts.remove(mine[0])
        del facts[:-30]
    kept[key] = note


def number_in(text: str) -> float | None:
    found = _NUMBER.findall(str(text or ""))
    return number(found[0]) if len(found) == 1 else None


def filled(a, name: str, old, new) -> None:
    """The same for a field that held a number and got another one."""
    was, now = number_in(old), number_in(new)
    if was and now is not None and was != now and len(str(old)) <= 20 and len(str(new)) <= 20:
        keep(a, name, str(old).strip(), str(new).strip())


def _remember(a, button: str, found, ours) -> None:
    """Whose number it is: what else changed by the same number and has words says it best ("Lawn 5:30, 30 min")."""
    c, d, old, new = ours
    said = [_says(f[0]) for f in found if f[2:] == (old, new) and re.search(r"[^\W\d_]{3}", _says(f[0])) and len(_says(f[0])) <= 60 and f[0] is not c]
    keep(a, max(said, key=len) if said else label(c, a.__dict__.get("_step_table")) or button, _says(c), _says(d))


# ------------------------------------------------------------------ in a task

class _Clicks:
    def __init__(self, a, name: str, line: str):
        self.a, self.name, self.line = a, name, line
        self.done: list[str] = []
        self.table: list[dict] = []
        self.first = self.found = self.ours = None  # the list before the first click; what changed since; the number beside it
        self.clicks, self.t0 = 0, time.monotonic()

    @property
    def known(self) -> dict:
        """Button -> how far one click goes, as the planner was told in this task."""
        kept, job = self.a.__dict__.setdefault("_step_sizes", {}), getattr(self.a, "job_t", None)
        if kept.get("job") != job:
            kept.clear()
            kept["job"] = job
        return kept

    async def look(self) -> None:
        from .drags import _look

        self.table = await _look(self.a) or self.table

    async def press(self, times: int, **more) -> dict:
        self.a._stepping = True
        try:
            res = await self.a._run_lines_in_turn([self.line, *[pageact.Again(self.line)] * (times - 1)], **more)
        finally:
            self.a._stepping = False
        self.done += res.get("done") or []
        self.clicks += len(res.get("done") or [])
        return res

    def at(self) -> tuple[float, float] | None:
        spot = next((t for t in reversed(getattr(self.a, "_line_targets", None) or [])), None)
        return (spot[1], spot[2]) if spot else None

    def _by_itself(self, c: dict) -> bool:
        tries = getattr(self.a, "_tries", None)
        return bool(tries) and tries.goes_by_itself(c)

    def _read(self) -> bool:
        """What changed since the first look. True when the number beside the button is among it."""
        frame = self.a.s.ring.newest()
        reach = REACH * max(1.0, (frame.width if frame else 1280) / 1280)
        self.found = [f for f in changes(self.first, self.table) if not self._by_itself(f[1])]
        if self.ours is None:
            at = self.at()
            self.ours = beside(self.found, *at, reach) if at else None
        else:
            c, _, old, _ = self.ours
            d = again(c, self.table)
            moved = one_number(_says(c), _says(d)) if d else None
            self.ours = (c, d, old, number(moved[1]) if moved else old) if d else None
        return self.ours is not None

    async def see(self, until=None, waits=(0.0, 0.12, 0.25)) -> bool:
        """Looks until the number has changed (or is the one that is waited for)."""
        old = self.ours[3] if self.ours else None
        for wait in waits:
            await asyncio.sleep(wait)
            await self.look()
            if self._read() and (self.ours[3] != old if until is None else self.ours[3] == until):
                return True
            if self.ours is None and self.table != self.first and wait:
                break  # something else changed: this button has no number
        return self.ours is not None

    def says(self) -> str:
        return f"{quoted(_says(self.ours[0]), 30)} became {quoted(_says(self.ours[1]), 30)}"

    def stands(self) -> str:
        """What the number beside the button is, when no click has changed it."""
        at = self.at()
        near = [c for c in _usable(self.table) if _PLAIN.fullmatch(_says(c)) and _role(c) in (*_TEXTS, *_HOLDS) and at and _away(c, *at) <= 60]
        return _says(min(near, key=lambda c: _away(c, *at))) if near else ""

    def told(self) -> None:
        """In the history and in the notes: from what to what the number went."""
        if self.ours and self.ours[2] != self.ours[3]:
            self.a._step_table = self.first
            _remember(self.a, self.name, self.found, self.ours)

    def end(self, n: int) -> bool:
        """The last clicks did nothing."""
        dead = getattr(self.a, "_dead_now", ())
        return n > 0 and self.line.strip()[:120] in dead[-1:]


def _held_back(res: dict) -> bool:
    return "Previous input unconfirmed" in str(res.get("error") or "")


async def run(a, line: Run, *, prepare_next=None) -> dict:
    """`click @"More minutes" x20`. The number of clicks was written before anybody knew what one click does: where it is more
    than one, the clicks stop where 20 more is reached, and the planner is told."""
    m = re.match(r'\s*click\s+@"(.+)"\s*$', line, re.I)
    t, n, clicked = _Clicks(a, m[1] if m else str(line), str(line)), line.times, getattr(a, "_clicked", ())
    await t.look()
    t.first = t.table
    out = await t.press(1)
    if not out.get("ok") or out.get("replan"):
        return out
    if not t.first or not await t.see() or t.ours is None:
        rest = await t.press(n - 1, **({"prepare_next": prepare_next} if prepare_next else {}))
        return {**rest, "done": t.done, **({"dead": [*(out.get("dead") or []), *(rest.get("dead") or [])]} if out.get("dead") or rest.get("dead") else {})}
    step = abs(t.ours[3] - t.ours[2])
    told, stop = t.known.get(t.name.lower()) == step, 0
    t.known[t.name.lower()] = step
    left = n - 1
    if step > 1 and not told and (left := max(0, int(n / step) - 1)) < n - 1:
        stop = n
    rest = await t.press(left) if left else {"ok": True}
    await t.see(until=t.ours[2] + (t.ours[3] - t.ours[2]) * (left + 1)) if left else None
    out = {**rest, "done": t.done, **({"dead": dead} if (dead := [*(out.get("dead") or []), *(rest.get("dead") or [])]) else {})}
    if t.ours is None:
        return out
    t.told()
    # The planner's own words for these clicks, with what they did.
    mine = getattr(a, "_clicked", ())[len(clicked):]
    a._clicked = (*clicked, *({**c, "went": t.says()} for c in mine))
    if stop and out.get("ok") and not out.get("replan"):
        out |= {"replan": True, "replan_note": f"one click on {quoted(t.name, 40)} changes the number beside it by {step:g}, not by 1: stopped after {t.clicks} of {stop} clicks, it says "
                f'{quoted(_says(t.ours[1]), 30)} now. Is that not the number you want: click @"{t.name}" until "<number>". The lines after it did not run'}
    return out


async def until(a, line: str) -> dict:
    """Clicks until the number beside the button is the one asked for, or until these words are on the screen."""
    m = LINE.match(line)
    name, want = m[1] or m[2], (m[3] or m[4]).strip()
    t = _Clicks(a, name, f'click @"{name}"' if m[1] else f"click @{name}")
    said, goal, clicked = f'{t.line} until "{want}"'[:120], goal_number(want), getattr(a, "_clicked", ())

    def answer(what: str, **more) -> dict:
        t.told()
        a._clicked = (*clicked, {"status": f"{said} -> {what}", "line": line.strip(), "page": "", "went": what})
        return {"ok": True, "done": [f"{said} -> {what}"], **more}

    def stop(why: str) -> dict:
        did = f"{t.clicks} click{'s' * (t.clicks != 1)}" + (f", {t.says()}" if t.ours and t.ours[2] != t.ours[3] else "")
        return answer(did, replan=True, replan_note=f"{said}: {why}")

    def broke(res: dict) -> dict:
        t.told()
        return {**res, "done": t.done}

    await t.look()
    t.first = t.table
    if goal is None:
        return await _words(a, t, want, answer, stop, broke)
    if (n := _by(t, name)) and number_in(_says(n)) == goal:
        return answer(f"it says {quoted(_says(n), 30)} already, nothing was clicked")
    res = await t.press(1)
    if not res.get("ok") or res.get("replan"):
        return broke(res)
    if not await t.see() or t.ours is None or t.ours[3] == t.ours[2]:
        if t.end(1):
            has = t.stands()
            return stop("nothing changed" + (f": it says {quoted(has, 30)} and goes no further that way, that is most likely its limit" if has else ""))
        return stop("no number beside that button changed with the first click. Look what it did")
    if pageact.risky(name) and t.ours[3] != goal:  # as with x3: what sends, pays or deletes is clicked once
        return stop("clicked once only")
    size, step = 4, t.ours[3] - t.ours[2]
    t.known[t.name.lower()] = abs(step)
    while True:
        old, new = t.ours[2:]
        if new == goal:
            return answer(f"{t.clicks} click{'s' * (t.clicks != 1)}, {t.says()}")
        n = int((goal - new) / step + 1e-6)
        if (goal - new) / step < 0:
            passed = min(old, new) < goal < max(old, new)
            return stop(f"one click changes it by {abs(step):g}, so it went past {want}" if passed else "that is the wrong way: use the button that does the opposite")
        if not n:
            return stop(f"one click changes it by {abs(step):g}: {quoted(_says(t.ours[1]), 30)} is as near as it gets from this side")
        if t.clicks >= MOST or time.monotonic() - t.t0 > LIMIT_S:
            return stop(f"not there yet, {n} more clicks are needed. Is there a field or a faster way?")
        n = min(n, size, MOST - t.clicks)
        size = min(10, size * 2)
        res = await t.press(n)
        if res.get("replan") or not res.get("ok") and not _held_back(res):
            await t.see(waits=(0.0,))
            return broke(res)
        if not await t.see(until=new + step * n, waits=(0.0, 0.1, 0.2, 0.3)):
            return stop("the number beside it can no longer be read: look at the screen")
        now = t.ours[3]
        if now == new or _held_back(res) and now != goal:
            return stop(f"it says {quoted(_says(t.ours[1]), 30)} and goes no further that way: that is its limit" if t.end(n) or _held_back(res)
                        else "the number stopped changing: look at the screen")
        if not t.end(n) and now != new + step * n:  # it goes faster now, or slower: one click tells how
            step, size = (now - new) / n, 1


def _by(t: _Clicks, name: str) -> dict | None:
    """The number that goes with the button of this name, before anything was clicked: only between a minus and a plus."""
    found = [n for n, less, more in steppers(t.table) if name.strip().lower() in (_name(less).lower(), _name(more).lower())]
    return found[0] if len(found) == 1 else None


async def _words(a, t: _Clicks, want: str, answer, stop, broke) -> dict:
    """`click @"Next month" until "May 2027"`."""
    from .agent import may_count_twice

    pats = seek.patterns(want)

    def shows() -> str:
        got = seek.hits(seek.things(t.table, frame=a.s.ring.newest()), pats)
        return got[0]["name"] if got else ""

    if not pats:
        return stop("says nothing to look for")
    if got := shows():
        return answer(f"{quoted(got, 40)} is on the screen already, nothing was clicked")
    still = 0
    while t.clicks < 40 and time.monotonic() - t.t0 < LIMIT_S:
        was, before = t.table, t.clicks
        res = await t.press(1)
        if not res.get("ok") and _held_back(res):
            return stop("the button changes nothing any more, and it is not on the screen")
        if not res.get("ok") or res.get("replan") or t.clicks == before:
            return broke(res)
        for wait in (0.0, 0.12, 0.25):
            await asyncio.sleep(wait)
            await t.look()
            if got := shows():
                return answer(f"{t.clicks} click{'s' * (t.clicks != 1)}, {quoted(got, 40)} is on the screen")
            if t.table != was:
                break
        if may_count_twice(t.name):  # it may send, buy or make something each time
            return stop("clicked once only, and it is not on the screen")
        still = still + 1 if t.table == was else 0
        if still == 2:
            return stop("the button changes nothing any more, and it is not on the screen")
    return stop("it did not come up")


def saw(a, lines, was, now) -> str:
    """After a step whose only click was one on such a button: what it did to the number, from the two looks there are anyway."""
    clicks = [ln for ln in lines if re.match(r"\s*(?:click|double|drag|press|type|fill|open)\b", ln, re.I)]
    if len(clicks) != 1 or not (m := re.fullmatch(r'\s*click\s+@"([^"]+)"\s*', clicks[0], re.I)) or not was or not now:
        return ""
    t = _Clicks(a, m[1], clicks[0])
    t.first, t.table = list(was), list(now)
    if not t._read() or t.ours[2] == t.ours[3] or not any(m[1].strip().lower() == _name(b).lower() for s in steppers(now) for b in s[1:]):
        return ""
    t.known[t.name.lower()] = abs(t.ours[3] - t.ours[2])
    t.told()
    return f" The number beside it: {t.says()}."
