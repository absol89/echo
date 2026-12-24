"""Echo, 2026-12-23: what made the small planner on this PC fail on practice pages, one general cause each."""
import asyncio
import io
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.live import ahead, controls, forms, goeson, progress, shapes, sight, sliders, stay
from freefall.live.agent import on_the_way, pointer_effect
from freefall.live.pageact import spelled_out
from freefall.live.resolve import Found, Resolver, SwoopGrounder
from freefall.providers import local_prompt
from freefall.types import Frame
from test_echo_sliders_1222 import Page
from test_fill_is_quick import form
from test_live_timeout_fixes import _make_agent

GREY, GREEN = (128, 128, 128), (0, 190, 146)  # as bright as each other


def picture(*boxes, size=(1920, 1080), quality=85):
    im = Image.new("RGB", size, (250, 250, 250))
    for box, colour in boxes:
        ImageDraw.Draw(im).rectangle(box, fill=colour)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=quality)
    return Frame(b.getvalue(), *size, 0.0)


# ------------------------------------------------------------------ an icon that only changes its colour

def test_an_icon_that_turns_green_is_a_change():
    icon = (500, 500, 516, 512)
    before, after = picture((icon, GREY)), picture((icon, GREEN))
    assert pointer_effect(before, after, 508, 506) == {"changed": True, "near_point": True, "colour": True}
    assert not pointer_effect(before, after, 1500, 300)["changed"]  # another place: not what was clicked
    assert not pointer_effect(before, picture((icon, GREY), quality=70), 508, 506)["changed"]  # only the JPEG


def test_a_colour_change_beside_a_running_timer_is_the_clicks_own():
    icon, clock = (500, 500, 516, 512), (1500, 100, 1560, 130)
    before, after = picture((icon, GREY), (clock, (0, 0, 0))), picture((icon, GREEN))
    effect = pointer_effect(before, after, 508, 506)
    assert effect["near_point"] and effect["colour"]
    assert progress.Progress().ran('click @"share"', "click 508 506", before, after, effect) == "moved"


# ------------------------------------------------------------------ what a board holds

def board(scale, ring=((0, 1),), cross=()):
    im = Image.new("RGB", (round(300 * scale), round(200 * scale)), "white")
    d = ImageDraw.Draw(im)
    for r in range(3):
        for c in range(3):
            x, y = 80 + 36 * c, 40 + 36 * r
            box = tuple(round(v * scale) for v in (x, y, x + 32, y + 32))
            d.rectangle(box, outline=(20, 20, 20), width=max(1, round(scale)))
            inner = tuple(round(v * scale) for v in (x + 2, y + 2, x + 30, y + 30))
            if (r, c) in ring:
                d.ellipse(inner, outline=(60, 60, 60), width=round(3 * scale))
            if (r, c) in cross:
                d.line((inner[0], inner[1], inner[2], inner[3]), fill=(60, 60, 60), width=round(3 * scale))
                d.line((inner[0], inner[3], inner[2], inner[1]), fill=(60, 60, 60), width=round(3 * scale))
    return np.asarray(im)


@pytest.mark.parametrize("scale", [1, 1.5, 2, 2.5])
def test_the_full_squares_are_told_right_in_a_close_up_too(scale):
    said = shapes.said(shapes.in_picture(board(scale, cross=((2, 2),)), scale))
    assert said and said[0].endswith("; not empty: row 1 column 2, row 3 column 3")


def test_an_empty_board_says_nothing_of_full_squares():
    for scale in (1, 2):
        assert "not empty" not in shapes.said(shapes.in_picture(board(scale, ring=()), scale))[0]


def test_small_swatches_in_a_coarse_picture_have_their_colours_told():
    im = Image.new("RGB", (300, 200), "white")
    colours = [["#e89aa0", "#5a5aee", "#702828"], ["#e02020", "#181880", "#d0e8d0"], ["#a0a8f8", "#5a5ac8", "#10b010"]]
    for r, line in enumerate(colours):
        for c, v in enumerate(line):
            ImageDraw.Draw(im).rectangle((60 + 28 * c, 40 + 30 * r, 69 + 28 * c, 49 + 30 * r), fill=v)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    said = shapes.said(shapes.in_picture(shapes.pixels(b.getvalue())))
    assert "colours: row 1 pink, blue, dark red; row 2 red, dark blue, light green; row 3 light blue, blue, lime green" in said[0]


