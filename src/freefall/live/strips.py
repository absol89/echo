"""Echo: the small icons of a toolbar, as one row whatever Windows calls them.

2026-12-23: a route page with four buttons all called "mode" (car, bus, walk, bicycle) and three without a name below them. The
planner read "3 icons under mode", asked ten times for "bus icon, icon 2 under mode" and switched ferries on and off. And
"swap icon" or "bookmark icon", which stand in no list, were looked for on the whole screen: right in 31 of 61 tries, and in 52
of 61 when the click model sees only the page's nameless icons, cut apart and enlarged, in a quarter of the time."""

from __future__ import annotations

import re
import time

import numpy as np

from .uimap import fold

ICON = 64  # the largest side of one, in frame pixels
_SMALL = ("button", "link", "menuitem", "image")


def _small(c: dict, role) -> bool:
    return role(c) in _SMALL and 7 <= min(c.get("w", 0), c.get("h", 0)) and max(c["w"], c["h"]) <= ICON and c["w"] <= 1.35 * c["h"]


def shared(cands: list[dict], role, name) -> list[dict]:
    """Windows' list, where a name that three or more icons beside each other have is no name: it goes to `shared`."""
    by: dict[tuple, list[dict]] = {}
    for c in cands:
        if _small(c, role) and len(said := name(c)) >= 3:
            by.setdefault((role(c), fold(said)), []).append(c)
    gone: dict[int, str] = {}
    for (_, _), some in by.items():
        if len(some) < 3:
            continue
        for across in (True, False):
            at, on, size = ("x", "y", "w") if across else ("y", "x", "h")
            lines: list[list[dict]] = []
            for c in sorted((c for c in some if id(c) not in gone), key=lambda c: (round(c[on] / 4), c[at])):
                last = lines[-1][-1] if lines else None
                # Across a toolbar with some room between; one below the other only when they touch: else it is a list with a
                # button in every row, and each belongs to its row.
                if last is not None and abs(c[on] - last[on]) <= 3 and -2 <= c[at] - last[at] - last[size] <= (2.5 if across else 0.35) * c[size]:
                    lines[-1].append(c)
                else:
                    lines.append([c])
            for line in lines:
                if len(line) >= 3:
                    gone.update({id(c): name(c) for c in line})
    return [{**{k: v for k, v in c.items() if k not in ("title", "label", "placeholder")}, "shared": gone[id(c)]} if id(c) in gone else c for c in cands]


def join(found: list, texts: list[dict]) -> list:
    """The parts of one toolbar as one row: with a wide gap in it, or with some icons that share a name and some that have none.
    Told apart, "icon 3 under Flyer" could be in either."""
    from .shapes import Group

    out: list = []
    for g in sorted(found, key=lambda g: (g.box[1], g.box[0])):
        x, y, w, h = g.box
        last = next((o for o in out if g.kind == o.kind == "icon" and g.rows == o.rows == 1 and g.elements and o.elements and abs(o.box[1] - y) <= 3 and abs(o.box[3] - h) <= 4
                     and g.where == o.where != "" and g.anchor is o.anchor and o.box[0] + o.box[2] <= x
                     and not any(o.box[0] + o.box[2] <= t["x"] and t["x"] + t["w"] <= x and min(y + h, t["y"] + t["h"]) > max(y, t["y"]) for t in texts)), None)
        if last is None:
            out.append(g)
            continue
        one = Group([last.cells[0] + g.cells[0]], "icon", last.role)
        for part, k in ((last, 0), (g, last.cols)):
            one.states.update({(0, c + k): v for (_, c), v in part.states.items()})
            one.elements.update({(0, c + k): v for (_, c), v in part.elements.items()})
        one.where, one.anchor, one.about, one.shared = last.where, last.anchor, last.about, last.shared if last.shared == g.shared else ""
        out[out.index(last)] = one
    return out


