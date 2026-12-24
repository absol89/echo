"""Echo: a scroll over a spot that does not scroll goes to the part that does, once, or says that there is none.

A list on the left with a fixed text above it: "scroll down 5" went to the middle of the window, beside the list, and
moved nothing, eight times until the time was up (2026-12-22)."""

import asyncio
from dataclasses import replace
from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live import pageact
from freefall.live.agent import LiveAgent, dead_click_note
from freefall.live.local import LocalLiveBackend
from freefall.live.pageact import Area, which
from freefall.live.resolve import Resolver
from freefall.types import Frame

W, H = 640, 360
META = {"settled": True, "display": 1, "scale": 0.5, "window": "77:5:1:[0, 0, 1280, 720]"}
LIST = Area(20, 100, 200, 200, False, 900, 1000)  # beside the middle of the window
PAGE = Area(0, 40, 640, 320, True, 500, 800)


def shot(t, box=None):
    im = Image.new("RGB", (W, H), "white")
    if box:
        ImageDraw.Draw(im).rectangle(box, fill="black")
    buf = BytesIO()
    im.save(buf, "JPEG")
    return Frame(buf.getvalue(), W, H, t, meta=dict(META))


def said(*areas):
    """As pageact.ps1 answers."""
    out = ["ok"]
    for p in areas:
        x0, y0, x1, y1 = (round(v * 10000 / of) for v, of in ((p.x, W), (p.y, H), (p.x + p.w, W), (p.y + p.h, H)))
        out.append(f"{x0} {y0} {x1} {y1} {int(p.page)} {p.left} {p.whole}" + (f" {p.notches}" if p.notches else ""))
    return out


def play(monkeypatch, *lines, areas=(LIST,), moves=LIST, small=None, cands=()):
    """Scrolls in a made-up window where only `moves` moves. (lines sent, results, the agent, what was asked)."""
    asked = []

    async def ask(job, seconds):
        asked.append(job)
        return None if areas is None else said(*areas) if job["do"] == "areas" else ["no", "missing"]

    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(pageact, "on", lambda: True)

    async def go():
        ring, sent = FrameRing(), []
        ring.push(shot(1.0))

        async def live_act(todo):
            if hasattr(todo, "check") and (problem := await todo.check()):
                return [problem]
            sent.append(todo[0])
            x, y = map(int, todo[0].split()[1:3])
            n = len(sent)
            hit = moves is not None and moves.holds((x, y))
            ring.push(shot(n + 1.0, (small or (30, 110 + n, 200, 250 + n)) if hit else None))
            return [f"{todo[0]} (ok)"]

        async def ax_query():
            return [dict(c) for c in cands]

        async def emit(*a, **k):
            pass

        s = SimpleNamespace(
            ring=ring, clock=SessionClock(), state={"front_program": "app.exe", "front_title": "Members"}, capabilities={"settled"},
            cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"), emit=emit, held=set(),
            displays={1: {"origin": [0, 0], "width_pt": 1280, "height_pt": 720}}, live_turn=lambda: nullcontext(True), live_act=live_act)
        a = LiveAgent(s, LocalLiveBackend("owl"), Resolver(ax_query, None, ring.newest, ring=ring), None)
        return sent, [await a._run_lines((ln,)) for ln in lines], a

    return (*asyncio.run(go()), asked)


def test_a_scroll_beside_the_list_moves_the_list_in_the_same_step(monkeypatch):
    sent, (out,), a, _ = play(monkeypatch, "scroll down 5")
    assert sent == ["scroll 320 180 0 600", "scroll 120 200 0 600"]
    assert out["ok"] and "dead" not in out and "feedback" not in out and a._uncertain_input is None
    assert a._as_asked(["scroll down 5"]) == ["scroll down 5 (nothing moved at that spot: scrolled the part at the left instead)"]
    assert a._as_asked(out["done"])[0].startswith("scroll down 5 (ok, nothing moved at that spot")


def test_a_text_outside_the_list_scrolls_the_list_too(monkeypatch):
    fixed = {"role": "text", "title": "Members of the club", "x": 30, "y": 50, "w": 100, "h": 20}
    sent, (out,), a, _ = play(monkeypatch, 'scroll @"Members of the club" down 5', cands=[fixed])
    assert sent == ["scroll 80 60 0 600", "scroll 120 200 0 600"] and "dead" not in out
    assert len(a._clicked) == 1 and "instead" in a._clicked[0]


def test_the_next_scroll_goes_there_at_once(monkeypatch):
    sent, _, a, _ = play(monkeypatch, "scroll down 5", "scroll down 5")
    assert sent[2:] == ["scroll 120 200 0 600"]


def test_a_scroll_that_works_asks_only_how_high_the_part_is(monkeypatch):
    sent, _, _, asked = play(monkeypatch, "scroll down 5", moves=PAGE)
    assert len(sent) == 1 and not asked  # not a page: a turn of the wheel is something else there
    monkeypatch.setattr(LiveAgent, "_app", lambda self: "chrome")
    sent, (out,), a, asked = play(monkeypatch, "scroll down 5", moves=PAGE)
    assert len(sent) == 1 and len(asked) == 1 and "dead" not in out and a._scrolled[1:] == (320, 180)
    sent, _, _, asked = play(monkeypatch, "scroll down 1", moves=PAGE)
    assert len(sent) == 1 and not asked


