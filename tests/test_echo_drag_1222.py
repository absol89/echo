"""Echo: drags by direction and distance, and what they did (2026-12-22: a cube was "turned" by
dragging it onto whatever words stood around it, and flew on after a fast release)."""

import asyncio
from types import SimpleNamespace as NS

import pytest

from freefall.live import agent, drags, owl_plan
from freefall.live.resolve import Found

CARD = {"role": "text", "title": "Three", "x": 100, "y": 200, "w": 80, "h": 40}
BIN = {"role": "button", "title": "Delete all", "x": 300, "y": 200, "w": 80, "h": 40}
PAGE = {"role": "document", "title": "Board", "x": 0, "y": 0, "w": 1280, "h": 720}


@pytest.mark.parametrize("line,out", [
    ('drag @"the cube" left 120', 'drag @"the cube" left 120'),
    ('drag "the cube" to the left by 120 px', 'drag @"the cube" left 120'),
    ('drag @"card" right 200 down 40', 'drag @"card" right 200 down 40'),
    ('drag @"card" down 40, right 200', 'drag @"card" right 200 down 40'),
    ('drag @"card" 200px right and 40px up slowly', 'drag @"card" right 200 up 40'),
    ("drag @t3 up 15", "drag @t3 up 15"),
    ('drag @"cube" left', 'drag @"cube" left 100'),
])
def test_near_misses_become_one_form(line, out):
    assert agent.repair_line(line) == out and agent.repair_line(out) == out


@pytest.mark.parametrize("line", [
    'drag @"a" @"b"', 'drag @"a" @"left panel"', 'drag @"left" @"right"', 'drag @"card" @"left 120"', "drag 1 2 3 4", "drag @t1 100 100", "drag @t1 @t2",
    'drag @"a" left 0', 'drag @"a" left 20 @"b"', 'drag @"a" until 37', 'click @"a" right',
])
def test_other_lines_are_left_alone(line):
    assert drags.parse(line) is None and agent.repair_line(line) == line


