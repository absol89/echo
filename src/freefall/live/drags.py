"""Echo: dragging by direction and distance, and what a drag did.

`drag @"the cube" left 120 down 40` becomes a drag between two known points, so everything after it (gate, target
checks, recipe) sees an ordinary `drag @tN @tM`. 2026-12-22: with only `drag @"from" @"to"` a cube was "turned" by
dragging it onto whatever words stood around it. `drag @"slider handle" until 37` is in sliders.py."""

from __future__ import annotations

import asyncio
import re
from io import BytesIO

from PIL import Image, ImageChops

from .resolve import Found, describe
from . import sliders, surface, turns
from .results import quoted

SCREEN = 1280  # a small model's distances are pixels of a screen this wide, whatever the picture's own size
OF_SCREEN, OF_PICTURE = "(the whole screen is 1280 wide)", "(in pixels of the picture you see)"
DEFAULT = 100  # `drag @"x" left` without a distance
WAYS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
_START = r'^\s*drag\s+(?:@?"([^"]+)"|@(t\d+)\b)[\s,]*'
_WAY = r"(?:to\s+)?(?:the\s+)?(left|right|up|down)(?:wards?)?\b"
_NUM = r"(\d{1,4})(?:\.\d+)?\s*(?:px|pixels?)?\b"
_MOVE = re.compile(rf"(?:by\s+)?(?:{_WAY}(?:\s*(?:by\s+)?{_NUM})?|{_NUM}\s*{_WAY})[\s,]*(?:and\s+)?", re.I)
_REST = re.compile(r"(?:slowly|gently|carefully|smoothly|a (?:bit|little))?[\s.]*$", re.I)
_DRAG = re.compile(_START + r"(.+)$", re.I | re.S)
_UNTIL = re.compile(_START + rf'(?:{_WAY}\s+)?until\s+(?:it\s+(?:says|is|shows)\s+)?"?(-?\d+(?:[.,]\d+)?)\s*%?"?\s*$', re.I)
_NUMBER = re.compile(r"(?<![\w.,])[-\u2212]?\d+(?:[.,]\d+)?(?![\w]*[:/]\d)")
_BARE = re.compile(r"\W{0,2}\d[\d.,]*\s*(?:%|\w{1,3})?")
# A clock or a countdown changes by itself.
_TICKS = re.compile(r"\d:\d\d|\d\s*(?:s|secs?|seconds?|min|mins|minutes?|ms|fps|[ap]m)\b", re.I)


def parse(line: str) -> tuple[str, int, int] | None:
    """('@"the cube"', dx, dy) of a drag by direction and distance, else None."""
    m = _DRAG.match(line)
    if not m:
        return None
    rest = m[3].strip()
    dx = dy = at = 0
    while move := _MOVE.match(rest, at):
        way = WAYS[(move[1] or move[4]).lower()]
        far = int(move[2] or move[3] or DEFAULT)
        dx, dy, at = dx + way[0] * far, dy + way[1] * far, move.end()
    if not at or not _REST.match(rest, at) or not (dx or dy):
        return None
    return (f'@"{m[1].strip()}"' if m[1] else f"@{m[2]}"), dx, dy


def set_picture(agent, seen, screen, width: int) -> None:
    """What one pixel of the planner's picture is on the screen. It measures distances in the picture it sees: when that
    grew from 1280 to 1568 wide, every drag went 1.2 times too far, and a tree off the page (2026-12-23)."""
    part = (getattr(seen, "meta", None) or {}).get("sight")
    sent = seen.width if part else min(seen.width, width or seen.width)
    agent._per_px = (part[2] if part else screen.width) / max(1, sent)


def per_px(agent, frame) -> float:
    return getattr(agent, "_per_px", None) or (frame.width / SCREEN if frame else 1.0)


def words(dx: int, dy: int) -> str:
    return " ".join(f"{way} {abs(n)}" for n, way in ((dx, "right" if dx > 0 else "left"), (dy, "down" if dy > 0 else "up")) if n)


def tidy(line: str) -> str | None:
    """The one way such a line is written further on."""
    if turn := turns.tidy(line):
        return turn
    got = parse(line)
    return f"drag {got[0]} {words(*got[1:])}" if got else None


def _under(cands, x: int, y: int) -> dict | None:
    """The smallest thing Windows lists at a point."""
    hits = [c for c in cands or [] if c.get("w", 0) > 0 and c.get("h", 0) > 0
            and c["x"] <= x < c["x"] + c["w"] and c["y"] <= y < c["y"] + c["h"]]
    return min(hits, key=lambda c: c["w"] * c["h"], default=None)


