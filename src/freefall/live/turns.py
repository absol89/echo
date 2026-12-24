"""Echo: `drag @"the cube" until "3" is in front`: turning or moving a thing while watching it.

With drags of a fixed length the planner was blind to how far a pull turns a thing: on 2026-12-22 a cube went left, right,
left, right for a minute, a quarter turn too far each time. Here Echo makes one short pull, measures in the picture how far
the thing went (surface.py), and pulls the rest, up to a few corrections. Where the wanted part is comes from the names
Windows lists, as long as they move the way the picture does, else from the click model. Every pull is an ordinary
`drag @tN left 40` through `_run_lines`: the same gate, the same target checks, the same stops. What was not seen is not
said to be done."""

from __future__ import annotations

import asyncio
import math
import re

from . import surface
from .results import quoted
from .surface import Motion, Thing

_PART = r'(?:@?"([^"]+)"|(?:the\s+)?([\w][\w .\'-]{0,40}?))'
_SEEN = r"(?:(?:is|are|comes?|gets?|faces?|shows?|looks?|sits?|moves?|turns?)\b[\w\s,'-]*\b(?:front|facing|faces|middle|cent(?:er|re)|cent(?:er|re)d|view|visible|towards?\s+(?:me|you|us|the\s+\w+))|faces?\s+(?:me|you|us|the\s+\w+|forwards?)|(?:is\s+)?(?:in\s+(?:the\s+)?)?(?:front|middle|cent(?:er|re)))"
_LINE = re.compile(rf'^\s*(?:drag|turn|rotate|spin|pan|swipe|move)\s+(?:@?"([^"]+)"|@(t\d+)\b)[\s,]*(?:(?:slowly|around|round|left|right|up|down)\s+)*until\s+{_PART}(\s+{_SEEN})?[\s.]*$', re.I)
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?\s*%?")
_PRESSED = frozenset({"button", "link", "field", "combobox", "checkbox", "radio", "slider", "tab", "menuitem"})
_WIDE = frozenset({"document", "window", "pane"})

PROBE = 18  # the first pull, in pixels of a screen 1280 wide
FRONT = math.radians(11)
FURTHEST = math.radians(85)  # in one pull
MOST = 9  # pulls
ASKS = 4  # looks of the click model


def parse(line: str) -> tuple[str, str] | None:
    """('@"the cube"', "3") of a line that ends when a part is in front, else None. `until 37` is about a number."""
    m = _LINE.match(line)
    if not m:
        return None
    part = " ".join((m[3] or m[4]).split())
    if not m[5] and (m[4] or _NUMBER.fullmatch(part)):
        return None
    return (f'@"{m[1].strip()}"' if m[1] else f"@{m[2]}"), part


def is_turn(line: str) -> bool:
    return parse(line) is not None


def tidy(line: str) -> str | None:
    got = parse(line)
    return f'drag {got[0]} until "{got[1]}" is in front' if got else None


def _norm(text) -> str:
    return re.sub(r"[^\w]+", " ", str(text or "").lower()).strip()


