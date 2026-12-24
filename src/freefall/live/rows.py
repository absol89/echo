"""Echo: the small controls in the row of a list: "heart icon next to Cold Coffee", "X button next to Cold Coffee in Up next",
"remove button, first row of Up next".

2026-12-23: a list of songs with four icons in each row and a queue with one, all of them "icon", "button" or nothing by
name. The planner said which it wanted, and the click model, shown the whole screen, hit the first row four times. Windows
lists the words of the row and the place of every control in it: only which of the row's icons is the heart is left to
sight, and that is asked of a picture of this row alone. The same words in two lists are told apart by the heading over
them; when the target does not say it, nothing is clicked and the planner is asked."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

import numpy as np

from . import beside, dots
from .uimap import fold

SMALL, WIDE, HIGH = 7, 260, 96  # the size of a control in a row, in frame pixels
_ICONIC = ("button", "link", "image", "menuitem")
_CONTROLS = (*_ICONIC, "checkbox", "radio", "combobox")
_WORDS = ("text", "heading", "link", "cell", "row", "listitem", "treeitem", "tab")

# ------------------------------------------------------------------ names that are none

_JUNK = frozenset({"icon", "Icon", "icons", "ico", "button", "Button", "btn", "svg", "img", "glyph", "undefined", "null", "[object Object]", "unlabeled", "unlabelled"})  # "SVG" is a format to choose
_OWN = {"image": {"image", "picture", "graphic", "img"}, "link": {"link"}, "menuitem": {"menu item", "menuitem"}}  # the kind of thing it is, once more
_CODE = re.compile(r"(?:btn|button|icon|ico|img|image|svg)(?:[-_][\w-]*|[A-Z]\w*|\d+)|[\w-]+[-_](?:btn|button|icon|svg)")
_HASHED = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]+|:[a-z]\w{0,4}:|ember\d+|(?:[a-z]{1,12}[-_:])?(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}", re.I)
_SIGNS = re.compile("[\ue000-\uf8ff\U000f0000-\U0010fffd\\s]+")


def meaningless(name: str, role: str) -> bool:
    """"icon", "btn-moon-2", a sign of an icon font: what the page's code calls it, not what a person reads there."""
    said = " ".join(name.split())
    return bool(said) and (said in _JUNK or said in _OWN.get(role, ()) or bool(_CODE.fullmatch(said)) or not _SIGNS.sub("", said))


def clean(cands: list[dict]) -> list[dict]:
    """Windows' list with such names taken away. They stay as `help`, which the safety gate reads: "btn-delete" is asked about."""
    out = []
    for c in cands:
        role = _role(c)
        if role in _CONTROLS or role == "tab":
            gone = [k for k in ("title", "label") if isinstance(c.get(k), str) and meaningless(c[k], role)]
            if isinstance(c.get("id"), str) and _HASHED.fullmatch(c["id"].strip()):
                gone.append("id")
            if gone:
                said = " ".join(dict.fromkeys(str(c[k]) for k in ("help", *gone) if c.get(k)))
                c = {**{k: v for k, v in c.items() if k not in gone}, "help": said}
        out.append(c)
    return out


# ------------------------------------------------------------------ the rows of a screen

_AX = {"AXCheckBox": "checkbox", "AXRadioButton": "radio", "AXButton": "button", "AXImage": "image", "AXLink": "link", "AXCell": "cell",
       "AXRow": "row", "AXMenuItem": "menuitem", "AXStaticText": "text", "AXHeading": "heading", "AXTab": "tab", "AXWebArea": "document"}


def _role(c: dict) -> str:
    r = str(c.get("win_role") or c.get("role") or "")
    return _AX.get(r, r)


def _name(c: dict) -> str:
    return next((" ".join(str(c[k]).split()) for k in ("title", "label", "placeholder") if str(c.get(k) or "").strip()), "")


def _short(name: str, n: int = 40) -> str:
    name = re.sub(r"<<<|>>>|\"", "", name).replace("'", "\u2019")
    return name if len(name) <= n else name[:n].rsplit(" ", 1)[0]


def _mid(c: dict) -> tuple[float, float]:
    return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2


def _level(a: dict, b: dict) -> bool:
    return min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]) > 0.5 * min(a["h"], b["h"])


def _in(c: dict, box: dict) -> bool:
    x, y = _mid(c)
    return box["x"] <= x < box["x"] + box["w"] and box["y"] <= y < box["y"] + box["h"]


@dataclass
class Row:
    texts: list[dict]
    controls: list[dict]  # all that may belong to it, from the left
    own: list[dict]  # those between its words and the next words that have controls of their own
    left: float  # the part of the window it is in
    right: float
    heading: dict | None = None
    run: list["Row"] = field(default_factory=list, repr=False)  # the list it is in
    cut: bool = False  # the edge of its list cuts through it

    @property
    def y(self) -> float:
        return min(t["y"] for t in self.texts)

    @property
    def words(self) -> str:
        return " ".join(fold(_name(t)) for t in self.texts)

    @property
    def nameless(self) -> list[dict]:
        return [c for c in self.controls if not _name(c)]


def _gutters(gray: np.ndarray | None, x0: int, x1: int, y0: int, y1: int) -> list[float]:
    """The strips between two parts of a window: the ground there is another one than beside it, from top to bottom. A line
    between two columns of a table is thinner, and the ground on both sides of it the same."""
    if gray is None or x1 - x0 < 12:
        return []
    part = gray[max(0, y0):y1, max(0, x0):x1].astype(np.int16)
    if part.shape[0] < 12 or part.shape[1] < 12:
        return []
    mid = np.median(part, axis=0)
    plain = (np.abs(part - mid) <= 4).mean(axis=0) >= 0.9
    ground = float(np.median(mid[plain])) if plain.any() else 0.0
    a, b = float(np.median(mid[:4])), float(np.median(mid[-4:]))
    other = plain & (np.abs(mid - ground) >= 5)
    out, i = [], 0
    while i < len(other):  # a strip of another colour
        j = i
        while j < len(other) and other[j]:
            j += 1
        if j - i >= 4 and i > 0 and j < len(other):
            out += [max(0, x0) + (i + j) / 2] if j - i <= 40 else [max(0, x0) + float(i), max(0, x0) + float(j)]  # wide: an empty part of its own
        i = max(j, i + 1)
    if not out and abs(a - b) >= 5 and plain[:4].all() and plain[-4:].all():  # one ground left of it, another right of it
        step = int(np.argmax(np.abs(mid - a) > abs(a - b) / 2))
        out.append(max(0, x0) + float(step))
    return out


