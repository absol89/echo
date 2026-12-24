"""Echo: a step that achieved nothing is known as one, and is not done again in other words (2026-12-22).

From two recordings: a noughts and crosses page with a running timer, where dead clicks were told as `ok New on screen:
"45 / 65sec"` and other words led to the same pixel; and ten drags that began beside the thing to turn, all told as "ok".
The pages here are drawn: same places, same numbers."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from freefall.live import agent as live_agent
from freefall.live.progress import Progress, keeps_time, landed
from freefall.types import Frame
from test_live_plan_recovery import _make_agent, _ScriptedCloud

W, H = 1280, 720


def shot(t, seq=0, *, timer=None, marks=(), boxes=(), big=14):
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    if timer is not None:
        d.text((586, 258), f"{timer} / 65sec", fill="black", font_size=big)
    for x, y in marks:
        d.line((x - 16, y - 16, x + 16, y + 16), fill="black", width=4)
    for b in boxes:
        d.rectangle(b, fill="black")
    out = BytesIO()
    im.save(out, "JPEG", quality=85)
    return Frame(out.getvalue(), W, H, t, seq=seq, meta={"settled": True})


def el(role, title, x, y, w=40, h=40):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h}


def timer(n):
    return el("text", f"{n} / 65sec", 585, 258, 66, 16)


# ------------------------------------------------------------------ what changes by itself


def ticking(p, start=0.0, n=65, seconds=4, page="Game", **more):
    p.watch([shot(start + i, int(start) + i + 1, timer=n - i, **more) for i in range(seconds)], start + seconds, page)
    return n - seconds + 1


def test_a_timer_is_no_sign_that_a_click_worked():
    p = Progress()
    n = ticking(p, big=60)
    before, after = shot(4, 9, timer=n, big=60), shot(5, 10, timer=n - 1, big=60)
    assert live_agent.pointer_effect(before, after, 391, 278)["changed"]  # what was believed until now
    assert p.ran('click @"top-right cell"', "click 391 278", before, after, {"changed": True, "near_point": False}) == "by itself"
    # The same tick, and a mark where it was clicked, or a page that changed somewhere else: a real effect.
    for real in (dict(marks=[(391, 278)]), dict(boxes=[(900, 500, 1000, 600)])):
        after = shot(5, 10, timer=n - 1, big=60, **real)
        assert p.ran('click @"x"', "click 391 278", before, after, live_agent.pointer_effect(before, after, 391, 278)) == "moved"


def test_a_click_beside_the_timer_is_never_called_dead():
    p = Progress()
    n = ticking(p)
    before, after = shot(4, 9, timer=n), shot(5, 10, timer=n - 1)
    assert p.ran('click @"Pause"', "click 660 265", before, after, {"changed": True, "near_point": True}) == "moved"


def test_a_page_that_was_loading_and_stopped_does_not_hide_a_result():
    p = Progress()
    boxes = [(300, 100 + 40 * i, 900, 130 + 40 * i) for i in range(3)]
    p.watch([shot(0.1 * i, i + 1, boxes=boxes[:i] + ([(300, 400, 900, 400 + 9 * i)] if i else [])) for i in range(4)], 4.0, "Shop")
    before = shot(4, 9, boxes=boxes)
    after = shot(5, 10, boxes=[(300, 400, 900, 600)])
    assert p.ran('click @"Next"', "click 1200 650", before, after, {"changed": True, "near_point": False}) == "moved"


def test_a_page_that_shows_each_result_late_does_not_hide_the_next_one():
    p, month = Progress(), lambda i: [(300, 200, 500 + 60 * i, 400)]
    for i in range(4):  # each result came a second after its click, while the planner was thinking
        p.watch([shot(5 * i, 2 * i + 1, boxes=month(i)), shot(5 * i + 1, 2 * i + 2, boxes=month(i + 1))], 5 * i + 3, "Calendar")
    before, after = shot(30, 90, boxes=month(4)), shot(31, 91, boxes=month(5))
    assert p.ran('click @"Next"', "click 1200 650", before, after, {"changed": True, "near_point": False}) == "moved"


def test_a_change_once_is_not_enough_and_another_page_starts_anew():
    p = Progress()
    p.watch([shot(0, 1, timer=65), shot(1, 2, timer=64)], 1.5, "A")
    assert not p._going()
    ticking(p, 10)
    assert p._going()
    p.watch([shot(20, 30, timer=50)], 21, "B")
    assert not p._going()


def test_nothing_is_compared_on_a_screen_that_stands_still(monkeypatch):
    p = Progress()
    monkeypatch.setattr(Progress, "_look", lambda *a: pytest.fail("a picture was opened"))
    same = shot(0, 1)
    p.watch([same, Frame(same.jpeg, W, H, 1.0, seq=2)], 3, "A")
    p.ran('click @"Save"', "click 100 100", same, shot(4, 5, marks=[(100, 100)]), {"changed": True, "near_point": True})


@pytest.mark.parametrize("old, new, seconds, clock", [
    ("60 / 65sec", "56 / 65sec", 4.5, True), ("56 / 65sec", "50 / 65sec", 5.3, True), ("45 / 65sec", "38 / 65sec", 6.1, True),
    ("Time 01:58", "Time 02:03", 5, True),
    ("1 contacts saved.", "2 contacts saved.", 1.2, False),  # one more is no clock
    ("Cart (2)", "Cart (12)", 4, False), ("Page 3 of 9", "Page 4 of 9", 3, False), ("Saved", "Saved", 3, False)])
def test_a_number_that_keeps_time(old, new, seconds, clock):
    assert keeps_time(old, new, seconds) is clock


def test_only_the_timer_is_taken_out_of_what_is_new():
    p, was = Progress(), [timer(60), el("text", "0 in the cart", 100, 100)]
    now = [timer(56), el("text", "1 in the cart", 100, 100), el("text", "Saved", 5, 5)]
    assert p.by_itself(["56 / 65sec", "1 in the cart", "Saved"], was, now, 4.4) == {"56 / 65sec"}
    # It is known now, so one tick is enough; but set back to the start is what "Reset" was pressed for.
    assert p.by_itself(["55 / 65sec"], [timer(56)], [timer(55)], 0.6) == {"55 / 65sec"}
    assert p.by_itself(["65 / 65sec"], [timer(30)], [timer(65)], 3) == set()


# ------------------------------------------------------------------ where it landed


def test_landed_says_what_is_there():
    cands = [el("document", "Game", 354, 197, 450, 300), el("image", "ttt-0", 366, 259), el("image", "ttt-4", 411, 304)]
    assert landed(cands, 391, 278, W, H) == 'on image "ttt-0"'
    assert landed(cands, 413, 350, W, H) == 'just below image "ttt-4"'
    assert landed(cands, 900, 600, W, H) == "" == landed(None, 1, 1, W, H)


# ------------------------------------------------------------------ circles


def click(p, asked, x, y, effect, step=True, **pics):
    if step:
        p.next_step()
    changed = {"dead": False, "moved": True}[effect]
    p.ran(f'click @"{asked}"', f"click {x} {y}", pics.get("before") or shot(0), pics.get("after"), {"changed": changed, "near_point": changed})


def test_other_words_for_the_same_place_are_the_same_try():
    p, cands = Progress(), [el("image", "ttt-0", 366, 259)]
    click(p, "top-middle cell of the board", 391, 278, "dead")
    assert p.note(cands, shot(0)) == ' It landed on image "ttt-0".'
    assert not p.used_up() and not p.harder()
    click(p, "top-right cell of the board", 393, 276, "dead")
    p.note(cands, shot(0))
    said = p.used_up()
    assert '2 tries at one place: "top-middle cell of the board" and "top-right cell of the board" landed on image "ttt-0"' in said
    assert len(said) < 330 and p.harder() and not p.harder()
    click(p, "next", 700, 300, "moved")
    assert not p.used_up()


def test_two_dead_clicks_at_two_places_are_told_with_both():
    p = Progress()
    click(p, "ttt-2", 413, 343, "dead")
    click(p, "ttt-2 image", 647, 365, "dead")
    assert p.used_up().startswith('2 tries in a row: "ttt-2"; "ttt-2 image"')


def test_the_note_ends_when_the_planner_does_something_else():
    p = Progress()
    click(p, "a", 10, 10, "dead")
    click(p, "a", 10, 10, "dead")
    assert p.used_up()
    for _ in range(3):
        p.next_step()
        p.ran("press down", "press down", None, None, None)
    assert not p.used_up()


def test_next_month_five_times_is_no_circle():
    p, pics = Progress(), [shot(i, boxes=[(500, 200, 540 + 30 * i, 260)]) for i in range(6)]
    for i in range(5):
        click(p, "Next month", 900, 200, "moved", before=pics[i], after=pics[i + 1])
        assert p.moved() and not p.used_up()
        p.next_step()
        assert p.may_repeat(['click @"Next month"'])
        assert not p.may_repeat(['click @"Previous month"'])
    # "the blue button" was the Send button: known by what is there, and what has no name is not pressed twice.
    once = lambda t: "Send" in t  # noqa: E731
    for cands, may in (([el("button", "Send", 880, 180)], False), ([el("button", "More", 880, 180)], True), ([], False)):
        p.ran('click @"the blue button"', "click 900 200", pics[0], pics[1], {"changed": True, "near_point": True}, True)
        p.note(cands, pics[0])
        p.next_step()
        assert p.may_repeat(['click @"the blue button"'], once) is may


def test_a_switch_pressed_back_and_a_round_of_two_are_circles():
    p, a, b = Progress(), shot(0), shot(1, boxes=[(500, 200, 700, 400)])
    click(p, "Menu", 900, 200, "moved", before=a, after=b)
    p.next_step()
    assert p.may_repeat(['click @"Menu"'])
    p.step -= 1
    click(p, "Menu", 900, 200, "moved", before=b, after=a)
    assert "as it was before" in p.used_up()
    p.next_step()
    assert not p.may_repeat(['click @"Menu"'])
    p = Progress()
    for _ in range(2):
        click(p, "Open", 100, 200, "moved", before=a, after=b)
        assert not p.used_up()
        click(p, "Back", 40, 40, "moved", before=b, after=a)
    assert '"Open", "Back" ran twice' in p.used_up()
    # Another row each time is work, not a circle.
    p = Progress()
    for y in (200, 240, 280, 320):
        click(p, f"Row {y}", 100, y, "moved", before=a, after=b)
        click(p, "Back", 40, 40, "moved", before=b, after=a)
        assert not p.used_up()


def test_a_drag_that_began_beside_the_thing_says_so():
    p, cands = Progress(), [el("image", "click-canvas", 519, 197, 160, 210), el("text", "6", 410, 270), el("text", "4", 400, 320)]
    p.next_step()
    before, after = shot(0), shot(1, boxes=[(390, 260, 470, 360)])
    p.ran('drag @"click-canvas" @"Last reward:"', "drag 599 302 620 390", before, after, {"changed": True, "near_point": False})
    assert p.note(cands, before) == ' Nothing changed where it began (on image "click-canvas"); what changed is around "6", "4".'
    p.next_step()
    p.ran('drag @"6" @"Submit"', "drag 430 290 435 390", before, after, {"changed": True, "near_point": True})
    assert p.note(cands, before) == ' What changed is around "6", "4".'
    p.next_step()
    p.ran('drag @"click-canvas" @"x"', "drag 599 302 620 390", before, before, {"changed": False, "near_point": False})
    assert p.note(cands, before) == ' It began on image "click-canvas".'


# ------------------------------------------------------------------ the recorded game, through the planner's loop


class Clock:
    t = 100.0

    def now(self):
        return self.t


CELLS = {(c, r): (387 + 45 * c, 279 + 45 * r) for c in range(3) for r in range(3)}


def game(monkeypatch, replies, finds, *, counts=True):
    """Noughts and crosses with a timer. `finds`: words -> where the click model puts them. Returns (prompts, clicks sent, thinking)."""
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    clock, sent, marks, thought = Clock(), [], [], []
    left = lambda: int(165 - clock.t) if counts else None  # noqa: E731

    def push():
        ring.push(shot(clock.t, timer=left(), marks=[CELLS[c] for c in marks]))

    async def live_act(lines):
        sent.append(lines[0])
        if lines[0].startswith("click"):
            x, y = map(int, lines[0].split()[1:3])
            cell = next((c for c, (cx, cy) in CELLS.items() if abs(cx - x) <= 20 and abs(cy - y) <= 20), None)
            if cell and cell not in marks:
                marks.append(cell)
        clock.t += 0.3
        push()
        return [f"{lines[0]} (ok)"]

    agent, session, ring = _make_agent(live_act)
    session.clock = clock

    async def ax_query():
        return [el("document", "Game", 354, 197, 450, 300), *([timer(left())] if counts else []),
                *(el("image", f"ttt-{c + 3 * r}", CELLS[c, r][0] - 21, CELLS[c, r][1] - 20, 42, 41) for c, r in marks)]

    class Finder:
        name = "stub"

        async def locate(self, target, frame):
            return finds[target]

    class Slow(_ScriptedCloud):
        async def stream(self, *a, thinking=None, **k):
            thought.append(thinking)
            for _ in range(4):
                clock.t += 1
                push()
            async for x in super().stream(*a, **k):
                yield x

    agent.resolver.ax_query, agent.resolver.grounder = ax_query, Finder()
    session.state.update(front_program="chrome.exe", front_title="Game - Google Chrome")
    monkeypatch.setattr(live_agent, "_window_title", lambda: "Game - Google Chrome")
    push()
    cloud = Slow(replies)
    agent._plan_cloud_provider = lambda: cloud
    agent.request_text, agent.job_t = "win the game", 1.0
    asyncio.run(agent.tool_operate("win the game"))
    return cloud.prompts, [s for s in sent if s.startswith("click")], thought


RECORDED = {"center cell of the board": (424, 307), "top-left cell of the board": (402, 280), "top-middle cell of the board": (391, 278),
            "top-right cell of the board": (391, 278), "empty cell at the top right corner of the board": (422, 280)}


def test_the_recorded_game(monkeypatch):
    prompts, sent, thought = game(monkeypatch, [*(f'click @"{w}"' for w in RECORDED), 'done "Played"'], RECORDED)
    assert not any('New on screen: "' in x for x in prompts)
    assert 'It landed on image "ttt-4"' in prompts[1]
    assert 'changed nothing on screen' in prompts[3] and 'It landed on image "ttt-0".' in prompts[3] and "2 tries" not in prompts[3]
    # Other words, the same pixel: it is not clicked again, and the planner hears why, once, and thinks more in that step.
    assert sent.count("click 391 278") == 1
    assert 'the place "top-middle cell of the board" landed' in prompts[4] and "2 tries at one place" in prompts[4]
    assert thought[:4].count("medium") == 0 and thought[4] == "medium" and thought[5] != "medium"
    # A click that did work, on another place than the one named.
    assert 'It landed on image "ttt-1": is that the place you meant?' in prompts[5] and "tries" not in prompts[5]
    assert "click its X or Close" not in "".join(prompts)


def test_without_a_timer_the_same_clicks_read_the_same(monkeypatch):
    prompts, sent, _ = game(monkeypatch, ['click @"top-left cell of the board"', 'click @"top-middle cell of the board"',
                                          'click @"top-middle cell of the board"', 'done "x"'], RECORDED, counts=False)
    assert "But this changed nothing on screen" in prompts[2] and "they already ran and changed nothing" in prompts[3]
    assert "2 tries at one place" in prompts[3] and len(sent) == 2


def test_a_form_that_is_empty_again_after_each_save_is_no_circle():
    p, empty = Progress(), shot(0)
    for i in range(3):
        click(p, "Store", 900, 600, "moved", before=shot(1, boxes=[(100, 100, 300 + 40 * i, 130)]), after=empty)
        assert not p.used_up()
    for _ in range(3):  # and one that another check saw being saved
        click(p, "Store", 900, 600, "moved", before=empty, after=empty)
        p.it_worked()
        assert not p.used_up()


def test_next_month_can_be_pressed_step_after_step(monkeypatch):
    from test_echo_true_results_1222 import box, play

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    pages = {"Calendar": [box("button", "Next month", 200), box("button", "Send", 300)]}
    out, prompts, sent = play(monkeypatch, ['click @"Next month"'] * 5 + ['done "June"'], pages, "Calendar", on_line=lambda *_: None)
    assert out["ok"] and len(sent) == 5 and "again" not in prompts[-1].split("Done so far:")[1]
    # What must happen once is still not done twice, whatever moved on the screen.
    _, prompts, sent = play(monkeypatch, ['click @"Send"', 'click @"Send"', 'done "Sent"'], pages, "Calendar", on_line=lambda *_: None)
    assert len(sent) == 1 and "(same lines again)" in prompts[2]