async def as_ends(agent, line: str) -> tuple[str, str | None]:
    """(`drag @tN @tM`, None), the line as it was, or (line, why not). The end is a target like any other: with what
    lies under it, so a drop on a button or a bin is judged as if it had been named."""
    got = parse(line)
    if got is None:
        return line, None
    start, dx, dy = got
    if start.startswith('@"'):
        name = start[2:-1]
        hit = await agent._find(name)
        if hit is None:
            seen = agent.resolver.visible_labels()
            return line, f"could not find {name!r} on screen" + (f"; visible: {'; '.join(seen)}" if seen else "")
        if why := agent._gone(name, hit):
            return line, why
        start = "@" + agent._ref(hit, name)
    elif (hit := agent.refs.get(start[1:])) is None:
        return line, f"unknown ref {start[1:]}"
    frame = hit.source or agent.s.ring.newest()
    if frame is None:
        return line, "no screen to drag on"
    scale = per_px(agent, frame)
    x = min(max(round(hit.x + dx * scale), 2), frame.width - 3)
    y = min(max(round(hit.y + dy * scale), 2), frame.height - 3)
    if abs(x - hit.x) + abs(y - hit.y) < 2:
        return line, f"drag {words(dx, dy)}: it is at the edge of the screen already"
    under = _under(await agent._scroll_cands(True), x, y)
    end = Found(x, y, describe(under) if under else "", "drag", 0, role=(under or {}).get("role", ""), source=frame,
                job_id=hit.job_id, foreground=hit.foreground, element=under)
    return f"drag {start} @{agent._ref(end)}", None


# ------------------------------------------------------------------ what it did


def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def _name(c: dict) -> str:
    return " ".join(str(c.get("title") or c.get("label") or "").split())


def _says(c: dict) -> str:
    """What it shows: its value, or for a plain text its words."""
    return " ".join(str(c.get("value") or "").split()) or (_name(c) if _role(c) == "text" else "")


def _pairs(before, after):
    """The same thing in two lists: by role and name where that is one of a kind, else by its place. A bare number by
    its place first: the same number may stand somewhere else."""
    def by_name(cands):
        out: dict = {}
        for c in cands:
            out.setdefault((_role(c), _name(c)), []).append(c)
        return out

    before, after = [c for c in before or [] if "x" in c], [c for c in after or [] if "x" in c]
    was, now = by_name(before), by_name(after)
    for c in before:
        key = (_role(c), _name(c))
        bare = _role(c) == "text" and _BARE.fullmatch(_name(c))
        if _role(c) == "text" and (bare or key not in now):
            near = [d for d in after if _role(d) == "text" and abs(d["y"] - c["y"]) <= 4
                    and min(abs(d["x"] - c["x"]), abs(d["x"] + d["w"] / 2 - c["x"] - c["w"] / 2)) <= 4
                    and (_BARE.fullmatch(_name(d)) if bare else (_role(d), _name(d)) not in was)]
            if len(near) == 1:
                yield c, near[0]
                continue
        if key[1] and len(was[key]) == 1 and len(now.get(key, ())) == 1:
            yield c, now[key][0]


def _far(c: dict, x: int, y: int) -> float:
    return max(c["x"] - x, x - c["x"] - c["w"], 0) + max(c["y"] - y, y - c["y"] - c["h"], 0)


def changed(before, after, x: int, y: int) -> list[tuple[dict, dict]]:
    """What says something else now, nearest to the point first."""
    out = [(c, d) for c, d in _pairs(before, after) if _says(c) and _says(d) and _says(c) != _says(d)
           and not _TICKS.search(_says(c)) and not _TICKS.search(_says(d))]
    return sorted(out, key=lambda p: _far(p[0], x, y))


