"""Echo: what three practice tasks of 2026-12-23 failed on: the end of a refusal that said how to go on was cut off, a name on
eight cards was clicked on a ninth, three dots were "stars", and `read each` ended at the first item of a list that stays."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from freefall import instant
from freefall.capture.ring import FrameRing
from freefall.live import agent as live_agent, beside, dots, marks, pagetext, panes, shapes, stay
from freefall.live.resolve import Resolver
from freefall.types import Frame
from test_echo_rows_1223 import AT, Screen, run
from test_echo_true_results_1222 import SHOP, play

HOW = 'the only icon in the row "Order name badges" does not plainly look like "tb" but like "stars" and nothing was clicked. If you mean that one: click @"icon 1 next to Order name badges"'


# ------------------------------------------------------------------ what a refusal says

def test_a_refusal_reaches_the_planner_with_its_end(monkeypatch):
    async def find(agent, target):
        return (None, HOW) if "TB" in target else (None, "")

    monkeypatch.setattr(marks, "find", find)
    _, prompts, sent = play(monkeypatch, ['press escape\nclick @"TB next to Order name badges"', 'done "x"'], SHOP, "Cables", on_line=lambda *_: None)
    assert sent == ["press escape"] and 'If you mean that one: click @"icon 1 next to Order name badges"' in prompts[1]


# ------------------------------------------------------------------ a name that several have

def board(who=("Tom", "Tina", "Tom", "Tom", "Tina", "Tom", "Tom", "Tom")):
    out = [{"role": "document", "title": "Planner", "x": 0, "y": 80, "w": 1200, "h": 600}]
    for i, w in enumerate(who):
        x, y = 20 + 200 * (i // 4), 100 + 60 * (i % 4)
        out += [{"role": "text", "title": f"Card {'abcdefgh'[i] * 3}", "x": x, "y": y, "w": 80, "h": 14}, {"role": "image", "title": w, "x": x + 150, "y": y, "w": 18, "h": 18}]
    return out


def test_a_look_that_lands_on_none_of_the_eight_is_a_question():
    on_tina, on_tom = (179, 169), (179, 109)
    asked = beside.none_of_them("Tom", board(), *on_tina)
    assert asked.startswith("6 things here are called 'Tom' and nothing was clicked") and '"Card aaa"' in asked
    assert live_agent.is_replan_refusal(asked)
    assert beside.none_of_them("Tom", board(), *on_tom) == ""
    assert beside.none_of_them("Tina", board(("Tom", "Tina")), *on_tom) == ""  # one has the name: that is another matter
    words = [{**c, "role": "text"} for c in board()]
    assert beside.none_of_them("Tom", [{**c, "role": "checkbox"} for c in board()], *on_tina) == ""
    assert beside.none_of_them("Tom", words, *on_tina) == "" and beside.none_of_them("Tom", None, 1, 1) == ""


@pytest.mark.parametrize("spot, sent", [((179, 169), 0), ((179, 109), 1)])
def test_the_click_model_does_not_put_a_name_on_another_one(monkeypatch, spot, sent):
    class Cards(Screen):
        def cands(self):
            return board()

    s = Cards()
    out, _ = run(s, ['click @"Tom"'], monkeypatch=monkeypatch, whole=spot)
    assert len(s.sent) == sent and (out["ok"] if sent else "6 things here are called 'Tom'" in out["error"]), out


def test_two_switches_that_the_program_calls_the_same_are_asked_about():
    """The list tells the last part of their place in the code, "button 'muteButton' x2": the click model took either."""
    cands = [{"role": "button", "title": "", "id": f"Main.mixerDock.{n}.muteButton", "x": 100, "y": 100 + 60 * i, "w": 20, "h": 20} for i, n in enumerate(("Mic", "Desktop"))]
    cands += [{"role": "text", "title": n, "x": 20, "y": 100 + 60 * i, "w": 60, "h": 16} for i, n in enumerate(("Mic", "Desktop"))]
    r = Resolver(None, None, None)
    r.sure = "all"
    assert '2 things here are called \'muteButton\'' in r.which("muteButton", cands) and beside.pick("muteButton next to Desktop", cands) is cands[1]
    assert beside.alike("Main", cands)[1] == [] and beside._names({"id": "item-2", "title": ""}) == []


# ------------------------------------------------------------------ three dots

def icon(draw, size=(24, 22)):
    im = Image.new("L", size, 255)
    draw(ImageDraw.Draw(im))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=85)
    with Image.open(BytesIO(buf.getvalue())) as got:
        return dots.drawn(np.asarray(got.convert("L")), (0, 0, *size))


def test_three_dots_are_counted():
    for r in (1, 2, 3):
        assert icon(lambda d: [d.rectangle((k, 10, k + r - 1, 10 + r - 1), fill=90) for k in (5, 11, 17)])
        assert icon(lambda d: [d.rectangle((11, k, 11 + r - 1, k + r - 1), fill=0) for k in (4, 10, 16)])
    assert not icon(lambda d: [d.rectangle((k, 10, k + 1, 11), fill=0) for k in (5, 11)])  # two
    assert not icon(lambda d: [d.rectangle((k, 10, k + 1, 11), fill=0) for k in (3, 6, 17)])  # not even
    assert not icon(lambda d: [d.line((5, k, 18, k), fill=0) for k in (5, 10, 15)])  # a menu of lines
    assert not icon(lambda d: [d.rectangle((x, y, x + 1, y + 1), fill=0) for x in (8, 14) for y in (4, 10, 16)])  # a handle to drag
    assert not icon(lambda d: [d.line((k, 4, k, 16), fill=0) for k in (5, 11, 17)]) and not icon(lambda d: None)
    assert not icon(lambda d: d.polygon([(12, 3), (15, 18), (4, 8), (20, 8), (9, 18)], fill=0))


@pytest.mark.parametrize("what, yes", [("more options", True), ("More actions icon", True), ("three dots", True), ("kebab menu", True), ("options", True), ("menu", False), ("three", False),
                                       ("more", True), ("trash", False), ("more like this", False), ("", False), ("delete options", False)])
def test_what_people_call_them(what, yes):
    assert dots.asked(what) is yes


@pytest.mark.parametrize("line", ["More options for Cold Coffee", "More options on Cold Coffee"])
def test_the_menu_of_an_item_is_found_in_its_row(monkeypatch, line):
    s = Screen()
    out, looks = run(s, [f'click @"{line} in Library"'], monkeypatch=monkeypatch, yes=lambda what, box: (1.0 if what == "more options" else 0.0, ""))
    assert out["ok"] and s.sent == [f"click {AT['dots']} 290"] and not looks, (out, s.sent)


def test_three_dots_are_not_asked_about(monkeypatch):
    """The click model said "stars" of them."""
    async def alone(*a):
        pytest.fail("the click model was asked")

    monkeypatch.setattr(shapes, "_alone", alone)
    s = Screen()
    agent = SimpleNamespace(resolver=SimpleNamespace(grounder=SimpleNamespace(kind="minicpm")), s=SimpleNamespace(capabilities=("capture.crop",)))
    box = (AT["dots"] - 9, 281, 19, 19)
    assert asyncio.run(shapes.shows(agent, s.ring.newest(), box, "more options")) == (1.0, "")
    assert asyncio.run(shapes.describe(agent, s.ring.newest(), box)) == dots.NAME
    with pytest.raises(pytest.fail.Exception):  # another icon, and another question about this one, are for the model as ever
        asyncio.run(shapes.shows(agent, s.ring.newest(), (AT["heart"] - 9, 281, 19, 19), "more options"))
    with pytest.raises(pytest.fail.Exception):
        asyncio.run(shapes.shows(agent, s.ring.newest(), box, "trash can"))


def test_equal_dots_of_several_items_are_not_chosen_by_a_look(monkeypatch):
    im = Image.new("RGB", (400, 60), "white")
    d = ImageDraw.Draw(im)
    cells = [(20 + 100 * i, 20, 20, 20) for i in range(4)]
    for x, y, *_ in cells[:3]:
        for k in (3, 9, 15):
            d.rectangle((x + k, y + 9, x + k + 1, y + 10), fill="black")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    frame = Frame(buf.getvalue(), 400, 60, 1.0, meta={})

    async def look_at(*a, **k):
        pytest.fail("a look cannot tell which of them")

    monkeypatch.setattr(shapes, "look_at", look_at)
    group = lambda cs: SimpleNamespace(elements={(0, i): {} for i in range(len(cs))}, cols=len(cs), cells=[cs], box=(0, 0, 400, 60))
    agent = SimpleNamespace(resolver=SimpleNamespace(grounder=None), s=SimpleNamespace(capabilities=()))
    assert asyncio.run(shapes._choose(agent, frame, group(cells), "more options")) == -1
    assert asyncio.run(shapes._choose(agent, frame, group(cells[2:]), "more options")) == 0


# ------------------------------------------------------------------ read each, and the list stays

MAILS = {"Olaf Brun": "Do you sell laces?", "Rita Holm": "The rain boots let water in. Order 47102.", "Edda Voss": "The shoes are a 42.", "Carmen Weiss": "The rain boots are a 37. Please make it a 40."}
NAMES = list(MAILS)


def inbox(monkeypatch, *, over=None, start="Olaf Brun", close=False):
    """The list at the left, the open mail beside it. `over`: what an open mail puts over the list."""
    cls = live_agent.LiveAgent
    me = SimpleNamespace(s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0), ring=FrameRing()), _app=lambda: "chrome", trace=[], _file_sink=[], at=start, ran=[])

    def push():
        im = Image.new("RGB", (600, 300), "white")
        d = ImageDraw.Draw(im)
        for i, n in enumerate(NAMES):
            d.text((20, 20 + 40 * i), n, fill="black")
        if me.at != start:
            if over == "shade":
                im = im.point(lambda v: v * 2 // 3)
            elif over == "card":
                ImageDraw.Draw(im).rectangle((0, 60, 300, 299), fill="white")
        ImageDraw.Draw(im).text((330, 20), MAILS[me.at], fill="black")
        buf = BytesIO()
        im.save(buf, "JPEG", quality=85)
        me.s.ring.push(Frame(buf.getvalue(), 600, 300, len(me.ran) + 1.0, meta={"settled": True}))

    async def go(lines):
        me.ran += lines
        me.at = at if (at := lines[0].split('"')[1]) in MAILS else me.at
        push()
        return {"ok": True}

    async def text(limit=None):
        return "Inbox", "\n".join(["Customer inbox", "Open", "Closed", *NAMES, "New", MAILS[me.at], me.at, "Assigned to", "Nobody"])

    async def cands():
        return [{"role": "text", "title": n, "x": 20, "y": 18 + 40 * i, "w": 90, "h": 16} for i, n in enumerate(NAMES)] + [{"role": "text", "title": me.at, "x": 330, "y": 60, "w": 90, "h": 16}] + (
            [{"role": "button", "title": "Close", "x": 500, "y": 20, "w": 50, "h": 16}] if close and me.at != start else [])

    async def address(a):
        return "shop.example/inbox"

    push()
    me._run_plan_lines, me.resolver = go, SimpleNamespace(ax_query=cands)
    me._buttons_now = lambda: cls._buttons_now(me)
    me._card_closed = lambda *a: cls._card_closed(me, *a)
    monkeypatch.setattr(instant, "is_browser", lambda app: True)
    monkeypatch.setattr(pagetext, "read_settled", text)
    monkeypatch.setattr(pagetext, "read_front", text)
    monkeypatch.setattr(stay, "address", address)
    return me, lambda *a: asyncio.run(cls._read_each(me, *a))


def test_every_item_is_read_while_the_list_stands_beside_it(monkeypatch):
    me, go = inbox(monkeypatch)
    said, note = go(["Rita Holm", "Edda Voss", "Carmen Weiss"], "")
    assert said == "3 of 3" and "still stands beside it" in note and "NOT read" not in note and "press alt+left" not in me.ran
    text = me._file_sink[0]
    assert "make it a 40" in text and "Order 47102" in text
    assert text.count("Customer inbox") == 0 and text.count(panes.LIST_CUT) == 3 and text.count("Nobody") == 3  # the list once, what holds for the item each time
    me, go = inbox(monkeypatch)
    assert go(["Rita Holm", "Olaf Brun", "Carmen Weiss"], "")[0] == "3 of 3"  # the one that was open at first is no "nothing opened"
    me, go = inbox(monkeypatch)
    assert go(["Rita Holm", "Carmen Weiss"], "rain boots | size")[0] == "2 of 2" and "make it a 40" in me._file_sink[0]


def test_an_item_further_down_the_list_is_told_as_that(monkeypatch):
    """"Use the page's own close button" was no way to it: the list was never gone."""
    me, go = inbox(monkeypatch, close=True)
    said, note = go(["Rita Holm", "Edda Voss", "Zoe Lang"], "")
    assert said == "2 of 3" and "Zoe Lang is not in view there: scroll to it" in note and "close button" not in note
    assert 'NOT read yet: "Zoe Lang"' in note and len(me.ran) == 2


def test_the_close_button_of_a_request_beside_the_list_is_left_alone(monkeypatch):
    me, go = inbox(monkeypatch, close=True)
    assert go(["Rita Holm", "Edda Voss", "Carmen Weiss"], "")[0] == "3 of 3" and not any("Close" in ln for ln in me.ran), me.ran


@pytest.mark.parametrize("over", ["shade", "card"])
def test_an_item_that_covers_the_list_is_not_clicked_through(monkeypatch, over):
    me, go = inbox(monkeypatch, over=over)
    said, note = go(["Rita Holm", "Edda Voss", "Carmen Weiss"], "")
    assert said == "1 of 3" and me.ran == ['click @"Rita Holm"']
    assert 'is still open' in note and 'NOT read yet: "Edda Voss", "Carmen Weiss"' in note


def test_the_text_of_an_item_without_the_list():
    a = "Tools\nName\nPlace\nLent to\nSaw\nShelf\nFind"
    assert panes.own(a, "Tools\nName\nPlace\nLent to\nSaw\nShelf\nSaw\nBack on Friday\nFind") == panes.LIST_CUT + "\nSaw\nBack on Friday\nFind"
    tabs = f"[tab Days]\nWednesday\n{panes._FIELDS}\nfield: Find = (empty)\n[tab Manual]\nIn the box\n{panes._FIELDS}\nfield: Find = (empty)\nfield: Pages = 3"
    assert panes.unsaid(tabs, "Saw\nfield: Find = (empty)") == f"[tab Days]\nWednesday\n[tab Manual]\nIn the box\n{panes._FIELDS}\nfield: Pages = 3"
    assert panes.unsaid(tabs, "Saw\nfield: Find = saw") == tabs
    assert panes.own(a, a) == a and panes.own(a, "Saw\nBack on Friday\nFind") == "Saw\nBack on Friday\nFind"