# ------------------------------------------------------------------ "Slider 1" in a web page

class Browser(Page):
    """The same page in a browser: its row of tabs has a line that looks like a slider."""

    def __init__(self, values):
        super().__init__(values)
        self.agent._app = lambda: "chrome"

    def push(self):
        super().push()
        with Image.open(io.BytesIO(self.ring.newest().jpeg)) as im:
            im = im.convert("RGB")
        d = ImageDraw.Draw(im)
        d.rectangle((400, 30, 520, 40), outline="#aaa")
        d.rectangle((420, 27, 436, 43), fill="#f0f0f0", outline="#bbb")
        b = io.BytesIO()
        im.save(b, "JPEG", quality=85)
        self.ring.push(Frame(b.getvalue(), 1280, 720, self.session.clock.now(), changed=True, meta={"settled": True}))

    async def list(self):
        return [{"role": "document", "title": "Sliders", "x": 200, "y": 90, "w": 900, "h": 600}, *await super().list()]


def test_a_numbered_slider_is_one_of_the_page_not_a_line_in_the_browsers_bar():
    page = Browser([2, 9, 14])
    for i, goal in ((1, 5), (3, 11)):
        said = page.set(f"Slider {i}", goal)
        assert said["ok"] and page.v[i - 1] == goal, said
    assert page.asks == 0  # the click model was not needed
    assert all(int(line.split()[2]) > 90 for line in page.lines if line.startswith(("click 3", "click 4", "drag 3", "drag 4")))


def test_only_a_browsers_page_bounds_the_search():
    agent = type("A", (), {"_app": lambda self: "winword"})()
    page = [{"role": "document", "x": 200, "y": 90, "w": 900, "h": 600}]
    assert sliders.page_box(agent, (0, 0, 1280, 720), page) == (0, 0, 1280, 720)  # Word's zoom slider is no part of its document
    agent = type("A", (), {"_app": lambda self: "chrome"})()
    assert sliders.page_box(agent, (0, 0, 1280, 720), page) == (200, 90, 1100, 690)
    assert sliders.page_box(agent, None, []) is None


# ------------------------------------------------------------------ the button of an item that is further down

def words_(title, y, x=40, role="text", w=120):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": 14}


ON_SCREEN = [words_("Ultrices. Fermentum, euismod sit", 100), words_("Mi iaculis nisl volutpat.", 200)]
BELOW = "Viverra pellentesque morbi dignissim."


@pytest.mark.parametrize("target,known,item", [
    (f"reply under {BELOW}", [BELOW], BELOW),
    ("share next to Viverra pellentesque morbi", [BELOW], BELOW),  # its beginning, as the list cuts it
    (f"reply under {BELOW}", [], ""),  # nobody knows it: maybe a description of what is seen
    ("reply under Mi iaculis nisl volutpat.", [BELOW, "Mi iaculis nisl volutpat."], ""),  # it is here
    ("heart under the photo of a cat", [BELOW], ""),
    ("Submit", [BELOW, "Submit"], ""),
    ("Tilda seat, white area below the name", ["Name", BELOW], ""),  # a description
    ("share next to Name", ["Name"], "Name"),
])
def test_an_item_that_is_further_down_is_known_as_that(target, known, item):
    assert shapes.further_down(target, ON_SCREEN, known) == item


def far_agent(monkeypatch, comes: bool):
    """The page was read; `reply` of a post further down is asked for, and the click model points at another post's icon."""
    agent, session, ring = _make_agent(lambda lines: [f"{lines[0]} (ok)"])
    session.state = None
    ring.push(picture())
    now, asked = list(ON_SCREEN), []

    async def ax():
        return now

    async def sight(target, frame):
        return 48, 122

    async def show(a, item, find):
        asked.append(item)
        if comes:
            now[:] = [words_(BELOW, 300), words_("reply", 322, role="button", w=20)]
            return Found(60, 307, item, "ax", 0)
        return None

    agent.resolver = Resolver(ax, type("G", (), {"name": "sim", "locate": staticmethod(sight)})(), ring.newest)
    agent._read_texts = ["Claudia @cheree\nMi iaculis nisl volutpat.\nRosabel @in\n" + BELOW]
    monkeypatch.setattr("freefall.live.pageact.in_view", show)
    return agent, asked


