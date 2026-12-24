"""Echo: dates, calendars, what a field holds after it was filled (live/dates.py, live/controls.py), and which of several
equal buttons is meant (live/beside.py). Without a browser; test_echo_controls_chrome.py has the same on real pages."""

import calendar
from datetime import date

import pytest

from freefall.live import beside, controls, dates, forms
from freefall.live.owl_plan import names_from
from freefall.live.resolve import mac_roles, match_ax
from test_echo_true_results_1222 import _env, box, field, play  # noqa: F401


def el(role, title, x, y, w=100, h=20, **more):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h, **more}


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("text, day", [
    ("2016-10-29", date(2016, 10, 29)), ("10/29/2016", date(2016, 10, 29)), ("29.10.2016", date(2016, 10, 29)), ("October 29, 2016", date(2016, 10, 29)),
    ("29 de octubre de 2016", date(2016, 10, 29)), ("sam. 29 oct. 2016", date(2016, 10, 29)), ("2016年10月29日", date(2016, 10, 29)),
    ("03/04/2016", None), ("2016-13-40", None), ("14:30", None), ("Rome", None), ("192.168.1.10", None), ("Meeting on 2016-10-29 at 14:30", None), ("may 5", None)])
def test_a_date_is_read_only_when_it_can_mean_one(text, day):
    assert dates.wanted(text) == day


@pytest.mark.parametrize("hint, said", [
    ("dd/mm/yyyy", "07/03/1994"), ("MM/DD/YYYY", "03/07/1994"), ("TT.MM.JJJJ", "07.03.1994"), ("jj/mm/aaaa", "07/03/1994"), ("d-m-yy", "7-3-94"), ("yyyy-mm-dd", "1994-03-07"),
    ("22/12/2026", "07/03/1994"), ("12/22/2026", "03/07/1994"), ("03/04/2026", None), ("Departure Date", None), ("", None)])
def test_a_date_is_written_as_its_field_asks(hint, said):
    assert dates.written_as(date(1994, 3, 7), hint) == said


@pytest.mark.parametrize("text, shown, ok", [
    ("2016-10-29", "29 Oct 2016", True), ("2016-10-29", "10/29/2016", True), ("2016-10-29", "10/28/2016", False), ("2016-10-29", "", False),
    ("1000", "$1,000.00", True), ("5", "4", False), ("5", "50", False), ("1.5", "15", False), ("-5", "5", False), ("600123456", "+34 600 123 456", True), ("(600) 123-456", "600123456", True),
    ("14:30", "2:30 PM", True), ("14:30", "2:30 AM", False), ("HKB", "Healy Lake, AK (HKB)", True), ("Rome", "RomeRome", False), ("ana@x.com", "ANA@X.COM", True)])
def test_the_pages_own_way_of_writing_a_value_counts(text, shown, ok):
    assert controls.accepted(text, shown) is ok


# ---------------------------------------------------------------- calendars

