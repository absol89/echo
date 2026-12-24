"""Review of 2026-12-23, fourth round: words marked over several boxes, and the cell of a table."""

import asyncio
import base64
from types import SimpleNamespace

import pytest

from freefall.live import beside, pageact, sight
from freefall.live.resolve import mac_roles
from test_echo_controls_1222 import el


@pytest.mark.parametrize("refused", ["", "hold shift", "click 300 400"])
def test_shift_is_down_when_the_last_line_is_clicked(monkeypatch, refused):
    """Every live_act ends with the label Listening, and with it the client lets go of all keys (clients/core/src/session.rs):
    shift held by an act of its own was up again before the click."""
    down, clicks = set(), []

    async def ask(job, seconds): return ["ok", "1", base64.b64encode(b"first last").decode(), "", "1000 2000 3000 4000", "", "apart"]
    async def nothing(): return None

    async def act(lines):
        out = []
        for line in lines:
            if line != refused:
                if line.startswith("click"):
                    clicks.append((line, set(down)))
                verb, _, key = line.partition(" ")
                down.update({key} if verb == "hold" else ())
                down.difference_update({key} if verb == "release" else ())
            out.append(f"{line} ({'denied: no' if line == refused else 'ok'})")
        down.clear()
        return out
    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(sight, "display_of", lambda *_: (0, 0, 1000, 1000))
    monkeypatch.setattr(sight, "stamp", lambda *_: (0, 0, (0, 0, 1000, 1000)))
    monkeypatch.setattr("freefall.live.pending.foreground", lambda s: None)
    frame = SimpleNamespace(width=1000, height=1000)
    a = SimpleNamespace(wait_voice=nothing, steer_notes=[], job_id=1, s=SimpleNamespace(ring=SimpleNamespace(newest=lambda: frame), live_act=act))
    done, why = asyncio.run(pageact.select(a, 'select "first" to "last"'))
    if refused:
        assert not done and why
    else:
        assert "marked" in done and clicks == [("click 100 200", set()), ("click 300 400", {"shift"})]


def table(rows, xs, y=130, role="cell", w=90):
    return [el(role, t, x, y + 30 * i, w, 29) for i, r in enumerate(rows) for x, t in zip(xs, r) if t]


HEAD = ("Plant", "Order amount", "In stock")


@pytest.mark.parametrize("form", [list, mac_roles])
def test_a_heading_that_two_tables_have_is_not_guessed(form):
    """The highest one was taken, and so the column of the other table."""
    left, right = table([HEAD, ("Sage", "15", "23")], (10, 110, 210)), table([HEAD, ("Chives", "20", "9")], (410, 510, 610))
    assert beside.pick("Order amount of Chives", form(left + right)) is None  # was the 15 of Sage
    above, below = table([HEAD, ("Sage", "15", "23")], (10, 110, 210)), table([("Plant", "In stock", "Order amount"), ("Chives", "9", "20")], (10, 110, 210), 300)
    assert beside.pick("Order amount of Chives", form(above + below)) is None  # was the 9 in stock
    same = form(above + table([HEAD, ("Chives", "20", "9")], (10, 110, 210), 300))
    assert beside.pick("Order amount of Chives", same)["title"] == "20"  # the same column in both


@pytest.mark.parametrize("form", [list, mac_roles])
def test_a_cell_over_several_rows_names_none_of_them(form):
    """"Herb" stands once for Chives and Sage: the first of their two cells was taken."""
    t = form([*table([("Kind", "Plant", "Order amount")], (10, 110, 210)), el("cell", "Herb", 10, 160, 90, 59), *table([("Chives", "15"), ("Sage", "15")], (110, 210), 160)])
    for said in ("15 next to Herb", "Order amount of Herb"):
        assert beside.pick(said, t) is None, said
    assert beside.pick("Order amount of Sage", t)["y"] == 190
    assert beside.pick("Herb next to Sage", t)["title"] == "Herb"


@pytest.mark.parametrize("form", [list, mac_roles])
def test_words_above_that_are_no_heading_of_a_table(form):
    """A label of a filter far above, with something else beside it, was taken for the heading of what stands under it."""
    page = form([el("text", "Price", 300, 80, 60), el("text", "Brand", 400, 80, 60), el("text", "Milk", 10, 300, 60), el("text", "2 for 1", 300, 300, 60)])
    assert beside.pick("Price for Milk", page) is None
    read = form(table([("Plant", "Price"), ("Milk", "3")], (10, 300), role="text", w=60))  # a table read from the picture
    assert beside.pick("Price for Milk", read)["title"] == "3"


@pytest.mark.parametrize("form", [list, mac_roles])
def test_a_link_over_the_whole_row_is_not_its_cell(form):
    t = form([*table([HEAD, ("Chives", "15", "9")], (10, 110, 210)), el("link", "Chives 15 9", 10, 160, 290, 29)])
    assert beside.pick("Order amount of Chives", t)["title"] == "15"


@pytest.mark.parametrize("form", [list, mac_roles])
def test_a_page_number_under_the_table_is_not_the_cell(form):
    t = form([*table([HEAD, ("Chives", "15", "9")], (10, 110, 210)), el("link", "15", 60, 230, 20)])
    assert beside.pick("15 next to Chives", t)["role"] in ("cell", "AXCell")