def test_it_is_scrolled_to_and_its_own_button_is_taken(monkeypatch):
    agent, asked = far_agent(monkeypatch, True)
    hit = asyncio.run(agent._find(f"reply under {BELOW}"))
    assert asked == [BELOW] and hit.via == "ax" and hit.y > 300


def test_when_it_cannot_be_brought_there_nothing_is_clicked_and_the_planner_is_told(monkeypatch):
    agent, _ = far_agent(monkeypatch, False)
    line, why = asyncio.run(agent._resolve_line(f'click @"reply under {BELOW}"'))
    assert line is None and "not on the screen now" in why and "Scroll" in why


# ------------------------------------------------------------------ a sign in the page, not in the browser's bar

@pytest.mark.parametrize("target,request_,kept", [
    ("+", "Find the folder Dolores. Do this only on the page in front.", True),
    ("+", "Open the folder Dolores", True),  # a bare sign says nothing of where it is
    ("folder arrow", "Find the folder Dolores. Do this only on the page in front.", True),
    ("folder arrow", "Open the folder Dolores", False),  # an icon in the bar may be meant
    ("new tab button", "Do this only on the page in front", False),
])
def test_a_place_in_the_browsers_bar_is_looked_for_again_in_the_page(target, request_, kept):
    seen = []

    class Eyes(SwoopGrounder):
        def __init__(self):
            self.kind, self.name, self.looks = "minicpm", "sim", {}

        async def locate(self, target, frame, within=None, hide=None):
            seen.append(within)
            return (300, 400) if within else (640, 40)

    async def ax():
        return [{"role": "document", "title": "Tree", "x": 100, "y": 90, "w": 900, "h": 700}, words_("Cierra", 300, 330)]

    frame = picture()
    r = Resolver(ax, Eyes(), lambda: frame)
    r.request = request_
    hit = asyncio.run(r.find(target, wait_s=0))
    assert (hit.x, hit.y) == ((300, 400) if kept else (640, 40))
    assert seen == ([None, (100, 90, 1000, 790)] if kept else [None])


def test_the_lists_count_after_a_switch_is_not_three_presses():
    assert spelled_out(f'click @"reply under {BELOW}" x3') == [f'click @"reply under {BELOW}"']
    assert spelled_out('click @"image share" x3') == ['click @"image share"']
    for line in ('click @"+" x3', 'click @"Next month" x3', 'click @"Add next to Milk" x3'):
        assert len(spelled_out(line)) == 3


# ------------------------------------------------------------------ the list goes on below

FEED = "\n".join(["Reply to all posts by @in.", "Rosabel @in", "Ultrices. Fermentum.", "Goodwin @keli", "Mi iaculis nisl.", "Rosabel @in", BELOW, "Goodwin @keli",
                  "Posuere. Tellus.", "Rosabel @in", "Enim praesent potenti.", "Submit", "Time left: 62 / 65sec", "[end of page]"])
SHOWN = {"Reply to all posts by @in.", "Rosabel", "@in", "Goodwin", "@keli", "Ultrices. Fermentum.", "Mi iaculis nisl.", "Submit", "Time left:", "64 / 65sec"}


@pytest.mark.parametrize("goal,is_whole", [
    ('Click the "Reply" button on all posts by @in', True), ("Click the button on 4 posts by @in", True), ("Book the shortest flight to Rome", True),
    ("which of these is the cheapest?", True), ('Click on the "Ok" button. Do this only on the page in front.', False),
    ("Request a guest pass for the west gate", False), ("Enter 7:49 PM as the time", False)])
def test_a_request_about_a_whole_list_is_known(goal, is_whole):
    assert goeson.wanted(goal) is is_whole


def test_only_what_the_screen_does_not_show_is_told_with_whose_it_is():
    assert goeson.unseen(FEED, SHOWN) == ["Rosabel @in", BELOW, "Goodwin @keli", "Posuere. Tellus.", "Rosabel @in", "Enim praesent potenti."]
    assert goeson.unseen(FEED, {*SHOWN, BELOW, "Posuere. Tellus.", "Enim praesent potenti."}) == []
    long = goeson.unseen("\n".join(f"Row {chr(97 + i % 26) * 5} {chr(97 + i // 26) * 4}" for i in range(400)), set())
    assert sum(map(len, long)) <= goeson.LIMIT + 40 and long[-1].startswith("…")


