"""next click @"...": clicks what the click before brings up, and nothing else."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.live import controls, forms, nextup, owl_plan


def at(role, x, y, title="", w=40, **k):
    return {"role": role, "x": x, "y": y, "w": w, "h": 20, "title": title, **k}


QUESTION = at("text", 10, 10, 'Click on the item labeled "7".')
PLUS = at("button", 50, 50, "+")


@pytest.fixture
def run(monkeypatch):
    def go(line, before, *tables):
        looks, pressed = iter(tables), []
        last = [tables[-1]]

        async def look(a):
            last[0] = next(looks, last[0])
            return last[0]

        async def press(a, el, words=""):
            pressed.append(el)
            return True

        monkeypatch.setattr(forms, "look", look)
        monkeypatch.setattr(controls, "press", press)
        monkeypatch.setattr(nextup, "WAIT_S", 0.9)
        monkeypatch.setattr(nextup, "STILL_S", 0.5)
        out = asyncio.run(nextup.click(SimpleNamespace(_was_there=tuple(before), steer_notes=[]), line))
        return pressed, out
    return go


def test_the_item_that_comes_up(run):
    seven = at("text", 90, 40, "7")
    pressed, out = run('next click @"7"', [QUESTION, PLUS], [QUESTION, PLUS], [QUESTION, PLUS, at("text", 70, 45, "7")], [QUESTION, PLUS, seven], [QUESTION, PLUS, seven])
    assert pressed == [seven] and not out.get("replan")  # and only once it stood still


def test_new_goes_before_old(run):
    old, new = at("link", 10, 300, "Reply"), at("button", 200, 80, "Reply")
    assert run('next click @"Reply"', [old], [old, new], [old, new])[0] == [new]
    assert run('next click @"Reply button"', [old], [old, new], [old, new])[0] == [new]


def test_the_words_on_a_button_are_the_button(run):
    b, t = at("button", 200, 80, "Reply"), at("text", 210, 82, "Reply")
    assert run('next click @"Reply"', [], [t, b], [t, b])[0] == [b]


@pytest.mark.parametrize("after", [
    [PLUS, at("text", 5, 200, "something else")],                          # it did not come
    [at("button", 200, 80, "7"), at("button", 200, 180, "7")],             # two of them
    [at("text", 200, 80, "17"), at("text", 200, 180, "Item 7 of 9")],      # only alike
])
def test_no_click_on_a_guess(run, after):
    pressed, out = run('next click @"7"', [QUESTION, PLUS], after)
    assert not pressed and out["replan"] and "not clicked" in out["done"][0]


def test_sending_and_paying_wait_for_a_look(run):
    for name in ("Send", "Delete", "Buy now"):
        assert not run(f'next click @"{name}"', [], [at("button", 1, 1, name)], [at("button", 1, 1, name)])[0]


def test_the_planner_can_write_it():
    lines, _, _ = owl_plan.parse('click @"+"\nnext click @"7"\ndone')
    assert lines == ['click @"+"', 'next click @"7"']
    assert owl_plan.parse("next, I will click it")[0] == []


ASK = [at("text", 10, 10, 'Click on the item labeled "', w=200), at("text", 210, 10, "7", w=8), at("text", 218, 10, '".', w=6)]


def test_wait_for_and_click_is_the_same_and_never_takes_the_question(run):
    closed, open_ = at("text", 100, 100, "7", w=8), at("text", 140, 90, "7", w=8)
    a = SimpleNamespace(_awaited="")
    nextup.waited(a, 'wait for "7" 3')
    assert nextup.is_next(a, 'click @"7"') and not nextup.is_next(a, 'click @"8"') and nextup.is_next(a, 'next click @"8"')
    for before in ([*ASK, PLUS], [*ASK, PLUS, closed]):  # the menu's items can be in the list while it is closed
        now = [*ASK, PLUS, open_]
        assert run('click @"7"', before, before, now, now, now)[0] == [open_]
        assert run('next click @"7"', before, before, now, now, now)[0] == [open_]
    assert run('next click @"7"', [*ASK, PLUS], [*ASK, PLUS])[0] == []


def test_what_stood_there_is_not_clicked_before_the_screen_changed(run):
    there = [PLUS, at("text", 100, 100, "7")]
    assert run('next click @"7"', there, there)[0] == []           # the click before did nothing
    assert run('click @"7"', there, there)[0] in ([], [there[1]])


def test_the_part_that_changed():
    import io

    from PIL import Image, ImageDraw

    from freefall.types import Frame

    def frame(*boxes):
        im = Image.new("RGB", (1280, 720), "white")
        for b in boxes:
            ImageDraw.Draw(im).rectangle(b, fill="black")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return Frame(out.getvalue(), 1280, 720, 0.0)

    menu = [(400, 200 + 30 * i, 520, 212 + 30 * i) for i in range(5)]
    x0, y0, x1, y1 = nextup.new_part(frame(), frame(*menu, (1200, 700, 1215, 708)))  # and the clock
    assert 370 <= x0 <= 400 and 170 <= y0 <= 200 and 520 <= x1 <= 550 and 332 <= y1 <= 362
    assert nextup.new_part(frame(), frame()) is None and nextup.new_part(None, frame()) is None


def test_an_icon_is_looked_for_only_where_the_screen_changed(run, monkeypatch):
    asked = []

    async def by_sight(a, words):
        asked.append(words)
        return {"x": 1, "y": 1, "w": 2, "h": 2, "via": "grounder:x"}

    monkeypatch.setattr(nextup, "_by_sight", by_sight)
    after = [PLUS, at("text", 5, 200, "something new")]
    monkeypatch.setattr(nextup, "STILL_S", 0.5)
    pressed, _ = run('next click @"heart icon"', [PLUS], after)
    assert asked == ["heart icon"] and len(pressed) == 1
    assert not run('next click @"Reply"', [PLUS], after)[0] and asked == ["heart icon"]  # a name is not guessed at
    assert not run('next click @"heart icon"', [PLUS], [PLUS])[0]  # nothing came up


def test_a_thing_that_flies_in_is_clicked_where_it_lands(run):
    """The items of a pie menu are listed in its middle while it is closed; the list tells of the flight in jumps."""
    def s(x):
        return [PLUS, at("text", x, 300, "S", w=8)]

    a, b, land = s(430), s(434), s(500)
    pressed, _ = run('next click @"S"', a, b, b, b, land, land, land, land, land, land, land, land, land)
    assert pressed == [land[1]]


def test_an_old_mail_by_that_name_is_not_what_was_waited_for(run):
    """`wait for "Othilie"`, `click @"Othilie"`: a mail by Othilie was in the list all along and was opened (2026-12-22)."""
    old = at("text", 370, 319, "Othilie")
    changed = [PLUS, old, at("text", 5, 200, "something else")]
    assert run('click @"Othilie"', [PLUS, old], changed)[0] == []
    new = at("text", 370, 240, "Othilie")
    assert run('click @"Othilie"', [PLUS, old], [*changed, new])[0] == [new]


def test_forward_in_a_mail_is_not_the_browsers_arrow(run):
    page = {"role": "document", "title": "Mail", "x": 350, "y": 190, "w": 450, "h": 300}
    arrow = at("button", 383, 150, "Forward")
    mail, new = at("text", 380, 280, "Deloria"), at("text", 440, 380, "Forward")
    assert run('next click @"Forward"', [page, arrow, mail], [page, arrow, new])[0] == [new]
    assert run('next click @"Forward"', [page, arrow, mail], [page, arrow, at("text", 5, 300, "a mail")])[0] == []
    bubble = at("button", 600, 120, "More details")  # the browser's own bubble came up: that one is new
    assert run('next click @"More details"', [page, arrow], [page, arrow, bubble])[0] == [bubble]


def test_a_button_that_is_still_grey_is_waited_for(run):
    grey = {**at("button", 440, 380, "Next"), "enabled": False}
    assert run('next click @"Next"', [PLUS], [PLUS, grey])[0] == []
