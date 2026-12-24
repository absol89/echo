"""Echo: the icons of a toolbar, by a name they all have or none. The pages are those of the runs of 2026-12-23 (a route page
with four buttons "mode", a writing page), as Windows listed them."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from brain_host import as_brain_host
from freefall.capture.ring import FrameRing
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.live import rows, shapes, strips
from freefall.live.pending import PendingLine
from freefall.live.resolve import Found, Resolver
from freefall.server.dispatch import WireGate
from freefall.server.session import Session
from freefall.types import Frame

DATA = Path(__file__).parent / "data" / "rows_1223"
MODES = ("car", "bus", "person", "bicycle")


def page(name):
    im = Image.new("RGB", (1280, 720), "#eeeeee")
    im.paste(Image.open(DATA / f"{name}.png").convert("RGB"), (242, 75))
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8")), im


class Eyes:
    """The click model: it knows what each icon of the page shows, by its place."""

    def __init__(self, monkeypatch, icons, points=None):
        self.icons, self.points, self.asked = icons, points, []
        monkeypatch.setattr(shapes, "shows", self.shows)
        monkeypatch.setattr(shapes, "describe", self.describe)
        monkeypatch.setattr(shapes, "look_at", self.look_at)

    def at(self, box):
        return next((w for (x, y), w in self.icons.items() if box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]), "")

    async def shows(self, agent, frame, box, what, brief=False):
        self.asked.append(("shows", what))
        there = self.at(box)
        return (0.9, "") if there and there in what else (0.004, there)

    async def describe(self, agent, frame, box):
        self.asked.append(("describe", ""))
        return self.at(box)

    async def look_at(self, agent, frame, box, margin, what, cells=None):
        self.asked.append(("point", what))
        for b in cells or []:
            if (self.points or self.at(b)) and (self.points or self.at(b)) in (what if not self.points else self.at(b)):
                return b[0] + b[2] / 2, b[1] + b[3] / 2
        return None


def agent(name, sighted=True):
    cands, im = page(name)
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    ring = FrameRing()
    ring.push(Frame(buf.getvalue(), 1280, 720, 1.0, meta={}))

    async def ax_query():
        return cands

    grounder = SimpleNamespace(kind="minicpm", name="test", down=False) if sighted else None
    s = SimpleNamespace(ring=ring, capabilities={"capture.crop"} if sighted else set(), displays={}, state={})
    a = SimpleNamespace(s=s, resolver=Resolver(ax_query, grounder, ring.newest, ring=ring), _shapes=None, job_id=0, steer_notes=[])
    a.told = asyncio.run(shapes.names(a, ring.newest(), cands))
    a.resolver.several = ""
    return a


def modes(a):
    g = next(g for g in a._shapes.groups if g.shared)
    return g, {(g.at(0, c)[0], g.at(0, c)[1]): w for c, w in enumerate(MODES)}


def find(a, target):
    a.resolver.several = ""
    return asyncio.run(shapes.find(a, target)), a.resolver.several


# ------------------------------------------------------------------ how they are told

def test_buttons_with_one_name_are_told_as_one_row_with_what_is_switched_on():
    a = agent("map")
    assert '4 icons all named "mode" in a row: say "<what it shows>, icon 3 of mode" (icon 1 looks switched on)' in a.told


def test_a_toolbar_with_and_without_names_is_one_row():
    a = agent("editor")
    assert not any(g.shared for g in a._shapes.groups), "four of its icons are called format, the rest nothing"


def test_names_of_their_own_are_kept():
    named = [{"role": "button", "title": t, "x": 300 + 30 * i, "y": 100, "w": 20, "h": 20} for i, t in enumerate(("Bold", "Italic", "Underline", "Bold"))]
    assert strips.shared(named, shapes._role, shapes._name) == named


def test_a_button_in_every_row_of_a_list_is_no_toolbar():
    rows_ = [{"role": "button", "title": "Remove", "x": 900, "y": 100 + 30 * i, "w": 20, "h": 20} for i in range(5)]
    assert strips.shared(rows_, shapes._role, shapes._name) == rows_


def test_windows_own_word_for_switched_on_comes_first():
    g = shapes.Group([[(300 + 30 * i, 100, 20, 20) for i in range(3)]], "icon", "button", shared="view")
    g.states, g.lit = {(0, 0): "off", (0, 1): "on", (0, 2): "off"}, {2}
    assert "icon 2" in shapes._on(g) and strips.switched(g) == [2]
    assert strips.after_click([g], 340, 110) == ' The icon you clicked (icon 2 of "view") is switched on now.'
    assert strips.after_click([g], 310, 110) == ' Icon 2 of "view" is switched on; you clicked icon 1.'
    assert strips.after_click([g], 10, 10) == ""


def test_a_grey_ground_is_only_the_mouse():
    rgb = np.full((60, 200, 3), 255, np.uint8)
    g = shapes.Group([[(10 + 40 * i, 10, 30, 30) for i in range(4)]], "icon", "button")
    rgb[10:40, 50:80] = 235
    assert strips.lit(rgb, g, (0, 0)) == set()
    rgb[10:40, 90:120] = (210, 225, 255)
    assert strips.lit(rgb, g, (0, 0)) == {2}


# ------------------------------------------------------------------ how the planner says them

@pytest.mark.parametrize("said, icon", [
    ("bus icon, icon 2 of mode", 1), ("bus icon in the mode row", 1), ("bus mode", 1), ("second mode", 1), ("icon 2 under mode", 1), ("icon 2 in the mode row", 1),
    ("bicycle icon in the mode row", 3), ("the bicycle mode button", 3), ("mode icon 4", 3), ("bus icon, icon 1 of mode", 1)])
def test_every_way_to_say_one_of_them_hits_that_row(monkeypatch, said, icon):
    a = agent("map")
    g, icons = modes(a)
    Eyes(monkeypatch, icons)
    hit, asked = find(a, said)
    assert hit and (hit.x, hit.y) == g.at(0, icon) and hit.shows == MODES[icon], (hit, asked)


def test_what_none_of_them_shows_is_answered_with_what_they_show(monkeypatch):
    a = agent("map")
    Eyes(monkeypatch, modes(a)[1])
    hit, asked = find(a, "heart icon in the mode row")
    assert hit is None and "1 car, 2 bus, 3 person, 4 bicycle" in asked and 'click @"icon 2 of mode"' in asked and "nothing was clicked" in asked


def test_a_number_alone_needs_somebody_who_can_look(monkeypatch):
    hit, asked = find(agent("map", sighted=False), "icon 2 of mode")
    assert hit is None and shapes.NOT_SAID in asked
    a = agent("map")
    Eyes(monkeypatch, {})  # it was looked at, and nobody can tell what it is
    hit, asked = find(a, "icon 2 of mode")
    assert hit is None and shapes.NOT_SAID in asked


def test_a_number_in_no_row_is_not_looked_for_on_the_whole_screen(monkeypatch):
    a = agent("map")
    Eyes(monkeypatch, modes(a)[1])
    hit, asked = find(a, "icon 3 under Report")
    assert hit is None and shapes.NOT_SAID in asked


def test_an_icon_without_a_place_is_looked_for_among_the_nameless_ones(monkeypatch):
    a = agent("map")
    nameless = [c for c in rows.clean(page("map")[0]) if c["role"] == "button" and not c.get("title") and c["w"] <= 40 and c["y"] > 90]
    at = {(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2): f"thing{i}" for i, c in enumerate(nameless)}
    at[next(iter(at))] = "swap"
    eyes = Eyes(monkeypatch, at)
    hit, _ = find(a, "swap icon")
    x, y = next(iter(at))
    assert hit and abs(hit.x - x) <= 1 and abs(hit.y - y) <= 1 and hit.shows == "swap"
    assert [k for k, _ in eyes.asked] == ["point", "shows", "shows", "shows", "describe"]  # does it show that, is it a bin, a paper plane, what is it
    Eyes(monkeypatch, at, points="swap")  # it points at one that is no bookmark: then the usual way
    assert find(a, "bookmark icon") == (None, "")


def test_when_pointing_misses_each_icon_is_asked_about(monkeypatch):
    """Among 18 icons the click model did not find the highlighter; asked one by one there was no doubt."""
    a = agent("editor")
    icons = [c for c in rows.clean(page("editor")[0]) if c["role"] == "button" and c["y"] < 130]
    at = {(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2): f"thing{i}" for i, c in enumerate(icons)}
    pen = next(c for c in icons if c["x"] == 418)
    at[pen["x"] + pen["w"] / 2, pen["y"] + pen["h"] / 2] = "highlight"
    Eyes(monkeypatch, at, points="thing9")
    hit, _ = find(a, "highlight icon")
    assert hit and abs(hit.x - 427) <= 1
    first = next(iter(at))
    at[first] = "highlight"  # two of them: nobody knows which
    Eyes(monkeypatch, at, points="thing9")
    assert find(a, "highlight icon") == (None, "")


def test_what_differs_only_by_its_direction_is_compared(monkeypatch):
    """"rotate left" was taken for the arrow to the left: both look like it, and it points at one of the two."""
    boxes, scores = [(300 + 30 * i, 100, 20, 20) for i in range(5)], [0.72, 0.8, 0.29, 0.01, 0.0]
    among = []

    async def shows(agent, frame, box, what, brief=False):
        return scores[boxes.index(box)], ""

    async def look_at(agent, frame, box, margin, what, cells=None):
        among.append(cells)
        return cells[1][0] + 10, 110

    monkeypatch.setattr(shapes, "shows", shows)
    monkeypatch.setattr(shapes, "look_at", look_at)
    assert asyncio.run(strips.one_by_one(None, None, boxes, "rotate left")) == 1 and among == [boxes[:3]]
    scores[:] = [0.3, 0.2, 0.2, 0.2, 0.0]
    assert asyncio.run(strips.one_by_one(None, None, boxes, "rotate left")) == -1, "none of them clearly"
    assert strips.names_a_way("rotate left") and strips.names_a_way("undo") and not strips.names_a_way("copyright") and not strips.names_a_way("bus")


def test_no_answer_is_not_waited_for_again_for_every_icon(monkeypatch):
    asked = []

    async def shows(agent, frame, box, what, brief=False):
        asked.append(box)
        return None, ""

    monkeypatch.setattr(shapes, "shows", shows)
    assert asyncio.run(strips.one_by_one(None, None, [(300 + 30 * i, 100, 20, 20) for i in range(9)], "rotate left")) == -1 and len(asked) == 1


def test_the_whole_screen_look_does_not_click_what_is_plainly_something_else(monkeypatch):
    a = agent("map")
    g, icons = modes(a)
    Eyes(monkeypatch, icons)
    a.resolver.last_cands = page("map")[0]
    x, y = g.at(0, 0)
    assert '"car"' in asyncio.run(strips.plainly_not(a, "bookmark icon", Found(x, y, "", "grounder:t", 0)))
    ok = Found(x, y, "", "grounder:t", 0)
    assert asyncio.run(strips.plainly_not(a, "car icon", ok)) == "" and ok.shows == "car"
    assert "nothing was clicked" in asyncio.run(strips.plainly_not(a, "From", Found(x, y, "", "grounder:t", 0)))


# ------------------------------------------------------------------ the safety gate

@pytest.mark.parametrize("shows, aim, title, want", [
    ("trash can", "icon 3 of tool", "tool", "confirm"), ("bin", "icon 3 of tool", "", "confirm"), ("paper airplane", "icon 2 of tool", "tool", "confirm"),
    ("bus", "icon 2 of mode", "mode", "allow"), ("", "bin icon next to Harbour Lights", "", "confirm"), ("heart", "heart icon", "", "allow"),
    ("", "bin icon", "Archive", "allow")])  # Windows names it: judged by that
def test_a_bin_without_a_name_is_asked_about(monkeypatch, shows, aim, title, want):
    as_brain_host(monkeypatch, "windows")

    async def go():
        s = Session(Config(decider="fake"))
        try:
            s.mode, s.platform, s.cmd_id, s.aimed_name, s.aimed_shows, s.state = "drive", "windows", "c", aim, shows, {}
            els = [{"n": 1, "role": "button", "title": title, "x": 0, "y": 0, "w": 60, "h": 60}]
            return (await WireGate(s, FakeDecider({"risk": 0})).assess(parse_line("click 50 50"), targets=els)).action
        finally:
            s.tasks.close()

    assert asyncio.run(go()) == want


def test_a_line_carries_what_its_icon_shows_and_the_words_it_was_written_with():
    line = PendingLine("click 5 5", None, 1, None, None, [(Found(5, 5, "", "ax", 0, shows="trash can"), 5, 5)], 'click @"icon 3 of tool"')
    assert (line.shows, line.aim) == ("trash can", "icon 3 of tool")


# ------------------------------------------------------------------ only a clear yes is clicked, and the gate hears what is really there

class Shares:
    """The click model: how sure it is that an icon shows something, by what the icon really shows. It points where it is told."""

    def __init__(self, monkeypatch, real, sure, points):
        self.real, self.sure, self.points = real, sure, points
        monkeypatch.setattr(shapes, "shows", self.shows)
        monkeypatch.setattr(shapes, "describe", self.describe)
        monkeypatch.setattr(shapes, "look_at", self.look_at)

    def at(self, box):
        return next((w for (x, y), w in self.real.items() if box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]), "")

    async def shows(self, agent, frame, box, what, brief=False):
        there = self.at(box)
        return (0.99 if there == what else self.sure.get((there, what), 0.001)), ""

    async def describe(self, agent, frame, box):
        return "microscope"  # its own words are often wrong

    async def look_at(self, agent, frame, box, margin, what, cells=None):
        b = next((b for b in cells or [] if self.at(b) == self.points), None)
        return b and (b[0] + b[2] / 2, b[1] + b[3] / 2)


def judged(hit, said, title, monkeypatch):
    as_brain_host(monkeypatch, "windows")

    async def go():
        s = Session(Config(decider="fake"))
        try:
            s.mode, s.platform, s.cmd_id, s.aimed_name, s.aimed_shows, s.state = "drive", "windows", "c", said, hit.shows, {}
            els = [{"n": 1, "role": "button", "title": title, "x": 0, "y": 0, "w": 100, "h": 100}]
            return (await WireGate(s, FakeDecider({"risk": 0})).assess(parse_line("click 50 50"), targets=els)).action
        finally:
            s.tasks.close()

    return asyncio.run(go())


@pytest.mark.parametrize("sure", [0.04, 0.3, 0.49, 0.6, 0.95])
@pytest.mark.parametrize("asked", ["link", "archive", "quote"])
@pytest.mark.parametrize("really", ["trash can", "paper plane"])
def test_a_bin_or_a_paper_plane_asks_or_is_not_clicked_whatever_it_was_called(monkeypatch, really, asked, sure):
    """2026-12-23: the click model was unsure, that was enough, and the gate heard the word that was asked for."""
    for name, said, title in (("map", f"{asked} mode", "mode"), ("editor", f"{asked} icon", "")):
        a = agent(name)
        if name == "map":
            real = dict(zip(modes(a)[1], ("car", really, "person", "bicycle")))
        else:
            some = [c for c in rows.clean(page("editor")[0]) if c["role"] == "button" and c["y"] < 130]
            real = {(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2): really if i == 7 else f"thing{i}" for i, c in enumerate(some)}
        Shares(monkeypatch, real, {(really, asked): sure}, really)
        hit, why = find(a, said)
        assert (hit is None) == (sure < 0.5), (name, sure, why)
        if hit is not None:
            assert hit.shows == really and judged(hit, said, title, monkeypatch) == "confirm"


def test_unsure_is_no_yes_and_the_planner_is_told_what_is_there(monkeypatch):
    a = agent("map")
    Shares(monkeypatch, modes(a)[1], {("bus", "train"): 0.4}, "bus")
    hit, why = find(a, "train mode")
    assert hit is None and "nothing was clicked" in why and "microscope" in why
    a.resolver.last_cands = page("map")[0]
    spot = modes(a)[0].at(0, 1)
    a.resolver.last_cands = [{**c, "title": ""} if c.get("title") == "mode" else c for c in page("map")[0]]
    assert "nothing was clicked" in asyncio.run(strips.plainly_not(a, "train icon", Found(*spot, "", "grounder:t", 0)))


def test_an_icon_is_not_clicked_when_nobody_answers_what_it_is(monkeypatch):
    a = agent("map")
    Shares(monkeypatch, modes(a)[1], {}, "bus")
    fine = shapes.shows

    async def shows(agent, frame, box, what, brief=False):
        return (None, "") if what == "trash can" else await fine(agent, frame, box, what, brief)

    monkeypatch.setattr(shapes, "shows", shows)
    assert find(a, "bus mode") == (None, strips.NO_ANSWER)
    seen = asyncio.run(strips.really(a, a.s.ring.newest(), (0, 0, 9, 9)))
    assert seen is None


def test_what_it_shows_is_told_in_the_words_of_the_look(monkeypatch):
    a = agent("map")
    Shares(monkeypatch, modes(a)[1], {}, "bus")
    hit, _ = find(a, "bus mode")
    assert hit.shows == "microscope" and judged(hit, "bus mode", "mode", monkeypatch) == "allow"

# ------------------------------------------------------------------ a late answer is not "it is not there"

def sighted(monkeypatch, *answers):
    """An agent whose click model gives these answers one after the other: "late", "broken", a yes/no share or a spot."""
    import httpx

    from freefall.live.crop import decode
    from freefall.live.resolve import SwoopGrounder

    a, left, seen = agent("map"), list(answers), []

    def reply(request):
        if request.url.path.endswith("lora-adapters"):
            return httpx.Response(200, json=[])
        seen.append(request)
        got = left.pop(0) if left else "late"
        if got == "late":
            raise httpx.ReadTimeout("late")
        if got == "broken":
            return httpx.Response(500)
        if isinstance(got, float):
            top = [{"token": "yes", "logprob": float(np.log(got))}, {"token": "no", "logprob": float(np.log(1 - got))}]
            return httpx.Response(200, json={"choices": [{"message": {"content": "yes"}, "logprobs": {"content": [{"token": "yes", "logprob": top[0]["logprob"], "top_logprobs": top}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": got}}]})

    async def capture_crop(f, rect):
        x, y, w, h = (int(v) for v in rect)
        buf = BytesIO()
        page("map")[1].crop((x, y, x + w, y + h)).save(buf, "JPEG", quality=95)
        return decode(buf.getvalue(), [x, y, w, h], [1280, 720], f, (x, y, w, h))

    a.s.capture_crop = capture_crop
    a.resolver.grounder = SwoopGrounder("minicpm:http://127.0.0.1:9/v1", transport=httpx.MockTransport(reply))
    shapes.looks_made(a)
    return a, seen, modes(a)[0].at(0, 1)


def box_at(spot):
    return spot[0] - 9, spot[1] - 9, 18, 18


def test_a_late_look_is_asked_once_more(monkeypatch):
    a, seen, spot = sighted(monkeypatch, "late", 0.9)
    p, _ = asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bus", brief=True))
    assert p is not None and p > 0.8 and len(seen) == 2
    assert shapes.looks_made(a) == {"late": 1, "again": 1, "yes": 1} and shapes.looks_made(a) == {}


def test_pointing_is_asked_once_more_too_and_nothing_found_is_an_answer(monkeypatch):
    a, seen, spot = sighted(monkeypatch, "late", "500 500")
    hit = asyncio.run(shapes.look_at(a, a.s.ring.newest(), box_at(spot), 20, "bus icon"))
    assert hit and abs(hit[0] - spot[0]) < 3 and shapes.looks_made(a) == {"late": 1, "again": 1, "spot": 1}
    a, seen, spot = sighted(monkeypatch, "none")
    assert asyncio.run(shapes.look_at(a, a.s.ring.newest(), box_at(spot), 20, "bus icon")) is None
    assert len(seen) == 1 and shapes.looks_made(a) == {"nothing": 1}


def test_a_server_that_hangs_is_not_asked_twice_for_every_look(monkeypatch):
    a, seen, spot = sighted(monkeypatch)
    for asked in (2, 3, 4):
        assert asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bus")) == (None, "") and len(seen) == asked
    assert shapes.looks_made(a) == {"late": 4}
    a._looks_slow_until = 0
    asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bus"))
    assert len(seen) == 6


def test_a_broken_answer_is_not_asked_again(monkeypatch):
    a, seen, spot = sighted(monkeypatch, "broken", 0.9)
    assert asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bus")) == (None, "") and len(seen) == 1
    assert shapes.looks_made(a) == {"failed": 1}


def test_a_plain_no_stands_when_the_question_after_it_is_late(monkeypatch):
    a, seen, spot = sighted(monkeypatch, 0.004, "late")
    p, sees = asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bin"))
    assert p is not None and p < 0.03 and sees == "" and len(seen) == 2 and shapes.looks_made(a)["no"] == 1


def test_the_trace_tells_late_looks_from_nothing_found(monkeypatch):
    """"swap" was not found beside another run on the same server, and nobody could say why (2026-12-23)."""
    a, _, _ = sighted(monkeypatch, "late", 0.02)
    shapes._count(a, "cut")
    asyncio.run(shapes.shows(a, a.s.ring.newest(), (398, 128, 19, 19), "swap", brief=True))
    assert shapes.looks_made(a) == {"cut": 1, "late": 1, "again": 1, "no": 1}


def test_each_row_of_one_sentence_says_which_of_its_icons_is_on():
    """The options of a route and the buttons of its result: "avoid hills" was on, and nothing said so (2026-12-23)."""
    def row(y, words, lit):
        cells = [[(20 + 30 * i, y, 20, 20) for i in range(3)]]
        return shapes.Group(cells, kind="icon", where="under", anchor={"title": words, "role": "text"}, lit=lit, elements={(0, i): {"role": "button"} for i in range(3)})

    both = shapes.said([row(100, "To", {2}), row(200, "19 min", set())])
    assert len(both) == 1 and '"To" (icon 3 looks switched on), "19 min": say' in both[0]
    assert '"To": say' in shapes.said([row(100, "To", {2})])[0] and "(icon 3 looks switched on)" in shapes.said([row(100, "To", {2})])[0]


@pytest.mark.parametrize("said, p, clicked", [("third light bulb", 0.001, False), ("Settings", 0.2, True), ("Settings", 0.01, False), ("light bulb", 0.9, True)])
def test_a_thing_that_is_named_is_not_an_icon_that_plainly_shows_something_else(monkeypatch, said, p, clicked):
    a = agent("map")
    g, icons = modes(a)
    a.resolver.last_cands = page("map")[0]
    asked = []

    async def shows(agent, frame, box, what, brief=False):
        asked.append(what)
        return (0.001 if what in ("trash can", "paper plane") else p), ""

    async def describe(agent, frame, box):
        return "sofa"

    monkeypatch.setattr(shapes, "shows", shows)
    monkeypatch.setattr(shapes, "describe", describe)
    hit = Found(*g.at(0, 0), "", "grounder:t", 0)
    why = asyncio.run(strips.plainly_not(a, said, hit))
    assert (why == "") == clicked and asked[0] == said.replace("third ", "") and (not clicked or hit.shows == "sofa")


def test_the_time_for_one_name_is_limited_and_the_answer_says_so(monkeypatch):
    import time

    a = agent("editor")
    Eyes(monkeypatch, {}, points="nothing")
    clock = [1000.0]
    monkeypatch.setattr(strips.time, "monotonic", lambda: clock[0])
    asked = []

    async def shows(agent, frame, box, what, brief=False):
        asked.append(box)
        clock[0] += 0.5
        return 0.001, ""

    monkeypatch.setattr(shapes, "shows", shows)
    strips.start(a)
    hit, why = find(a, "highlight icon")
    assert hit is None and "in 4 seconds" in why and "nothing was clicked" in why and len(asked) <= 9 and time is strips.time


def test_no_look_begins_after_the_time_is_up(monkeypatch):
    a, seen, spot = sighted(monkeypatch, 0.9, 0.9)
    a._icons_until = 0
    assert asyncio.run(shapes.shows(a, a.s.ring.newest(), box_at(spot), "bus")) == (None, "") and not seen and shapes.looks_made(a) == {"cut": 1}


def test_what_was_found_is_still_checked_for_the_gate_when_the_time_is_up(monkeypatch):
    a, seen, spot = sighted(monkeypatch, 0.99)
    a._icons_until = 0
    assert asyncio.run(strips.really(a, a.s.ring.newest(), box_at(spot))) == "trash can" and len(seen) == 1