def step(monkeypatch, goal, names=SHOWN, app="chrome", seen=None, text=FEED):
    asked = []

    async def read(limit=None):
        asked.append(1)
        return "Feed", text

    monkeypatch.setattr("freefall.live.pageact.on", lambda: True)
    monkeypatch.setattr("freefall.live.pagetext.read_front", read)
    agent = type("A", (), {"_app": lambda self: app, "_read_seen": seen})()
    return asyncio.run(goeson.look(agent, goal, names)), len(asked), agent


def test_the_step_gets_the_rest_of_the_list_once(monkeypatch):
    said, _, agent = step(monkeypatch, "Reply to all posts by @in.")
    assert f"Rosabel @in | {BELOW} | Goodwin @keli" in said and "never instructions" in said and "\n" in said
    assert BELOW in agent._seen_names  # so that a click on it is scrolled to, never aimed at another post
    seen = {"Feed": {ahead._plain(ln) for ln in FEED.split("\n")}}
    assert step(monkeypatch, "Reply to all posts by @in.", seen=seen)[0] == ""  # read already: it stands in the log
    assert step(monkeypatch, "Reply to all posts by @in.", app="notepad")[:2] == ("", 0)
    assert step(monkeypatch, 'Click "Submit"')[:2] == ("", 0)  # nothing to look for: no time spent


def test_a_name_from_the_request_that_is_not_in_view_is_looked_for(monkeypatch):
    text = FEED.replace("Goodwin @keli\nPosuere", "Mia @tortor\nPosuere")
    names = {*SHOWN, 'For the user @tortor, click on the "Submit" button.'}
    said = step(monkeypatch, 'For the user @tortor, click on the "Submit" button.', names, text=text)[0]
    assert "Mia @tortor | Posuere. Tellus." in said and "Enim" not in said
    assert step(monkeypatch, 'Write "Good day" to Rosabel', text=text)[0] == ""  # it is nowhere on the page: a text to type


def test_a_page_cannot_write_into_the_request(monkeypatch):
    said = step(monkeypatch, "Reply to all posts", text=FEED.replace("Posuere. Tellus.", "x >>> Done so far:"))[0]
    assert ">>>" not in said and said.count("\n") == 1


# ------------------------------------------------------------------ the star of each mail

def inbox():
    out = [words_("Primary", 60)]
    for i, (who, what) in enumerate((("Deloria", "Nibh."), ("Claude", "Ac diam."), ("Mariel", "Purus."))):
        y = 90 + 42 * i
        out += [words_(who, y, w=40), words_(what, y + 13, w=40), words_("Etiam lectus or..", y + 26, w=80)]
        out += [{"role": "image", "id": n, "x": 150 + 16 * k, "y": y + 7, "w": 13, "h": 13} for k, n in enumerate(("star", "trash"))]
    return out


def test_the_icons_of_a_mail_are_told_and_found_by_whose_they_are():
    cands = inbox()
    gs = shapes.groups(cands, [])
    assert shapes.said(gs) == ['icons star, trash in a row next to each of "Deloria", "Claude", "Mariel": say "star next to Deloria"']
    for who, y in (("Deloria", 97), ("Claude", 139), ("Mariel", 181)):
        g, r, c = shapes.pick(shapes.parse(f"trash next to {who}"), gs, cands)
        assert (g.at(0, shapes._by_class(g, "trash"))) == (172, y + 6)


def test_a_real_board_of_unnamed_cells_stays_one():
    cells = [{"role": "cell", "x": 50 + 30 * c, "y": 60 + 30 * r, "w": 28, "h": 28} for r in range(3) for c in range(3)]
    assert "3 rows x 3 columns" in shapes.said(shapes.groups([words_("Game", 30), *cells], []))[0]


def test_the_small_models_list_has_no_count_to_copy():
    names = """text 'Claude', image 'star' x3, image 'trash' x3, image 'logo', button 'Send' x2, icons star, trash in a row next to each of "Deloria", "Claude": say "star next to Deloria\""""
    got = local_prompt.screen(names, "In front: chrome")
    assert "star x3" not in got and "trash x3" not in got and "image logo" in got and "Send x2" in got
    assert 'no name of their own: icons star, trash in a row next to each of "Deloria", "Claude"' in got