def month_grid(year, month, *, first=6, x=0, y=100, other=True, weeks=False, role="link", off=()):
    """The days of one month as Windows lists them, with the greyed ones around them."""
    lead = (calendar.monthrange(year, month)[0] - first) % 7
    length, before = calendar.monthrange(year, month)[1], calendar.monthrange(year - (month == 1), (month - 2) % 12 + 1)[1]
    out = []
    for i in range(42):
        d = i - lead + 1
        n = d if 1 <= d <= length else d + before if d < 1 else d - length
        if other or n == d:
            out.append(el(role, str(n), x + (i % 7 + weeks) * 30, y + i // 7 * 30, 28, 28, mine=n == d, **({"enabled": False} if n == d and d in off else {})))
        if weeks and i % 7 == 0:
            out.append(el("text", str(i // 7 + 5), x, y + i // 7 * 30, 28, 28))
    return out


@pytest.mark.parametrize("first", [0, 5, 6])
@pytest.mark.parametrize("weeks", [False, True])
@pytest.mark.parametrize("year, month", [(2016, 10), (2026, 2), (2027, 1), (2024, 9)])
def test_every_day_is_the_one_of_its_own_month(first, weeks, year, month):
    table = [el("text", f"{calendar.month_name[month]} {year}", 60, 60), *month_grid(year, month, first=first, weeks=weeks)]
    (got,) = dates.calendars(table)
    assert (got.year, got.month, len(got.days)) == (year, month, calendar.monthrange(year, month)[1])
    assert all(c["mine"] for c in got.days.values())


def test_two_months_beside_each_other_keep_their_days_apart():
    table = [el("text", "October 2016", 60, 60), el("text", "November 2016", 360, 60), *month_grid(2016, 10), *month_grid(2016, 11, x=300)]
    a, b = dates.calendars(table)
    assert (a.month, b.month) == (10, 11) and a.days[29]["x"] < 250 < b.days[29]["x"]


def test_a_heading_that_does_not_fit_its_days_and_numbers_that_are_no_calendar_give_none():
    assert dates.calendars([el("text", "November 2016", 60, 60), *month_grid(2016, 10)]) == []  # the page is still drawing
    assert dates.calendars([el("text", "October 2016", 60, 60), *(el("link", str(n), n * 30, 100) for n in range(1, 30))]) == []  # pages of results
    assert dates.calendars(None) == []


def test_days_with_their_whole_date_as_a_name_need_no_heading():
    table = [el("button", f"Choose Saturday, October {d}th, 2016", d % 7 * 30, 100 + d // 7 * 30, 28, 28) for d in range(1, 32)]
    assert dates.calendars(table)[0].days[29]["title"].startswith("Choose Saturday, October 29th")


@pytest.mark.parametrize("controls_, back, on", [
    ([el("link", "Prev", 0, 60, 20), el("link", "Next", 190, 60, 20)], 0, 1),
    ([el("button", None, 0, 60, 20), el("button", None, 190, 60, 20)], 0, 1),
    ([el("button", None, 160, 60, 20), el("button", None, 190, 60, 20)], 0, 1),
    ([el("button", None, 0, 60, 12), el("button", None, 14, 60, 12), el("button", None, 170, 60, 12), el("button", None, 190, 60, 12)], 1, 2),
    ([el("button", "Mes siguiente", 0, 60, 20), el("button", "Mes anterior", 190, 60, 20)], 1, 0),
    ([el("button", "Next year", 170, 60, 20), el("button", "Next month", 190, 60, 20), el("button", "Previous month", 0, 60, 20)], 2, 1),
    ([el("button", "Предыдущий месяц", 0, 60, 20), el("button", "Следующий месяц", 190, 60, 20)], 0, 1),
    ([el("button", "Next", 0, 700, 60), el("button", None, 0, 60, 20), el("button", None, 190, 60, 20)], 1, 2),  # the page's own Next
])
def test_arrows_by_their_name_or_their_place(controls_, back, on):
    table = [el("text", "October 2016", 60, 60, 90), *month_grid(2016, 10), *controls_]
    left, right = dates.arrows(table, dates.calendars(table))
    assert left[0] is controls_[back] and right[0] is controls_[on]


# ---------------------------------------------------------------- fields without a name

def test_a_field_is_found_by_its_name_its_id_or_the_words_beside_it():
    table = [el("text", "Departure Date", 0, 0), el("field", None, 5, 24, id="datepicker", value=""), el("text", "City", 0, 80, 40), el("field", None, 60, 80, value=""),
             el("text", "Notes", 0, 120), el("field", "Comment", 0, 142, value="")]
    assert controls.find_field(table, "datepicker") is table[1] is controls.find_field(table, "departure date:")
    assert controls.find_field(table, "City") is table[3]
    assert controls.find_field(table, "Notes") is None  # that one says it is something else
    assert controls.find_field([*table, el("field", "City", 0, 300), el("field", "City", 0, 400)], "City") is None


def test_a_field_that_did_not_take_typing_is_not_ok(monkeypatch):
    """2026-12-22: click, type, escape, Search: "ok", six times."""
    pages = {"Flights": [field("From", 40, "Rome"), {**field(None, 100), "id": "datepicker"}, box("button", "Search", 160)]}
    lines = 'click @"datepicker"\ntype "10/29/2016"\npress escape\nclick @"Search"'
    _, prompts, _ = play(monkeypatch, [lines, 'done "x"'], pages, "Flights", on_line=lambda *_: None)
    assert "result: NOT right" in prompts[1] and '"datepicker" did NOT take "10/29/2016"' in prompts[1] and 'fill "datepicker" "2016-10-29"' in prompts[1]


BOX = [field("To", 40, "Ana"), field("Message", 100), box("button", "Send", 160)]


@pytest.mark.parametrize("after, now", [
    (['click @"Send"'], BOX), (["press enter"], BOX), (['click @"Next"'], [*BOX, box("text", "hello there", 300)]), ([], [BOX[0], field("Message", 100, "hello there")]),
    (['click @"Next"'], [field("To", 40), *BOX[1:]])])
def test_a_box_that_was_sent_and_emptied_is_never_called_not_taken(after, now):
    from freefall.live.agent import once_only

    lines = ['click @"Message"', 'type "hello there"', *after]
    assert controls.not_taken(lines, BOX, now, lambda t: once_only({"title": t})) == ""


def test_a_slider_is_listed_with_where_it_stands():
    assert names_from([{"role": "slider", "title": "Volume", "value": "30"}]) == ["slider 'Volume' = \"30\""]


# ---------------------------------------------------------------- the right one of equal buttons

SHOP = [el("link", "USB-C cable", 0, 0), el("text", "4.99", 0, 24), el("button", "Add to cart", 0, 50), el("link", "HDMI cable", 0, 100), el("text", "7.99", 0, 124),
        el("button", "Add to cart", 0, 150), el("link", "Lamp", 0, 200), el("text", "Sold out", 0, 224), el("link", "Fan", 0, 300), el("button", "Add to cart", 0, 350)]


@pytest.mark.parametrize("said, y", [
    ("Add to cart next to HDMI cable", 150), ("Add to cart for the USB-C cable", 50), ("Add to cart button of the 7.99 item", 150),
    ("Add to cart next to Lamp", None), ("Add to cart next to Toaster", None), ("Add to cart", None), ("Add to cart next to cable", None)])
def test_the_button_of_the_named_item(said, y):
    got = match_ax(said, mac_roles(SHOP))
    assert (got and got[0]["title"] == "Add to cart" and got[0]["y"]) == y if y else got is None


def test_the_button_in_the_row_or_in_the_card():
    rows = [c for i, n in enumerate(("Ana", "Ben")) for c in (el("cell", n, 0, i * 30), el("button", "Edit", 300, i * 30))]
    assert beside.pick("Edit next to Ben", rows)["y"] == 30
    cards = [c for i, n in enumerate(("Ana", "Ben")) for c in (el("text", n, i * 200, 0), el("button", "Open", i * 200, 60))]
    assert beside.pick("Open for Ben", cards)["x"] == 200


def test_a_button_whose_own_name_has_such_a_word_is_itself():
    table = [el("button", "Book flight for $502", 0, 0), el("button", "Book flight for $50", 0, 50), el("button", "Book flight", 0, 90), el("text", "$50", 0, 70)]
    assert match_ax("Book flight for $50", mac_roles(table))[0]["y"] == 50


@pytest.mark.parametrize("said", ["$50", "Book flight for $34", "$5"])
def test_a_number_is_not_the_start_of_another(said):
    table = [el("button", "Book flight for $502", 0, 0), el("button", "Book flight for $345", 0, 50)]
    assert match_ax(said, mac_roles(table)) is None


def test_look_without_a_resolver_is_no_error():
    import asyncio
    from types import SimpleNamespace

    assert asyncio.run(forms.look(SimpleNamespace())) is None


@pytest.mark.parametrize("client, slides", [("focus", 0), ("missing", 0), ("focus", 2)])
def test_a_whole_step_picks_the_date_with_real_clicks_and_goes_on(monkeypatch, client, slides):
    """Through the agent's own click path: its checks, its waits, its history. A calendar that still slides open (its days
    lie lower with every look) is not clicked before it stands still: the 30 was taken for the 16 (2026-12-23)."""
    pages, now, real = {}, {"m": 2016 * 12 + 10 + (not slides), "open": False, "slides": slides}, controls._look
    where = {**field(None, 40), "id": "datepicker"}
    button = box("button", "Search", 700)

    def draw():
        y, m = divmod(now["m"] - 1, 12)
        cal = [el("text", f"{calendar.month_name[m + 1]} {y}", 160, 100, 90), el("button", None, 100, 100, 20), el("button", None, 290, 100, 20),
               *month_grid(y, m + 1, x=100, y=140 - 26 * now["slides"])] if now["open"] else []
        pages["Flights"] = [where, *cal, button]

    async def look(a):
        table = await real(a)
        if now["open"] and now["slides"]:
            now["slides"] -= 1
            draw()
        return table

    monkeypatch.setattr(controls, "_look", look)

    def on_line(line, state):
        if not line.startswith("click"):
            return
        x, y = map(int, line.split()[1:3])
        hit = next((c for c in pages["Flights"] if c["x"] <= x < c["x"] + c["w"] and c["y"] <= y < c["y"] + c["h"]), None)
        if hit is where:
            now["open"] = True
        elif hit and hit["title"] is None:
            now["m"] += -1 if x < 200 else 1
        elif hit and hit["title"].isdigit():
            y_, m = divmod(now["m"] - 1, 12)
            where["value"], now["open"] = f"{m + 1:02}/{int(hit['title']):02}/{y_}", False
        draw()

    async def ax_fill(fields):
        if client == "focus":
            now["open"] = True
            draw()
        return [(n, client, "field" if client == "focus" else "") for n, *_ in fields]

    draw()
    out, prompts, sent = play(monkeypatch, ['fill "datepicker" "2016-10-29"\nclick @"Search"', 'done "Found"'], pages, "Flights", on_line=on_line, ax_fill=ax_fill)
    assert where["value"] == "10/29/2016" and out["ok"], (out, sent)
    assert sent[-1] == "click 160 712" and len(sent) == (3 if client == "focus" else 4), sent
    assert '/ click @"Search"], result: ok' in prompts[1] and "field 'datepicker' = \"10/29/2016\"" in prompts[1]


def test_a_day_is_clicked_by_its_date_when_two_months_are_shown():
    """Two nines side by side: "second 9" was the one in July (2026-12-23)."""
    table = [el("text", "July 2027", 60, 60), el("text", "August 2027", 360, 60), *month_grid(2027, 7), *month_grid(2027, 8, x=300)]
    august = dates.calendars(table)[1].days
    for said in ("9 August 2027", "Aug 9", "August 9, 2027", "Monday 9 August", "the 9 in August"):
        assert dates.day_shown(said, table) is august[9], said
    for said in ("9", "second 9", "9 September 2027", "9 August 2026", "August 2027", "Flight on 9 August", "9 to 20 August"):
        assert dates.day_shown(said, table) is None, said
    assert 'shows July 2027 and August 2027. Click a day in it by its whole date: click @"9 August 2027"' in dates.days_hint(table)
    assert dates.days_hint([]) == "" and dates.day_shown("9 August", []) is None


def test_the_boxes_of_a_time_field_are_not_called_sliders():
    """"slider 'Hours'" was dragged (2026-12-23)."""
    row = [el("slider", n, 100 + i * 24, 80, 20, 18) for i, n in enumerate(("Hours", "Minutes", "AM/PM"))]
    volume = el("slider", "Volume", 100, 200, 60, 18)
    told, how = controls.called_boxes([*row, volume], ["button 'Submit'", "slider 'Hours' = \"0\"", "slider 'Minutes' = \"0\"", "slider 'AM/PM' = \"0\"", "slider 'Volume' = \"3\""])
    assert told == ["button 'Submit'", "number box 'Hours' = \"0\"", "number box 'Minutes' = \"0\"", "number box 'AM/PM' = \"0\"", "slider 'Volume' = \"3\""]
    assert how.endswith('fill "Hours" "<its part>" "Minutes" "<its part>" "AM/PM" "<its part>"')
    assert [k for *_, k in controls.clock_parts(row, [("number box Hours", "1"), ("Minutes", "34"), ("AM/PM", "PM")])] == ["01", "34", "p"]
    assert controls.called_boxes([volume], ["slider 'Volume'"]) == (["slider 'Volume'"], "") and controls.called_boxes(None, []) == ([], "")
