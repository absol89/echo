"""Echo: what a form's button is told to have done when the page rejects fields (rejected.py), and a calendar that is cut
off by the window (dates.py, controls.py). The same on real pages: test_echo_controls_chrome.py."""

import asyncio
import calendar as months
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from freefall.live import controls, dates, forms, rejected

BOX = (100, 60, 200, 30)


def picture(draw, back="white"):
    im = Image.new("RGB", (640, 360), back)
    draw(ImageDraw.Draw(im))
    out = BytesIO()
    im.save(out, "JPEG", quality=75)
    return out.getvalue()


def outline(color, width=1, back="white"):
    return picture(lambda d: d.rounded_rectangle((100, 60, 299, 89), 4, outline=color, width=width), back)


@pytest.mark.parametrize("jpeg, red", [
    (outline("#d10000"), True), (outline("#dc3545", 2), True), (outline("#f44336", 1, "#1e1e1e"), True),
    (picture(lambda d: d.line((100, 89, 299, 89), fill="#d32f2f", width=2)), True),  # only the lower side, as Material does
    (outline("#333333"), False), (outline("#1a73e8", 2), False), (outline("#ffa500", 2), False), (outline("#ffc107", 2), False),
    (picture(lambda d: d.rectangle((100, 60, 299, 89), fill="#d10000")), False),  # a red button, a red field
    (picture(lambda d: d.line((100, 60, 299, 60), fill="#d10000", width=2)), False),  # something red above it
    (picture(lambda d: d.text((104, 80), "This field is required", fill="#d10000")), False),
])
def test_a_red_line_around_a_field_is_seen_and_nothing_else(jpeg, red):
    assert rejected.red_edges(jpeg, [BOX], 640) == [red]


def test_boxes_are_measured_in_the_frame_and_a_field_at_the_edge_is_left_out():
    assert rejected.red_edges(outline("#d10000", 2), [(200, 120, 400, 60), (0, 0, 200, 30)], 1280) == [True, False]


def field(name, value="", y=60, **more):
    return {"role": "field", "title": name, "value": value, "x": 100, "y": y, "w": 200, "h": 30, **more}


def agent(table, now=None, dead=()):
    ran = []

    async def ax_query():
        return table

    async def run(lines):
        ran.extend(lines)
        return {"ok": True, "done": list(lines), **({"dead": list(dead)} if dead else {})}

    frame = SimpleNamespace(seq=2, width=640, height=360, meta={}, jpeg=now or outline("#333333"))
    return SimpleNamespace(_set_here=(), _filled=(), _keys_only=frozenset(), steer_notes=[], job_id=1, _run_plan_lines=run, ran=ran,
                           resolver=SimpleNamespace(ax_query=ax_query, elements=None), s=SimpleNamespace(state={}, ring=SimpleNamespace(newest=lambda: frame)))


BEFORE = SimpleNamespace(seq=1, width=640, height=360, meta={}, jpeg=outline("#333333"))
BUTTON = {"role": "button", "title": "Search", "x": 100, "y": 200, "w": 80, "h": 30}
DEAD = {"ok": True, "done": ['click @"Search" (ok)'], "dead": ['click @"Search"']}


def press(a, out=DEAD, picture=BEFORE):
    return asyncio.run(forms.after_press(a, ['click @"Search"'], out, picture))


def test_a_field_that_turned_red_is_named_whoever_typed_into_it():
    a = agent([field("Guests", "0"), BUTTON], outline("#d10000"))
    note = press(a)["replan_note"]
    assert '"Search" did nothing; Guests looks rejected' in note and '"Search" again changes nothing' in note and not a.ran


def test_what_windows_calls_invalid_is_named_too_and_an_empty_one_is_told_as_empty():
    a = agent([field("Mail", "ana@", marks="invalid"), field("Phone", y=120), BUTTON])
    assert "Mail looks rejected" in press(a)["replan_note"]
    assert "Guests looks rejected (marked as wrong on the page). Guests is empty." in press(agent([field("Guests"), BUTTON], outline("#d10000")))["replan_note"]


def test_a_dead_button_without_any_sign_of_a_rejected_field_is_told_as_before():
    red = SimpleNamespace(seq=1, width=640, height=360, meta={}, jpeg=outline("#d10000"))
    for a, was in ((agent([field("City", "Rome"), BUTTON]), BEFORE), (agent([field("City", "Rome"), BUTTON], outline("#d10000")), red), (agent([BUTTON]), None)):
        assert press(a, picture=was) is DEAD and not a.ran


