"""`drag @"the third slider handle" until 11`: the handle is found in the picture, then set with the arrow keys (sliders.py)."""

import asyncio
import io

import pytest
from PIL import Image, ImageDraw

from freefall.live import drags, sliders
from freefall.live.pending import foreground
from freefall.live.resolve import Found
from freefall.types import Frame
from test_live_timeout_fixes import _make_agent


class Page:
    """Sliders without a name, each with its number, drawn as they look: 0 to 20 on a bar of 120 pixels."""

    def __init__(self, values, *, keys=True, level=True, frame=False, wrong_focus=None):
        self.v, self.keys, self.level, self.frame, self.wrong = list(values), keys, level, frame, wrong_focus
        self.focus, self.lines, self.asks, self.refuse = None, [], 0, None
        self.agent, self.session, self.ring = _make_agent(self.act)
        self.session.state = None
        r = self.agent.resolver
        r.ax_query, real = self.list, self.agent._run_lines

        async def run(lines, *a, **k):
            self.lines += lines
            return {"ok": False, "error": "denied"} if self.refuse and lines[0].startswith(self.refuse) else await real(lines, *a, **k)

        async def find(name, **_):
            self.asks += 1
            return Found(self.handle(0)[0] + 3, self.handle(0)[1] + 2, name, "grounder:sim", 0, source=self.ring.newest(), job_id=self.agent.job_id, foreground=foreground(self.session))
        self.agent._run_lines, self.agent._find = run, find
        self.push()

    def handle(self, i):
        far = round(self.v[i] / 20 * 120)
        return (300 + far, 200 + 44 * i) if self.level else (300 + 60 * i, 320 - far)

    def push(self):
        im = Image.new("RGB", (1280, 720), "white")
        d = ImageDraw.Draw(im)
        d.text((290, 150), "Set the sliders to the combination [17,10,11]", fill="black")
        for i in range(len(self.v)):
            x, y = self.handle(i)
            bar = (300, y - 5, 420, y + 5) if self.level else (x - 5, 200, x + 5, 320)
            d.rectangle(bar, outline="#aaa")
            if self.frame and i == self.focus:
                d.rectangle((bar[0] - 4, bar[1] - 4, bar[2] + 4, bar[3] + 4), outline="black")
            d.rectangle((x - 8, y - 8, x + 8, y + 8), fill="#f0f0f0", outline="#bbb")
        b = io.BytesIO()
        im.save(b, "JPEG", quality=85)
        self.ring.push(Frame(b.getvalue(), 1280, 720, self.session.clock.now(), changed=True, meta={"settled": True}))

    def at(self, x, y):
        return next((i for i in range(len(self.v)) if max(abs(x - self.handle(i)[0]), abs(y - self.handle(i)[1])) <= 8), None)

    async def act(self, lines):
        verb, *n = lines[0].split()
        if verb == "click":
            i = self.at(int(n[0]), int(n[1]))
            self.focus = self.wrong if i is not None and self.wrong is not None else i
        elif verb == "press" and self.keys and self.focus is not None:
            self.v[self.focus] = max(0, min(20, self.v[self.focus] + (1 if n[0] in ("right", "up") else -1)))
        elif verb == "drag" and (i := self.at(int(n[0]), int(n[1]))) is not None:
            far = int(n[2]) - int(n[0]) if self.level else int(n[1]) - int(n[3])
            self.v[i] = max(0, min(20, round(self.v[i] + far / 6)))
        self.push()
        return [f"{lines[0]} (ok)"]

    async def list(self):
        out = [{"role": "text", "title": "Set the sliders to the combination [17,10,11]", "x": 290, "y": 150, "w": 250, "h": 12}]
        for i, v in enumerate(self.v):  # between two bars, as near to the next one
            x, y = (350, 215 + 44 * i) if self.level else (294 + 60 * i, 340)
            out.append({"role": "text", "title": str(v), "x": x, "y": y, "w": 14, "h": 12})
        return out

    def set(self, name, goal):
        return asyncio.run(drags.until(self.agent, f'drag @"{name}" until {goal}'))


