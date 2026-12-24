"""Echo: the rows of a list that was scrolled. The boxes are those of real pages, as Windows tells them: also the whole place
of a row of which one pixel shows, which then lies under the heading of the list. "Library" became a row and the page's title the
heading, and nothing was found any more (2026-12-23)."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from freefall.live import pageact, rows
from freefall.live.agent import LiveAgent
from freefall.live.rows import _name, clean, table, told, which
from freefall.types import Frame

DATA = Path(__file__).with_name("data") / "rows_1223"


def page(name):
    cands = json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
    whole = Image.new("RGB", (1280, 720), (32, 33, 36))
    whole.paste(Image.open(DATA / f"{name}.png"), (242, 75))
    texts = [c for c in cands if c["role"] == "text"]
    return clean(([c for c in cands if c["role"] != "text"] + texts)[:150]), whole


def lists(name):
    cands, im = page(name)
    found = table(cands, np.asarray(im.convert("L")))
    return cands, found, {_name(r.heading): r.run for r in found if r.heading}


@pytest.mark.parametrize("name, library, queue", [("list_30", "Autumn Ferry", "Cold Coffee"), ("two_lists", "Harbour Lights (live)", "Night Train Home"),
                                                  ("list_128", None, None), ("list_104", None, None)])
def test_a_scrolled_list_keeps_its_heading(name, library, queue):
    _, found, heads = lists(name)
    assert set(heads) == {"Library", "Up next"} and len({id(r.run) for r in found}) == 2
    assert all(len(r.own) == 4 for r in heads["Library"]) and all(len(r.own) == 1 for r in heads["Up next"])
    assert not any(_name(t) in ("Library", "Up next", "Music") for r in found for t in r.texts), "a heading is no row"
    assert all(len(r.texts) == 2 for r in found if not r.cut), "a song and who sings it"
    if library:
        assert (_name(heads["Library"][0].texts[0]), _name(heads["Up next"][0].texts[0])) == (library, queue)
    lines, _ = told(found)
    assert len(lines) == 2 and all('" has ' in ln for ln in lines) and not any('"Music"' in ln for ln in lines)


def test_a_table_and_its_heading():
    _, found, heads = lists("table")
    assert list(heads) == ["Files"] and [len(r.own) for r in heads["Files"]] == [3] * 7
    assert _name(heads["Files"][0].texts[0]) == "letter-2004.pdf"


def test_a_row_at_the_edge_is_marked():
    _, _, heads = lists("list_30")
    assert [r.cut for r in heads["Library"]] == [False] * 8 + [True]


def test_words_that_stand_only_in_the_other_list_are_looked_for_in_the_right_one():
    cands, found, heads = lists("two_lists")
    said = which("heart icon next to Blue Kitchen in Library", found, cands)
    assert said.row is None and said.absent == "Blue Kitchen" and "Library" in said.asked
    assert said.part == (heads["Library"][0].left, heads["Library"][0].right) and said.part[1] <= heads["Up next"][0].left
    assert which("X button next to Blue Kitchen in Up next", found, cands).row is not None


# ------------------------------------------------------------------ in a task

def agent(name, monkeypatch, answers=()):
    cands, im = page(name)
    buf = BytesIO()
    im.save(buf, "JPEG", quality=92)
    meta = {"settled": True, "display": 1, "scale": 0.5, "window": "77:5:1:[480, 72, 2352, 1248]"}
    frame, asked = Frame(buf.getvalue(), 1280, 720, 1.0, meta=meta), []

    async def ax_query():
        return cands

    async def ask(job, seconds):
        asked.append(job)
        return answers[min(len(asked), len(answers)) - 1] if answers else None

    async def quiet(*a, **k):
        return True

    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(pageact, "on", lambda: bool(answers))
    monkeypatch.setattr("freefall.live.settle.wait_still", quiet)
    a = object.__new__(LiveAgent)
    a.s = SimpleNamespace(ring=SimpleNamespace(newest=lambda: frame, changes=0), displays={1: {"origin": [0, 0], "width_pt": 2560, "height_pt": 1440}}, capabilities=())
    a.resolver, a.wait_voice, a.steer_notes = SimpleNamespace(ax_query=ax_query, prefetched=None), quiet, []
    return a, cands, asked


def test_a_row_at_the_edge_is_brought_into_view_first(monkeypatch):
    a, _, asked = agent("list_30", monkeypatch, [["ok", "shown"]])
    hit, why = asyncio.run(rows.find(a, "heart icon next to Everybody's Aunt in Library"))
    assert asked[0]["names"] == ["Everybody's Aunt"] and asked[0]["force"] and asked[0]["part"][1] < 6000
    assert hit is None and "cut off" in why and "down 2" in why, "still cut: no click"
    hit, why = asyncio.run(rows.find(a, "heart, icon 1 next to Dancing Shoes Off in Library"))
    assert hit is not None and len(asked) == 1


@pytest.mark.parametrize("item, spot, answers", [
    ("Dancing Shoes Off", (0, 315), [None]),  # in view: itself
    ("Library", None, [None]),  # the list by its heading
    ("After the Rain", None, [["ok", "150 500 700 700 1"]]),  # out of view: the list it is in
    ("Moonlight Bus by Otto & the Keys", None, [["no", "missing"], ["ok", "150 30000 700 30100 1"]]),
])
def test_the_wheel_turns_over_the_list_that_has_the_item(monkeypatch, item, spot, answers):
    a, cands, asked = agent("list_30", monkeypatch, answers)
    at, why = asyncio.run(rows.list_at(a, item, cands))
    assert why == "" and 255 < at[0] < 690 and 135 < at[1] < 350
    assert not spot or abs(at[1] - spot[1]) < 8


def test_what_is_nowhere_is_said_with_what_the_lists_show(monkeypatch):
    a, cands, _ = agent("list_30", monkeypatch, [["no", "missing"]])
    at, why = asyncio.run(rows.list_at(a, "Silent Night", cands))
    assert at is None and 'the list "Library" shows "Autumn Ferry" to' in why and '"Up next"' in why
    assert asyncio.run(rows.list_at(a, "the panel on the left", cands)) == (None, "")
    monkeypatch.setattr(pageact, "on", lambda: False)
    assert asyncio.run(rows.list_at(a, "Silent Night", cands)) == (None, ""), "not known: as ever"


def test_scroll_to_understands_the_words_of_a_row(monkeypatch):
    a, _, asked = agent("list_30", monkeypatch, [["no", "missing"], ["ok", "shown"]])
    done, why = asyncio.run(pageact.scroll_to(a, "Moonlight Bus by Otto & the Keys"))
    assert "in view now" in done and not why
    assert asked == [{"do": "show", "names": ["Moonlight Bus by Otto & the Keys"]}, {"do": "show", "names": ["Moonlight Bus"], "also": "Otto & the Keys"}]