def test_the_first_clean_picture_is_kept_while_fields_stay_red():
    """The second click finds them red already: they are still what is wrong."""
    a = agent([field("Guests", "0"), BUTTON], outline("#d10000"))
    press(a)
    again = press(a, picture=SimpleNamespace(seq=2, width=640, height=360, meta={}, jpeg=outline("#d10000")))
    assert "Guests looks rejected" in again["replan_note"]


def test_a_click_into_a_field_or_that_worked_is_left_alone():
    a = agent([field("Search", "abc", marks="invalid"), {**BUTTON, "title": "Go"}])
    assert press(a) is DEAD
    worked = {"ok": True, "done": ["x"]}
    a = agent([field("City", "Rome"), BUTTON])
    a._filled = ((("City", "Rome"),), 0, BEFORE)
    assert press(a, worked) is worked and not a.ran and a._filled[1] == 1  # looked at again after the next button, not for ever
    press(a, worked), press(a, worked)
    assert a._filled == ()


def test_only_text_that_can_be_an_entry_is_typed_again():
    can = lambda t, n="From", **c: rejected.can_suggest({"role": "field", **c}, n, t)  # noqa: E731
    assert can("HKB") and can("Decatur, IL")
    assert not any((can("2016-10-29"), can("ana@example.com"), can("600 123 456"), can("x" * 61), can("{{password}}"), can("shoes", "Search"), can("Rome", role="checkbox")))


# ------------------------------------------------------------------ a calendar that is cut off

def sheet(y, m, rows=6, top=100, left=100, dy=0):
    first, length = months.monthrange(y, m)
    out = [{"role": "text", "title": f"{months.month_name[m]} {y}", "x": left, "y": top + dy, "w": 200, "h": 20}]
    for d in range(1, length + 1):
        r, k = divmod((first + 1) % 7 + d - 1, 7)
        if r < rows:
            out.append({"role": "link", "title": str(d), "x": left + 28 * k, "y": top + 50 + 24 * r + dy, "w": 24, "h": 20})
    return out


def test_a_cut_off_calendar_is_known_only_where_one_is_expected():
    part = sheet(2016, 10, rows=3)
    assert dates.calendars(part) == [] and [(c.at, max(c.days)) for c in dates.calendars(part, part=True)] == [(2016 * 12 + 10, 15)]
    assert dates.calendars(sheet(2016, 10, rows=1), part=True) == []
    prices = [{"role": "text", "title": str(n), "x": 100, "y": 150 + 24 * n, "w": 24, "h": 20} for n in range(1, 16)]
    assert dates.calendars(part[:1] + prices, part=True) == []  # a list of numbers under a month


def test_a_day_is_found_in_its_place_after_the_heading_scrolled_away():
    cal = dates.calendars(sheet(2016, 10, rows=4))[0]
    moved = [c for c in sheet(2016, 10, dy=-120) if c["y"] > 40]
    assert controls.day_below(moved, cal, 29)["y"] == 100 + 50 + 24 * 4 - 120
    without = [c for c in moved if c["title"] != "29"]
    assert controls.day_below(without, cal, 29) is None
    assert controls.day_below([*without, {**moved[-1], "title": "29", "x": 500}], cal, 29) is None  # a 29 somewhere else on the page
    assert controls.day_below([c for c in moved if int(c["title"]) > 27], cal, 29) is None  # too little to be sure how far it moved


def test_a_button_that_worked_is_not_disturbed_by_a_field_that_was_invalid_all_the_time():
    a, worked = agent([field("Mail", "ana@", marks="invalid"), BUTTON]), {"ok": True, "done": ["x"]}
    a._filled = ((("Mail", "ana@"),), 0, BEFORE)
    assert press(a, worked) is worked and not a.ran


def test_the_button_is_not_called_used_up_when_it_was_the_fields():
    a = agent([field("Guests", "0"), BUTTON], outline("#d10000"))
    a._dead_now = ('click @"Search"',)
    a._tries = SimpleNamespace(step=3, tries=[SimpleNamespace(step=3, fruitless=True, effect="dead"), SimpleNamespace(step=2, fruitless=True, effect="dead")])
    press(a)
    assert a._dead_now == () and [t.effect for t in a._tries.tries] == ["moved", "dead"]


def test_red_on_another_page_is_measured_against_that_page():
    a = agent([field("Guests", "0"), BUTTON], outline("#d10000"))
    a.s.state["front_title"] = "Hotels"
    press(a)
    a.s.state["front_title"] = "Red shop"
    red = SimpleNamespace(seq=2, width=640, height=360, meta={}, jpeg=outline("#d10000"))
    assert press(a, picture=red) is DEAD