def _item(t: dict) -> bool:
    letters = len(re.sub(r"[\W\d_]", "", _name(t)))
    return letters >= 3 and letters >= 0.4 * len(_name(t).replace(" ", ""))


def _cut(items: list[dict], i: int, j: int, controls: set[int]) -> float | None:
    """Where the row of the words `items[i]` ends and that of `items[j]` begins: the widest gap after a control."""
    gaps = [(items[k + 1]["x"] - items[k]["x"] - items[k]["w"], k) for k in range(i, j) if id(items[k]) in controls]
    if not gaps:
        return (items[j - 1]["x"] + items[j - 1]["w"] + items[j]["x"]) / 2 if j == i + 1 else None
    k = max(gaps)[1]
    return (items[k]["x"] + items[k]["w"] + items[k + 1]["x"]) / 2


def _single(controls: list[dict]) -> list[dict]:
    """Without the picture inside a button."""
    out = []
    for c in controls:
        x, y = _mid(c)
        if not any(o is not c and o["x"] <= x < o["x"] + o["w"] and o["y"] <= y < o["y"] + o["h"]
                   and (o["w"] * o["h"], -controls.index(o)) > (c["w"] * c["h"], -controls.index(c)) for o in controls):
            out.append(c)
    return out


def _patch_of(gray: np.ndarray, c: dict) -> np.ndarray:
    """What is drawn there, without the ground."""
    x, y, w, h = int(c["x"]), int(c["y"]), int(c["w"]), int(c["h"])
    part = gray[max(0, y):y + h, max(0, x):x + w].astype(np.int16)
    return part - np.int16(np.median(part)) if part.size else part


def _showing(a: np.ndarray, b: np.ndarray) -> float | None:
    """How much of the drawing `b` can be seen in `a`, by its lines from top to bottom. None: `b` is empty."""
    if a.shape[1] != b.shape[1] or min(b.shape) < 6:
        return None
    h, ink = min(a.shape[0], b.shape[0]), np.abs(b) > 40
    lines = np.flatnonzero(ink[:h].any(axis=1))
    if len(lines) < 4:
        return None
    best = 0.0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            there = np.roll(b[:h], (dy, dx), (0, 1))[2:h - 2, 2:-2]
            on = np.abs(there) > 40
            rows_ = on.any(axis=1)
            if rows_.any():
                right = (np.abs(a[2:h - 2, 2:-2] - there) <= 60) & on
                best = max(best, float((right.sum(axis=1)[rows_] >= 0.6 * on.sum(axis=1)[rows_]).mean()))
    return best


