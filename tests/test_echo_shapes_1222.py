"""Echo: small things without a name: boxes in rows and columns, boards, swatches, a row of icons under a post."""

import asyncio
import math
from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.elements import ElementStore
from freefall.live import shapes
from freefall.live.agent import LiveAgent
from freefall.live.local import LocalLiveBackend
from freefall.live.resolve import Resolver
from freefall.types import Frame

W, H = 640, 400


def text(words, x, y, w=None, h=16, role="text"):
    return {"role": role, "title": words, "x": x, "y": y, "w": w or 7 * len(words), "h": h}


def page(draw=None):
    im = Image.new("RGB", (W, H), "white")
    if draw:
        draw(ImageDraw.Draw(im))
    return im


def frame(im, t=1.0):
    buf = BytesIO()
    im.save(buf, "JPEG", quality=85)
    return Frame(buf.getvalue(), W, H, t, meta={"settled": True, "window": "w"})


def found(im, cands=()):
    return shapes.groups(list(cands), shapes.in_picture(shapes.pixels(frame(im).jpeg), named=shapes._named(list(cands))))


def sizes(im, cands=()):
    return [(g.kind, g.rows, g.cols) for g in found(im, cands)]


def board(d, rows=3, cols=3, x=40, y=60, side=40, gap=5, fill=None, width=2):
    for r in range(rows):
        for c in range(cols):
            a, b = x + c * (side + gap), y + r * (side + gap)
            d.rectangle((a, b, a + side - 1, b + side - 1), outline="black" if width else None, width=width, fill=fill(r, c) if fill else None)


def icons(d, y, x=40, n=4, pale="#999"):
    for i in range(n):
        a = x + 40 * i
        [lambda: d.polygon([(a, y + 8), (a + 8, y), (a + 8, y + 5), (a + 16, y + 12), (a + 8, y + 10), (a + 8, y + 15)], fill=pale),
         lambda: d.rectangle((a, y + 2, a + 16, y + 13), outline=pale, width=3),
         lambda: d.ellipse((a, y, a + 15, y + 14), fill=pale),
         lambda: d.polygon([(a, y + 14), (a + 8, y), (a + 16, y + 14)], outline=pale, width=2)][i % 4]()


# ------------------------------------------------------------------ the picture

def test_a_board_is_found_empty_and_half_played():
    assert sizes(page(board)) == [("square", 3, 3)]

    def played(d):
        board(d)
        d.ellipse((40, 60, 79, 99), outline="black", width=4)
        d.line((90, 110, 120, 140), fill="black", width=5)
        d.line((120, 110, 90, 140), fill="black", width=5)

    (g,) = found(page(played))
    assert (g.rows, g.cols) == (3, 3) and abs(g.at(0, 0)[0] - 60) <= 1 and abs(g.at(2, 1)[1] - 170) <= 1 and not g.missing


def test_a_chess_board_and_colour_swatches():
    chess = page(lambda d: board(d, 8, 8, side=30, gap=0, width=0, fill=lambda r, c: "#f0d9b5" if (r + c) % 2 else "#b58863"))
    assert sizes(chess) == [("square", 8, 8)]
    many = ["#d33", "#3a3", "#33d", "#dd3", "#3dd", "#d3d"]
    assert sizes(page(lambda d: board(d, 2, 6, side=20, gap=8, width=0, fill=lambda r, c: many[(c + 2 * r) % 6]))) == [("square", 2, 6)]


def test_a_row_a_line_runs_through_is_counted_too():
    def dots(d):
        for r in range(5):
            for c in range(5):
                x, y = 60 + 30 * c, 60 + 30 * r
                d.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#0000c0")
        d.line((120, 40, 120, 200), fill="black")
        d.line((40, 120, 200, 120), fill="black")
    (g,) = found(page(dots))
    assert (g.rows, g.cols) == (5, 5) and g.at(0, 0) == pytest.approx((60, 60), abs=2) and g.at(4, 4) == pytest.approx((180, 180), abs=2)


