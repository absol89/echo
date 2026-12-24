"""`drag @"the globe" until "Quito" is in front`: Echo turns or moves a thing while watching it (turns.py, surface.py)."""

import asyncio
import io
import math
import random
import re

import pytest
from PIL import Image, ImageDraw

from freefall.live import drags, owl_plan, surface, turns
from freefall.live.pending import foreground
from freefall.live.resolve import Found
from freefall.providers.local_planner import _COMMAND
from freefall.types import Frame
from test_live_timeout_fixes import _make_agent

R, CX, CY = 84, 500, 300


@pytest.mark.parametrize("line, want", [
    ('drag @"the cube" until "3" is in front', 'drag @"the cube" until "3" is in front'),
    ('turn @"the globe" until "Japan" faces me', 'drag @"the globe" until "Japan" is in front'),
    ('rotate "the globe" left until @"Japan" is in the middle', 'drag @"the globe" until "Japan" is in front'),
    ('drag @t4 until "Old Town"', 'drag @t4 until "Old Town" is in front'),
])
def test_a_turn_is_read(line, want):
    assert turns.tidy(line) == drags.tidy(line) == want
    assert drags.is_until(line) and owl_plan.LINE.match(line)


@pytest.mark.parametrize("line", [
    'drag @"the handle" until 37', 'drag @"the handle" until "37"', 'drag @"the handle" until it says 37', 'drag @"the card" @"the bin"',
    'drag @"the card" right 60', 'drag @"the card" until it moves', 'turn off the light until "3"', 'scroll @"list" until "3" is in front'])
def test_what_is_no_turn(line):
    assert not turns.is_turn(line)


def test_only_a_line_that_turns_a_named_thing_is_a_command():
    assert owl_plan.LINE.match('turn @"the cube" until "3" is in front') and not owl_plan.LINE.match("turn the volume down until it is quiet")
    assert _COMMAND.match('turn @"the cube" until "3" is in front') and not _COMMAND.match("Turn the cube slowly")


def test_the_one_that_moved_is_the_one_on_the_thing():
    def at(x):
        return {"role": "text", "title": "3", "x": x, "y": 50, "w": 10, "h": 10}
    assert turns.moved([at(10), at(200)], [at(10), at(230)]) == [(at(200), at(230))]
    assert turns.moved([at(10)], [at(10)]) == []


class World:
    """A globe, a map or a picture that does nothing, drawn pixel by pixel. `see`: what the click model answers."""

    def __init__(self, kind, lon=0.0, lat=0.0, names=True, see=None, stop_at=None):
        self.kind, self.lon, self.lat, self.names, self.see, self.stop_at = kind, lon, lat, names, see, stop_at
        rng = random.Random(5)
        self.skin = Image.new("L", (360, 180), 150)
        d = ImageDraw.Draw(self.skin)
        for _ in range(170):
            x, y, s = rng.randrange(360), rng.randrange(180), rng.randint(4, 15)
            d.ellipse((x - s, y - s, x + s, y + s), fill=rng.randrange(30, 250))
        self.pulls = self.asks = 0
        self.agent, self.session, self.ring = _make_agent(self.act)
        r = self.agent.resolver
        r.ax_query, r.grounder = self.list, type("G", (), {"name": "sim", "locate": self.locate})()

        async def find(name, **_):
            return Found(CX, CY, name, "grounder:sim", 0, source=self.ring.newest(), job_id=self.agent.job_id, foreground=foreground(self.session))
        self.agent._find = find
        self.push()

    def place(self):
        """(x, y, depth) of the part, which sits at 0/0."""
        if self.kind != "globe":
            return CX + 40 + self.lon, CY - 25 + self.lat, 1
        a, t = -self.lon, self.lat
        return CX + R * math.sin(a), CY + R * math.cos(a) * math.sin(t), math.cos(a) * math.cos(t)

    def push(self):
        full, px, skin = Image.new("L", (1280, 720), 235), None, self.skin.load()
        px = full.load()
        for y in range(-R, R):
            for x in range(-R, R):
                if self.kind == "globe":
                    if x * x + y * y >= R * R:
                        continue
                    u, v = x / R, y / R
                    w = math.sqrt(1 - u * u - v * v)
                    c, s = math.cos(self.lat), math.sin(self.lat)
                    v, w = c * v - s * w, s * v + c * w
                    px[CX + x, CY + y] = skin[int(math.degrees(math.atan2(u, w) + self.lon)) % 360, min(179, int(90 + math.degrees(math.asin(max(-1, min(1, v))))))]
                else:
                    px[CX + x, CY + y] = skin[round(x - self.lon) % 360, round(y - self.lat) % 180]
        b = io.BytesIO()
        full.convert("RGB").save(b, "JPEG", quality=85)
        self.ring.push(Frame(b.getvalue(), 1280, 720, self.session.clock.now(), changed=True, meta={"settled": True}))

    async def act(self, lines):
        if m := re.match(r"drag (\d+) (\d+) (\d+) (\d+)", lines[0]):
            x1, y1, x2, y2 = map(int, m.groups())
            self.pulls += 1
            if self.kind == "globe":
                self.lon -= (x2 - x1) / R
                self.lat = max(-1.4, min(1.4, self.lat + (y2 - y1) / R))
            elif self.kind == "map" and (self.stop_at is None or self.pulls <= self.stop_at):
                self.lon, self.lat = self.lon + x2 - x1, self.lat + y2 - y1
            self.push()
        return [f"{lines[0]} (ok)"]

    async def list(self):
        x, y, z = self.place()
        return [{"role": "text", "title": "Quito", "x": round(x) - 12, "y": round(y) - 6, "w": 24, "h": 12}] if self.names and z > 0 else []

    async def locate(self, target, frame):
        self.asks += 1
        return self.see(self) if self.see else None

    def run(self):
        return asyncio.run(turns.turn(self.agent, 'drag @"the globe" until "Quito" is in front'))

    def off(self):
        x, y, z = self.place()
        return math.hypot(x - CX, y - CY) if z > 0 else 999


