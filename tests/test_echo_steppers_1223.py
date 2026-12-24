"""`click @"More minutes" until "50"`, and `x20` on a button whose one click is five (steppers.py): a watering plan went from
30 to 120 minutes, was put back, saved, and got the same 20 minutes once more (2026-12-23)."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from freefall.live import owl_plan, steppers
from freefall.live.pending import foreground
from freefall.live.progress import Progress
from freefall.live.resolve import Found
from freefall.providers import local_planner, local_prompt
from freefall.types import Frame
from test_live_timeout_fixes import _make_agent

W, H = 1280, 720


class Page:
    """Two rows of a list, the chosen one with a number between a minus and a plus; months; a button that only sends."""

    def __init__(self, values=(30, 15), step=5, top=120, unit="", late=0, named=True, clock=False, turbo=0):
        self.v, self.step, self.top, self.unit, self.late, self.turbo = list(values), step, top, unit, late, turbo
        self.row, self.month, self.clicks, self.sent, self.named, self.clock = 0, 0, [], 0, named, clock
        self.shown, self.wait, self.looks, self.after = list(values), 0, 0, None
        self.agent, self.session, self.ring = _make_agent(self.act)
        self.agent.resolver.ax_query = self.list
        self.agent._facts_sink = []
        self.agent._tries = Progress()
        self.push()

    BUTTONS = {"Fewer minutes": (400, 200), "More minutes": (470, 200), "Lawn": (100, 100), "Beds": (100, 140), "Next month": (700, 100), "Send": (700, 300), "Save": (100, 500)}

    def push(self):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        for n, (x, y) in self.BUTTONS.items():
            d.rectangle((x, y, x + 24, y + 20), outline="black")
        d.text((430, 200), str(self.v[self.row]), fill="black", font_size=18)
        d.text((740, 100), str(self.month), fill="black", font_size=18)
        d.rectangle((200, 100 + 40 * self.row, 260, 110 + 40 * self.row), fill="black")
        d.rectangle((740, 300, 750 + 9 * self.sent, 320), fill="black")
        b = BytesIO()
        im.save(b, "JPEG", quality=92)
        self.ring.push(Frame(b.getvalue(), W, H, self.session.clock.now(), changed=True, meta={"settled": True}))

    async def act(self, todo):
        verb, x, y = todo[0].split()[:3]
        name = next((n for n, (bx, by) in self.BUTTONS.items() if bx <= int(x) <= bx + 24 and by <= int(y) <= by + 20), "")
        self.clicks.append(name)
        by = self.step * (3 if self.turbo and len(self.clicks) > self.turbo else 1)
        if name in ("More minutes", "Fewer minutes"):
            self.v[self.row] = max(5, min(self.top, self.v[self.row] + (by if name[0] == "M" else -by)))
            self.wait = self.late
        elif name in ("Lawn", "Beds"):
            self.row = ("Lawn", "Beds").index(name)
        elif name == "Next month":
            self.month += 1
        elif name == "Send":
            self.sent += 1
        if self.after:
            self.after()
        self.push()
        return [f"{todo[0]} (ok)"]

    async def list(self):
        self.looks += 1
        if self.wait:
            self.wait -= 1
        else:
            self.shown = list(self.v)
        months = ["December 2026", "January 2027", "February 2027", "March 2027", "April 2027", "May 2027", "June 2027"]
        n = f"{self.shown[self.row]}{self.unit}"
        out = [{"role": "button", "title": k, "x": x, "y": y, "w": 24, "h": 20} for k, (x, y) in self.BUTTONS.items() if k not in ("Lawn", "Beds")]
        for i, k in enumerate(("Lawn", "Beds")):
            out.append({"role": "button", "title": f"{k} 5:30, {self.shown[i]} min", "x": 100, "y": 100 + 40 * i, "w": 24, "h": 20})
        out += [{"role": "text", "title": n, "x": 446 - 4 * len(n), "y": 200, "w": 8 * len(n), "h": 18}] if self.named else []
        out += [{"role": "text", "title": "Minutes", "x": 400, "y": 176, "w": 60, "h": 16}, {"role": "text", "title": "Days", "x": 100, "y": 300, "w": 60, "h": 16},
                {"role": "text", "title": f"{self.sent} sent", "x": 740, "y": 330, "w": 60, "h": 16},
                {"role": "text", "title": months[min(self.month, 6)], "x": 740, "y": 100, "w": 90, "h": 18}]
        if self.clock:
            out.append({"role": "text", "title": str(self.looks), "x": 446, "y": 224, "w": 16, "h": 16})
        return out

    def run(self, reply):
        self.agent._clicked, self.agent._dead_now = (), ()
        lines = owl_plan.parse(reply)[0]
        out = asyncio.run(self.agent._run_plan_lines(lines))
        out["told"] = self.agent._as_asked(out["done"])
        return out

    @property
    def facts(self):
        return self.agent._facts_sink


def test_x20_stops_where_twenty_more_is_reached_and_says_what_a_click_does():
    p = Page()
    out = p.run('click @"More minutes" x20\nclick @"Save"')
    assert p.v[0] == 50 and p.clicks == ["More minutes"] * 4
    assert out["replan"] and "by 5, not by 1" in out["replan_note"] and '"50" now' in out["replan_note"] and "4 of 20" in out["replan_note"]
    assert out["told"] == ['click @"More minutes" (ok, "30" became "50")'] * 4


def test_a_step_that_is_known_is_clicked_as_often_as_was_written():
    p = Page()
    p.run('click @"More minutes" x3')
    assert p.v[0] == 35  # one click is more than three already
    out = p.run('click @"More minutes" x3\nclick @"Save"')
    assert p.v[0] == 50 and not out.get("replan") and p.clicks[-1] == "Save"


@pytest.mark.parametrize("how, reply, clicks", [
    ({"step": 1}, 'click @"More minutes" x6', 6), ({"step": 1, "clock": True}, 'click @"Fewer minutes" x6', 6),
    ({}, 'click @"Next month" x5', 5), ({"named": False}, 'click @"Next month" x3', 3)])
def test_other_runs_are_what_they_were(how, reply, clicks):
    p = Page(**how)
    out = p.run(reply + '\nclick @"Save"')
    assert out["ok"] and not out.get("replan") and len(p.clicks) == clicks + 1 and p.clicks[-1] == "Save"
    assert len(out["done"]) == clicks + 1


@pytest.mark.parametrize("how", [{}, {"late": 2}, {"unit": " min"}, {"step": 1}, {"clock": True}, {"step": 10}])
@pytest.mark.parametrize("goal", ['"50"', "50", '"50 min"'])
def test_until_the_number_is_right(how, goal):
    p = Page(**how)
    out = p.run(f'click @"More minutes" until {goal}\nclick @"Save"')
    assert p.v[0] == 50 and p.clicks[-1] == "Save" and not out.get("replan"), (out, p.clicks)
    assert '"30' in out["told"][0] and "became" in out["told"][0] and "until" in out["told"][0]


def test_until_goes_down_too_and_clicks_nothing_when_it_is_right():
    p = Page((120, 15))
    assert not p.run('click @"Fewer minutes" until "50"').get("replan") and p.v[0] == 50
    n = len(p.clicks)
    out = p.run('click @"More minutes" until "50"')
    assert len(p.clicks) == n and not out.get("replan") and "already" in out["done"][0]


@pytest.mark.parametrize("how, reply, ends, why", [
    ({}, 'click @"More minutes" until "140"', 120, "goes no further"),
    ({"values": (120, 15)}, 'click @"More minutes" until "140"', 120, "goes no further"),
    ({}, 'click @"More minutes" until "48"', 45, "as near as it gets"),
    ({}, 'click @"More minutes" until "32"', 35, "went past 32"),
    ({}, 'click @"Fewer minutes" until "50"', 25, "wrong way"),
    ({}, 'click @"Next month" until "50"', 30, "no number beside")])
def test_until_says_why_it_ended_elsewhere(how, reply, ends, why):
    p = Page(**how)
    out = p.run(reply + '\nclick @"Save"')
    assert p.v[0] == ends and out["replan"] and why in out["replan_note"] and "Save" not in p.clicks, out
    assert len(p.clicks) < 25


def test_a_number_that_goes_faster_while_it_is_clicked():
    p = Page((10, 15), step=1, turbo=6)
    p.run('click @"More minutes" until "50"')
    assert abs(p.v[0] - 50) <= 2 or p.v[0] < 50


def test_words_a_button_brings_up():
    p = Page()
    out = p.run('click @"Next month" until "May 2027"\nclick @"Save"')
    assert p.clicks == ["Next month"] * 5 + ["Save"] and not out.get("replan")
    out = p.run('click @"Send" until "9 of them"')
    assert p.sent == 1 and out["replan"] and "once only" in out["replan_note"]


def test_when_the_user_says_something_else_it_stops():
    p = Page(step=1)
    p.after = lambda: len(p.clicks) == 3 and p.agent.steer_notes.append("no, 40")
    out = p.run('click @"More minutes" until "60"')
    assert len(p.clicks) == 3 and (out.get("replan") or not out["ok"])


def test_what_it_was_at_the_start_is_kept_for_each_thing():
    p = Page()
    p.run('click @"More minutes" until "50"')
    p.run('click @"Beds 5:30, 15 min"')
    p.run('click @"More minutes" until "25"')
    p.run('click @"Lawn 5:30, 50 min"')
    p.run('click @"More minutes" until "70"')
    assert len(p.facts) == 2 and '"Lawn 5:30, 30 min" was "30" at the start, you set it to "70"' in p.facts[0] and '"15" at the start, you set it to "25"' in p.facts[1]
    plan = owl_plan.Planner("The lawn gets 20 minutes more", [])
    plan.facts = p.facts
    said = plan.messages("", [])[1]["content"][1]["text"].removesuffix(" " + owl_plan.GO_ON)
    assert 'was "30" at the start' in said and 'was "30" at the start' in str(local_prompt.split(said))


def test_the_note_of_one_click_and_a_field():
    p = Page()
    was = asyncio.run(p.list())
    p.run('click @"More minutes"')
    now = asyncio.run(p.list())
    assert '"30" became "35"' in steppers.saw(p.agent, ['click @"More minutes"'], was, now) and '"30" at the start' in p.facts[0]
    assert steppers.saw(p.agent, ['click @"Lawn 5:30, 35 min"'], was, now) == ""
    steppers.filled(p.agent, "Copies", "2", "5")
    steppers.filled(p.agent, "Name", "Ana", "Ben")
    steppers.filled(p.agent, "Amount", "", "5")
    assert len(p.facts) == 2 and '"Copies" was "2" at the start, you set it to "5"' in p.facts[1]


def test_a_number_between_two_buttons_is_no_field():
    p = Page((120, 15))
    said = steppers.as_line(asyncio.run(p.list()), "Minutes", "140")
    assert "is no field" in said and 'click @"More minutes" until "140"' in said
    assert 'click @"Fewer minutes" until "50"' in steppers.as_line(asyncio.run(p.list()), "Minutes", "50")
    assert steppers.as_line(asyncio.run(p.list()), "Days", "3") == ""


@pytest.mark.parametrize("target, pressed", [("the box next to Minutes", False), ("the minus beside the number", True), ("check box next to Minutes", True)])
def test_the_box_next_to_it_is_not_the_minus(target, pressed):
    p = Page()

    async def find(name, **_):
        p.agent.resolver.last_cands = await p.list()
        return Found(410, 210, name, "grounder:sim", 0, source=p.ring.newest(), job_id=p.agent.job_id, foreground=foreground(p.session))

    p.agent.resolver.find = find
    p.agent.resolver.several = ""
    out = p.run(f'click @"{target}"\ntype "140"' if not pressed else f'click @"{target}"')
    assert (p.v[0] != 30) == pressed
    if not pressed:
        assert "no box to type in" in str(out) and "until" in str(out)


def test_sixty_that_became_seventy_is_not_the_screen_as_it_was():
    p = Page((60, 15))
    t = p.agent._tries
    p.run('click @"More minutes"\nclick @"Lawn"')
    t.tries.clear()
    p.run('click @"More minutes" x2')
    assert t.used_up() == ""
    q = Progress()  # the same picture before and after: that is a round
    a, b = p.ring.newest(), Page((90, 15)).ring.newest()
    for x, y in ((a, b), (b, a)):
        q.ran('click @"X"', "click 100 510", x, y, {"changed": True})
    assert "ran twice" in q.used_up()


def test_the_planner_is_told_and_the_grammar_knows_it():
    want = owl_plan.system_for("Turn on bluetooth")
    assert 'click @"+" until "50"' in want and 'click @"+" until "50"' in local_prompt.system(want)
    assert '" until " str' in local_planner.LINES.split("\none ::=")[1].split("\n")[0]
    assert local_prompt._in_words('click @"+" (ok, "30" became "50") x4') == 'clicked "+" 4 times ("30" became "50")'
    assert local_prompt._in_words('click @"+" until "50" (4 clicks, "30" became "50")') == 'clicked "+" until "50" (4 clicks, "30" became "50")'


def test_numbers():
    assert [steppers.goal_number(w) for w in ("50", "50 min", "6:20", "-5 °C", "1,200", "May 2027", "3 June", "Page 5")] == [50, 50, 380, -5, 1200, None, None, None]
    one = {"role": "text", "x": 10, "y": 10, "w": 20, "h": 10}
    found = steppers.changes([{**one, "title": "2"}, {**one, "title": "€25.00", "y": 60}], [{**one, "title": "3"}, {**one, "title": "€37.50", "y": 60}])
    week = steppers.changes([{**one, "title": "Wed 23 Dec"}], [{**one, "title": "Wed 30 Dec"}])
    assert len(week) == 1 and steppers.beside(week, 20, 12) is None
    assert len(found) == 2 and steppers.beside(found, 20, 40)[2:] == (2, 3)


def test_fill_says_how_such_a_number_is_set_and_keeps_what_a_field_held():
    p, held = Page((120, 15)), {"Copies": "2"}
    p.session.state = {"front_program": "chrome.exe", "front_title": "Garden"}
    real = p.list

    async def table():
        return [*await real(), {"role": "field", "title": "Copies", "value": held["Copies"], "x": 100, "y": 400, "w": 80, "h": 20}]

    async def ax_fill(pairs):
        out = []
        for name, text, *_ in pairs:
            out.append((name, "missing", "") if name not in held else (name, "same" if held[name] == text else "value", "field"))
            held.update({name: text} if name in held else {})
        return out

    p.agent.resolver.ax_query, p.session.ax_fill = table, ax_fill
    out = p.run('fill "Minutes" "140"')
    assert out["replan"] and 'Write click @"More minutes" until "140"' in out["replan_note"] and p.v[0] == 120
    out = p.run('fill "Copies" "5"')
    assert out["ok"] and '"Copies" was "2" at the start, you set it to "5"' in p.facts[0], (out, p.facts)
    out = p.run('click @"Lawn 5:30, 120 min"\nclick @"Fewer minutes" x20\nclick @"Save"')  # in a page whose fields can be set at once too
    assert p.v[0] == 100 and out["replan"] and "4 of 20" in out["replan_note"]
