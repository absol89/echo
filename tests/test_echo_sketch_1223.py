"""Drawing on the screen itself (`screen.draw`), and cards that go by themselves or with the next task."""

import asyncio
import contextlib
import math


from freefall.live import owl_plan, sketch
from freefall.live.agent import old_cards_leave, rubs_out


def test_paths_curves_and_groups_become_outlines():
    a, b, c = sketch.shapes("<path d='M0 0h10v10z' fill='red'/><g transform='translate(100 0) scale(2)'><circle cx='5' cy='5' r='5' stroke='#000' fill='none' stroke-width='1'/></g>"
                            "<path d='M0 0 A 50 50 0 0 1 100 0' stroke='blue' fill='none'/>")
    assert a["parts"] == [[[[0, 0], [10, 0], [10, 10]], True]] and a["fill"] == [0xFF3B30, 1.0] and a["line"] is None
    ring = b["parts"][0][0]
    assert b["width"] == 2 and all(abs(math.hypot(x - 110, y - 10) - 10) < 0.2 for x, y in ring)
    assert min(y for _, y in c["parts"][0][0]) < -49 and c["parts"][0][0][-1] == [100, 0]


def test_a_sheet_of_its_own_size_fills_the_screen_and_junk_draws_nothing():
    s = sketch.shapes("<svg viewBox='0 0 640 360'><rect x='0' y='0' width='640' height='360'/></svg>")
    assert s[0]["parts"][0][0][2] == [1280, 720]
    assert sketch.shapes("<script>alert(1)</script><defs><circle r='5'/></defs><path d='M0 0 L'/><circle r='-3'/>") == []
    assert len(sketch.shapes("<circle cx='1' cy='1' r='1'/>" * 900)) == sketch.MAX_SHAPES


def test_the_line_is_read_however_its_quotes_came_out():
    want = "<circle cx='1' cy='2' r='3'/>"
    assert sketch.read(f'screen.draw "sun" "{want}"') == ("sun", want, False)
    assert sketch.read(f'screen.draw "sun" "{want}" keep')[2]
    assert sketch.read('screen.draw {"id":"sun","svg":"<circle cx=\\"1\\"/>"}')[:2] == ("sun", '<circle cx="1"/>')


def test_draw_requests_get_the_command_and_others_do_not():
    for ask in ("draw a cat", "Can you circle the save button", "dibuja una casa"):
        assert "screen.draw " in owl_plan.system_for(ask)
    for ask in ("open Spotify", "open Paint and draw a red square in it", "draw a cat in Paint", "dibuja una casa en Paint"):
        assert "screen.draw " not in owl_plan.system_for(ask), ask
    assert "screen.draw " in owl_plan.system_for("paint me a cat")
    assert "screen.draw " in owl_plan.system_for("add a hat", "drawing")
    lines, end, _ = owl_plan.parse("screen.draw \"cat\" \"<circle cx='1' cy='2' r='3'/>\"\ndone \"Done.\"")
    assert len(lines) == 1 and end == "done"


def make():
    from types import SimpleNamespace

    from freefall.capture.ring import Frame
    from freefall.live.agent import LiveAgent

    class S:
        cfg = SimpleNamespace(resume_after_idle_s=0.0, early_start="off", stt_early="off")
        ring = SimpleNamespace(newest=lambda: Frame(b"\xff\xd8\xff\xd9", 1280, 720, 1.0, seq=1), seq=1, changes=1)

        def __init__(self):
            self.t, self.sent = 10.0, []
            self.clock = SimpleNamespace(now=lambda: self.t)

        async def emit(self, kind, **data):
            self.sent.append(data)

    s = S()
    a = LiveAgent(s, SimpleNamespace(max_fps=1.0), resolver=None, decider=None)
    a.job_t = 9.0
    return s, a


NOTE = 'note.show {"id":"tips","text":"Fresh beans"}'
SUN = "screen.draw \"sun\" \"<circle cx='640' cy='300' r='90' fill='gold'/>\""