def test_blocks_with_a_hole_are_not_told_as_a_full_board():
    def blocks(d):
        board(d, 2, 3, side=20, gap=3, fill=lambda r, c: "#7af")
        d.rectangle((40, 106, 59, 125), outline="black", width=2, fill="#7af")
    got = found(page(blocks))
    assert got and got[0].missing == {(2, 1), (2, 2)} and shapes.said(got) == []
    assert shapes.pick(shapes.parse("square row 3 column 3"), got, []) is None
    assert shapes.pick(shapes.parse("square row 3 column 1"), got, [])[1:] == (2, 0)


POSTS = [text("Larson", 40, 40), text("@deneen", 100, 40), text("Id. Auctor.", 40, 58), text("Larson", 40, 140), text("@deneen", 100, 140), text("Diam, arcu.", 40, 158)]


def posts(d):
    icons(d, 90)
    icons(d, 190)


def test_a_row_of_icons_belongs_to_the_words_over_it():
    got = found(page(posts), POSTS)
    assert [(g.kind, g.rows, g.cols, g.anchor["title"]) for g in got] == [("icon", 1, 4, "Id. Auctor."), ("icon", 1, 4, "Diam, arcu.")]
    assert shapes.said(got) == ['4 icons without names in a row under each of "Id. Auctor." (Larson @deneen), "Diam, arcu." (Larson @deneen): say "what it shows, icon 3 under Id. Auctor."']

    def where(said):
        hit = shapes.pick(shapes.parse(said), got, POSTS)
        return hit and (hit[0].at(0, max(hit[2], 0))[1] > 150, hit[2])

    assert where("heart, icon 3 under Id. Auctor.") == (False, 2) and where("heart, icon 3 under Diam, arcu.") == (True, 2)
    assert where("the third icon under Larson @deneen Diam, arcu.") == (True, 2)
    assert where("heart icon under Id. Auctor.") == (False, -1) and where("Like of Larson @deneen Diam, arcu.") == (True, -1)
    assert where("heart, icon 3 under Larson") is None  # there are two of him
    assert where("heart, icon 5 under Id. Auctor.") is None and where("heart, icon 3 under Nobody here") is None


def test_the_row_of_the_next_post_is_never_taken():
    got = found(page(lambda d: icons(d, 190)), POSTS)  # the first row was not seen
    assert shapes.pick(shapes.parse("heart, icon 3 under Id. Auctor."), got, POSTS) is None
    assert shapes.pick(shapes.parse("heart, icon 3 under Diam, arcu."), got, POSTS) is not None


def test_a_row_with_a_pale_icon_that_was_missed_is_left_out():
    def odd(d):
        icons(d, 90, x=80, n=3)
        d.text((40, 90), "@&", fill="#777", font_size=15)
    assert found(page(odd), [text("Hello there", 40, 60)]) == [] or found(page(odd), [text("Hello there", 40, 60)])[0].cols == 4


def test_no_groups_in_ordinary_pages():
    words = "Lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore"
    prose = page(lambda d: [d.text((20, 20 + 22 * i), words[i:] + words[:i], fill="black", font_size=14) for i in range(15)])
    assert found(prose) == []
    form = page(lambda d: [d.rectangle((20, 20 + 50 * i, 300, 48 + 50 * i), outline="gray") for i in range(5)])
    assert found(form) == []
    noise = Image.effect_noise((W, H), 90).resize((80, 50)).resize((W, H)).convert("RGB")
    assert found(noise) == []


def test_what_has_a_name_is_no_nameless_group():
    cands, im = [], page(lambda d: board(d, 4, 3, side=40, gap=6))
    for r in range(4):
        for c in range(3):
            cands.append({"role": "button", "title": str(r * 3 + c + 1), "x": 40 + 46 * c, "y": 60 + 46 * r, "w": 40, "h": 40})
    assert found(im) and found(im, cands) == []
    row = [{"role": "button", "title": n, "x": 38 + 40 * i, "y": 88, "w": 20, "h": 20} for i, n in enumerate(("Reply", "Repost", "Like", "Share"))]
    assert found(page(posts), row + POSTS)[0].box[1] > 150


# ------------------------------------------------------------------ Windows' list

