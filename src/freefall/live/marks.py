"""Echo: numbers on the icons that have no name, in the picture the planner gets.

2026-12-23: in an editor whose buttons Windows calls "format", "button" and "icon", the planner knew what it wanted ("the
highlighter, right of the A") and said so fifteen times; the small click model called that icon letter, microscope and
eraser, and nothing was clicked. Who sees best should point: each icon without a name gets a small number under it, and the
planner says `click @"#7 (highlighter)"`. What is clicked is the button Windows lists at that place, if it is still there with
the same words around it, and the look for a bin or a paper plane stays before the click."""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from io import BytesIO

import numpy as np

from ..types import Frame
from . import strips

MOST = 60
# 2026-12-23, a page of 16 icons read by the planner: at 48 a cooking pot was a bathtub and a tree a lamp in 4 of 4 answers, at 62
# the pot was a toilet, at 77 and 96 all were right.
CELL = 78  # pixels for one enlarged icon
SMALL = 48  # only when there are many
SHIFT = 5  # frame pixels an icon may have moved
_SAID = re.compile(r"^\s*(?:the\s+)?(?:(?:icon|button|symbol|number|no\.?)\s*)?(#)?\s*(\d{1,2})\b(?:\s*[(:,\-\u2013\u2014]\s*(.*?)\)?|\s+(.*))?\s*$", re.I)


@dataclass(frozen=True)
class Mark:
    n: int
    role: str
    box: tuple[float, float, float, float]
    near: tuple[tuple[str, float, float], ...]  # names around it, and where they stand from it
    own: tuple[tuple[str, float, float], ...] = ()  # those that are there only once: they tell one row of a list from the next


def on() -> bool:
    return os.environ.get("ECHO_PLAN_MARKS", "1") != "0"


def _around(c: dict, named: list[dict], name) -> tuple:
    x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
    some = sorted(named, key=lambda o: abs(o["x"] - x) + 2 * abs(o["y"] - y))
    often = Counter(name(o) for o in named)
    near, own = some[:3], [o for o in some if often[name(o)] == 1][:4]
    return tuple(tuple((name(o), o["x"] - c["x"], o["y"] - c["y"]) for o in part) for part in (near, own))


def _stays(m: Mark, now: dict[str, list[tuple[float, float]]]) -> bool:
    """Is it the same thing, by the names around it? `now`: where each name stands from that place. With "Alice" deleted, the
    bin of "Bob" stands where hers was, beside the same "Edit"."""
    def there(t, dx, dy):
        return any(abs(x - dx) <= 2 * SHIFT and abs(y - dy) <= 2 * SHIFT for x, y in now.get(t, ()))

    if not m.own:
        return not m.near or any(there(*o) for o in m.near)
    # A zoom of "100 %" beside it may have changed. Then nothing around it may have moved, and most of it is still there.
    still = [there(*o) for o in m.own]
    return still[0] or not any(o[0] in now and not s for o, s in zip(m.own, still)) and 2 * sum(still) >= len(still) > 1


def _bars(icons: list[dict]) -> list[dict]:
    """Bar by bar, not line by line: a column of rooms at the left has numbers that follow each other."""
    left, out = list(icons), []
    while left:
        bar, more = [], [left.pop(0)]
        while more:
            bar += more
            near = [c for c in left if any(
                abs(c["y"] + c["h"] / 2 - o["y"] - o["h"] / 2) < 6 and max(c["x"], o["x"]) - min(c["x"] + c["w"], o["x"] + o["w"]) < 1.2 * max(c["w"], o["w"])
                or abs(c["x"] + c["w"] / 2 - o["x"] - o["w"] / 2) < 6 and max(c["y"], o["y"]) - min(c["y"] + c["h"], o["y"] + o["h"]) < 1.2 * max(c["h"], o["h"])
                for o in more)]
            left, more = [c for c in left if not any(c is o for o in near)], near
        out += sorted(bar, key=lambda c: (round(c["y"] / 12), c["x"]))
    return out


def _same(m: Mark, o: Mark) -> bool:
    """`o` is from the picture before."""
    now: dict = {}
    for t, dx, dy in {*m.near, *m.own}:
        now.setdefault(t, []).append((dx, dy))
    return m.role == o.role and all(abs(a - b) <= SHIFT for a, b in zip(m.box, o.box)) and (not m.near or _stays(o, now))