def lit(rgb: np.ndarray, g, at: tuple[float, float], scale: float = 1.0) -> set[int]:
    """Which icons of this row stand on a ground of another colour than the others: switched on, as far as one can see. A grey
    ground is only the mouse that rests there."""
    grounds = []
    for x, y, w, h in g.cells[0]:
        x0, y0, x1, y1 = (int((v - o) * scale) for v, o in ((x, at[0]), (y, at[1]), (x + w, at[0]), (y + h, at[1])))
        part = rgb[max(0, y0):y1, max(0, x0):x1].astype(np.int16)
        if min(part.shape[:2], default=0) < 6:
            return set()
        k = max(1, min(part.shape[:2]) // 8)
        inner = part[k:-k, k:-k]
        ring = np.concatenate([inner[:k].reshape(-1, 3), inner[-k:].reshape(-1, 3), inner[:, :k].reshape(-1, 3), inner[:, -k:].reshape(-1, 3)])
        grounds.append(np.median(ring, axis=0))
    if len(grounds) < 3:
        return set()
    plain = np.median(np.array(grounds), axis=0)

    def colour(v) -> float:
        return float(v.max() - v.min())

    on = {i for i, v in enumerate(grounds) if np.abs(v - plain).max() >= 12 and (colour(v) - colour(plain) >= 10 or np.abs(v - plain).max() >= 90)}
    return on if len(on) <= len(grounds) / 2 else set()


_GROUP = r"(?:row|bar|tool ?bar|strip|group|column|rail|buttons?|icons?)"
_NUMBER = re.compile(r"\b(?:icon|button|symbol|number|no\.?|#)\s*#?(\d{1,2})\b|^(\d{1,2})$")
_DEED = re.compile(r"\b(?:(?:dust|recycle|rubbish|trash|waste)?\s?bin|waste ?(?:paper )?basket|garbage(?: can)?|rubbish|trash(?: ?can)?)\b|\bpaper (?:air)?planes?\b", re.I)


def deed(shows: str) -> bool:
    """A picture that stands for deleting or sending. The word lists of the safety gate have the deeds, not their pictures."""
    return bool(_DEED.search(shows or ""))


NO_ANSWER = "the click model did not answer in time about that icon, and nothing was clicked: write the same line once more"
_DANGER = ("trash can", "paper plane")
LIKE = 0.3  # for these two. 2026-12-23: two bins and two planes had 0.99, 70 other icons at most 0.16, but a box for "archive" 0.46: that asks, too


async def really(agent, frame, box) -> str | None:
    """What the icon that is about to be clicked shows, for the safety gate: never the words it was asked for with, because
    those may be wrong ("link" was taken for undo). Asked outright about the bin and the paper plane: in its own words the
    click model calls a highlighter a microscope. None: no answer, and then it is not clicked."""
    from .shapes import describe, shows

    agent.__dict__["_icons_until"] = max(agent.__dict__.get("_icons_until", 0), time.monotonic() + 1.5)  # found: this is never cut short
    for what in _DANGER:
        p = (await shows(agent, frame, box, what, brief=True))[0]
        if p is None:
            return None
        if p >= LIKE:
            return what
    return await describe(agent, frame, box)


NAME_S = 4.0  # for all looks at icons for one name, then nothing is clicked


def start(agent) -> None:
    """A new name is looked for: its seconds start now."""
    agent.__dict__["_icons_until"] = time.monotonic() + NAME_S


def out_of_time(what: str, n: int) -> str:
    """The answer when none of the page's icons showed it in time."""
    from .shapes import _short

    return f'"{_short(what)}" was not found among the {n} icons without names in {NAME_S:.0f} seconds, and nothing was clicked. Say what the icon really shows, or where it is'


def left(agent) -> float:
    """Seconds that may still be spent on the icons for this name."""
    return getattr(agent, "_icons_until", float("inf")) - time.monotonic()


def told(target: str, found: list):
    """What a target means that names one of the groups by the name all its icons have: "bus icon in the mode row", "bus mode",
    "second mode", "icon 2 of mode". None: it does not, or two groups have that name."""
    from .shapes import _NTH, Want

    text = " ".join(fold(target).split()).strip(" .,;")
    named = {fold(g.shared): g for g in found if g.shared}
    hits = [n for n in named if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)]
    if len(hits) != 1 or sum(fold(g.shared) == hits[0] for g in found if g.shared) != 1:
        return None
    left = re.sub(rf"(?:(?:^|\s)(?:in|on|of|under|from|at|for|next to|below|beside))?(?:\s+the)?(?:^|\s)(?:{_GROUP}\s+)?(?<!\w){re.escape(hits[0])}(?!\w)(?:\s+{_GROUP}(?!\s*#?\d))?", " ", text, count=1).strip(" ,:=(-")
    n, m = 0, _NUMBER.search(left)
    if m:
        n, left = int(m[1] or m[2]), left[:m.start()] + " " + left[m.end():]
    elif m := re.search(rf"^(?:the\s+)?({'|'.join(_NTH)})\b(?!\s+row)", left):
        n, left = _NTH[m[1]], left[m.end():]
    what = " ".join(re.sub(r"\b(?:the|an?|icon|button|symbol|one)\b|[,()]", " ", left).split())
    if not n and not what or len(what) > 40:
        return None
    return Want(1, n, beside=named[hits[0]].shared, icon=what, kind="count" if n else "icon", noun="icon")