def test_a_scroll_goes_no_further_than_what_is_shown_at_once(monkeypatch):
    """Five turns in a small box of posts went past three of them (2026-12-23)."""
    monkeypatch.setattr(LiveAgent, "_app", lambda self: "chrome")
    small, page = replace(LIST, notches=3.6), replace(PAGE, notches=7.0)
    row = {"role": "text", "title": "Quis. Sem.", "x": 30, "y": 150, "w": 100, "h": 20}
    for said_, areas_, sent_ in (('scroll @"Quis. Sem." down 5', (page, small), "scroll 80 160 0 360"), ('scroll @"Quis. Sem." up 5', (page, small), "scroll 80 160 0 -360"),
                                 ('scroll @"Quis. Sem." down 2', (page, small), "scroll 80 160 0 240"), ('scroll @"Quis. Sem." down 30', (page, small), "scroll 80 160 0 3600"),
                                 ('scroll @"Quis. Sem." down 5', None, "scroll 80 160 0 600"), ("scroll down 10", (page,), "scroll 320 180 0 720")):
        assert play(monkeypatch, said_, areas=areas_, moves=PAGE, cands=[row] if "@" in said_ else ())[0][0] == sent_, said_


@pytest.mark.parametrize("areas, words", [
    ((Area(20, 100, 200, 200, False, 0, 1000),), "already at the end"),
    ((), "nothing moved at that spot"),
])
def test_when_nothing_can_move_it_says_so_and_sends_nothing_more(monkeypatch, areas, words):
    sent, (out,), a, _ = play(monkeypatch, "scroll down 5", areas=areas, moves=None)
    assert len(sent) == 1 and out["dead"] == ["scroll down 5"]
    assert words in dead_click_note(out["dead"], a._scroll_why)


def test_a_list_at_its_end_is_not_swapped_for_another_one(monkeypatch):
    ended = Area(300, 100, 200, 200, False, 0, 700)
    sent, (out,), a, _ = play(monkeypatch, "scroll down 5", areas=(ended, LIST), moves=LIST)
    assert len(sent) == 1 and out["dead"]
    assert "already at the end" in a._scroll_why and "The part at the left can still scroll down" in a._scroll_why


def test_it_is_scrolled_once_more_at_most(monkeypatch):
    sent, (out,), a, _ = play(monkeypatch, "scroll down 5", moves=None)
    assert len(sent) == 2 and out["dead"] == ["scroll down 5"] and a._uncertain_input == sent[0]
    assert "Name an item INSIDE" in dead_click_note(out["dead"], a._scroll_why)


def test_no_answer_from_the_window_leaves_it_as_it_was(monkeypatch):
    sent, (out,), a, _ = play(monkeypatch, "scroll down 5", areas=None)
    assert len(sent) == 1 and out["dead"] and a._scroll_why == ""


def test_a_spot_that_echo_itself_chose_is_left_alone(monkeypatch):
    """A calendar is scrolled by its ref, and its own code sees whether it moved."""
    monkeypatch.setattr(pageact, "on", lambda: True)
    monkeypatch.setattr(pageact, "areas", lambda *a: pytest.fail("asked"))
    dead = {"changed": False}
    a = SimpleNamespace()
    for line in ("scroll @t3 0 360", "scroll 320 180 0 360"):
        assert asyncio.run(pageact.scroll_that_moves(a, line, "scroll 320 180 0 360", None, dead, "")) == ("scroll 320 180 0 360", dead)


def test_a_small_list_that_did_move_is_not_scrolled_twice(monkeypatch):
    tiny = Area(300, 170, 40, 24, False, 300, 600)
    sent, (out,), _, _ = play(monkeypatch, "scroll down 5", areas=(tiny,), moves=tiny, small=(316, 172, 319, 190))
    assert len(sent) == 1 and "dead" not in out


def test_which_part_is_taken():
    a, b = LIST, Area(420, 100, 150, 100, False, 300, 400)
    at = (320, 180)
    assert which([a, b], at) == (a, "")  # the biggest
    assert which([a, b], at, worked=(450, 150)) == (b, "")  # where it worked last
    assert which([PAGE, b], at) == (b, "")  # the page under the spot did not move
    assert which([PAGE], (10, 50)) == (PAGE, "")  # but its middle may
    assert which([PAGE], PAGE.middle) == (None, "")
    assert which([a, b], (30, 110)) == (a, "")  # over the list itself, on a spot that keeps the wheel
    barely = Area(0, 0, 640, 360, True, 0, 12)  # a page that is a few pixels too high is not what was meant
    assert which([barely, a], at) == (a, "")
    assert which([barely], at) == (None, "end") and which([], at) == (None, "nothing")


def test_a_list_is_known_by_the_buttons_that_come_again():
    """Chrome does not tell that a list inside a page scrolls (2026-12-23)."""
    frame = SimpleNamespace(width=W, height=H)
    cands = [{"title": "Reply", "x": 40, "y": y, "w": 20, "h": 20} for y in (110, 170, 230)] + [{"title": "Submit", "x": 400, "y": 300, "w": 60, "h": 20}]
    assert pageact.list_spot(cands, (320, 180), frame) == (50, 180)
    assert pageact.list_spot(cands, (50, 180), frame) is None
    assert pageact.list_spot(cands[-1:], (320, 180), frame) is None