def named(cands, part: str) -> list[dict]:
    """What Windows lists under this name: exactly, else with the name as whole words in a short one."""
    from .drags import _name, _role

    want = _norm(re.sub(r"^(?:the\s+)?(?:side|face|number|slide|picture|city)\s+(?=\S)", "", part, flags=re.I)) or _norm(part)
    usable = [c for c in cands or [] if c.get("w", 0) > 0 and c.get("h", 0) > 0 and _role(c) not in _WIDE and _name(c)]
    if same := [c for c in usable if _norm(_name(c)) in (want, _norm(part))]:
        return same
    return [c for c in usable if len(_norm(_name(c))) <= len(want) + 14 and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", _norm(_name(c)))]


def mid(c: dict) -> tuple[float, float]:
    return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2


def moved(before, after) -> list[tuple[dict, dict]]:
    """The same thing at another place. With a name twice on the page (the "3" of the request and the one on the cube) it is
    the one that did not stay."""
    from .drags import _name, _role

    def by_name(cands):
        out: dict = {}
        for c in cands or []:
            if "x" in c and _name(c) and _role(c) not in _WIDE:
                out.setdefault((_role(c), _name(c)), []).append(c)
        return out

    was, now, out = by_name(before), by_name(after), []
    for key, olds in was.items():
        news = list(now.get(key, ()))
        if len(news) != len(olds):
            continue
        rest = []
        for c in olds:
            same = next((d for d in news if all(abs(c[k] - d[k]) <= 1 for k in "xywh")), None)
            if same is None:
                rest.append(c)
            else:
                news.remove(same)
        if len(rest) == 1 and math.dist(mid(rest[0]), mid(news[0])) >= 2:
            out.append((rest[0], news[0]))
    return out


def within(c: dict, box, more: float = 0.1) -> bool:
    x, y = mid(c)
    return box[0] - more * box[2] <= x <= box[0] + (1 + more) * box[2] and box[1] - more * box[3] <= y <= box[1] + (1 + more) * box[3]


def _around(pairs) -> tuple[float, float, float, float]:
    ends = [c for pair in pairs for c in pair]
    x0, y0 = min(c["x"] for c in ends), min(c["y"] for c in ends)
    return x0, y0, max(c["x"] + c["w"] for c in ends) - x0, max(c["y"] + c["h"] for c in ends) - y0


def thing_of(box) -> Thing:
    return Thing(box[0] + box[2] / 2, box[1] + box[3] / 2, max(8.0, min(box[2], box[3]) / 2), box[2], box[3])


class Turn:
    def __init__(self, agent, thing: str, part: str):
        self.agent, self.name, self.part = agent, thing, part
        self.done: list[str] = []
        self.pulls = self.asks = 0
        self.box = self.thing = None
        self.fixed = False  # Windows gave the thing's own place
        self.flat = False
        self.k: list[float | None] = [None, None]  # radians (or pixels) per pixel of the pull, across and down
        self.turning = False  # it was seen to turn, not to slide
        self.lean: tuple[float, ...] | None = None
        self.radius = None
        self.d = None  # where the part is, in radii; None: not known
        self.listed = True  # do Windows' places tell the truth here?
        self.seen = False  # the picture showed the part move as it should
        self.still = [0, 0]  # pulls along each way that did nothing
        self.cands: list[dict] = []
        self.pairs: list[tuple[dict, dict]] = []  # what Windows says the last pull moved
        self.last: Motion | None = None  # what the last pull did, if it was measured
        self.asked_at = -1
        self.frame = self.picture = None

    # -------------------------------------------------------------- looking

    async def look(self) -> None:
        from .drags import _look
        from .resolve import mac_roles
        from .settle import wait_still

        await wait_still(self.agent.s.ring, timeout=0.8)
        self.cands = await _look(self.agent) or self.cands
        self.agent.resolver.last_cands = mac_roles(self.cands)  # what the gate is told lies under both ends
        self.frame = self.agent.s.ring.newest()
        self.picture = await asyncio.to_thread(surface.gray, self.frame) if self.frame else None

    async def ask(self) -> tuple[float, float] | None:
        """The click model's word for where the part is."""
        r = self.agent.resolver
        if getattr(r, "grounder", None) is None or self.asks >= ASKS or self.frame is None:
            return None
        self.asks += 1
        thing = re.sub(r'^@"?|"$', "", self.name)
        return await r._ground(f'"{self.part}" on {thing}' if not self.name.startswith("@t") else f'"{self.part}"', self.frame)

    def unit(self) -> float:
        return self.frame.width / 1280 if self.frame else 1.0

    def radii(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.thing.x) / self.thing.r, (y - self.thing.y) / self.thing.r

    def _ball(self, x: float, y: float, front: bool = True):
        """A place in the picture as a place on the thing."""
        u, v = self.radii(x, y)
        if self.flat:
            return u, v, 1.0
        r = self.radius or 0.8
        if (far := math.hypot(u, v)) > r:
            r = min(far, 1.1)
            self.radius = r if self.radius else None
        return surface.lift(u / r, v / r, front)

    # -------------------------------------------------------------- pulling

    def _spot(self, dx: float, dy: float) -> tuple[int, int, int, int]:
        """Start and end of a pull that goes over the middle of the thing, begins on it, and lies on no button."""
        from .drags import _role, _under

        def pressed(x, y):
            c = _under(self.cands, round(x), round(y))
            return c is not None and _role(c) in _PRESSED

        t, far = self.thing, math.hypot(dx, dy) or 1
        ux, uy = dx / far, dy / far
        back = min(far / 2, (.8 if self.flat else .5) * t.r)
        best = None
        for side in (0, .25, -.25, .45, -.45):
            x, y = t.x - ux * back - uy * side * t.r, t.y - uy * back + ux * side * t.r
            for part in (1, .85, .7):
                if not pressed(x, y) and not pressed(x + dx * part, y + dy * part):
                    return round(x), round(y), round(dx * part), round(dy * part)
            best = best or (round(x), round(y), round(dx), round(dy))
        return best

    async def pull(self, dx: float, dy: float, at=None) -> dict:
        """One drag of this many frame pixels. The pointer rests on the thing before the press: a thing that follows the
        pointer all the time takes the way there for a part of the pull (that alone turned the cube by 99 degrees)."""
        from .drags import _under, words
        from .pending import foreground
        from .resolve import Found, describe
        from .settle import wait_still

        a, unit = self.agent, self.unit()
        x, y, dx, dy = (*at, dx, dy) if at else self._spot(dx, dy)
        way = words(*(n if abs(n := round(v / unit)) > 1 else 0 for v in (dx, dy)))
        self.ends = None
        if not way:
            return {"ok": True}

        def ref() -> str:
            under = _under(a.resolver.last_cands, x, y)
            return "@" + a._ref(Found(x, y, describe(under) if under else "", "drag", 0, role=(under or {}).get("role", ""), source=a.s.ring.newest(),
                                      job_id=a.job_id, foreground=foreground(a.s), element=under))

        for again in (False, True):
            res = await a._run_lines([f"move {ref()}"])
            if res.get("ok") and not res.get("replan"):
                await asyncio.sleep(0.06)
                res = await a._run_lines([f"drag {ref()} {way}"])
            if res.get("ok") or again or res.get("error") != "Live target changed":
                break
            await wait_still(a.s.ring, timeout=0.8)  # it lit up under the pointer; nothing was sent
        self.done += [ln for ln in res.get("done") or [] if not ln.startswith("move")]
        if res.get("ok") and self.done and (m := re.match(r"drag (\d+) (\d+) (\d+) (\d+)", self.done[-1])):
            self.ends = tuple(map(int, m.groups()))
            self.pulls += 1
        return res

    # -------------------------------------------------------------- measuring

    def _measure(self, was, before) -> bool:
        """What the last pull did, from the looks before and after it. False: nothing moved."""
        x1, y1, x2, y2 = self.ends
        drag = (x2 - x1, y2 - y1)
        pairs = moved(was, self.cands)
        box = surface.changed_box(before, self.picture, (x1, y1), self.frame.width)
        if box is None and not (near := [p for p in pairs if math.dist(mid(p[0]), (x1, y1)) < 200 * self.unit()]):
            return False
        if not self.fixed:
            self._size(box or _around(near))
        self.pairs = pairs = [p for p in pairs if within(p[0], self.box)]
        a, b = surface.cut(before, self.thing), surface.cut(self.picture, self.thing)
        kx, ky = self.k[0] or self.k[1], self.k[1] or self.k[0]
        expected = (drag[0] * kx, drag[1] * ky) if kx else None
        sure = tuple(k is not None for k in self.k)
        old = self._target(was) if self.listed else None
        spot = self._seen_at(old)
        motion, known = self._motion(pairs, a, b, drag, spot, expected, sure)
        if known:
            self.last = motion
            self._learn(motion, drag)
            if self.flat and not self.fixed:
                self._frame_of(x1, y1)
        self._follow(old, motion, known, a, b, spot)
        return True

    def _size(self, box) -> None:
        """The thing is what changed around the pull; a later pull may show more of it."""
        old = self.box
        if old and not self.flat and (box[2] > 1.6 * old[2] or box[3] > 1.6 * old[3]):
            return
        if old:
            x0, y0 = min(old[0], box[0]), min(old[1], box[1])
            box = x0, y0, max(old[0] + old[2], box[0] + box[2]) - x0, max(old[1] + old[3], box[1] + box[3]) - y0
            if abs(box[2] - old[2]) + abs(box[3] - old[3]) < .15 * (old[2] + old[3]):
                return
        was, self.box, self.thing = self.thing, box, thing_of(box)
        if self.d and was:
            r = 1.0 if self.flat else self.radius or .8
            self.d = self._ball(was.x + self.d[0] * r * was.r, was.y + self.d[1] * r * was.r, self.d[2] > 0)

    def _frame_of(self, x: float, y: float) -> None:
        """The window a map is moved in, if Windows lists one round it: what changed is often only a piece of it."""
        from .drags import _name, _role

        box = self.box
        around = [c for c in self.cands if c.get("w", 0) >= box[2] * .9 and c.get("h", 0) >= box[3] * .9 and _name(c) and _role(c) not in ("document", "window", "text")
                  and c["x"] <= x < c["x"] + c["w"] and c["y"] <= y < c["y"] + c["h"] and c["w"] * c["h"] < .6 * self.frame.width * self.frame.height
                  and within({"x": box[0] + box[2] / 2, "y": box[1] + box[3] / 2, "w": 0, "h": 0}, (c["x"], c["y"], c["w"], c["h"]), 0)]
        if around:
            c = min(around, key=lambda c: c["w"] * c["h"])
            self.box = c["x"], c["y"], c["w"], c["h"]
            self.thing, self.fixed = thing_of(self.box), True

    def _seen_at(self, old) -> tuple[float, float] | None:
        """Where the part was to be seen before this pull, in radii of the thing."""
        if self.d and self.d[2] > .2:
            r = 1.0 if self.flat else self.radius or .8
            spot = self.d[0] * r, self.d[1] * r
        elif self.point:
            spot = self.radii(*self.point)
        else:
            spot = self.radii(*mid(old)) if old and self.d is None else None
        return spot if spot and math.hypot(*spot) < .95 else None

    def _motion(self, pairs, a, b, drag, spot, expected, sure) -> tuple[Motion | None, bool]:
        """(what the pull did, was it measured)."""
        by = expected if self.flat else None
        if self.flat:
            expected, sure = None, (False, False)
        ends = [(mid(p), mid(q)) for p, q in pairs]
        if len(ends) == 1 and not self.turning and max(abs(q - p - v) for p, q, v in zip(*ends[0], drag)) <= 1.5:
            return Motion(True, *drag, score=1.0), True  # it goes exactly with the pointer: a map with one name in view
        told = surface.places(ends, self.thing, drag, a, b, expected, sure, self.lean, self.radius)
        if told and told.motion.flat and not self.turning:
            return told.motion, True
        if told and told.shown is not None and told.off < .12:
            if told.shown >= surface.SURE:
                self.turning = self.turning or not told.motion.flat
                return told.motion, True
        flat = None if self.turning else surface.slides(a, b, self.thing, drag)
        turn = surface.turns(a, b, self.thing, drag, spot, expected, sure, self.lean, self.radius) if spot else None
        turn = turn or surface.turns(a, b, self.thing, drag, None, expected, sure, self.lean, self.radius)
        if flat and (turn is None or flat.score > max(.85, turn.score)):
            return flat, True
        if turn:
            self.turning = self.turning or max(abs(turn.across), abs(turn.down)) > .35
            return turn, True
        if told and told.shown is None and told.off < .06 and (len(pairs) > 1 or expected):
            return told.motion, True
        if by:
            return Motion(True, *by), False
        if expected:
            return Motion(False, *expected, (self.lean or (0.0,))[0], self.radius or .8), False
        return (told.motion, True) if told and told.shown is None else (None, False)

    def _learn(self, motion: Motion, drag) -> None:
        if motion.flat != self.flat:
            self.k = [None, None]
        self.flat = motion.flat
        far = max(map(abs, drag))
        for i, (v, px) in enumerate(((motion.across, drag[0]), (motion.down, drag[1]))):
            if abs(px) < max(3, .25 * far):
                continue
            if not v:
                self.still[i] += 1
                continue
            new, old = v / px, self.k[i]
            if old and motion.score < .75 and not .6 < new / old < 1.6:
                continue  # one doubtful look does not overturn the last
            self.k[i], self.still[i] = new if old is None or old * new <= 0 else (old + new) / 2, 0
        if not motion.flat:
            if drag[0]:  # a globe on its stand leans with it, a ball that is rolled does not
                self.lean = tuple({motion.lean, math.atan(math.tan(motion.lean + motion.down))})
            elif self.lean:
                self.lean = tuple({self.lean[0], math.atan(math.tan(self.lean[0] + motion.down))})
            elif motion.down:
                self.lean = tuple(math.radians(v) for v in range(-75, 76, 25))
            self.radius = motion.radius

    def _target(self, cands) -> dict | None:
        near = [c for c in named(cands, self.part) if self.box is None or within(c, self.box)]
        if len(near) > 1:
            near = [c for c in near if any(c is e for pair in self.pairs for e in pair)]
        return near[0] if len(near) == 1 else None

    def _follow(self, old, motion: Motion | None, known: bool, a, b, spot) -> None:
        """Where the part is now."""
        new, start, self.point = self._target(self.cands) if self.listed else None, self.d, None
        turn = surface.matrix(motion.across, motion.down, motion.lean) if motion and not self.flat else None
        if old and new:
            if self.flat:
                went = math.dist(mid(old), mid(new))
                if known and abs(went - math.hypot(motion.across, motion.down)) > max(4, .4 * went):
                    self.listed, self.d = False, None  # it stood still in Windows' list while the picture moved
                    return
                self.d, self.seen = self._ball(*mid(new)), True
                return
            if motion is None:
                self.d = None
                return
            u, v, _ = self._ball(*mid(new))
            best = None
            for front in (True, False) if start is None or abs(start[2]) < .4 else (start[2] > 0,):
                d0 = self._ball(*mid(old), front)
                e = surface.apply(turn, d0)
                if best is None or math.hypot(e[0] - u, e[1] - v) < best[0]:
                    best = math.hypot(e[0] - u, e[1] - v), d0, e[2] > 0
            should = math.dist(surface.apply(turn, best[1])[:2], best[1][:2])
            did = math.dist(best[1][:2], (u, v))
            if best[0] < .35 and (should < .2 or did > .4 * should):
                self.d = self._ball(*mid(new), best[2])
                if best[1][2] > .2 and self.d[2] > .2 and did > .15:
                    self.seen = surface.same_piece(a, b, self.thing, best[1], motion) >= surface.SURE or self.seen
                return
            if known:
                self.listed, self.d = False, None  # it stood still while the thing turned, or went elsewhere
                return
        if self.flat and known and spot:
            self.d = spot[0] + motion.across / self.thing.r, spot[1] + motion.down / self.thing.r, 1.0
        elif turn and known and spot and not (old and new):
            d0 = start or surface.lift(spot[0] / motion.radius, spot[1] / motion.radius)
            self.d = surface.apply(turn, d0) if surface.same_piece(a, b, self.thing, d0, motion) >= surface.SURE else None
        else:
            self.d = None

    # -------------------------------------------------------------- the whole of it

    def quarter(self) -> str:
        k = next((k for k in self.k if k), None)
        return "" if self.flat or not k else f" A quarter turn is a drag of about {round(math.pi / 2 / abs(k) / self.unit())}."

    def stop(self, said: str, *, replan: bool = True) -> dict:
        n = f" ({self.pulls} drag{'s' if self.pulls != 1 else ''})" if self.pulls else ""
        line = f'drag {self.name} until {quoted(self.part, 40)} is in front -> {said}{n}'
        if not replan:
            return {"ok": True, "done": [line]}
        return {"ok": True, "done": [line], "replan": True, "replan_note": said + "." + self.quarter()}

    def where(self) -> str:
        """How far it still is, in the planner's own pixels."""
        if self.d is None:
            return "it is not in view"
        if self.d[2] < 0:
            return "it is at the back"
        from .drags import words

        r = self.thing.r * (1 if self.flat else self.radius or .8) / self.unit()
        off = words(round(self.d[0] * r), round(self.d[1] * r))
        return f"it is {off} from the middle" if off else "it is in the middle"

    def left(self) -> float:
        if self.flat:
            return 0.0 if math.hypot(self.d[0], self.d[1]) * self.thing.r <= max(4 * self.unit(), .05 * self.thing.r) else 9.0
        return math.acos(max(-1.0, min(1.0, self.d[2])))

    def hidden(self, at) -> bool:
        """The click model points at something in any case: is that a part Windows knows by another name?"""
        return any(math.dist(mid(q), at) < .3 * self.thing.r and _norm(self.part) not in _norm(q.get("title")) for _, q in self.pairs)

    async def run(self) -> dict:
        a = self.agent
        await self.look()
        if self.frame is None or self.picture is None:
            return self.stop("there is no picture of the screen to watch")
        if self.name.startswith('@"'):
            name = self.name[2:-1]
            hit = await a._find(name)
            if hit is None or (why := a._gone(name, hit)):
                return {"ok": False, "done": [], "error": why if hit else f"could not find {name!r} on screen"}
        elif (hit := a.refs.get(self.name[1:])) is None:
            return {"ok": False, "done": [], "error": f"unknown ref {self.name[1:]}"}
        el, unit = hit.element, self.unit()
        from .drags import _role

        if el and _role(el) not in _WIDE and min(el.get("w", 0), el.get("h", 0)) >= 60 * unit:
            self.box, self.fixed = (el["x"], el["y"], el["w"], el["h"]), True
            self.thing = thing_of(self.box)
        own = (el or {}).get("title")
        at, self.point = (hit.x, hit.y), None
        start = [c for c in named(self.cands, self.part) if math.dist(mid(c), at) < (max(self.box[2:]) if self.box else 260 * unit)]
        guess = mid(min(start, key=lambda c: math.dist(mid(c), at))) if start else None
        if guess is None and (p := await self.ask()) and math.dist(p, at) < (max(self.box[2:]) if self.box else 260 * unit):
            guess = self.point = p
        gx, gy = (guess[0] - at[0], guess[1] - at[1]) if guess else (0, 0)
        level = abs(gx) >= .6 * abs(gy)
        tries = [(-PROBE if gx >= 0 else PROBE, 0), (0, -PROBE if gy >= 0 else PROBE)]
        tries = tries if level else tries[::-1]
        tries[1] = tuple(2 * v for v in tries[1])  # more, for a thing that needs a real pull
        for dx, dy in tries:
            was, before = self.cands, self.picture
            res = await self.pull(dx * unit, dy * unit, at)
            if not res.get("ok") or res.get("replan"):
                return {**res, "done": self.done}
            if self.ends is None:
                return self.stop("the drag could not be measured")
            await self.look()
            if own and any(p.get("title") == own and _role(p) == _role(el) for p, _ in moved(was, self.cands)):
                return self.stop(f"it moves as a whole with the mouse and does not turn: put it where it belongs with drag {self.name} right 60 (or left, up, down)")
            if self._measure(was, before):
                break
            self.still[0 if dx else 1] = 9
        else:
            self.k = [None, None]
            return self.stop("it does not react to dragging: nothing moved, neither sideways nor up and down")
        hunted = blind = 0
        while True:
            if self.d is None:
                if (old := self._target(self.cands)) and self.listed and self.flat:
                    self.d = self._ball(*mid(old))
                elif (p := await self.ask()) is not None and within({"x": p[0], "y": p[1], "w": 0, "h": 0}, self.box) and not self.hidden(p):
                    self.d = self._ball(*p)
                    self.point, self.listed = None, False
                    self.asked_at = self.pulls
            if self.d is not None:
                if self.left() <= FRONT or self._as_far_as_it_goes():
                    end = await self._confirm()
                    if end is not None:
                        return end
                    continue
                across, down = (-self.d[0] * self.thing.r, -self.d[1] * self.thing.r) if self.flat else surface.to_front(self.d, self.lean[-1] if self.lean and len(self.lean) < 3 else 0.0)
            elif self.flat or hunted >= 3:
                if not self.flat and any(self.k):
                    self._keep()
                    return self.stop(f"{quoted(self.part, 40)} was not found on it. Look. If it is not in front, write the same line again and Echo turns on to the next side")
                return self.stop(f"{quoted(self.part, 40)} is not to be seen on it. Look where it is, then use drag {self.name} left 60 (or right, up, down)")
            else:  # it may be on a side that is turned away
                hunted += 1
                across, down = (math.pi / 2, 0) if hunted != 3 or self.still[1] > 1 else (0, math.pi / 2)
            if self.pulls >= MOST:
                if not self.flat and any(self.k):
                    self._keep()
                return self.stop(f"{quoted(self.part, 40)} did not get to the front: {self.where()}. Look")
            kx, ky = self.k[0] or self.k[1], self.k[1] or self.k[0]
            if kx is None:
                blind += 1
                if blind > 2:
                    return self.stop("how far it moves could not be measured in the picture. Look what the drags did")
                kx = ky = 1 / (.8 * self.thing.r)  # most things follow the pointer
            if not self.flat and (far := max(abs(across), abs(down))) > FURTHEST:  # further is hard to follow with the eye
                across, down = across * FURTHEST / far, down * FURTHEST / far
            dx, dy = 0 if self.still[0] > 1 else across / kx, 0 if self.still[1] > 1 else down / ky
            most = self.thing.r * (1.5 if self.flat else 1.7)
            if (far := math.hypot(dx, dy)) > most:
                dx, dy = dx * most / far, dy * most / far
            was, before = self.cands, self.picture
            res = await self.pull(dx, dy)
            if not res.get("ok") or res.get("replan"):
                return {**res, "done": self.done}
            if self.ends is None:  # less than a pixel
                self.still = [9, 9]
                continue
            await self.look()
            if not self._measure(was, before):
                for i, v in enumerate((dx, dy)):
                    self.still[i] += abs(v) > .4 * far
                if min(self.still) > 1:
                    return self.stop(f"it stopped reacting to dragging, and {self.where()}")

    def _as_far_as_it_goes(self) -> bool:
        """It turns only one way, and that way the part is in the middle."""
        if self.d[2] <= 0:
            return False
        rest = [abs(v) for v, still in zip(self.d[:2], self.still) if still <= 1]
        return len(rest) < 2 and (not rest or rest[0] * self.thing.r <= max(4 * self.unit(), .12 * self.thing.r))

    def _keep(self) -> None:
        """For when the planner sees that it is the wrong side and writes the line again."""
        self.agent._turned = {"key": (self.name.lower(), self.part.lower(), self.agent.job_id), "turn": self, "sides": 0}

    async def next_side(self, kept: dict) -> dict:
        """The planner looked and it is not this side: the next one, a quarter turn further. Three sideways, then up and down."""
        kept["sides"] += 1
        n = kept["sides"]
        if n > 5:
            self.agent._turned = None
            return self.stop(f"all sides were shown and {quoted(self.part, 40)} was not among them")
        self.pulls, self.done = 0, []
        await self.look()
        if self.frame is None or self.picture is None:
            return self.stop("there is no picture of the screen to watch")
        if n == 1:  # with its top in front a thing on a stand only spins sideways
            kept["first"] = "down" if self.lean and min(map(abs, self.lean)) > 1 else ""
        level = n != 1 if kept["first"] else n < 4
        rest = math.pi / 2 * (2 if n == 5 and not level else 1)
        while rest > .15 and self.pulls < 5:  # an eighth at a time: what was in front must stay in view to be measured
            k = (self.k[0] or self.k[1]) if level else (self.k[1] or self.k[0])
            part = rest if rest < 1 else min(rest / 2, math.pi / 4)
            was, before, self.d, self.point, self.last = self.cands, self.picture, None, None, None
            res = await self.pull(*((part / k, 0) if level else (0, part / k)))
            if not res.get("ok") or res.get("replan"):
                return {**res, "done": self.done}
            if self.ends is None:
                break
            await self.look()
            if not self._measure(was, before):
                break
            went = (self.last.across if level else self.last.down) if self.last else part
            rest -= went if .4 * part < went < 2 * part else part
        return self.stop(f"turned a quarter further, the next side is in front: is it {quoted(self.part, 40)}? If not, write the same line again")

    async def _confirm(self) -> dict | None:
        """The end, or None: the part is somewhere else after all."""
        told = f"{quoted(self.part, 40)} is in {'the middle' if self.flat else 'front'} now"
        if self.listed and self.seen:
            return self.stop(told, replan=False)
        fresh = self.asked_at == self.pulls  # it was just asked about this very picture
        p = None if fresh else await self.ask()
        if p is not None:
            u, v = self.radii(*p)
            if math.hypot(u, v) > .3:
                if not within({"x": p[0], "y": p[1], "w": 0, "h": 0}, self.box):
                    return self.stop(f"{told}, by the picture alone: look whether it is right")
                self.listed, self.point, self.asked_at = False, None, self.pulls
                self.d = self._ball(*p)
                return None
        if self.flat or self.k == [None, None]:
            return self.stop(f"what looks like {quoted(self.part, 40)} is in {'the middle' if self.flat else 'front'} now: look whether it is the right one")
        self._keep()
        return self.stop(f"what looks like {quoted(self.part, 40)} is in front now: look. If it is another side, write the same line again and Echo turns on to the next one")


async def turn(agent, line: str) -> dict:
    t = Turn(agent, *parse(line))
    kept = getattr(agent, "_turned", None)
    if kept and kept["key"] == (t.name.lower(), t.part.lower(), agent.job_id):
        return await kept["turn"].next_side(kept)
    agent._turned = None
    return await t.run()