def _picture(before, after, start, end) -> tuple[bool, bool] | None:
    """Did the picture change around the start, and around the end?"""
    if before is None or after is None or (before.width, before.height) != (after.width, after.height):
        return None

    def gray(frame):
        with Image.open(BytesIO(frame.jpeg)) as img:
            img.draft("L", (frame.width // 4, frame.height // 4))
            return img.convert("L")

    try:
        diff = ImageChops.difference(gray(before), gray(after))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    k = diff.width / before.width

    def near(p):
        x, y = int(p[0] * k), int(p[1] * k)
        return sum(diff.crop((x - 5, y - 5, x + 6, y + 6)).histogram()[24:]) >= 4

    return near(start), near(end)


def _parts(before, was, after, cands, start, scale) -> list[str]:
    """What moved on the thing that was dragged (the sides of a cube, a town on a map), and how far it is from its middle.
    Only what Windows' places and the picture both say."""
    a, b = surface.gray(before), surface.gray(after)
    box = surface.changed_box(a, b, start, before.width) if before is not None else None
    if box is None or box[2] * box[3] > .6 * before.width * before.height:
        return []
    mx, my = box[0] + box[2] / 2, box[1] + box[3] / 2
    movers = [(c, d) for c, d in turns.moved(was, cands) if turns.within(c, box, 0) and turns.within(d, box, 0)]
    out = []
    for c, d in sorted(movers, key=lambda p: abs(turns.mid(p[1])[0] - mx) + abs(turns.mid(p[1])[1] - my))[:2]:
        (cx, cy), (x, y) = turns.mid(c), turns.mid(d)
        went = words(round((x - cx) / scale), round((y - cy) / scale))
        if not went or not surface.changed_box(a, b, (x, y), before.width):
            continue
        off = [f"{abs(n)} {way}" for n, way in ((round((x - mx) / scale), "right" if x > mx else "left"), (round((y - my) / scale), "below" if y > my else "above")) if abs(n) > 3]
        out.append(f"{quoted(_name(d), 30)} moved {went}, now " + (f"{' and '.join(off)} of the middle of what you dragged".replace("above of", "above").replace("below of", "below") if off else "in the middle of what you dragged"))
    return out


def note(line, trace, before, was, after, cands, scale=None) -> str:
    """What the last drag did, from the looks before and after it. "" when nothing is known for sure."""
    m = next((m for t in reversed(trace[-12:]) if isinstance(t, dict) and "line" in t
              for m in [re.match(r"drag (\d+) (\d+) (\d+) (\d+)", str(t["line"]))]), None)
    if not m or turns.is_turn(line):  # such a line has said it itself
        return ""
    x1, y1, x2, y2 = map(int, m.groups())
    scale = scale or ((after.width / SCREEN) if after is not None else 1)
    out = []
    said = m[1].strip().lower() if (m := re.match(r'\s*drag\s+@?"([^"]+)"', line, re.I)) else None
    named = [c for c in was or [] if said and _name(c).lower() == said]
    thing = named[0] if len(named) == 1 else _under([c for c in was or [] if _role(c) not in ("document", "window", "pane")], x1, y1)
    if thing and _name(thing):
        same = next((d for c, d in _pairs(was, cands) if c is thing), None)
        if same:
            dx = round((same["x"] + same["w"] / 2 - thing["x"] - thing["w"] / 2) / scale)
            dy = round((same["y"] + same["h"] / 2 - thing["y"] - thing["h"] / 2) / scale)
            if abs(dx) + abs(dy) >= 3:
                out.append(f"{quoted(_name(thing), 40)} moved {words(dx, dy)}")
    if not out:
        out = _parts(before, was, after, cands, (x1, y1), scale)
    told = set()
    for c, d in changed(was, cands, x1, y1):
        if (pair := (_says(c), _says(d))) not in told and len(told) < 2:
            told.add(pair)
            what = "" if _role(c) == "text" else f"{quoted(_name(c), 40)}: "
            out.append(f"{what}{quoted(pair[0], 30)} became {quoted(pair[1], 30)}")
    if not out and (seen := _picture(before, after, (x1, y1), (x2, y2))) == (True, False):
        out.append("the picture changed where the drag began, nothing arrived at its end")
    return f" The drag: {'; '.join(out)}." if out else ""


# ------------------------------------------------------------------ until a number is right


def is_until(line: str) -> bool:
    """A drag that Echo watches itself: until a number is right, or until a part of the thing is in front (turns.py)."""
    return bool(_UNTIL.match(line)) or turns.is_turn(line)


def _number(c: dict) -> float | None:
    found = _NUMBER.findall(_says(c))
    return float(found[0].replace("\u2212", "-").replace(",", ".")) if len(found) == 1 else None


async def _look(agent) -> list[dict]:
    try:
        async with asyncio.timeout(1.0):
            return await agent.resolver.ax_query() or []
    except Exception:  # noqa: BLE001 - nothing read is nothing known
        return []


async def until(agent, line: str, *, tries: int = 6) -> dict:
    """Until the number that goes with it is right (sliders.py), or a part of the thing is in front (turns.py)."""
    if turns.is_turn(line):
        return await turns.turn(agent, line)
    m = _UNTIL.match(line)
    return await sliders.until(agent, f'@"{m[1].strip()}"' if m[1] else f"@{m[2]}", float(m[4].replace(",", ".")), m[3].lower() if m[3] else None, tries)
