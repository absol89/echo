"""Echo: how a thing on screen moved under a drag, measured from two pictures and from the places Windows lists.

A globe, a cube or a 3D view turns; a map or a carousel slides. Both are described here by one small model: the thing has
a middle and a size, a turning thing has a radius, and what is on its front follows the pointer. Lengths are counted in
radii: x to the right, y down, z towards the user; the part of a turning thing that is wanted in front has to get to
(0, 0, 1). The axis for left and right may lean towards the user (`lean`): most 3D viewers turn round the thing's own axis.

Windows alone is not enough. For a cube made of CSS transforms Chrome reports the sides without their depth: the front and
the back stand in the middle for good, whatever is turned (measured 2026-12-22 on Chrome's real UI Automation tree). So a
listed place counts only when it moves the way the picture does."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from io import BytesIO
from operator import mul

from PIL import Image, ImageChops

CELL = 8  # frame pixels a cell, for where the picture changed
SIDE = 160  # the thing is compared at this size: 1.3 radii each way
REACH = 1.3
GRID = 14  # samples a side of the piece that is followed
SURE = 0.6  # how alike two pieces must be to be the same one
RADII = (0.62, 0.8, 1.0)  # of half the thing's size: the middle of a cube's side is nearer to its centre than its corners

Vec = tuple[float, float, float]


@dataclass(frozen=True)
class Thing:
    x: float
    y: float
    r: float  # half its smaller side, in frame pixels
    w: float = 0
    h: float = 0


@dataclass(frozen=True)
class Motion:
    """What a drag of (dx, dy) did. Turning: radians to the right and down. Sliding: pixels."""

    flat: bool
    across: float
    down: float
    lean: float = 0.0
    radius: float = 1.0  # in Thing.r
    score: float = 0.0


# ------------------------------------------------------------------ pictures


def gray(frame, scale: int = 1) -> Image.Image | None:
    try:
        with Image.open(BytesIO(frame.jpeg)) as im:
            if scale > 1:
                im.draft("L", (frame.width // scale, frame.height // scale))
            return im.convert("L")
    except (OSError, ValueError, AttributeError, Image.DecompressionBombError):
        return None


def changed_box(a: Image.Image, b: Image.Image, at, frame_width: int) -> tuple[float, float, float, float] | None:
    """The part of the picture around `at` that changed, as one piece: x, y, w, h in frame pixels."""
    if a is None or b is None or a.size != b.size:
        return None
    k = a.width / frame_width
    cell = max(1, round(CELL * k))
    diff = ImageChops.difference(a, b).point(lambda v: 255 if v > 14 else 0)
    small = diff.resize((max(1, a.width // cell), max(1, a.height // cell)), Image.Resampling.BOX)
    w, h, data = *small.size, small.tobytes()
    unit = cell / k
    cx, cy = int(at[0] / unit), int(at[1] / unit)
    todo = [(x, y) for y in range(max(0, cy - 3), min(h, cy + 4)) for x in range(max(0, cx - 3), min(w, cx + 4)) if data[y * w + x] > 8]
    seen = set(todo)
    while todo:
        x, y = todo.pop()
        for v in range(max(0, y - 2), min(h, y + 3)):
            for u in range(max(0, x - 2), min(w, x + 3)):
                if (u, v) not in seen and data[v * w + u] > 8:
                    seen.add((u, v))
                    todo.append((u, v))
    if len(seen) < 4:
        return None
    x0, y0 = min(x for x, _ in seen), min(y for _, y in seen)
    x1, y1 = max(x for x, _ in seen) + 1, max(y for _, y in seen) + 1
    return x0 * unit, y0 * unit, (x1 - x0) * unit, (y1 - y0) * unit


def cut(im: Image.Image, thing: Thing) -> Image.Image:
    """The thing and a little around it, always at the same size."""
    r = thing.r * REACH
    return im.transform((SIDE, SIDE), Image.Transform.EXTENT, (thing.x - r, thing.y - r, thing.x + r, thing.y + r), Image.Resampling.BILINEAR)


def _piece(im: Image.Image, x: float, y: float, j, size: float) -> list[float] | None:
    """GRID x GRID samples around a point (in radii), the piece `size` radii wide and bent by the 2x2 matrix `j`."""
    k = SIDE / (2 * REACH)
    s = size * k / GRID
    half = (GRID - 1) / 2
    a, b, c, d = (v * s for v in j)
    cx, cy = (x + REACH) * k, (y + REACH) * k
    got = im.transform((GRID, GRID), Image.Transform.AFFINE,
                       (a, b, cx - a * (half + .5) - b * (half + .5), c, d, cy - c * (half + .5) - d * (half + .5)), Image.Resampling.BILINEAR)
    data = got.tobytes()
    mean = sum(data) / len(data)
    out = [v - mean for v in data]
    power = math.sqrt(sum(map(mul, out, out)))
    return [v / power for v in out] if power > 5 * GRID else None  # nothing to see on it


def _alike(a, b) -> float:
    return sum(map(mul, a, b)) if a and b else 0.0


# ------------------------------------------------------------------ turning


def matrix(across: float, down: float, lean: float = 0.0):
    """Left and right round an axis that leans, then up and down round the level one."""
    ca, sa, cl, sl, cb, sb = math.cos(across), math.sin(across), math.cos(lean), math.sin(lean), math.cos(down), math.sin(down)
    # undo the lean, turn, lean again: about the axis (0, cos lean, sin lean)
    one = ((ca, -sa * sl, sa * cl),
           (sa * sl, cl * cl + sl * sl * ca, cl * sl * (1 - ca)),
           (-sa * cl, cl * sl * (1 - ca), sl * sl + cl * cl * ca))
    two = ((1, 0, 0), (0, cb, sb), (0, -sb, cb))
    return tuple(tuple(sum(two[i][k] * one[k][n] for k in range(3)) for n in range(3)) for i in range(3))


def apply(m, d: Vec) -> Vec:
    return tuple(sum(m[i][k] * d[k] for k in range(3)) for i in range(3))


def lift(x: float, y: float, front: bool = True) -> Vec:
    """The point of the ball that is seen at (x, y)."""
    n = math.hypot(x, y)
    if n >= 0.999:
        return x / n * .999, y / n * .999, .045 if front else -.045
    z = math.sqrt(1 - n * n)
    return x, y, z if front else -z


def to_front(d: Vec, lean: float) -> tuple[float, float]:
    """(across, down) that bring this part to the front."""
    if abs(d[0]) < .2:  # above, below or behind: up and down is enough, and the shortest
        return 0.0, -math.atan2(d[1], d[2])
    x, z = d[0], math.cos(lean) * d[2] - math.sin(lean) * d[1]  # as seen along the leaning axis
    across = -math.atan2(x, z) if math.hypot(x, z) > .15 else 0.0  # on the axis itself turning round it does nothing
    e = apply(matrix(across, 0, lean), d)
    return across, -math.atan2(e[1], e[2])


def _bend(m, d: Vec):
    """How a small piece of the surface at d looks after the turn: old picture -> new picture, as a 2x2 matrix."""
    nx, ny = -d[0] / d[2], -d[1] / d[2]
    return m[0][0] + m[0][2] * nx, m[0][1] + m[0][2] * ny, m[1][0] + m[1][2] * nx, m[1][1] + m[1][2] * ny


def same_piece(a: Image.Image, b: Image.Image, thing: Thing, d: Vec, motion: Motion) -> float:
    """Is the piece of surface at d in the new picture where this motion takes it? 1 = the same, 0 = no."""
    if motion.flat:
        x, y = d[0], d[1]
        k = 1 / thing.r
        return _alike(_piece(a, x, y, (1, 0, 0, 1), .5), _piece(b, x + motion.across * k, y + motion.down * k, (1, 0, 0, 1), .5))
    if d[2] < .2:
        return 0.0
    m = matrix(motion.across, motion.down, motion.lean)
    e = apply(m, d)
    if e[2] < .2:
        return 0.0
    j, r = _bend(m, d), motion.radius
    # letters that stay upright (a map's names) are carried along, not bent
    return max(_alike(_piece(a, d[0] * r, d[1] * r, k, .45 * r), _piece(b, e[0] * r, e[1] * r, n, .45 * r)) for k, n in (((1, 0, 0, 1), j), ((1, 0, 0, 1), (1, 0, 0, 1))))


TRIES = (.55, .65, .75, .83, .9, .96, 1, 1.05, 1.11, 1.18, 1.28, 1.4, 1.6)


def _ways(drag, expected, sure) -> list[tuple[float, float]]:
    """Turns worth trying. `expected`: what this drag should do by the last measure, `sure`: which of its two ways were measured."""
    dx, dy = drag
    if expected is None:
        far = math.hypot(dx, dy) or 1
        first = [math.radians(v) for v in (*range(4, 30, 2), *range(30, 80, 4))]
        return [(v * dx / far, v * dy / far) for v in (*first, *(-v for v in first))]
    out = []
    for v, px, known in zip(expected, drag, sure):
        # never measured: it may not turn this way at all, or the other way
        out.append([0.0] if not px else [v * t for t in TRIES] + ([] if known else [0.0, -.7 * v, -v, -1.3 * v]))
    if dx and dy:
        out[1] = out[1][::2] + ([] if sure[1] else [0.0, -expected[1]])
    return [(x, y) for x in out[0] for y in out[1]]


def _leans(drag, lean) -> list[float]:
    """`lean`: what it may be by the last measures, or None."""
    if not drag[0]:
        return [lean[0] if lean else 0.0]
    if lean is None or len(lean) > 2:
        return [math.radians(v) for v in range(-75, 76, 15)]
    return sorted({round(n + math.radians(v), 2) for n in lean for v in (-14, -7, 0, 7, 14)})


def _small(across, down, lean) -> float:
    """Of two that fit as well, the smaller turn."""
    return .02 * (abs(across) + abs(down) + abs(lean))


def slides(a, b, thing: Thing, drag, spot=None) -> Motion | None:
    """The whole of it moved by the same distance: a map, a row of pictures."""
    spots = [spot] if spot else [(0, 0), (-.5, 0), (.5, 0), (0, -.5), (0, .5), (-.4, -.4), (.4, .4), (-.4, .4), (.4, -.4)]
    pieces = [(s, p) for s in spots if (p := _piece(a, *s, (1, 0, 0, 1), .5))]
    k, best = 1 / thing.r, None
    for step in [v / 25 for v in range(12, 41)] + [v / 8 for v in range(13, 33)]:
        x, y = drag[0] * step * k, drag[1] * step * k
        got = [_alike(p, _piece(b, u + x, v + y, (1, 0, 0, 1), .5)) for (u, v), p in pieces if abs(u + x) < 1 and abs(v + y) < 1]
        if got and len(got) * 2 >= len(pieces) and (best is None or sum(got) / len(got) > best.score):
            best = Motion(True, drag[0] * step, drag[1] * step, score=sum(got) / len(got))
    return best if best and best.score >= SURE else None


def turns(a, b, thing: Thing, drag, spot=None, expected=None, sure=(False, False), lean=None, radius=None) -> Motion | None:
    """The turn that explains the new picture best, from the piece at `spot` (radii of Thing.r) or from some near the middle.
    None: not certain, also when the piece sits on the axis and looks the same after any turn."""
    spots = [spot] if spot else [(0, 0), (-.35, 0), (.35, 0), (0, -.35), (0, .35), (-.28, -.28), (.28, .28), (-.28, .28), (.28, -.28)]
    ways, leans, best = _ways(drag, expected, sure), _leans(drag, lean), None

    def score(old, w, n, r) -> float:
        m, got = matrix(*w, n), []
        for d, p in old:
            e = apply(m, d)
            if e[2] > .25:
                got.append(_alike(p, _piece(b, e[0] * r, e[1] * r, _bend(m, d), .45 * r)))
        return sum(got) / len(got) - _small(*w, n) if len(got) * 2 > len(old) else -1.0

    olds = {}
    for r in RADII if radius is None else (radius,):
        olds[r] = old = [(d, p) for x, y in spots if math.hypot(x, y) < .97 * r and (d := lift(x / r, y / r))[2] > .25
                         and (p := _piece(a, x, y, (1, 0, 0, 1), .45 * r))]
        for w in ways if old else ():
            for n in leans:
                if best is None or (s := score(old, w, n, r)) > best.score:
                    best = Motion(False, *w, n, r, s if best else score(old, w, n, r))
    if best is None or best.score < .3:
        return None
    r, old = best.radius, olds[best.radius]
    for grain in (.5, .25):  # between the steps that were tried
        near = [((best.across * (1 + .1 * grain * p), best.down * (1 + .1 * grain * q)), best.lean + math.radians(14 * grain * t))
                for p in ((-1, 0, 1) if drag[0] else (0,)) for q in ((-1, 0, 1) if drag[1] else (0,)) for t in ((-1, 0, 1) if drag[0] else (0,))]
        best = max((Motion(False, *w, n, r, score(old, w, n, r)) for w, n in near), key=lambda m: m.score)
    m = matrix(best.across, best.down, best.lean)
    idle = max(math.dist(d, apply(m, d)) for d, _ in old) < .15
    return None if idle or best.score < SURE else best


# ------------------------------------------------------------------ places Windows lists


@dataclass(frozen=True)
class Told:
    """What the listed places say. `off`: how far they are from it, in radii. `shown`: how well the picture agrees, None
    when none of them is in view before and after."""

    motion: Motion
    front: tuple[bool, ...]
    off: float
    shown: float | None = None


def places(pairs, thing: Thing, drag, a=None, b=None, expected=None, sure=(False, False), lean=None, radius=None) -> Told | None:
    """The motion that explains how the listed places moved. `pairs`: ((x, y), (x, y)) in frame pixels. Of the turns that
    fit about as well, the one the picture agrees with. A side that Windows lists without its depth fits none of them."""
    if not pairs:
        return None
    moves = [(q[0] - p[0], q[1] - p[1]) for p, q in pairs]
    mean = sum(m[0] for m in moves) / len(moves), sum(m[1] for m in moves) / len(moves)
    wide = max(math.dist(p, q) for p, _ in pairs for q, _ in pairs)
    if len(pairs) > 1 and wide > .3 * thing.r and max(math.dist(m, mean) for m in moves) <= 2.5 and math.hypot(*mean) > 3:
        return Told(Motion(True, *mean, score=1.0), (True,) * len(pairs), 0.0, 1.0)
    need = max(math.hypot(p[0] - thing.x, p[1] - thing.y) for pair in pairs for p in pair) / thing.r
    radii = ([r for r in (.5, *RADII) if r >= need - .03] or [need]) if radius is None else [radius if radius >= need - .06 else need]
    # the names alone cannot tell the front from the back
    ways = [w for w in _ways(drag, expected, sure) if expected or w[0] * drag[0] + w[1] * drag[1] > 0]
    fits = []
    for r in radii:
        k = 1 / (thing.r * r)
        ends = [(lift((p[0] - thing.x) * k, (p[1] - thing.y) * k), lift((p[0] - thing.x) * k, (p[1] - thing.y) * k, False),
                 (q[0] - thing.x) * k, (q[1] - thing.y) * k) for p, q in pairs]
        for w in ways:
            for n in _leans(drag, lean):
                m, off, front = matrix(*w, n), 0.0, []
                for f, back, x, y in ends:
                    e, g = apply(m, f), apply(m, back)
                    u, v = math.hypot(e[0] - x, e[1] - y), math.hypot(g[0] - x, g[1] - y)
                    off += min(u, v, .3)  # one of them may be told wrong
                    front.append(u <= v)
                fits.append((off / len(ends) + _small(*w, n), off / len(ends), Motion(False, *w, n, r), front))
    fits.sort(key=lambda f: f[0])

    def ends_in_front(m, front):
        k, turn = 1 / (thing.r * m.radius), matrix(m.across, m.down, m.lean)
        was = [lift((p[0] - thing.x) * k, (p[1] - thing.y) * k, f) for (p, _), f in zip(pairs, front)]
        return was, [apply(turn, d) for d in was]

    best = None
    if a is not None and b is not None:
        for cost, off, m, front in fits[:60]:
            if off > fits[0][1] + .07:
                continue
            was, now = ends_in_front(m, front)
            got = [same_piece(a, b, thing, d, m) for d, e in zip(was, now) if d[2] > .25 and e[2] > .25]
            if got and (best is None or sum(got) / len(got) - 2 * cost > best[0]):
                best = sum(got) / len(got) - 2 * cost, Told(replace(m, score=sum(got) / len(got)), tuple(e[2] > 0 for e in now), off, sum(got) / len(got))
    if best:
        return best[1]
    _, off, m, front = fits[0]
    return Told(m, tuple(e[2] > 0 for e in ends_in_front(m, front)[1]), off)