def boxes(rows=7, cols=4, on=(), x=40, y=80, step=22):
    return [{"role": "checkbox", "value": "on" if (r + 1, c + 1) in on else "off", "x": x + step * c, "y": y + step * r, "w": 13, "h": 13}
            for r in range(rows) for c in range(cols)]


def test_nameless_checkboxes_are_told_with_their_state():
    cands = [text('Draw the number "7" in the boxes', 40, 40), *boxes(on={(1, 1), (1, 2), (3, 4)})]
    got = found(page(), cands)
    assert shapes.said(got) == ['boxes without names, 7 rows x 4 columns below "Draw the number 7 in the boxes": say "box row 2 column 3" '
                                '(ticked: row 1 column 1+2, row 3 column 4)']
    g, r, c = shapes.pick(shapes.parse("checkbox row 6 column 2"), got, cands)
    assert (r, c) == (5, 1) and g.at(r, c) == (68, 196)
    assert shapes.pick(shapes.parse("checkbox row 8 column 1"), got, cands) is None


def test_a_box_beside_its_text():
    cands = [c for i, t in enumerate(("Buy milk", "Call Ana", "Pay rent"))
             for c in ({"role": "checkbox", "value": "off", "x": 20, "y": 50 + 40 * i, "w": 13, "h": 13}, text(t, 44, 48 + 40 * i))]
    got = found(page(), cands)
    assert shapes.said(got) == ['3 boxes without a name beside texts: say "box next to Buy milk" (none ticked)']
    g, r, c = shapes.pick(shapes.parse("the checkbox next to Call Ana"), got, cands)
    assert g.at(r, c) == (26, 96) and shapes.pick(shapes.parse("checkbox next to Feed cat"), got, cands) is None


def test_two_grids_and_no_word_which():
    cands = [text("Morning shift", 40, 40), *boxes(3, 3), text("Evening shift", 300, 40), *boxes(3, 3, x=300)]
    got = found(page(), cands)
    assert shapes.pick(shapes.parse("box row 1 column 2"), got, cands) is None
    assert shapes.pick(shapes.parse("box row 1 column 2 under Evening shift"), got, cands)[0].box[0] == 300
    assert all("under" in line for line in shapes.said(got))


def test_a_table_with_names_is_no_board():
    cands = [{"role": "cell", "title": f"{r}{c}", "x": 40 + 60 * c, "y": 40 + 24 * r, "w": 60, "h": 24} for r in range(8) for c in range(5)]
    assert shapes.in_table(cands) == [] and shapes.said(found(page(), cands)) == []


# ------------------------------------------------------------------ the planner's words

@pytest.mark.parametrize("said, place", [
    ("top left cell", (0, 0)), ("bottom middle cell", (2, 1)), ("top middle square", (0, 1)), ("middle cell", (1, 1)), ("center square", (1, 1)),
    ("middle center cell", (1, 1)), ("the middle right square", (1, 2)), ("row 3 column 2", (2, 1)), ("column 2, row 3", (2, 1)), ("third row, first column", (2, 0)),
    ("cell in row 1, column 3 of the board", (0, 2)),
])
def test_places_on_a_board(said, place):
    assert shapes.pick(shapes.parse(said), found(page(board)), [])[1:] == place


@pytest.mark.parametrize("said", ["Submit", "Delete in row 2 column 3", "left cell", "bottom right corner", "cell B3", "Sign in", "Send to back", "box", "top cell", "Row 2"])
def test_other_words_are_left_alone(said):
    want = shapes.parse(said)
    assert want is None or shapes.pick(want, found(page(board)), []) is None


def test_the_middle_of_an_even_board_is_nowhere():
    chess = found(page(lambda d: board(d, 8, 8, side=30, gap=0, width=0, fill=lambda r, c: "#f0d9b5" if (r + c) % 2 else "#b58863")))
    assert shapes.pick(shapes.parse("middle square"), chess, []) is None and shapes.pick(shapes.parse("bottom right square"), chess, [])[1:] == (7, 7)


# ------------------------------------------------------------------ in a task