def numbered(marks: list[Mark], before: list[Mark] | None) -> list[Mark]:
    """An icon that is still where it was keeps its number, and a new one gets one that was not just used: the planner writes
    "#2 (lamp)" from what it did two steps ago, and #2 had become the sofa (2026-12-23)."""
    old = {i: o.n for i, m in enumerate(marks) if (o := next((o for o in before or () if _same(m, o)), None))}
    top = max((o.n for o in before or ()), default=0)
    if not old or top + len(marks) - len(old) > 99 or len(set(old.values())) < len(old):
        return marks
    out = []
    for i, m in enumerate(marks):
        if i not in old:
            top += 1
        out.append(replace(m, n=old.get(i, top)))
    return out


def again(marks: list[Mark], past: list[Mark]) -> list[Mark]:
    """`numbered`, against all pictures of this task: back in a room it has been in, the lamp has the number it had there. The
    numbers of one page had grown to #71 by switching to and fro. `past` is kept up here, the newest last."""
    out = numbered(marks, past[::-1])
    if out is marks and marks:  # it starts at 1 again
        past.clear()
    past[:] = [o for o in past if o.n not in {m.n for m in out}] + out
    return out


def of(cands: list[dict] | None) -> list[Mark]:
    from . import rows
    from .shapes import _name, _role

    if not on() or not cands:
        return []
    cands = strips.shared(rows.clean(cands), _role, _name)
    some = strips.loose(cands, set())
    # A link around a button, or a picture in one, is the same spot twice.
    once: list[dict] = []
    for c in some:
        x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        if not any(o["x"] <= x <= o["x"] + o["w"] and o["y"] <= y <= o["y"] + o["h"] for o in once):
            once.append(c)
    named = [c for c in cands if len(_name(c)) >= 3 and _role(c) not in ("document", "window", "pane", "group") and not any(c is o for o in once)]
    return [Mark(i, _role(c), (c["x"], c["y"], c["w"], c["h"]), *_around(c, named, _name)) for i, c in enumerate(_bars(once)[:MOST], 1)]


def _rim(part) -> int:
    """Pixels around the drawing that can be cut off on all sides: a round button of 40 has a drawing of 20 in its middle. Only
    what is empty: a heart that fills its button had lost its tip, and a "share" its three dots (2026-12-23)."""
    a = np.asarray(part, dtype=np.int16)
    h, w = a.shape[:2]
    out, off = 0, round(0.15 * min(w, h))  # the corners do not count: those of a round button are the page's
    ground = np.median(np.concatenate([a[1, off:w - off], a[-2, off:w - off], a[off:h - off, 1], a[off:h - off, -2]]), axis=0) if min(w, h) >= 12 else None
    for d in range(round(0.24 * min(w, h)) if ground is not None else 0):
        ring = np.concatenate([a[d, off:w - off], a[h - 1 - d, off:w - off], a[off:h - off, d], a[off:h - off, w - 1 - d]])
        if (np.abs(ring - ground).max(axis=1) > 28).sum() > 1:
            break
        out = d + 1
    return max(0, out - max(1, round(0.05 * min(w, h))))