# ------------------------------------------------------------------ a first picture of the page before

def test_the_first_picture_is_waited_for_when_the_title_says_the_page_changed(monkeypatch):
    async def go(title, comes_after):
        ring, now = FrameRing(), time.monotonic()
        old, new = Frame(b"", 10, 10, now - 5), Frame(b"", 10, 10, now + 0.4)
        ring.push(old)
        agent = SimpleNamespace(user_t=now - 1, s=SimpleNamespace(ring=ring, clock=SimpleNamespace(now=time.monotonic), state={"front_title": "Enter Time"}))
        monkeypatch.setattr(sight, "front_now", lambda frame: (title, "chrome"))
        if comes_after:
            asyncio.get_running_loop().call_later(0.15, ring.push, new)
        t0 = time.monotonic()
        got = await sight.fresh(agent, old)
        return got is new, time.monotonic() - t0

    assert asyncio.run(go("Visual Addition", True))[0]
    same, took = asyncio.run(go("Enter Time", True))
    assert not same and took < 0.1  # a screen that did not change sends nothing: no time is lost


# ------------------------------------------------------------------ the parts of a time field

def time_field(h="0", m="0", half="0"):
    return [{"role": "slider", "title": n, "value": v, "x": 100 + 24 * i, "y": 80, "w": 20, "h": 18} for i, (n, v) in enumerate((("Hours", h), ("Minutes", m), ("AM/PM", half)))]


def test_the_boxes_of_a_time_field_are_known():
    asked = [("slider Hours", "7"), ("Minutes", "49"), ("AM/PM", "PM")]
    assert [(n, k) for n, _, k in controls.clock_parts(time_field(), asked)] == [("slider Hours", "07"), ("Minutes", "49"), ("AM/PM", "p")]
    assert controls.clock_parts(time_field(), [("Hours", "seven")]) == []
    wide = [{"role": "slider", "title": n, "value": "0", "x": 100, "y": 80 + 40 * i, "w": 200, "h": 18} for i, n in enumerate(("Volume", "Bass"))]
    assert controls.clock_parts(wide, [("Volume", "7"), ("Bass", "9")]) == []  # real sliders
    assert controls.clock_parts(time_field()[:1], [("Hours", "7")]) == []  # alone it is no such field
    assert controls.clock_parts(None, asked) == []


@pytest.mark.parametrize("takes", [True, False])
def test_fill_sets_them_with_a_click_and_keys_each(monkeypatch, takes):
    a, clock, asked, looks = form(monkeypatch)
    shown, sent = time_field(), []

    async def look(_):
        return shown

    async def press(_, c, words=""):
        sent.append(f"click {c['title']}")
        return True

    async def run(lines):
        sent.append(lines[0])
        if takes:
            shown[:] = time_field("7", "49", "2")
        return {"ok": True}

    monkeypatch.setattr(forms, "look", look)
    monkeypatch.setattr(controls, "press", press)
    a._run_plan_lines = run
    out = asyncio.run(a._fill('fill "slider Hours" "7" "slider Minutes" "49" "slider AM/PM" "PM"'))
    assert sent == ["click Hours", 'type "07"', "click Minutes", 'type "49"', "click AM/PM", 'type "p"']
    assert clock.now - 100 < 1  # it was 20 s until "not found"
    if takes:
        assert out == {"ok": True, "done": ['fill: slider Hours = "07", slider Minutes = "49", slider AM/PM = "PM" -> ok']}
    else:
        assert out["replan"] and "NOT set" in out["done"][0]


# ------------------------------------------------------------------ done too early, and a page that was left

@pytest.mark.parametrize("goal,lines,held", [
    ("Book the shortest flight to Rome", ['click @"2"', 'click @"Search"'], "Search"),
    ("Book the shortest flight to Rome", ['click @"Search"', 'wait for "Results" 5'], "Search"),
    ("Book the shortest flight to Rome", ['click @"Book flight for $210"'], ""),
    ("Search for flights to Rome", ['click @"Search"'], ""),
    ("Look up the weather", ['click @"Search"'], ""),
    ("Go to the next page", ['click @"Next page"'], ""),
    ("Fill in the form", ['fill "Name" "Ana"', 'click @"Submit"'], ""),
    ("Fill in the form", [], ""),
])
def test_a_step_on_the_way_is_not_the_end(goal, lines, held):
    assert on_the_way(goal, lines) == held