@pytest.mark.parametrize("values", [(10, 10, 10), (0, 20, 20), (20, 0, 0)])
@pytest.mark.parametrize("how", [{}, {"keys": False}, {"level": False}, {"frame": True}])
def test_three_sliders_without_a_name(values, how):
    p = Page(values, **how)
    for name, goal in (("the first slider handle", 17), ("second slider handle", 10), ("the third slider's handle", 11)):
        out = p.set(name, goal)
        assert out["ok"] and not out.get("replan"), (out, p.lines)
    assert p.v == [17, 10, 11] and p.asks == 0
    drags_ = [ln for ln in p.lines if ln.startswith("drag")]
    assert len(drags_) <= 9 if how.get("keys") is False else not drags_


def test_the_click_model_is_asked_once_and_its_point_is_moved_onto_the_handle():
    p = Page((20,))
    assert not p.set("the volume", 11).get("replan") and p.v == [11] and p.asks == 1
    assert p.lines.count("press left") == 9


def test_keys_that_go_to_another_slider_are_taken_back():
    p = Page((10, 10), wrong_focus=1)
    out = p.set("first slider handle", 13)
    assert p.v == [13, 10] and not out.get("replan")
    assert any(ln.startswith("drag") for ln in p.lines)


def test_a_value_it_cannot_reach_is_not_called_right():
    out = Page((10,)).set("the slider handle", 90)
    assert out["replan"] and "could not be hit exactly" in out["replan_note"]


@pytest.mark.parametrize("verb", ["click", "press", "drag"])
def test_what_the_gate_refuses_ends_it(verb):
    p = Page((10,), keys=verb != "drag")
    p.refuse = verb
    out = p.set("the slider handle", 15)
    assert not out["ok"] and out["error"] == "denied" and p.v == [10] and p.lines[-1].startswith(verb)


def test_the_third_needs_all_of_them_in_the_picture():
    found = [sliders.Track(300, 195, 420, 205, 360, 200), sliders.Track(300, 239, 420, 249, 360, 244)]
    assert sliders.pick("the second slider handle", found) == found[1] and sliders.pick("the last slider", found) == found[1]
    assert sliders.pick("the third slider handle", found) is None and sliders.pick("the slider handle", found) is None
    assert sliders.pick("the card", found[:1]) is None and sliders.pick("the card", found, (900, 600)) is None


def test_what_is_no_slider():
    im = Image.new("L", (1280, 720), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((100, 100, 300, 125), outline=120)  # a field
    d.line((100, 200, 900, 200), fill=120)  # a rule
    d.rectangle((100, 300, 400, 308), outline=120)  # progress
    d.rectangle((101, 301, 220, 307), fill=60)
    d.rectangle((500, 300, 620, 360), outline=120)  # a card
    assert sliders.tracks(im) == []


def test_a_line_in_the_program_behind_is_no_slider():
    from PIL import Image, ImageDraw

    im = Image.new("L", (600, 400), 250)
    d = ImageDraw.Draw(im)
    for x, y in ((20, 60), (250, 200)):  # one behind, one in the window in front
        d.rectangle((x, y, x + 150, y + 8), fill=190)
        d.rectangle((x + 60, y - 5, x + 74, y + 13), fill=90)
    assert len(sliders.tracks(im)) == 2
    (t,) = sliders.tracks_in(im, (200, 100, 600, 400))
    assert 310 <= t.x <= 324 and 200 <= t.y <= 208 and t.left >= 248


def test_a_handle_at_the_very_end_of_its_bar():
    """The first of three stood at 20 of 20 and was missed: "first" set the second, "second" the third (2026-12-22)."""
    from pathlib import Path

    from PIL import Image

    im = Image.open(Path(__file__).parent / "fixtures" / "sliders_at_end.png").convert("L")
    got = sliders.tracks(im)
    assert len(got) == 3 and all(abs(t.x - x) <= 6 and abs(t.y - y) <= 3 for t, (x, y) in zip(got, ((150, 64), (32, 85), (74, 106))))