def test_a_drawing_goes_to_the_screen_and_is_told_to_the_planner():
    async def run():
        s, a = make()
        out = await a._run_plan_lines([SUN])
        assert out["ok"] and not out.get("replan") and s.sent[-1]["shape"] == "sketch" and s.sent[-1]["ttl_ms"] == 180_000
        assert "a drawing: <circle" in a._format_active_notes()
        out = await a._run_plan_lines(['screen.draw "x" "a cat"'])
        assert out["replan"] and "SVG" in out["replan_note"]
        assert "password" in (await a._run_plan_lines(["screen.draw \"p\" \"<text x='1' y='1'>Enter your password</text>\""]))["replan_note"]

    asyncio.run(run())


def test_the_next_task_takes_old_cards_away_but_not_when_it_is_about_them():
    async def run():
        s, a = make()
        await a._run_plan_lines([NOTE, SUN])
        assert 40_000 < next(d for d in s.sent if d["shape"] == "note")["ttl_ms"] < 60_000
        a.job_t, s.t = 20.0, 21.0  # "add a hat"
        await old_cards_leave(a, ["screen.draw \"hat\" \"<path d='M0 0h9'/>\""])
        await old_cards_leave(a, ['click @"Save"'])
        assert set(a._screen_notes) == {"tips", "sun"}
        a.job_t, s.t = 30.0, 31.0  # another task
        await old_cards_leave(a, ["read"])
        assert len(a._screen_notes) == 2
        await old_cards_leave(a, ['open "Spotify"'])
        assert not a._screen_notes and [d["params"]["id"] for d in s.sent[-2:]] == ["tips", "sun"]

    asyncio.run(run())


def test_what_the_user_wants_to_keep_stays():
    async def run():
        s, a = make()
        await a._run_plan_lines(['note.show {"id":"list","text":"Milk","minutes":60}', SUN + " keep"])
        a.job_t, s.t = 20.0, 21.0
        await old_cards_leave(a, ['open "Spotify"'])
        assert set(a._screen_notes) == {"list", "sun"}

    asyncio.run(run())


def test_clear_it_right_after_a_drawing_means_the_drawing():
    """The planner took "clear it" for the document (ctrl+a, delete) and "close it" for the app (alt+f4)."""
    async def run():
        s, a = make()
        assert rubs_out(a, "clear it") == []  # nothing there: the planner's
        await a._run_plan_lines([SUN, NOTE])
        for said in ("clear it", "Close it.", "close that", "Okay, can you remove it please?", "get rid of the drawing", "take it away", "clear", "bórralo", "quita el dibujo", "ciérralo", "erase that from the screen"):
            assert len(rubs_out(a, said)) == 2, said
        for said in ("close Spotify", "close the tab", "clear the cart", "delete the file", "close it and open Spotify", "clear everything", "delete the text", "remove the last line", "close all windows"):
            assert rubs_out(a, said) == [], said
        assert "never the document" in a._format_active_notes()
        out = await a._run_plan_lines(rubs_out(a, "clear it"))
        assert out["ok"] and not a._screen_notes and rubs_out(a, "clear it") == []

    asyncio.run(run())


def test_close_it_means_the_app_again_once_another_task_ran():
    async def run():
        s, a = make()
        await a._run_plan_lines([SUN + " keep"])
        a.job_t, s.t = 20.0, 21.0
        await old_cards_leave(a, ['open "Spotify"'])
        assert "sun" in a._screen_notes and rubs_out(a, "close it") == [] and "never the document" not in a._format_active_notes()

    asyncio.run(run())


def test_a_whole_request_to_clear_ends_without_the_planner():
    async def run():
        s, a = make()
        await a._run_plan_lines([SUN])
        a.operator, a._resume_context, s.live_turn = "owl:x", None, lambda: contextlib.nullcontext(True)
        out = await a.tool_operate("clear it")
        assert out["ok"] and out["summary"] == "Done." and not a._screen_notes and s.sent[-1]["shape"] == "note_hide"

    asyncio.run(run())