def _seen(seen: list[dict], gray: np.ndarray) -> tuple[list[dict], set[int], set[int]]:
    """(what is really in view, the controls that the edge of a list cuts through, words that stand over or under such a row). Windows gives the whole place
    of an item of which one pixel shows, also where it lies under the words over the list: the list's own heading then stood
    in the line of its icons (2026-12-23). The icons of a column look alike, and the first or the last one is not there."""
    lines: dict[tuple, list[dict]] = {}
    for c in seen:
        if _role(c) in _CONTROLS and SMALL <= c["w"] <= WIDE and SMALL <= c["h"] <= HIGH:
            lines.setdefault((_role(c), round(c["x"]), round(c["w"]), round(c["h"])), []).append(c)
    much: dict[int, float] = {}
    columns = []
    for col in lines.values():  # a button of the bar under the list may stand in line with its icons
        col.sort(key=lambda c: c["y"])
        steps = [b["y"] - a["y"] for a, b in zip(col, col[1:])]
        part = [col[0]]
        for c, step in zip(col[1:], steps):
            if step > 1.25 * float(np.median(steps)):
                columns.append(part)
                part = []
            part.append(c)
        columns.append(part)
    columns = [col for col in columns if len(col) >= 4]
    for col in columns:
        inner = [_patch_of(gray, c) for c in col[1:-1]][:4]
        like = [max((s for b in inner if b is not a and (s := _showing(a, b)) is not None), default=0.0) for a in inner]
        if len(inner) > 1 and np.median(like) < 0.8:
            continue  # every one shows something else
        for c in (col[0], col[-1]):
            got = max((s for b in inner if (s := _showing(_patch_of(gray, c), b)) is not None), default=None)
            if got is not None:
                much[id(c)] = got
    away: dict[int, float] = {}
    cut: set[int] = set()
    first = {id(o) for col in columns for o in col if o["y"] < col[len(col) // 2]["y"]}
    judged = [c for c in seen if id(c) in much]
    for c in seen if judged else ():
        if _role(c) not in _CONTROLS or c["h"] > HIGH:
            continue
        line = [much[id(o)] for o in judged if abs(_mid(o)[1] - _mid(c)[1]) <= 3 and abs(o["x"] - c["x"]) <= 200]
        if not line:
            continue
        best = float(np.median(line)) if len(line) >= 3 else max(line)  # one of them may be filled in, or lit up
        if best < 0.45:
            away[id(c)] = best
        elif best < 0.85:
            cut.add(id(c))
    if not away and not cut:
        return seen, cut, set()
    # Its words went with it. What stands there and is not where the words of the other rows are is something else.
    texts, every = [t for t in seen if _role(t) in _WORDS and _name(t)], [c for col in lines.values() for c in col]
    where = {(t["x"], t["y"] - o["y"], t["h"]) for col in columns if any(id(c) in away or id(c) in cut for c in col)
             for o in col if id(o) not in away and id(o) not in cut for t in texts if _level(o, t)}

    def its(t: dict, c: dict) -> bool:
        return any(abs(t["x"] - x) <= 2 and abs(t["y"] - c["y"] - dy) <= 2 and abs(t["h"] - h) <= 1 for x, dy, h in where)

    gone, other = set(away), set()
    for t in texts:
        c = min((c for c in every if _level(c, t)), key=lambda c: (c["x"] < t["x"], abs(c["x"] - t["x"])), default=None)
        if c is None or id(c) not in away and id(c) not in cut:
            continue
        # All of it is drawn, and the edge that cuts the row runs through or before that place: it is not the row's.
        over = t["y"] < c["y"] + 5 if id(c) in first else t["y"] + t["h"] > c["y"] + c["h"] - 5
        alone = id(c) in away and not any(o is not t and abs(o["x"] - t["x"]) <= 60 and 0 < t["y"] - o["y"] <= 40 for o in texts)  # else that one is the heading
        # Where it lies on another text, what is drawn there is the one outside the list.
        on = [o for o in texts if o is not t and (o["y"] < t["y"] if id(c) in first else o["y"] > t["y"]) and o["x"] < t["x"] + t["w"] and o["x"] + o["w"] > t["x"]
              and o["y"] < t["y"] + t["h"] and o["y"] + o["h"] > t["y"]]
        if _drawn(gray, t, on) and (over or alone or not its(t, c)):
            other.add(id(t))
        elif id(c) in away:
            gone.add(id(t))
    return [c for c in seen if id(c) not in gone], cut, other


def _drawn(gray: np.ndarray, t: dict, on: list[dict] | tuple = ()) -> bool:
    """These words fill their place, from left to right and from top to bottom. What belongs to the texts `on` is not counted."""
    ink = np.abs(_patch_of(gray, t)) > 40
    for o in on:
        ink[max(0, int(o["y"] - t["y"])):max(0, int(o["y"] + o["h"] - t["y"]))] = False
    if ink.shape[0] < 4 or ink.shape[1] < 6:
        return False
    at, down = np.flatnonzero(ink.any(axis=0)), np.flatnonzero(ink.any(axis=1))
    if not len(down) or down[0] > 0.45 * ink.shape[0] or down[-1] < 0.6 * ink.shape[0] - 1:
        return False
    return len(at) > 0 and at[0] <= 4 and at[-1] >= ink.shape[1] - max(5, 0.12 * ink.shape[1]) and bool(np.diff(at).max(initial=0) <= max(12, t["h"]))


def table(cands: list[dict], gray: np.ndarray | None = None) -> list[Row]:
    """Every row of words with controls on its line. `gray`: the frame, to tell two lists side by side apart."""
    seen = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]
    pages = [c for c in seen if _role(c) == "document" and c["w"] >= 60 and c["h"] >= 60]
    page = max(pages, key=lambda d: d["w"] * d["h"]) if pages else None
    if page is not None:  # the browser's own bar is no part of the page
        seen = [c for c in seen if c is not page and _in(c, page)]
    halved: set[int] = set()
    other: set[int] = set()
    if gray is not None:
        seen, halved, other = _seen(seen, gray)
    texts = [c for c in seen if _role(c) in _WORDS and _name(c) and c["h"] <= HIGH * 1.5]
    held = [t for t in texts if _role(t) != "text"]  # a cell or link and the words in it are one thing
    texts = [t for t in texts if _role(t) != "text" or not any(_in(t, o) and _name(t) == _name(o) for o in held)]
    lines = [t for t in texts if id(t) not in other]
    controls = _single([c for c in seen if _role(c) in _CONTROLS and c not in texts and SMALL <= c["w"] <= WIDE and SMALL <= c["h"] <= HIGH])
    ids = {id(c) for c in controls}
    ends = (page["x"], page["x"] + page["w"]) if page else (0, max((c["x"] + c["w"] for c in seen), default=0))
    strips: dict[int, list[float]] = {}

    def strip(y: int, h: float) -> list[float]:
        """Between which parts of the window this line runs."""
        y = y // 6 * 6
        if y not in strips:
            strips[y], end, high = [], ends[0], max(20.0, 1.5 * h)
            for a in sorted((c for c in (*controls, *texts) if c["y"] < y + high and c["y"] + c["h"] > y - high), key=lambda c: c["x"]):
                strips[y] += _gutters(gray, int(end) + 1, int(a["x"]) - 1, int(y - 1.5 * high), int(y + 1.5 * high))
                end = max(end, a["x"] + a["w"])
            strips[y] += _gutters(gray, int(end) + 1, int(ends[1]) - 1, int(y - 1.5 * high), int(y + 1.5 * high))
        return strips[y]

    def walls(y: float, h: float) -> list[float]:
        """The same, also for the first and the last line of a part: there the picture goes on over its edge."""
        if gray is None:
            return []
        got, step = list(strip(int(y), h)), max(20, int(2 * h))
        for sign in (-1, 1):
            near, far = (strip(int(y + sign * k * step), h) for k in (1, 2))
            got += [c for c in near if any(abs(c - f) <= 4 for f in far) and not any(abs(c - g) <= 4 for g in got)
                    and not any(o["x"] < c < o["x"] + o["w"] and o["y"] < y < o["y"] + o["h"] for o in (*controls, *lines))]
        return got

    out: dict[tuple, Row] = {}
    for t in sorted(lines, key=lambda c: (c["y"], c["x"])):
        if not _item(t) and _role(t) not in ("row", "listitem"):
            continue
        inside = [c for c in controls if _in(c, t)]
        if inside and _role(t) in ("row", "listitem", "treeitem", "cell"):  # the whole row is one thing, with its controls in it
            mine, left, right = sorted(inside, key=lambda c: c["x"]), t["x"], t["x"] + t["w"]
            own, words = mine, [t, *(w for w in lines if w is not t and _in(w, t))]
        else:
            line = [c for c in controls if _level(c, t)]
            if not line:
                continue
            high = [min(c["y"] for c in line), max(c["y"] + c["h"] for c in line)]
            items = sorted([*line, *(w for w in lines if _level(w, t))], key=lambda c: _mid(c)[0])
            at = items.index(t)
            left, right = ends
            cuts = walls((high[0] + high[1]) / 2, t["h"])
            soft = [left, right]
            for j, w in enumerate(items):
                if j == at or id(w) in ids:
                    continue
                i, k = min(at, j), max(at, j)
                same = fold(_name(w)) == fold(_name(t))
                if (same or _item(w)) and (cut := _cut(items, i, k, ids)) is not None and (same or any(id(c) in ids for c in items[i + 1:k])):
                    (cuts if same else soft).append(cut)
            x = _mid(t)[0]
            left, right = max([left, *(c for c in cuts if c <= x)]), min([right, *(c for c in cuts if c > x)])
            near = max([left, *(c for c in soft if c <= x)]), min([right, *(c for c in soft if c > x)])
            mine = [c for c in line if left <= _mid(c)[0] <= right]
            own = [c for c in mine if near[0] <= _mid(c)[0] <= near[1]]
            if not mine:
                continue
            low, deep = min(c["y"] for c in mine), max(c["y"] + c["h"] for c in mine)
            words = [t, *(w for w in lines if w is not t and near[0] <= _mid(w)[0] <= near[1] and low < _mid(w)[1] < deep)]
        key = tuple(id(c) for c in mine), tuple(id(c) for c in own)
        if key in out:
            out[key].texts += [w for w in words if not any(w is o for o in out[key].texts)]
        else:
            out[key] = Row(words, mine, own or mine, left, right, cut=any(id(c) in halved for c in mine))
    rows = sorted(out.values(), key=lambda r: (r.y, r.left))
    _lists(rows, texts)
    return rows


def _alike(a: Row, b: Row) -> bool:
    """Two rows of one list: the same controls at the same places, and the words begin at one edge."""
    return len(a.own) == len(b.own) and all(abs(_mid(p)[0] - _mid(q)[0]) <= 4 for p, q in zip(a.own, b.own)) \
        and abs(min(t["x"] for t in a.texts) - min(t["x"] for t in b.texts)) <= 40


def _lists(rows: list[Row], texts: list[dict]) -> None:
    """Which rows make one list, and the words over it."""
    for r in rows:
        if r.run:
            continue
        like = [o for o in rows if not o.run and _alike(r, o)]
        steps = [b.y - a.y for a, b in zip(like, like[1:])]
        part, parts = [like[0]], []
        for a, b, step in zip(like, like[1:], steps):
            titled = any(_role(t) == "heading" and a.y < t["y"] < b.y and a.left <= _mid(t)[0] <= a.right and not any(t is w for w in (*a.texts, *b.texts)) for t in texts)
            if step > 1.8 * float(np.median(steps)) or titled:
                parts.append(part)
                part = []
            part.append(b)
        for part in [*parts, part]:
            first = next((o for o in part if not o.cut), part[0])
            x0 = min(c["x"] for c in (*first.texts, *first.own))
            over = [t for t in texts if t["y"] + t["h"] / 2 <= min(c["y"] for c in (*first.texts, *first.own)) + 1 and max(first.left - 16, x0 - 60) <= t["x"] <= first.right
                    and first.y - t["y"] <= 160 and t["x"] <= max(c["x"] + c["w"] for c in first.own) and len(_name(t)) <= 80
                    and not any(any(t is w for w in o.texts) for o in part)]
            titles = [t for t in over if _role(t) == "heading"] or over
            low = max((t["y"] for t in titles), default=0)
            head = min((t for t in titles if t["y"] >= low - 4), key=lambda t: t["x"], default=None)
            left, right = (float(np.median([getattr(o, side) for o in part])) for side in ("left", "right"))
            for o in part:
                o.run, o.heading, o.left, o.right = part, head, left, right


# ------------------------------------------------------------------ what the planner reads

def told(rows: list[Row]) -> tuple[list[str], set[int]]:
    """(one entry for each list whose rows have icons without names, which controls they are)."""
    out, spoken, done = [], set(), set()
    twice = [w for r in rows for w in {fold(_name(t)) for t in r.texts[:1]}]
    for r in rows:
        if id(r.run) in done:
            continue
        done.add(id(r.run))
        some = [o for o in sorted(r.run, key=lambda o: o.cut) if any(_role(c) in _ICONIC and not _name(c) for c in o.own)]
        if len(some) < 2 or len(out) == 4:
            continue
        counts = [sum(_role(c) in _ICONIC and not _name(c) for c in o.own) for o in some]
        n = max(set(counts), key=counts.count)
        words = _short(_name(some[0].texts[0]), 30)
        head = _short(_name(r.heading), 30) if r.heading else ""
        lists = {id(o.run) for o in rows if any(fold(_name(t)) in {fold(_name(w)) for s in some for w in s.texts[:1]} for t in o.texts[:1])}
        where = f" in {head}" if head and len(lists) > 1 and len(twice) > len(set(twice)) else ""
        of = f'of "{head}"' if head else f'from "{words}" to "{_short(_name(some[-1].texts[0]), 30)}"'
        out.append(f'each of the {len(some)} rows {of} has {n} icon{"s" * (n > 1)} without {"names" if n > 1 else "a name"}: '
                   f'say "<what it shows> icon next to {words}{where}"')
        spoken |= {id(c) for o in some for c in o.own}
    return out, spoken


# ------------------------------------------------------------------ what the planner says

_NTH = {w: i for i, ws in enumerate(("first 1st top", "second 2nd", "third 3rd", "fourth 4th", "fifth 5th", "sixth 6th", "seventh 7th", "eighth 8th", "ninth 9th", "tenth 10th"), 1) for w in ws.split()} | {"last": -1, "bottom": -1}
_PARTS = re.compile(r"\s+(?:(?:to the )?(?:right|left) of|next to|beside|near|in the (?:row|line|entry) (?:of|with|for)|in|for|of|on|from|at|with|by)\s+|\s*,\s+", re.I)
_UNDER = re.compile(r"\s+(?:in|under|inside|on|from|of|within|below)\s+(?:the\s+)?|\s*[,(]\s*(?:in\s+)?(?:the\s+)?", re.I)
_LIST = re.compile(r"\s+(?:list|section|panel|column|table|area|part|side|sidebar|box|card)$|[\s)]+$", re.I)
_PLACE = re.compile(rf"^(?:the\s+)?(?:({'|'.join(_NTH)})(?:\s+(?:row|item|entry|line|card|result|song|track|one))?|(?:row|item|entry|line)\s+#?(\d{{1,2}}))$", re.I)
_KINDS = re.compile(r"\b(?:the|a|an|icon|button|btn|symbol|small|little|sign|control)\b|[\W_]+", re.I)
_NO_ICON = re.compile(r"\b(?:field|text ?box|input|menu item|tab|text|title|name|label|heading|link|picture|photo|thumbnail|cover|row|slider|handle)\b", re.I)
_COUNT = re.compile(rf"(?:^|[\s,:(-])(?:icon|button|symbol)\s+#?(\d{{1,2}})\)?$|^(?:the\s+)?({'|'.join(_NTH)})\s+(?:icon|button|symbol)$", re.I)


@dataclass
class Want:
    what: str
    item: str
    under: str = ""
    strong: bool = True  # it speaks of a row or of an icon; "Open in Documents" may be a name
    near: bool = True  # it speaks of a row: "search icon in Google Chrome" does not


_STRONG = re.compile(r"next to|beside|near|left of|right of|\b(?:row|line) (?:of|with|for)", re.I)


def readings(target: str) -> list[Want]:
    """The ways a target can be split into what, whose row, and in which list."""
    out = []
    for m in _PARTS.finditer(target):
        what, rest = target[:m.start()].strip(" ,"), target[m.end():].strip(" ,.")
        if not what or len(rest) < 2 or len(what) > 60 or _NO_ICON.search(what):
            continue
        near = bool(_STRONG.search(m[0]) or re.search(r"\brow\b", rest, re.I))
        strong = near or bool(re.search(r"\b(?:icon|button|symbol|check ?box)\b", what, re.I))
        out.append(Want(what, rest, "", strong, near))
        out += [Want(what, rest[:u.start()].strip(), _LIST.sub("", rest[u.end():].strip()), strong, near) for u in reversed(list(_UNDER.finditer(rest))) if u.start() >= 2 and rest[u.end():].strip()]
    return out


def in_a_row(target: str) -> bool:
    """It names a small thing by its row: never to be looked for on the whole screen ahead of time."""
    return any(w.near for w in readings(target))


def _bare(item: str) -> str:
    return fold(beside._TAIL.sub("", beside._LEAD.sub("", item.strip()))).strip(" '\"\u201c\u201d")


_NTH_OF = re.compile(rf"^(?:the\s+)?({'|'.join(_NTH)})\s+(?=\S)", re.I)  # "the first Dancing Shoes Off row"
_LINK = {"by", "from", "of", "the", "and", "with", "in", "a"}


def _means(item: str, r: Row) -> int:
    """How well these words name this row: 3 one of its texts, or several of them together; 1 a part of one."""
    names = [fold(_name(t)) for t in r.texts]
    if item in names:
        return 3
    if any(len(n) >= 3 and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", item) for n in names):
        left, there = [w for w in re.findall(r"\w+", item) if w not in _LINK], set(re.findall(r"\w+", r.words))
        if all(w in there for w in left):
            return 3
    if len(item) >= 4 and any(len(n) <= 200 and re.search(rf"(?<!\w){re.escape(item)}(?!\w)", n) for n in names):
        return 1
    return 0


def _headed(under: str, r: Row) -> bool:
    name = fold(_name(r.heading)) if r.heading else ""
    return bool(name) and (name == under or len(under) >= 3 and bool(re.search(rf"(?<!\w){re.escape(under)}(?!\w)", name))
                           or len(name) >= 4 and bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", under)))


@dataclass
class Told:
    """Which row a target means, or what to ask."""

    want: Want | None = None
    row: Row | None = None
    asked: str = ""
    absent: str = ""  # words of a row that is not on the screen
    part: tuple[float, float] | None = None  # the list it must be in: from where to where across the frame


def _call(what: str, r: Row, under: str = "", also: str = "") -> str:
    return f'click @"{what} next to {_short(_name(r.texts[0]), 60)}{" by " + also if also else ""}{" in " + under if under else ""}"'


def which(target: str, rows: list[Row], cands: list[dict]) -> Told:
    """The row this target speaks of."""
    heads = {fold(_name(r.heading)) for r in rows if r.heading}
    for want in readings(target):
        under = fold(want.under)
        m = _PLACE.match(want.item)
        if m:
            # "first row of Up next", or "first row" where there is one list
            runs = {id(r.run): r.run for r in rows if (_headed(under, r) if under else len(r.run) > 1)}
            n = _NTH[m[1].lower()] if m[1] else int(m[2])
            if len(runs) == 1:
                run = next(iter(runs.values()))
                if n <= len(run):
                    return Told(want, run[n - 1 if n > 0 else -1])
                return Told(want, asked=f"{want.under or 'the list'!r} shows only {len(run)} rows")
            continue
        item = _bare(want.item)
        if len(item) < 2:
            continue
        said = [(k, r) for r in rows if (k := _means(item, r))]
        nth = 0
        if not said and (m := _NTH_OF.match(want.item)):
            nth, item = _NTH[m[1].lower()], _bare(want.item[m.end():])
            said = [(k, r) for r in rows if len(item) >= 2 and (k := _means(item, r))]
        if not said:
            continue
        best = max(k for k, _ in said)
        hits = [r for k, r in said if k == best]
        if under:
            mine = [r for r in hits if _headed(under, r)]
            if not mine and under in heads:
                have = ", ".join(dict.fromkeys(f'"{_short(_name(r.heading))}"' for r in hits if r.heading))
                return Told(want, asked=f'"{_short(want.item)}" is not in the part of "{want.under}" that shows' + (f", only in {have}" if have else "") + ": nothing was clicked", absent=beside._TAIL.sub("", beside._LEAD.sub("", want.item)).strip(),
                            part=next((r.left, r.right) for r in rows if _headed(under, r)))
            if not mine and len(hits) > 1:
                continue
            hits = mine or hits
        if nth and len({id(r.run) for r in hits}) == 1 and nth <= len(hits):
            return Told(want, hits[nth - 1 if nth > 0 else -1])
        if len(hits) == 1 or len({(id(r.run), r.words) for r in hits}) == 1:  # the very same row several times: the first
            return Told(want, hits[0])
        what = " ".join(want.what.split())
        lists = {id(r.run): r for r in sorted(hits, key=lambda r: (r.left, r.y))}
        if len(lists) > 1:
            names = [_short(_name(r.heading), 40) if r.heading else "" for r in lists.values()]
            if all(names) and len(set(map(fold, names))) == len(names):
                return Told(want, asked=f'"{_short(want.item)}" stands in {len(names)} lists and nothing was clicked. Say which: '
                            + ", or ".join(_call(what, r, n) for r, n in zip(lists.values(), names)))
        ways = []
        for r in hits[:5]:
            also = next((_name(t) for t in r.texts[1:] if sum(fold(_name(t)) in o.words for o in hits) == 1), "")
            if also:
                ways.append(_call(what, r, also=_short(also, 40)))
        if ways:
            return Told(want, asked=f'{len(hits)} rows have the words "{_short(want.item)}" and nothing was clicked. Say which: {", or ".join(ways)}')
        return Told(want, asked=f'{len(hits)} rows have the words "{_short(want.item)}" and nothing was clicked. Say the place: click @"{what}, second row of <heading>"')
    # A list like that is here, and none of its rows has these words: the click model would take another row's.
    some = [r for r in rows if len(r.run) > 1 and r.nameless]
    first = next((w for w in readings(target) if w.near and not _PLACE.match(w.item)), None)
    if some and first and re.match(r"\s*(?:the\s+)?[A-Z0-9\"\u201c]", first.item):
        named = [w for w in readings(target) if w.what == first.what]
        short = min((w for w in named if not w.under or fold(w.under) in heads), key=lambda w: len(w.item), default=first)
        text = fold(_LIST.sub("", short.item))
        if not any(text and text in fold(_name(c)) for c in cands):
            part = next(((r.left, r.right) for r in rows if short.under and _headed(fold(short.under), r)), None)
            return Told(short, absent=beside._TAIL.sub("", beside._LEAD.sub("", short.item)).strip(), part=part)
    return Told()


def _kind(what: str, controls: list[dict]) -> list[dict]:
    if re.search(r"check ?box|tick ?box|radio", what, re.I):
        return [c for c in controls if _role(c) in ("checkbox", "radio")]
    return [c for c in controls if _role(c) in _ICONIC] if re.search(r"\b(?:icon|button)\b", what, re.I) else controls


def _plain(what: str) -> str:
    return fold(_KINDS.sub(" ", what)) or fold(what)  # "+" is all sign


def by_name(what: str, r: Row) -> dict | None:
    """The control of this row that is called so, or whose code says so ("btn-trash" for a trash icon)."""
    want = _plain(what)
    for group in (r.own, r.controls):
        hits = [c for c in group if _name(c) and _plain(_name(c)) == want]
        if len(hits) == 1:
            return hits[0]
    asked = {w for w in re.findall(r"[a-z]{3,}", want)}
    hits = [c for c in r.own if not _name(c) and any(w == k or min(len(w), len(k)) >= 4 and (w.startswith(k) or k.startswith(w))
                                                     for w in asked for k in re.findall(r"[a-z]{3,}", _KINDS.sub(" ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f"{c.get('help') or ''} {c.get('id') or ''}")).lower()))]
    return hits[0] if len(hits) == 1 else None


# ------------------------------------------------------------------ in a task

def _patch(gray: np.ndarray, c: dict) -> np.ndarray:
    x, y = _mid(c)
    m = max(6, int(min(c["w"], c["h"]) / 2) - 1)
    return gray[max(0, int(y) - m):int(y) + m, max(0, int(x) - m):int(x) + m].astype(np.int16)


def _same_icon(a: np.ndarray, b: np.ndarray) -> bool:
    """The same drawing, if need be half a pixel beside: another row of the list."""
    if a.shape != b.shape or min(a.shape) < 8:
        return False
    da, best = a - np.median(a), 0.0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            db = np.roll(b, (dy, dx), (0, 1)) - np.median(b)
            p, q = da[2:-2, 2:-2].ravel(), db[2:-2, 2:-2].ravel()
            n = float(np.sqrt((p * p).sum() * (q * q).sum()))
            best = max(best, float((p * q).sum()) / n if n > 200 else 0.0)
    return best >= 0.9


def _kept(known: list[tuple], here, hit: dict):
    """What was said of this icon in another row. In its own column only: of two icons cut by the edge of the list just the edge is seen."""
    return next((said for x, k, said in known if abs(x - _mid(hit)[0]) <= 3 and _same_icon(k, here)), None)


async def _by_sight(agent, frame, gray, r: Row, some: list[dict], what: str) -> dict | None:
    """Which of these controls shows that? The click model sees the row's controls alone, enlarged; the nearest one is taken."""
    from .shapes import look_at

    memo = agent.__dict__.setdefault("_row_icons", {})
    key = fold(what), len(some)
    if (kept := memo.get(key)) is not None and gray is not None:  # the row before: the icon that looks just like it, at the same place
        like = [c for c in some if abs(_mid(c)[0] - kept[0]) <= 3 and _same_icon(kept[1], _patch(gray, c))]
        if len(like) == 1:
            return like[0]
    x0, y0 = min(c["x"] for c in some), min(c["y"] for c in some)
    x1, y1 = max(c["x"] + c["w"] for c in some), max(c["y"] + c["h"] for c in some)
    at = await look_at(agent, frame, (x0, y0, x1 - x0, y1 - y0), 0.3 * max(c["h"] for c in some), what, [(c["x"], c["y"], c["w"], c["h"]) for c in some] if len(some) <= 12 else None)
    if at is None:  # no answer: once more, the row as it stands there
        at = await look_at(agent, frame, (x0, y0, x1 - x0, y1 - y0), 1.5 * max(c["h"] for c in some), what)
    if at is None:
        return None
    hit = min(some, key=lambda c: (max(c["x"] - at[0], 0, at[0] - c["x"] - c["w"]), abs(_mid(c)[0] - at[0])))
    if gray is not None:
        if not any(hit is c for c in r.own):  # it stands with other words of this line: is there one just like it beside these?
            like = [c for c in r.own if not _name(c) and _same_icon(_patch(gray, hit), _patch(gray, c))]
            hit = like[0] if len(like) == 1 else hit
        memo[key] = _mid(hit)[0], _patch(gray, hit)
    return hit


SURE = 0.5  # that an icon shows it, where a button with a name stands in the same row


async def _looks_like(agent, frame, gray, r: Row, hit: dict, what: str) -> tuple[float | None, str]:
    """(how likely this icon shows it, what to say instead of a click when it plainly shows something else): a heart was asked
    for and this is the bin. None: not known. An icon that was looked at once is not looked at again in the next row."""
    from .shapes import YES, look_at, shows

    words = _plain(what)
    known = agent.__dict__.setdefault("_icons_seen", {}).setdefault(words, [])
    here = _patch(gray, hit) if gray is not None else None
    if here is not None and (kept := _kept(known, here, hit)) is not None:
        return kept, ""
    p, sees = await shows(agent, frame, (hit["x"], hit["y"], hit["w"], hit["h"]), words)
    if p is None and getattr(getattr(agent.resolver, "grounder", None), "kind", "") == "planner":
        # The planner's own eyes say no yes or no, but they point at nothing when it is not there: shown the row with its names.
        x0, x1 = min(c["x"] for c in r.texts + r.own), max(c["x"] + c["w"] for c in r.own + [hit])
        at = await look_at(agent, frame, (x0, hit["y"], x1 - x0, hit["h"]), 4, what)
        if at is not None and hit["x"] - 2 <= at[0] <= hit["x"] + hit["w"] + 2 and hit["y"] - 2 <= at[1] <= hit["y"] + hit["h"] + 2:
            p = 0.9
    if p is None or p >= YES:
        if p is not None and here is not None:
            known.append((_mid(hit)[0], here, p))
        return p, ""
    row = _short(_name(r.texts[0]))
    alone = "the only icon" if len(r.own) == 1 else "the nearest icon"
    line = [c for c in r.own if not _name(c)]
    n = next((i for i, c in enumerate(line, 1) if c is hit), 0)
    return p, (f'{alone} in the row "{row}" does not plainly look like "{words}"' + (f' but like "{sees}"' if sees else "") + " and nothing was clicked"
               + (f'. If you mean that one: click @"icon {n} next to {row}"' if n else ". Say what the icon really shows"))


async def _seen_as(agent, frame, gray, hit: dict) -> str | None:
    """What this icon really shows, for the safety gate; the same drawing in another row is not looked at again. None: no answer."""
    from .strips import really

    known = agent.__dict__.setdefault("_icons_called", [])
    here = _patch(gray, hit) if gray is not None else None
    if here is not None and (said := _kept(known, here, hit)):
        return said
    said = await really(agent, frame, (hit["x"], hit["y"], hit["w"], hit["h"]))
    if said and here is not None:
        known.append((_mid(hit)[0], here, said))
        del known[:-40]
    return said


def _gray(frame) -> np.ndarray | None:
    from .shapes import _gray

    try:
        return _gray(frame)
    except Exception:  # noqa: BLE001 - then without it
        return None


async def find(agent, target: str, *, below: bool = True, uia_only: bool = False):
    """(the control this target means in the row of its words, "") or (None, a question); (None, "") when it is not said that
    way or no such row is there: then it goes the way it always went."""
    from .resolve import Found, mac_roles
    from .shapes import NOT_SAID, _sighted
    from .strips import NO_ANSWER

    resolver = agent.resolver
    if not readings(target) or getattr(resolver, "ax_query", None) is None or agent.s.ring.newest() is None:
        return None, ""
    t0, ring = time.perf_counter(), agent.s.ring
    for go in range(2):
        kept = getattr(resolver, "_take_prefetched", lambda: None)() if go == 0 else None
        frame, changes = ring.newest(), getattr(ring, "changes", 0)
        try:
            cands = kept[0] if kept else await resolver.ax_query()
        except Exception:  # noqa: BLE001
            return None, ""
        if not cands:
            return None, ""
        if not kept and hasattr(resolver, "prefetch"):
            resolver.prefetch(cands if getattr(ring, "changes", 0) == changes else None, source=frame)  # for whoever looks next
        cands = clean(cands)
        if any(fold(target) == fold(_name(c)) for c in cands) or beside.pick(target, cands) is not None:
            break  # it has that name after all
        gray = await asyncio.to_thread(_gray, frame)
        rows = await asyncio.to_thread(table, cands, gray)
        said = which(target, rows, cands)
        if said.absent and go == 0 and below and not uia_only and await _scrolled(agent, said.absent, frame, said.part):
            continue
        if said.want and not said.want.strong and said.row is None:
            break
        if said.absent and not said.asked:
            return None, (f'"{_short(said.absent, 60)}" is in no row that shows now, and nothing was clicked: scroll to @"{_short(said.absent, 60)}" first, '
                          "or read the page to see what it is called")
        if said.asked or said.row is None:
            return None, said.asked
        what, r = said.want.what, said.row
        if r.cut:  # its middle may lie under the edge of the list
            if go == 0 and below and not uia_only and await _scrolled(agent, _name(r.texts[0]), frame, (r.left, r.right), force=True):
                continue
            way = "up" if r is r.run[0] and len(r.run) > 1 else "down"
            return None, f'the row "{_short(_name(r.texts[0]))}" is cut off by the edge of its list and nothing was clicked: scroll @"{_short(_name(r.run[len(r.run) // 2].texts[0]))}" {way} 2 first'
        hit = by_name(what, r)
        named, numbered, sees = hit is not None, False, ""
        elsewhere = any(_name(c) and _plain(_name(c)) == _plain(what) and _role(c) in _CONTROLS for c in cands)
        if hit is None and not elsewhere and dots.asked(what) and len(menu := [c for c in r.own if not _name(c) and _role(c) in _ICONIC and dots.drawn(gray, (c["x"], c["y"], c["w"], c["h"]))]) == 1:
            hit = menu[0]  # "More options for Order name badges" speaks of no icon, but this is one, in this very row
        if hit is None and (not said.want.strong or elsewhere):
            break  # "Embed Tweet next to Marie": an entry of the menu that is open there
        some = _kind(what, [c for c in r.controls if not _name(c)])
        own = [c for c in some if any(c is o for o in r.own)]
        if hit is None and not some:
            break
        if hit is None and (m := _COUNT.search(what)):
            n = int(m[1]) if m[1] else _NTH[m[2].lower()]
            line = own or some
            if n > len(line):
                return None, f'the row "{_short(_name(r.texts[0]))}" has {len(line)} icons'
            hit, numbered = line[n - 1 if n > 0 else -1], True
        words = _COUNT.sub(" ", what)
        words = _plain(words) if re.search(r"\w", _KINDS.sub("", words)) else ""
        if hit is None and len(some) == 1 and words and _role(some[0]) in _ICONIC:
            # The row's only icon without a name was clicked whatever was asked for: "heart" beside a button "Like" hit the bin.
            # It has to show it; and where a named button may be the one that is meant, plainly so.
            p, why = await _looks_like(agent, frame, gray, r, some[0], words) if not uia_only else (None, "")
            beside_it = any(_name(c) and _role(c) in _CONTROLS for c in r.own)
            if p is None or beside_it and p < SURE:
                break
            if why:
                return None, why
            hit = some[0]
        elif hit is None and len(some) == 1:
            hit = some[0]
        if hit is not None and not named and _role(hit) in _ICONIC and not uia_only:
            if words and (why := (await _looks_like(agent, frame, gray, r, hit, words))[1]):
                return None, why
            # Without a model that says yes or no the words asked for are all there is: they can only add a question.
            sees = await _seen_as(agent, frame, gray, hit) if _sighted(agent) else words
            if sees is None and not numbered:
                return None, NO_ANSWER
            if not sees and numbered and not getattr(agent, "_only_points", False):
                return None, f"{target!r}: {NOT_SAID}"  # by its number alone, and nobody knows what it is: it may be the bin
        if hit is None and not uia_only and (_KINDS.sub("", what) or not re.search(r"\w", what)):
            hit = await _by_sight(agent, frame, gray, r, some, what)
            if hit is not None and _role(hit) in _ICONIC and (why := (await _looks_like(agent, frame, gray, r, hit, what))[1]):
                return None, why
            if hit is not None and _role(hit) in _ICONIC:
                sees = await _seen_as(agent, frame, gray, hit) if _sighted(agent) else _plain(what)
                if sees is None:
                    return None, NO_ANSWER
        if hit is None and len(own) == 1 and not words:
            hit = own[0]
        if hit is None:
            return None, "" if uia_only else f'the row "{_short(_name(r.texts[0]))}" has {len(some)} icons and a look did not tell which of them is that; nothing was clicked. Say its place from the left as well: click @"{_plain(what) or "heart"}, icon 2 next to {_short(_name(r.texts[0]))}"'
        if hit.get("enabled") is False:
            return None, f"{what!r} in that row is switched off"
        el = mac_roles([hit])[0]
        resolver.last_cands = mac_roles(cands)
        x, y = _mid(hit)
        return Found(int(x), int(y), target, "ax", (time.perf_counter() - t0) * 1000, 1.0, el.get("role", ""), source=frame, element=el, shows=sees or ""), ""
    return None, ""


async def _scrolled(agent, item: str, frame=None, part: tuple[float, float] | None = None, force: bool = False) -> bool:
    """These words stand further down in a list (`part`: in this one), or are cut off by its edge: brought into view."""
    from . import pageact

    if not pageact.on():
        return False
    try:
        across = pageact.share(agent, frame, *part) if part and frame is not None else None
        done, _ = await pageact.scroll_to(agent, item, part=across, force=force, any=True)
    except Exception:  # noqa: BLE001
        return False
    if "in view now" in done:
        agent.resolver.prefetched = None  # what was read before it moved
        return True
    return False


_A_PART = re.compile(r"\b(?:list|panel|pane|side ?bar|bar|area|page|column|table|section|window|menu|results?|feed|chat|document|editor|canvas|map)\b", re.I)


async def list_at(agent, target: str, cands: list[dict] | None) -> tuple[tuple[int, int] | None, str]:
    """Where to turn the wheel for `scroll @"item"`: (a spot in the list that has this item, also when it is out of view, "")
    or (None, why not). (None, ""): nothing is known of it here, then it is looked for as ever."""
    from . import pageact

    frame = agent.s.ring.newest()
    if frame is None or not cands:
        return None, ""
    cands = clean(cands)
    rows = await asyncio.to_thread(table, cands, await asyncio.to_thread(_gray, frame))
    lists = [run for run in {id(r.run): [o for o in r.run if not o.cut] for r in rows}.values() if len(run) >= 3]
    if not lists:
        return None, ""

    def middle(run: list[Row]) -> tuple[int, int]:
        x, y = _mid(run[len(run) // 2].texts[0])
        return int(x), int(y)

    item = _bare(target)
    hits = [(k, r) for r in rows if (k := _means(item, r))]
    whole = [r for k, r in hits if k == max(k for k, _ in hits)]
    runs = {id(r.run): r.run for r in whole if sum(not o.cut for o in r.run) >= 3}
    if runs and len(runs) == len({id(r.run) for r in whole}):
        r = next((r for r in whole if not r.cut), None)
        return (int(_mid(r.texts[0])[0]), int(_mid(r.texts[0])[1])) if r else middle(next(iter(runs.values()))), ""
    headed = [run for run in lists if run[0].heading and fold(_name(run[0].heading)) == item]
    if len(headed) == 1:
        return middle(headed[0]), ""
    if whole or _A_PART.search(target):
        return None, ""
    away = await pageact.places(agent, target) if pageact.on() else None
    if away is None:
        return None, ""
    for x, _, w, _, off in sorted(away, key=lambda p: not p[4]):
        there = [run for run in lists if off and run[0].left <= x + w / 2 <= run[0].right]
        if there:
            return middle(max(there, key=len)), ""
    if away or any(fold(target) in fold(_name(c)) for c in cands) or not re.match(r"\s*(?:the\s+)?[A-Z0-9\"\u201c]", target):
        return None, ""
    shows = "; ".join(f'the list {"" if not run[0].heading else chr(34) + _short(_name(run[0].heading)) + chr(34) + " "}shows "{_short(_name(run[0].texts[0]))}" to "{_short(_name(run[-1].texts[0]))}"' for run in lists[:3])
    return None, f'"{_short(target, 60)}" is not in this window, also not out of view, and nothing was scrolled: {shows}. Name an item of the list to scroll'