def live(cands, width=1280, height=720):
    a = object.__new__(agent.LiveAgent)
    frame = NS(width=width, height=height, seq=1, meta={}, jpeg=b"")
    a.s = NS(ring=NS(newest=lambda: frame), state={})
    a.resolver = NS(last_cands=cands, visible_labels=lambda: ["text 'Three'"], ax_query=None)
    a.refs, a.ref_targets, a._ref_serial, a.job_id, a._line_targets = {}, {}, 0, 0, []

    async def find(name, **kw):
        c = next((c for c in cands if c["title"] == name), None)
        return c and Found(c["x"] + c["w"] // 2, c["y"] + c["h"] // 2, c["title"], "ax", 0, source=frame, element=c)

    a._find = find
    return a


def resolved(a, line):
    a._line_targets = []
    return asyncio.run(a._resolve_line(line)), [(t.element, x, y) for t, x, y in a._line_targets]


def test_it_is_the_same_drag_as_one_between_two_names():
    """The gate and the target checks get the same line and the same things under both ends."""
    a = live([PAGE, CARD, BIN])
    named = resolved(a, 'drag @"Three" @"Delete all"')
    assert named == (("drag 140 220 340 220", None), [(CARD, 140, 220), (BIN, 340, 220)])
    assert resolved(a, 'drag @"Three" right 200') == named


def test_distances_do_not_depend_on_the_picture():
    assert resolved(live([CARD], 2560, 1440), 'drag @"Three" right 100')[0][0] == "drag 140 220 340 220"


def test_the_end_stays_on_the_screen():
    a = live([CARD])
    assert resolved(a, 'drag @"Three" left 900')[0][0] == "drag 140 220 2 220"
    assert "edge" in resolved(live([{**CARD, "x": 0, "w": 4}]), 'drag @"Three" left 50')[0][1]
    assert "could not find 'Four' on screen; visible" in resolved(a, 'drag @"Four" left 50')[0][1]
    assert resolved(a, "drag @t99 left 50")[0] == (None, "unknown ref t99")


def test_what_the_drag_did():
    trace = [{"line": "drag 140 220 340 220"}]
    say = lambda line, was, now: drags.note(line, trace, None, was, None, now)
    line = 'drag @"Three" right 200'
    assert say(line, [CARD], [{**CARD, "x": 298}]) == ' The drag: "Three" moved right 198.'
    level = {"role": "slider", "title": "Level", "value": "20", "x": 100, "y": 210, "w": 200, "h": 20}
    assert say('drag @"Level" right 200', [level], [{**level, "value": "71"}]) == ' The drag: "Level": "20" became "71".'
    n = {"role": "text", "title": "12", "x": 350, "y": 210, "w": 16, "h": 16}
    asked = {**n, "title": "19", "x": 20, "y": 20}  # the same number in the page's own words is not it
    assert say('drag @"handle" right 20', [n, asked], [{**n, "title": "19"}, asked]) == ' The drag: "12" became "19".'
    clock = {**n, "title": "56 / 65sec"}
    assert say(line, [clock], [{**clock, "title": "51 / 65sec"}]) == ""
    assert say(line, [CARD], [CARD]) == "" and say(line, None, None) == ""


class Slider:
    """A slider with its number beside it: `scale` values a pixel, arrow keys one by one."""

    def __init__(self, low, high, px, value, relative=False):
        self.low, self.high, self.px, self.value, self.relative = low, high, px, value, relative
        self.lines, self.serial, self.refs = [], 0, {}
        self.s = NS(ring=NS(newest=lambda: NS(width=1280, height=720, seq=1, meta={})), state={})
        self.job_id, self.resolver = 0, NS(ax_query=self.look)

    def at(self):
        return 100 if self.relative else 100 + round((self.value - self.low) / (self.high - self.low) * self.px)

    async def look(self):
        return [{"role": "text", "title": str(self.value), "x": 400, "y": 200, "w": 20, "h": 16},
                {"role": "text", "title": "Set it, 65 seconds left", "x": 0, "y": 0, "w": 90, "h": 16}]

    def _ref(self, found, target=""):
        self.serial += 1
        self.refs[f"t{self.serial}"] = found
        return f"t{self.serial}"

    async def _run_lines(self, lines):
        done = []
        for ln in lines:
            self.lines.append(ln)
            if ln.startswith("press"):
                self.value += 1 if ln.endswith("right") else -1
                done.append(f"{ln} (ok)")
                continue
            start, dx, _ = drags.parse(ln)
            x = self.at() if start.startswith('@"') else self.refs[start[1:]].x
            if abs(x - self.at()) <= 8 and dx:
                self.value = min(self.high, max(self.low, round(self.value + dx * (self.high - self.low) / self.px)))
            done.append(f"drag {x} 208 {x + dx} 208 (ok)")
        return {"ok": True, "done": done}


@pytest.mark.parametrize("slider,goal", [
    (Slider(0, 50, 110, 10), 37), (Slider(0, 50, 110, 50), 3), (Slider(-100, 0, 80, -40), -87), (Slider(10, 15, 60, 11), 14),
    (Slider(0, 1000, 100, 200), 777),  # ten values a pixel: the rest with the arrow keys
    (Slider(-9999, 9999, 40000, 50, relative=True), 91),  # a number that is dragged and stays in its place
])
def test_a_slider_is_set_by_measuring(slider, goal):
    out = asyncio.run(drags.until(slider, f'drag @"handle" until {goal}'))
    assert slider.value == goal and out["ok"] and "replan" not in out, slider.lines
    assert out["done"] == [f'drag @"handle" until {goal} -> it says "{goal}"']
    assert sum(ln.startswith("drag") for ln in slider.lines) <= 6


def test_a_slider_that_cannot_be_set_says_so():
    s = Slider(0, 50, 110, 10)
    out = asyncio.run(drags.until(s, 'drag @"handle" until 90'))
    assert out["replan"] and "could not be hit exactly" in out["replan_note"] and len(s.lines) < 12
    s.look = None
    s.resolver.ax_query = None
    assert "no number near it changed" in asyncio.run(drags.until(s, 'drag @"handle" right until 9'))["replan_note"]


def test_a_refused_drag_ends_it():
    s = Slider(0, 50, 110, 10)

    async def refuse(lines):
        s.lines += lines
        return {"ok": False, "done": [], "error": "denied by the user"}

    s._run_lines = refuse
    out = asyncio.run(drags.until(s, 'drag @"handle" until 37'))
    assert not out["ok"] and out["error"] == "denied by the user" and len(s.lines) == 1


def test_the_planner_can_write_them():
    for line in ('drag @"the shape" left 120', 'drag @"the slider handle" until 37'):
        assert line in owl_plan.SYSTEM and owl_plan.LINE.match(line)
    assert drags.is_until('drag "Volume" right until "37%"') and not drags.is_until('drag @"until 5" @"b"')


def test_through_the_whole_planner(monkeypatch):
    """Written by the planner, sent as an ordinary drag, and told on the next look what it did."""
    from test_live_timeout_fixes import _frame, _make_agent, _ScriptedCloud

    for k, v in {"ECHO_PLAN_CLOUD": "always", "ECHO_PLAN_STREAM": "0", "ECHO_STEP_CHECK": "off"}.items():
        monkeypatch.setenv(k, v)
    number = {"role": "text", "title": "20", "x": 400, "y": 200, "w": 20, "h": 16}
    cands = [{"role": "button", "title": "Handle", "x": 100, "y": 190, "w": 20, "h": 40}, number]
    sent = []

    async def live_act(batch):
        sent.append(batch[0])
        x1, _, x2, _ = map(int, batch[0].split()[1:])
        cands[0] = {**cands[0], "x": x2 - 10}
        cands[1] = {**number, "title": str(int(cands[1]["title"]) + (x2 - x1) // 4)}
        ring.push(_frame("gray", rect=(x2 - 10, 190, x2 + 10, 230), seq_t=len(sent) + 1.0, settled=True))
        return [f"{batch[0]} (ok)"]

    a, _, ring = _make_agent(live_act, cands=cands)
    scale = ring.newest().width / 960  # what the planner measures in: the picture is sent 960 wide
    cloud = _ScriptedCloud(['drag "Handle" right 40', 'drag @"Handle" until 50', 'done "It is 50."'])
    a._plan_cloud_provider = lambda: cloud
    out = asyncio.run(a.tool_operate("set the level to 50"))
    assert out["ok"] is True, out
    assert sent[0] == f"drag 110 210 {110 + round(40 * scale)} 210"
    assert '"Handle" moved right 40' in cloud.prompts[1] and '"20" became "' in cloud.prompts[1]
    assert cands[1]["title"] == "50" and 'became "50"' in cloud.prompts[2] and len(sent) <= 5