def _enlarged(img, sharp, inside: list[Mark], at: tuple, font):
    """The strip under the picture: each icon four to five times as large. A car and a bus of 16 pixels were taken for each
    other (2026-12-23). `sharp`: the same part of the screen in real pixels, when there is one."""
    from PIL import Image, ImageDraw

    left, top, w, h = at
    source = sharp if sharp is not None and sharp.width >= img.width else img
    kx, ky = source.width / w, source.height / h
    cell = next((c for c in (CELL, 62) if len(inside) <= 2 * (img.width // c)), SMALL)  # two rows, if it can be
    per, line = max(1, img.width // cell), cell + 13 * cell // 48
    strip = Image.new("RGB", (img.width, (len(inside) + per - 1) // per * line + 3), (60, 60, 60))
    pen = ImageDraw.Draw(strip)
    font = font.font_variant(size=round(11 * cell / 48)) if hasattr(font, "font_variant") else font
    for i, m in enumerate(inside):
        x, y, bw, bh = m.box
        part = source.crop(tuple(round(v) for v in ((x - left) * kx, (y - top) * ky, (x + bw - left) * kx, (y + bh - top) * ky)))
        if min(part.size) < 2:
            continue
        if rim := _rim(part):
            part = part.crop((rim, rim, part.width - rim, part.height - rim))
        k = (cell - 6) / max(part.size)
        part = part.resize((max(1, round(part.width * k)), max(1, round(part.height * k))), Image.Resampling.LANCZOS)
        cx, cy = i % per * cell, i // per * line + 2
        strip.paste(part, (cx + (cell - part.width) // 2, cy + (cell - 4 - part.height) // 2))
        pen.text((cx + cell / 2 - pen.textlength(str(m.n), font=font) / 2, cy + cell - 4), str(m.n), fill=(255, 221, 0), font=font)
    return strip


def _joined(img, strip):
    from PIL import Image

    out = Image.new("RGB", (img.width, img.height + strip.height))
    out.paste(img, (0, 0))
    out.paste(strip, (0, img.height))
    return out


_SIDES = ((0, 0.5, 1), (6, 1, 0.5), (9, 0, 0.5), (9, 1, 1), (12, 0.5, 0))  # how much worse than below, and where on the box


def _places(plain, boxes: list[tuple], wide: list[float], high: int = 11) -> list[tuple[int, int]]:
    """Where each number goes, in the picture: on the lower edge of its icon, unless that hides something and a place beside it
    does not. 2026-12-23: in a column of icons each number lay on the icon below it, and on the initials of who has the task."""
    gray = np.asarray(plain.convert("L"), dtype=np.int16)
    out: list[tuple[int, int]] = []
    for i, ((x, y, w, h), tw) in enumerate(zip(boxes, wide)):
        tw, off = int(tw + 0.99), 4 if min(w, h) >= 22 else 0  # a button has some room around its drawing, a bare drawing none
        x0, y0 = max(0, int(x) - tw - 4), max(0, int(y) - high - 4)
        part = gray[y0:int(y + h) + high + 6, x0:int(x + w) + tw + 6]
        ink = np.zeros(part.shape, dtype=bool)
        ink[:, 1:] |= np.abs(np.diff(part, axis=1)) > 24
        ink[1:] |= np.abs(np.diff(part, axis=0)) > 24
        near = [tuple(b) for j, b in enumerate(boxes) if j != i and b[0] < x + w + tw + 6 and b[0] + b[2] > x - tw - 6 and b[1] < y + h + high + 6 and b[1] + b[3] > y - high - 6]
        best = None
        for worse, across, down in _SIDES:
            px = x + w / 2 - tw / 2 if across == 0.5 else x + w - off if across else x - tw + off
            py = y + h / 2 - high / 2 if down == 0.5 else y + h - off if down else y - high + off
            px, py = round(min(max(0, px), plain.width - tw)), round(min(max(0, py), plain.height - high - 1))
            beside, cost = False, worse + float(ink[max(0, py - y0):py - y0 + high, max(0, px - x0):px - x0 + tw].sum())
            for ox, oy, ow, oh in near:
                a, b = min(ox + ow, px + tw) - max(ox, px), min(oy + oh, py + high) - max(oy, py)
                if a > -3 and b > -3:  # it would look like the number of that one
                    cost += 0.3 * max(0, a) * max(0, b) + (0 if beside else 6)
                    beside = True
            cost += sum(5 * max(0, min(ox + ow, px + tw) - max(ox, px)) * max(0, min(oy, py) + high - max(oy, py)) for (ox, oy), ow in zip(out, wide))
            if best is None or cost < best[0]:
                best = cost, px, py
            if cost <= 4:
                break
        out.append(best[1:])
    return out


def draw(frame: Frame, marks: list[Mark], full: tuple[int, int], width: int, sharp=None) -> tuple[Frame, list[Mark]]:
    """(the picture with the numbers, those that are in it). `full`: the size of the frame the places are measured in."""
    from PIL import Image, ImageDraw, ImageFont

    from .owl_plan import shrink_cloud_frame

    left, top, w, h = frame.meta.get("sight") or (0, 0, *full)
    inside = [m for m in marks if left <= m.box[0] + m.box[2] / 2 <= left + w and top <= m.box[1] + m.box[3] / 2 <= top + h]
    if not inside:
        return frame, []
    small = shrink_cloud_frame(frame, max_width=width)
    with Image.open(BytesIO(small.jpeg)) as im:
        img = im.convert("RGB")
    kx, ky = img.width / w, img.height / h
    plain, pen, font = img.copy(), ImageDraw.Draw(img), None
    for name in ("arialbd.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(name, 11)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    wide = [pen.textlength(str(m.n), font=font) + 4 for m in inside]
    boxes = [((m.box[0] - left) * kx, (m.box[1] - top) * ky, m.box[2] * kx, m.box[3] * ky) for m in inside]
    for m, tw, (cx, cy) in zip(inside, wide, _places(plain, boxes, wide)):
        pen.rectangle((cx, cy, cx + tw, cy + 11), fill=(20, 20, 20))
        pen.text((cx + 2, cy - 1), str(m.n), fill=(255, 221, 0), font=font)
    strip = _enlarged(plain, sharp, inside, (left, top, w, h), font)
    img = _joined(img, strip)
    buf = BytesIO()
    img.save(buf, "JPEG", quality=85)
    return Frame(buf.getvalue(), img.width, img.height, frame.t, seq=frame.seq, changed=frame.changed,
                 meta={**frame.meta, "sight": [left, top, w, h]}), inside


def words(inside: list[Mark]) -> str:
    if not inside:
        return ""
    some = sorted(m.n for m in inside)
    ns = f"{some[0]} to {some[-1]}" if len(some) > 1 else str(some[0])
    return (f'. Icons without a name carry a small yellow number in the picture ({ns}), at their edge, mostly the lower one, and stand enlarged in the strip under it: click one by its number and say what it shows, '
            f'click @"#{inside[-1].n} (<what it shows>)". An icon that stays where it is keeps its number')


def hint(agent) -> str:
    """After an icon asked for by its look was not found."""
    return ". Or click it by its small yellow number in the picture" if getattr(agent, "_marks", None) else ""


def said(target: str) -> tuple[int, str] | None:
    """`#7 (highlighter)` -> 7, "highlighter". Without the # it must say icon, and nothing but the number: "icon 2 of mode" is
    another one, and "12" is a day, "10:30" an hour, "button 7" a key."""
    m = _SAID.match(target)
    if not m or not m[1] and (m[4] or not re.match(r"\s*(?:the\s+)?icon\b", target, re.I)):
        return None
    return int(m[2]), (m[3] or m[4] or "").strip(" ()")


def _is_a_name(target: str, cands: list[dict], name) -> bool:
    """`#12 Fix the login` in a list of issues: something Windows lists begins like that."""
    want = " ".join(target.split()).casefold()
    return want.startswith("#") and any(re.match(re.escape(want) + r"(?!\d)", name(c).casefold()) for c in cands)


def unnumbered(line: str) -> tuple[str, bool]:
    """(the line without the number of that one picture, was there one), for what is kept for the next time."""
    found = False

    def plain(m):
        nonlocal found
        if "#" not in m[2] or (got := said(m[2])) is None:
            return m[0]
        found = True
        shows = re.sub(r"\s+(?:icon|button)$", "", got[1])
        return f"@{m[1]}{shows} icon{m[1]}" if shows else ""

    return re.sub(r"""@(["'])(.*?)\1""", plain, line), found


async def find(agent, target: str):
    """(the icon with that number, why not). (None, ""): the target speaks of no number."""
    from . import rows
    from .controls import _look
    from .resolve import Found
    from .shapes import _box, _name, _role, _sighted

    marks = getattr(agent, "_marks", None)
    if not marks or (want := said(target)) is None:
        return None, ""
    n, shows = want
    cands = await _look(agent) or []
    if _is_a_name(target, cands, _name):
        return None, ""
    mark = next((m for m in marks if m.n == n), None)
    if mark is None:
        return (None, "") if "#" not in target else (None, f"no icon in the picture has the number {n}")
    frame = agent.s.ring.newest()
    x, y, w, h = mark.box
    there = [c for c in strips.shared(rows.clean(cands), _role, _name) if not _name(c) and _role(c) == mark.role
             and abs(c["x"] - x) <= SHIFT and abs(c["y"] - y) <= SHIFT and abs(c["w"] - w) <= SHIFT and abs(c["h"] - h) <= SHIFT]
    now: dict = {}
    for c in cands:
        now.setdefault(_name(c), []).append((c["x"] - x, c["y"] - y))
    if not there or not _stays(mark, now):
        return None, f"icon #{n} is not where it was: the page has moved or changed since that picture. Its icons have new numbers in the next one"
    el = min(there, key=lambda c: abs(c["x"] - x) + abs(c["y"] - y))
    # For the safety gate: what the planner takes it for, and what the click model sees in it.
    seen = await strips.really(agent, frame, _box(el)) if _sighted(agent) and frame is not None else ""
    if seen is None:  # it may be the bin, whatever the planner takes it for
        return None, strips.NO_ANSWER
    seen = ", ".join(t for t in (shows, seen) if t)
    if not seen:
        return None, f'say what icon #{n} shows as well: click @"#{n} (<what it shows>)"'
    hit = Found(round(el["x"] + el["w"] / 2), round(el["y"] + el["h"] / 2), target, "ax", 0.0, source=frame, element=el)
    hit.shows = seen
    return hit, ""