class Screen:
    """A page that answers clicks: ticks, and a list that says so."""

    def __init__(self, rows=7, cols=4, dead=(), scroll_at=None, moved=0):
        self.on, self.dead, self.dy, self.sent, self.dims = set(), set(dead), 0, [], (rows, cols)
        self.scroll_at, self.moved, self.ring, self.asked = scroll_at, moved, FrameRing(), 0
        self.push()

    def cands(self):
        return [text("Draw the number here", 40, 40 + self.dy), *boxes(*self.dims, on=self.on, y=80 + self.dy)]

    def push(self):
        def draw(d):
            d.text((40, 40 + self.dy), "Draw the number here", fill="black", font_size=14)
            for b in self.cands()[1:]:
                d.rectangle((b["x"], b["y"], b["x"] + 12, b["y"] + 12), outline="gray", fill="#06f" if b["value"] == "on" else "white")
        self.ring.push(frame(page(draw), len(self.sent) + 1.0))

    async def act(self, lines):
        if hasattr(lines, "check") and (problem := await lines.check()):
            return [f"{lines[0]} (error: {problem})"]
        self.sent.append(lines[0])
        x, y = map(int, lines[0].split()[1:3])
        for i, b in enumerate(self.cands()[1:]):
            if b["x"] <= x < b["x"] + 13 and b["y"] <= y < b["y"] + 13 and i not in self.dead:
                self.on ^= {(i // self.dims[1] + 1, i % self.dims[1] + 1)}
        if len(self.sent) == self.scroll_at:
            self.dy += self.moved
        self.push()
        return [f"{lines[0]} (ok)"]


def run(screen, lines, grounder=None):
    async def go():
        async def ax_query():
            screen.asked += 1
            return screen.cands()

        async def emit(*a, **k):
            pass

        session = SimpleNamespace(ring=screen.ring, clock=SessionClock(), state={"front_program": "chrome.exe"}, capabilities={"settled"}, displays={},
                                  cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"), emit=emit, held=set(),
                                  live_turn=lambda: nullcontext(True), live_act=screen.act)
        a = LiveAgent(session, LocalLiveBackend("owl"), Resolver(ax_query, grounder, screen.ring.newest, ring=screen.ring, elements=ElementStore()), None)
        told = await shapes.names(a, screen.ring.newest(), screen.cands())
        return told, await a._run_lines(tuple(lines)), a

    return asyncio.run(go())


class NoModel:
    name, down = "test", False

    async def locate(self, target, frame):
        pytest.fail(f"the click model was asked for {target!r}")


ALL = [(r, c) for r in range(1, 8) for c in range(1, 5)]


def test_all_boxes_in_one_reply_each_exactly():
    s = Screen()
    told, out, _ = run(s, [f'click @"box row {r} column {c}"' for r, c in ALL], NoModel())
    assert told and out["ok"] and s.on == set(ALL) and len(s.sent) == 28 and "dead" not in out


def test_a_dead_box_does_not_end_the_batch():
    s = Screen(dead={1})
    _, out, _ = run(s, [f'click @"checkbox row 1 column {c}"' for c in (1, 2, 3, 4)], NoModel())
    assert out["ok"] and s.on == {(1, 1), (1, 3), (1, 4)} and out["dead"] == ['click @"checkbox row 1 column 2"']


def test_a_page_that_moved_is_looked_at_again():
    s = Screen(scroll_at=2, moved=22)  # by just one row: the old places would tick the row above
    _, out, _ = run(s, [f'click @"box row {r} column 1"' for r in (1, 2, 3, 4)], NoModel())
    assert out["ok"] and s.on == {(1, 1), (2, 1), (3, 1), (4, 1)}


def test_an_icon_told_only_by_its_number_is_not_clicked():
    s = Screen()
    _, out, _ = run(s, ['click @"icon 3 under Draw the number here"'], NoModel())
    assert not out["ok"] and "what the icon shows" in out["error"] and not s.sent
    assert not shapes.unsaid("bin, icon 3 under Report") and not shapes.unsaid("box row 1 column 2") and shapes.unsaid("third icon under Report")


@pytest.mark.parametrize("answer, col, sure", [("620 500", 2, 0.9), ("130 500", 0, 0.9), ("500 500", None, 0.9), ("none", None, 0.9), ("620 500", None, 0.3), ("620 500", None, 0.01)])
def test_a_described_icon_is_chosen_only_from_its_own_row(answer, col, sure):
    """The click model sees the row alone and has to point into one of the icons; between two of them it is not sure."""
    import httpx

    from freefall.live.crop import decode
    from freefall.live.resolve import SwoopGrounder

    seen = []

    def reply(request):
        if request.url.path.endswith("lora-adapters"):
            return httpx.Response(200, json=[])
        seen.append(request)
        if b"top_logprobs" in request.content:  # is that a heart?
            top = [{"token": "yes", "logprob": math.log(sure)}, {"token": "no", "logprob": math.log(1 - sure)}]
            return httpx.Response(200, json={"choices": [{"message": {"content": "yes"}, "logprobs": {"content": [{"token": "yes", "logprob": top[0]["logprob"], "top_logprobs": top}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    async def go():
        ring = FrameRing()
        ring.push(frame(page(posts)))

        async def capture_crop(f, rect):
            x, y, w, h = rect
            buf = BytesIO()
            page(posts).crop((x, y, x + w, y + h)).save(buf, "JPEG", quality=95)
            return decode(buf.getvalue(), list(rect), [W, H], f, rect)

        async def ax_query():
            return POSTS

        grounder = SwoopGrounder("minicpm:http://127.0.0.1:9/v1", transport=httpx.MockTransport(reply))
        s = SimpleNamespace(ring=ring, capabilities={"capture.crop"}, displays={}, capture_crop=capture_crop, state={})
        a = SimpleNamespace(s=s, resolver=Resolver(ax_query, grounder, ring.newest, ring=ring), _shapes=None)
        return await shapes.find(a, "heart icon under Diam, arcu."), await shapes.find(a, "heart icon under Nobody")

    hit, none = asyncio.run(go())
    assert none is None and (col is None or len(seen) > 1)  # the one it points at is looked at alone, too
    assert (hit is None) if col is None else hit.shows == "trash can" and (  # this model says yes to that, too: then the gate has to ask
        abs(hit.x - (48 + 40 * col)) <= 2 and 190 <= hit.y <= 206)


CALLED = ("reply", "retweet", "like", "share")


def tagged(y, words=CALLED):
    return [{"role": "image", "id": w, "x": 40 + 40 * i, "y": y, "w": 16, "h": 16} for i, w in enumerate(words)]


def seen_by(im, cands, grounder=None):
    ring = FrameRing()
    ring.push(frame(im))

    async def ax_query():
        return cands

    s = SimpleNamespace(ring=ring, capabilities=set(), displays={}, state={})
    return SimpleNamespace(s=s, resolver=Resolver(ax_query, grounder, ring.newest, ring=ring), _shapes=None, job_id=0, steer_notes=[])


def test_icons_are_called_what_the_page_calls_them():
    """Two curved arrows were taken for "reply" (2026-12-22). The class of a nameless icon says what it is, on any page."""
    cands = [*POSTS, *tagged(90), *tagged(190)]
    a = seen_by(page(posts), cands)
    got = asyncio.run(shapes.names(a, a.s.ring.newest(), cands))
    assert got == ['icons reply, retweet, like, share in a row under each of "Id. Auctor." (Larson @deneen), "Diam, arcu." (Larson @deneen): say "reply under Id. Auctor."']
    for said, x in (("reply under Diam, arcu.", 48), ("Share next to Diam, arcu.", 168), ("the like icon under Diam, arcu.", 128)):
        hit = asyncio.run(shapes.find(a, said))
        assert hit and abs(hit.x - x) <= 3 and 185 <= hit.y <= 210, said
    assert asyncio.run(shapes.find(a, "bookmark icon under Diam, arcu.")) is None  # none is called so, and there is no click model


def test_half_a_set_of_classes_is_not_told():
    cands = [*POSTS, *tagged(90, ("reply", "", "like", "share")), *tagged(190, ("a", "a", "a", "a"))]
    a = seen_by(page(posts), cands)
    assert asyncio.run(shapes.names(a, a.s.ring.newest(), cands))[0].startswith("4 icons without names")


def test_an_icon_in_the_row_of_another_post_is_refused():
    """The row of the last post is cut off by the edge: the click model pointed at the same icon one post higher."""
    im = page(lambda d: icons(d, 90))
    cands = [*POSTS, *tagged(90)]
    a = seen_by(im, cands)
    asyncio.run(shapes.names(a, a.s.ring.newest(), cands))
    assert shapes.others_row(a, "Reply next to Diam, arcu.", 48, 98)
    assert not shapes.others_row(a, "Reply next to Id. Auctor.", 48, 98)
    assert not shapes.others_row(a, "Reply next to Diam, arcu.", 48, 198) and not shapes.others_row(a, "Submit", 48, 98)


def test_the_list_is_scrolled_until_its_own_icons_show(monkeypatch):
    from freefall.live import controls

    cut = [*POSTS, *tagged(90)]
    a = seen_by(page(lambda d: icons(d, 90)), cut)
    up = [{**c, "y": c["y"] - 50} for c in [*POSTS, *tagged(90), *tagged(190)]]
    turned = []

    async def shove(agent, x, y, by):
        turned.append((round(x), round(y), by))
        agent.s.ring.push(frame(page(lambda d: (icons(d, 40), icons(d, 140))), 2.0))

        async def ax_query():
            return up

        agent.resolver.ax_query = ax_query

    monkeypatch.setattr(controls, "_shove", shove)
    hit = asyncio.run(shapes.find(a, "Reply next to Diam, arcu."))
    assert len(turned) == 1 and hit and abs(hit.x - 48) <= 3 and 135 <= hit.y <= 160
    assert asyncio.run(shapes.find(a, "Reply next to Id. Auctor.")) and len(turned) == 1  # it shows: nothing is scrolled


def test_swatches_that_stand_far_apart_are_one_board():
    """Three rows of four colours, 36 px apart: they were three rows, and "second row, second" was clicked in the third (2026-12-22)."""
    im = Image.new("RGB", (900, 600), "white")
    d = ImageDraw.Draw(im)
    for i, colour in enumerate(("#e9a8a8", "#6d6df0", "#7a3030", "#1414b8", "#e82828", "#1c1c78", "#cde9d0", "#b8d8b8", "#b0b0f8", "#5c5cc4", "#a4dca4", "#10b010")):
        d.rectangle((100 + i % 4 * 36, 100 + i // 4 * 38, 111 + i % 4 * 36, 111 + i // 4 * 38), fill=colour)
    a = np.asarray(im)
    board = [g for g in shapes.in_picture(a, 1.0, (0, 0), []) if g.rows > 1]
    assert [(g.rows, g.cols, g.missing) for g in board] == [(3, 4, set())]
    x, y = board[0].at(1, 1)
    assert abs(x - 142) <= 1 and abs(y - 144) <= 1
    words = [{"role": "text", "title": "a post", "x": 100, "y": 118, "w": 90, "h": 14}]  # then they are rows of their own
    assert not [g for g in shapes.in_picture(a, 1.0, (0, 0), words) if g.rows > 1]


def test_colours_have_names():
    for name, rgb in {"pink": (255, 192, 203), "orange": (255, 165, 0), "olive": (128, 128, 0), "purple": (128, 0, 128), "blue": (30, 60, 230), "red": (230, 30, 30),
                      "white": (252, 252, 252), "gray": (130, 130, 134), "yellow": (250, 240, 20), "black": (12, 12, 12)}.items():
        assert shapes.colour(rgb) == name
    for blue in ((30, 40, 90), (60, 90, 160), (150, 175, 230), (100, 130, 180)):
        assert "blue" in shapes.colour(blue), (blue, shapes.colour(blue))
    for green in ((40, 90, 40), (90, 160, 100), (150, 210, 150)):
        assert "green" in shapes.colour(green), (green, shapes.colour(green))


def test_swatches_are_told_with_their_colours():
    im = Image.new("RGB", (420, 420), "white")
    d = ImageDraw.Draw(im)
    for i, c in enumerate(("#808000", "#800080", "#ffa500", "#ffc0cb")):
        x, y = 40 + i % 2 * 120, 60 + i // 2 * 120
        d.rectangle((x, y, x + 90, y + 90), fill=c, outline="black", width=2)
    got = shapes.said(shapes.groups([], shapes.in_picture(np.asarray(im), 1.0, (0, 0), [])))
    assert len(got) == 1 and got[0].endswith("; colours: row 1 olive, purple; row 2 orange, pink"), got
    plain = Image.new("RGB", (420, 420), "white")
    board(ImageDraw.Draw(plain))
    assert "colours" not in "".join(shapes.said(shapes.groups([], shapes.in_picture(np.asarray(plain), 1.0, (0, 0), []))))


def test_a_close_up_of_the_page_before_does_not_hide_the_board():
    a = seen_by(page(board), [text("Pick a square", 40, 30)])
    f = a.s.ring.newest()
    f.meta["display"] = "d"
    a.s.displays, a.s.capabilities, asked = {"d": {"width_pt": 2 * W}}, {"capture.crop"}, []

    async def crop(fr, rect):
        asked.append(rect)
        return SimpleNamespace(image=page().resize((2 * W, 2 * H)), size=(2 * W, 2 * H), rect=(0, 0, 2 * W, 2 * H))

    a.s.capture_crop = crop
    assert asyncio.run(shapes.names(a, f, [text("Pick a square", 40, 30)]))[0].startswith("squares without names, 3 rows x 3 columns") and asked


def test_a_swatch_is_found_by_its_colour():
    def draw(d):
        for i, c in enumerate(("#808000", "#800080", "#ffa500", "#ffc0cb")):
            x, y = 40 + i % 2 * 120, 60 + i // 2 * 120
            d.rectangle((x, y, x + 90, y + 90), fill=c, outline="black", width=2)
    a = seen_by(page(draw), [])
    a._shapes = asyncio.run(shapes.look(a, a.s.ring.newest(), []))
    for said, at in (("orange", (85, 225)), ("the pink square", (205, 225)), ("olive colored box", (85, 105))):
        hit = asyncio.run(shapes.find(a, said))
        assert abs(hit.x - at[0]) < 5 and abs(hit.y - at[1]) < 5, said
    for said in ("blue", "orange juice", "Orange link"):
        assert asyncio.run(shapes.find(a, said)) is None
    a._shapes.cands.append(text("Orange", 300, 300))
    assert asyncio.run(shapes.find(a, "orange")) is None


def test_two_lines_of_the_page_written_as_one():
    read = "Hart @truman\nCras vivamus.\nVyky @sergio\nAuctor. Urna pellentesque.\nVyky @sergio\nIn lacus.\nSubmit"
    assert shapes.one_line("share under Vyky @sergio Auctor. Urna pellentesque.", ["other", read]) == "share under Auctor. Urna pellentesque."
    assert shapes.one_line("share icon under Hart @truman Cras vivamus.", [read]) == "share icon under Cras vivamus."
    for same in ("share under In lacus.", "share under Vyky @sergio", "Submit", "square row 1 column 2", "share under Nobody In lacus."):
        assert shapes.one_line(same, [read]) == same
    assert shapes.one_line("share under Vyky @sergio In lacus.", None).endswith("@sergio In lacus.")


def test_a_board_says_which_places_are_taken():
    def draw(d):
        board(d)
        d.line((92, 112, 118, 138), fill="black", width=4)
        d.ellipse((46, 156, 74, 184), outline="black", width=4)
    im = page(draw)
    got = shapes.said(shapes.groups([], shapes.in_picture(np.asarray(im), 1.0, (0, 0), [])))
    assert got and got[0].endswith("; not empty: row 2 column 2, row 3 column 1"), got
    assert "not empty" not in "".join(shapes.said(shapes.groups([], shapes.in_picture(np.asarray(page(board)), 1.0, (0, 0), []))))