def test_a_globe_is_turned_until_the_part_is_in_front():
    w = World("globe", lon=.7, lat=.4)
    res = w.run()
    assert res["ok"] and not res.get("replan") and "in front now" in res["done"][0]
    assert w.off() < R * .3 and w.pulls <= 6


def test_without_names_the_picture_and_the_click_model_do_it_and_it_is_not_called_certain():
    w = World("globe", lon=-.6, names=False, see=lambda w: w.place()[:2] if w.place()[2] > .2 else (CX + 5, CY - 60))
    res = w.run()
    assert res["replan"] and "look" in res["replan_note"] and w.off() < R * .3


def test_a_map_is_moved_until_the_part_is_in_the_middle():
    w = World("map")
    res = w.run()
    assert not res.get("replan") and "in the middle" in res["done"][0] and w.off() < 12 and w.pulls <= 5


def test_what_does_not_react_is_left_after_two_pulls():
    w = World("still")
    res = w.run()
    assert w.pulls == 2 and res["replan"] and "does not react" in res["replan_note"]


def test_what_stops_reacting_is_said_with_how_far_it_still_is():
    w = World("map", stop_at=1)
    res = w.run()
    assert res["replan"] and "in the middle now" not in res["done"][0] and w.pulls <= 9
    assert re.search(r"(left|right|up|down) \d+", res["replan_note"])


def test_every_pull_goes_through_the_gate():
    w = World("globe", lon=.7)
    lines = []
    real = w.agent._run_lines

    async def run(ls, *a, **k):
        lines.extend(ls)
        return {"ok": False, "error": "denied"} if len(lines) > 3 else await real(ls, *a, **k)
    w.agent._run_lines = run
    res = w.run()
    assert not res["ok"] and res["error"] == "denied" and w.pulls == 1
    assert [ln.split()[0] for ln in lines] == ["move", "drag", "move", "drag"][:len(lines)]


def test_a_quarter_turn_and_back():
    m = surface.matrix(math.pi / 2, 0)
    assert abs(surface.apply(m, surface.apply(m, (0, 0, 1)))[2] + 1) < 1e-9
    for d in ((.5, .2, .84), (-.3, -.6, .74), (0, .8, -.6)):
        across, down = surface.to_front(d, 0.0)
        assert surface.apply(surface.matrix(across, down), d)[2] > .97


def _dragged(kind="map", far=30):
    w = World(kind)
    before, was = w.ring.newest(), asyncio.run(w.list())
    asyncio.run(w.act([f"drag {CX} {CY} {CX - far} {CY}"]))
    after, now = w.ring.newest(), asyncio.run(w.list())
    return [{"line": f"drag {CX} {CY} {CX - far} {CY}"}], before, was, after, now


def test_an_ordinary_drag_says_what_moved_and_where_it_is_now():
    said = drags.note('drag @"the map" left 30', *_dragged())
    assert '"Quito" moved left 30' in said and "above the middle of what you dragged" in said


def test_nothing_is_said_when_the_picture_does_not_agree_or_the_line_said_it_itself():
    trace, before, was, after, now = _dragged()
    assert "Quito" not in drags.note('drag @"the map" left 30', trace, before, was, before, now)
    assert drags.note('drag @"the map" until "Quito" is in front', trace, before, was, after, now) == ""