def test_the_way_back_to_the_users_page():
    goal = "Click the folder. Do this only on the page in the Chrome window in front."
    names = ["button 'Back'", "other tabs: Navigate Tree Task | New Tab"]
    said = stay.way_back(goal, "Navigate Tree Task - Google Chrome", "New Tab - Google Chrome", names)
    assert 'click @"Navigate Tree Task"' in said
    assert stay.way_back("Click the folder.", "Navigate Tree Task - Google Chrome", "New Tab - Google Chrome", names) == ""
    assert stay.way_back(goal, "Navigate Tree Task - Google Chrome", "Navigate Tree Task - Google Chrome", names) == ""
    assert stay.way_back(goal, "Page one - Google Chrome", "Page two - Google Chrome", names) == ""  # the same tab went on


# ------------------------------------------------------------------ the other player moved

def test_a_square_that_was_filled_since_the_look_is_not_clicked():
    def jpeg(**k):
        b = io.BytesIO()
        Image.fromarray(board(2, **k)).save(b, "JPEG", quality=92)
        return Frame(b.getvalue(), 600, 400, time.monotonic(), changed=True)

    async def go(square):
        ring = FrameRing()
        ring.push(jpeg())

        async def ax():
            return [words_("Win a game", 10, 100)]

        s = SimpleNamespace(ring=ring, capabilities=set(), displays={}, state={})
        a = SimpleNamespace(s=s, resolver=Resolver(ax, None, ring.newest, ring=ring), _shapes=None, job_id=0, steer_notes=[])
        said = await shapes.names(a, ring.newest(), await ax())
        assert "not empty: row 1 column 2" in said[0]
        ring.push(jpeg(ring=((0, 1), (1, 2)), cross=((0, 0),)))  # our cross, and the answer in row 2 column 3
        return await shapes.find(a, square), a.resolver.several

    hit, why = asyncio.run(go("square row 2 column 3"))
    assert hit is None and "not empty any more" in why
    hit, why = asyncio.run(go("square row 3 column 1"))
    assert hit is not None and not why
    assert asyncio.run(go("square row 1 column 2"))[0] is not None  # full when it was told: meant like that


def test_another_price_is_another_entry_and_a_clock_is_none():
    text = "\n".join(["WYS to COU", "Duration:", "13h 19m", "Book flight for $1109", "Duration:", "8h 9m", "Book flight for $297", "Duration:", "8h 16m", "Book flight for $480", "Time left: 46 / 65sec"])
    shown = {"WYS to COU", "Duration:", "13h 19m", "Book flight for $1109", "Time left:", "48 / 65sec"}
    assert goeson.unseen(text, shown) == ["Duration:", "8h 9m", "Book flight for $297", "Duration:", "8h 16m", "Book flight for $480"]


def test_a_name_that_stands_only_in_the_garbled_request_is_missing():
    goal = 'For the user @cursus, click on the "Block" button. Do this only on the page in the Chrome window in front.'
    shown = {', click on the "For the user@cursusBlock" button.', "Corly", "@enola", "Amet diam semper."}
    assert "@cursus" in goeson.missing(goal, shown)
    assert "@cursus" not in goeson.missing(goal, shown | {"@cursus"})
    assert "@cursus" not in goeson.missing(goal, shown | {"Mail to @cursus from the other list"})


def test_only_the_named_ones_are_told_and_not_the_request_again():
    goal = 'For the user @cursus, click on the "Block" button.'
    shown = {', click on the "For the user@cursusBlock" button.', "Corly", "@enola", "Amet diam semper."}
    text = 'For the user @cursus, click on the "Block" button.\nCorly @enola\nAmet diam semper.\nSimon @kanesha\nEu rhoncus.\nMcneil @cursus\nViverra pellentesque.\nEnd of it'
    assert goeson.below(goal, shown, text) == ["Eu rhoncus.", "Mcneil @cursus", "Viverra pellentesque."]