def handle(g, col: int) -> str:
    """How the planner says this one: `icon 2 of mode`. "" when the row has no words of its own."""
    from .shapes import _name, _short

    return f"icon {col + 1} of {_short(g.shared, 24)}" if g.shared else f"icon {col + 1} {g.where} {_short(_name(g.anchor), 24)}" if g.anchor else ""


def switched(g) -> list[int]:
    """The icons of the row that are switched on, by Windows' word or else by their ground. From 1."""
    return sorted(c + 1 for (_, c), v in g.states.items() if v in ("on", "selected")) or sorted(c + 1 for c in g.lit)


def after_click(found: list, x: float, y: float) -> str:
    """For the result of a click on one of a row: which one is switched on now. "" when nothing shows it."""
    for g in found:
        if g.kind != "icon" or g.rows != 1 or g.cols < 3:
            continue
        for c, (cx, cy, w, h) in enumerate(g.cells[0]):
            if cx <= x <= cx + w and cy <= y <= cy + h and (on := switched(g)):
                name = f' of "{g.shared}"' if g.shared else ""
                sure = "is" if any(v in ("on", "selected") for v in g.states.values()) else "looks"
                if c + 1 in on:
                    return f" The icon you clicked (icon {c + 1}{name}) {sure} switched on now."
                return f" Icon {' and '.join(map(str, on))}{name} {'are' if sure == 'is' and len(on) > 1 else 'look' if len(on) > 1 else sure} switched on; you clicked icon {c + 1}."
    return ""


async def shown(agent, frame, boxes: list) -> list[str]:
    """What each of these icons seems to show, in a few words. Only when nothing was clicked: about 0.15 s for each."""
    import asyncio

    from .shapes import describe

    out: list[str] = []
    try:
        async with asyncio.timeout(max(0.6, min(NAME_S, left(agent)))):
            for b in boxes[:12]:
                out.append(await describe(agent, frame, b))
                if len(out) == 3 and not any(out):
                    break  # nobody tells
    except Exception:  # noqa: BLE001 - then what is known so far
        pass
    return out


ONE_BY_ONE = 20  # icons that are asked about in turn, 0.1 to 0.2 s each
ALL_S = 6.0  # for all of them
_WAY = re.compile(r"\b(?:left|right|up|down|previous|prev|next|back|backwards?|forwards?|undo|redo|rewind|(?:counter|anti)?-?clockwise)\b", re.I)


def names_a_way(what: str) -> bool:
    """Icons that differ only by where they point: the click model took "left" for "rotate left"."""
    return bool(_WAY.search(what))


async def one_by_one(agent, frame, boxes: list, what: str) -> int:
    """Each icon alone: does it show that? Then the click model points among those that come close, and nothing else. -1: none.
    2026-12-23: pointing among 18 icons missed the highlighter, which had 0.68 here and the others at most 0.03; "rotate left",
    "previous" and the like: 10 of 10 this way, 7 when it pointed among all, 8 by the best score alone."""
    from .shapes import YES, _count, look_at, shows

    if not 2 <= len(boxes) <= ONE_BY_ONE:
        return -1
    got: list[float] = []
    ends = time.monotonic() + min(ALL_S, left(agent))
    for b in boxes:
        p = (await shows(agent, frame, b, what, brief=True))[0]
        if p is None:
            return -1  # the click model does not answer: not once more for each icon
        if time.monotonic() > ends:
            _count(agent, "cut")
            return -1  # it is too slow now
        got.append(p)
    top = max(got)
    close = [i for i, p in enumerate(got) if p >= max(top / 4, 0.05)]
    if top < YES or len(close) > 4:
        return -1
    if len(close) == 1:
        return close[0]
    some = [boxes[i] for i in close]
    x, y = min(b[0] for b in some), min(b[1] for b in some)
    at = await look_at(agent, frame, (x, y, max(b[0] + b[2] for b in some) - x, max(b[1] + b[3] for b in some) - y), 2, f"{what} icon", some)
    if at is None:
        return -1
    n = min(close, key=lambda i: abs(boxes[i][0] + boxes[i][2] / 2 - at[0]) + abs(boxes[i][1] + boxes[i][3] / 2 - at[1]))
    return n if got[n] >= YES else -1


async def refusal(agent, frame, g, what: str) -> str:
    """None of the row shows it: what each one seems to show, so that one more step by number is enough."""
    from .shapes import _name, _short

    name = f'of "{_short(g.shared, 24)}"' if g.shared else f'{g.where} "{_short(_name(g.anchor))}"' if g.anchor else "of that row"
    seen = await shown(agent, frame, g.cells[0])
    out = f'none of the {g.cols} icons {name} plainly shows "{what}", and nothing was clicked'
    if any(seen):
        out += ". They seem to show: " + ", ".join(f"{i + 1} {t or '?'}" for i, t in enumerate(seen))
    say = handle(g, 1)
    return out + (f'. Look at the picture and say the one you mean by its number alone: click @"{say}"' if say else ". Say what the icon really shows")


_BAR = re.compile(r"^(?:the\s+)?(.{1,40}?)\s+(?:icon|button|symbol)(?:\s+(?:in|on|at|of|from)\s+(?:the\s+)?(?:\w+\s+)?(?:tool ?bar|bar|top|bottom|side|sidebar|rail|page|editor|player|controls|header|footer|left|right|corner)\b.*"
                  r"|\s*,(?!.*(?:\d|\b(?:row|first|second|third|last|next to|under|below|above|of|in)\b)).{2,40})?$", re.I)


def wanted(target: str) -> str:
    """"swap icon", "bold button in the toolbar" -> what it shows. "" when it is said in another way."""
    m = _BAR.match(" ".join(target.split()))
    return m[1] if m and not re.search(r"\b(?:next to|beside|under|below|above|row|first|second|third|last|icon|button)\b", m[1], re.I) else ""


def loose(cands: list[dict], held: set[int]) -> list[dict]:
    """The nameless icons of the page (or of the window in front, without one) that are in no row of a list."""
    from .shapes import _box, _inside, _name, _named, _role, _speaks

    pages = [_box(c) for c in cands if _role(c) == "document" and c.get("w", 0) >= 60 and c.get("h", 0) >= 60]
    page = max(pages, key=lambda b: b[2] * b[3]) if pages else None
    cands = shared(cands, _role, _name)
    some = [c for c in cands if _small(c, _role) and not _name(c) and c.get("enabled") is not False
            and (page is None or _inside(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2, page)) and (c["x"], c["y"]) not in held]
    said = _speaks([_box(c) for c in some], _named(cands)) if some else []
    return sorted((c for c, s in zip(some, said) if not s), key=lambda c: (round(c["y"] / 12), c["x"]))


_FIRST = re.compile(r"^\s*(?:the\s+)?(?:(?:first|second|third|fourth|fifth|sixth|last|left|right|top|bottom|upper|lower|middle)\s+)*", re.I)
NOT_AT_ALL = 0.03  # for a word that is no picture ("Settings"): its icon need not be sure to "show" it, only not plainly something else


async def plainly_not(agent, target: str, hit) -> str:
    """The look at the whole screen always points at something. When that is an icon without a name which plainly shows something
    else than was asked for, this says so and nothing is clicked. "": it may be the one, or it is no such icon."""
    from . import rows as lists
    from .shapes import YES, _box, _name, _role, _short, _sighted, parse, shows

    want = parse(target)
    said = next(iter(lists.readings(target)), None)
    what = wanted(target) or (said.what if said else "") or (want.icon if want and want.kind in ("icon", "count") else "")
    plain = not (re.search(r"\b(?:icon|button|symbol)\b", target, re.I) or said)  # "third light bulb" was clicked on a sofa (2026-12-23)
    what = _FIRST.sub("", target).strip() if plain else lists._plain(what)
    frame = agent.s.ring.newest()
    if not re.search(r"\w", what) or what in ("icon", "button", "symbol") or frame is None or plain and len(what) > 40:
        return ""
    cands = shared(lists.clean(getattr(agent.resolver, "last_cands", None) or []), _role, _name)
    over = [c for c in cands if _small(c, _role) and c["x"] <= hit.x <= c["x"] + c["w"] and c["y"] <= hit.y <= c["y"] + c["h"]]
    if not over or any(_name(c) for c in over):
        return ""
    box = _box(min(over, key=lambda c: c["w"] * c["h"]))
    p, sees = await shows(agent, frame, box, what)
    if p is None:
        return NO_ANSWER if _sighted(agent) else ""
    if p >= (NOT_AT_ALL if plain else YES):
        if (seen := await really(agent, frame, box)) is None:
            return NO_ANSWER
        hit.shows = seen
        return ""
    return (f'"{_short(what)}" was not found: the nearest icon looks like "{sees}"' if sees else f'"{_short(what)}" was not found: the nearest icon does not plainly show it') + \
        ", and nothing was clicked. Say what the icon really shows, or where it is"
