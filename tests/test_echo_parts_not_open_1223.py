"""What a page has but does not show: tabs inside it that are not open, closed fold-outs (folds.py, 2026-12-23)."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import instant
from freefall.live import ahead, folds, pageact, pagetext, stay

DISCLOSURE = "disclosure triangle"


def field(kind, name, *, id=None, holder="r1", type="", said="", open=False, x=500, y=1000, w=4000, h=200, how=None):
    type = type or ("TabItem" if kind == "tab" else "Button")
    how = how or ("select invoke" if kind == "tab" else "expand")
    return "\x1f".join(map(str, (kind, id or name, holder, type, said or type.lower(), int(open), x, y, w, h, how, name)))


def tab(name, **k):
    return field("tab", name, w=800, **k)


def fold(name, y=2000, **k):
    return field("fold", name, y=y, **k)


def parts(*fields):
    return folds.parse(["ok", *fields])


# ------------------------------------------------------------------ the line


def test_tabs_and_fold_outs_that_are_not_open_are_named():
    said = folds.line(parts(tab("Welcome", open=True), tab("Prices"), tab("Rules"), fold("What is not included", said=DISCLOSURE)))
    assert said == '[not open, so not in this text: tabs "Prices", "Rules"; fold-outs "What is not included"]'


def test_nothing_is_said_when_everything_shows():
    assert folds.line([]) == folds.line(parts(tab("Welcome", open=True))) == folds.line(parts(tab("Only one"))) == ""
    assert folds.line(folds.parse(None)) == folds.line(folds.parse(["no", "nodocument"])) == folds.line(folds.parse(["ok", "broken"])) == ""


def test_a_page_that_does_not_say_which_tab_is_open():
    said = folds.line(parts(tab("Welcome"), tab("Prices")))
    assert '"Welcome", "Prices" (all but the one that is open)' in said


def test_at_most_eight_names():
    said = folds.line(parts(tab("A", open=True), *(tab(f"Day {i}") for i in range(6)), *(fold(f"Question {i}", y=2000 + 300 * i) for i in range(5))))
    assert said.count('"') == 16 and said.endswith(" and 3 more]")


@pytest.mark.parametrize("closed", [
    [fold("Country", type="ComboBox")], [fold("File", type="MenuItem")], [fold("Account menu")], [fold("Sort", said="pop-up button")],
    [fold("More actions", y=1000 + 300 * i, id=str(i)) for i in range(4)],  # one in each row of a list
    [fold(n, x=x, y=100) for x, n in ((3000, "Products"), (5000, "Solutions"), (7000, "Company"))],  # the header of a site
    [fold(n, x=x, y=100) for x, n in ((3000, "Products"), (5000, "Solutions"))],
    [fold(f"Folder {i}", type="TreeItem", y=300 * i) for i in range(12)],
    [fold(f"Chapter {i}", x=0, w=1500, y=300 * i) for i in range(12)],  # a narrow column: the way through a site
    [fold("+")]])
def test_menus_and_the_way_through_a_site_are_no_fold_outs(closed):
    assert folds.line(parts(*closed)) == ""


def test_questions_below_each_other_are_also_in_two_columns():
    assert len(folds.names(parts(*(fold(f"Question {i}?", y=300 * i, w=8000) for i in range(12))))) == 12
    assert len(folds.names(parts(*(fold(f"Question {i}?", x=5000 * (i % 2), y=300 * (i // 2)) for i in range(8))))) == 8


def test_only_tabs_and_real_fold_outs_are_opened_and_nothing_that_does_something():
    ok = lambda f: folds.may_open(parts(f)[0])  # noqa: E731
    assert ok(tab("Prices")) and ok(fold("What is not included", said=DISCLOSURE)) and ok(fold("Mehr", said="Aufklappdreieck"))
    assert not ok(fold("What is not included")) and not ok(tab("Delete account")) and not ok(tab("Pay now")) and not ok(tab("Book"))
    assert not ok(fold("Send", said=DISCLOSURE))


def test_behind_a_tab_stands_the_whole_of_it():
    page = lambda t: "\n".join(["Birch Bay", "Low season", "High season", *t, "Contact", "Imprint"])  # noqa: E731
    new = folds._behind(page(["Per night", "Adult", "5.00", "Dog", "2.00"]), page(["Per night", "Adult", "8.00", "Dog", "2.00"]), ("Low season", "High season"))
    assert new[:5] == ["Per night", "Adult", "8.00", "Dog", "2.00"]
    assert folds._behind("a\nMore\nz", "a\nMore\ntourist tax 1.50\nz") == ["tourist tax 1.50"]


# ------------------------------------------------------------------ a page in front


class Page:
    """Pages in front, made of tabs and fold-outs, with the browser's own Back."""

    def __init__(self, monkeypatch, pages, *, knows=True, addresses=False, how="select invoke", dead=()):
        self.pages, self.knows, self.addresses, self.how, self.dead = pages, knows, addresses, how, dead
        self.past, self.at, self.asked, self.slow = [], ("List", 0, ()), [], 0
        self.window = 7
        monkeypatch.setattr(pageact, "on", lambda: True)
        monkeypatch.setattr(pageact, "_ask", self.ask)
        monkeypatch.setattr(pagetext, "read_front", self.read)
        monkeypatch.setattr(pagetext, "read_settled", self.read)
        monkeypatch.setattr(stay, "address", self.address)
        monkeypatch.setattr(instant, "is_browser", lambda app: True)
        monkeypatch.setattr(folds, "_front", lambda: self.window)
        monkeypatch.setattr(folds, "WAIT_S", 0.3)

    def body(self):
        name, k, unfolded = self.at
        t = self.pages[name]
        return ((list(t.values())[k]) if isinstance(t, dict) else t), unfolded

    async def read(self, limit=None):
        name, k, unfolded = self.at
        t = self.pages[name]
        out = [name, *(t if isinstance(t, dict) else ())]
        for ln in self.body()[0].split("\n"):
            m = re.fullmatch(r"<(.+?)>(.*)", ln)
            out += [ln] if not m else [m[1], m[2]] if m[1] in unfolded else [m[1]]
        return name, "\n".join([*out, "Contact"])

    async def address(self, a):
        return f"site/{self.at[0]}" + (f"#{self.at[1]}" if self.addresses and self.at[1] else "")

    async def ask(self, job, seconds):
        name, k, unfolded = self.at
        t = self.pages[name]
        if job["do"] == "parts":
            tabs = [tab(n, id=f"{name}.{n}", open=self.knows and i == k, how=self.how) for i, n in enumerate(t)] if isinstance(t, dict) else []
            shut = [m for m in re.findall(r"^<(.+?)>", self.body()[0], re.M) if m not in unfolded]
            return ["ok", *tabs, *(fold(n, said=DISCLOSURE) for n in shut)]
        self.asked.append((job["name"], job["how"]))
        if job["name"] in self.dead:
            return ["ok"]
        if job["how"] == "expand":
            self.at = (name, k, (*unfolded, job["name"]))
        elif list(t).index(job["name"]) != k:
            if self.addresses:
                self.past.append(self.at)
            target = list(t.values())[list(t).index(job["name"])]
            self.at = (target[3:], 0, ()) if target.startswith("-> ") else (name, list(t).index(job["name"]), ())
            if target.startswith("-> ") and not self.addresses:
                self.past.append((name, k, unfolded))
        return ["ok"]


def agent(page):
    from freefall.live import agent as mod

    me = SimpleNamespace(s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0)), _app=lambda: "msedge", trace=[], _file_sink=[], ran=[])

    async def run(lines):
        me.ran += lines
        if lines == ["press alt+left"]:
            page.at = page.past.pop() if page.past else ("Start page", 0, ())
        else:
            page.past.append(page.at)
            page.at = (lines[0].split('"')[1], 0, ())
        return {"ok": True}

    me._run_plan_lines = run
    return me, lambda *a: asyncio.run(mod.LiveAgent._read_each(me, *a))


CAMPS = {"List": "Birch Bay\nHeron Point\nStone Bridge", "Start page": "News",
         "Birch Bay": {"Welcome": "A quiet place", "Prices": "Adult\n8.00\nDog\n2.00", "Rules": "Dogs on a lead\nTourist tax 1.50 for each night"},
         "Heron Point": "Family pitch 41.00\n<What is not included>Tourist tax 1.20", "Stone Bridge": "Adult 10.00"}


@pytest.mark.parametrize("knows", [True, False])
@pytest.mark.parametrize("addresses", [True, False])
def test_read_each_opens_the_tabs_of_every_item(monkeypatch, knows, addresses):
    page = Page(monkeypatch, CAMPS, knows=knows, addresses=addresses)
    me, go = agent(page)
    said, note = go(["Birch Bay", "Heron Point", "Stone Bridge"], "price | dog | adult")
    text = me._file_sink[0]
    assert said == "3 of 3" and page.at[0] == "List" and "with their tabs" in note, note
    assert "[tab Prices]\nAdult\n8.00\nDog\n2.00" in text and "[tab Rules]\nDogs on a lead\nTourist tax 1.50" in text
    assert "[fold-out What is not included]\nTourist tax 1.20" in text
    assert "not open" not in text and "[tab Welcome]" not in text  # it was open: its text stands above
    assert text.index("[Birch Bay]") < text.index("[tab Rules]") < text.index("[Heron Point]")
    assert [n for n, _ in page.asked] == ["Prices", "Rules", "Welcome", "What is not included"]
    assert me.ran.count("press alt+left") == (6 if addresses else 3)


def test_when_another_tab_was_open_the_first_is_read_too(monkeypatch):
    page = Page(monkeypatch, CAMPS, knows=False)
    me, _ = agent(page)
    page.at = ("Birch Bay", 1, ())
    got = asyncio.run(folds.open_all(me, asyncio.run(page.read())[1], "", set(), 9000, 1e12))
    assert "[tab Welcome]\nA quiet place" in got.text and "[tab Rules]" in got.text and "[tab Prices]" not in got.text and "not open" not in got.text


def test_a_fold_out_behind_a_tab_is_opened_too(monkeypatch):
    page = Page(monkeypatch, {"List": "Site", "Site": {"Welcome": "Hello", "Rules": "No fires\n<Fees>Tax 1.50"}})
    me, go = agent(page)
    go(["Site"], "")
    assert "[fold-out Fees]\nTax 1.50" in me._file_sink[0]


def test_what_does_something_by_its_name_is_only_named(monkeypatch):
    page = Page(monkeypatch, {"List": "Site", "Site": {"Welcome": "Hello", "Delete": "gone", "Rules": "No fires"}})
    me, go = agent(page)
    go(["Site"], "")
    assert "Delete" not in [n for n, _ in page.asked] and "No fires" in me._file_sink[0]
    assert '[not open, so not in this text: tabs "Delete"]' in me._file_sink[0]


def test_a_tab_that_does_not_open_is_said_to_be_closed(monkeypatch):
    page = Page(monkeypatch, CAMPS, dead=("Rules",))
    me, go = agent(page)
    go(["Birch Bay"], "")
    assert "[tab Prices]" in me._file_sink[0] and 'not in this text: tabs "Rules"]' in me._file_sink[0]
    assert ("Rules", "invoke") in page.asked  # select did nothing: the other way was tried


def test_at_most_six_for_an_item_and_none_without_room(monkeypatch):
    many = {"List": "Site", "Site": {f"Day {i}": f"Plan {i}" for i in range(10)}}
    page = Page(monkeypatch, many)
    me, go = agent(page)
    go(["Site"], "")
    assert me._file_sink[0].count("[tab Day") == 6 and '"Day 7", "Day 8", "Day 9"]' in me._file_sink[0]
    assert page.asked[-1][0] == "Day 0"
    page = Page(monkeypatch, many)
    page.at = ("Site", 0, ())
    got = asyncio.run(folds.open_all(me, "x", "", set(), 100, 1e12))
    assert not page.asked and "Day 1" in got.text


def test_the_tabs_of_the_whole_site_are_left_alone(monkeypatch):
    site = {"Shop": "Cables", "Help": "Call us"}
    page = Page(monkeypatch, {"List": site, "Cable": site})
    me, go = agent(page)
    go(["Cable"], "")
    assert not page.asked and "not open" not in me._file_sink[0]


def test_a_tab_that_leads_to_another_page_ends_it_and_the_list_comes_back(monkeypatch):
    page = Page(monkeypatch, {**CAMPS, "Birch Bay": {"Welcome": "Hello", "Map": "-> Big map", "Rules": "No fires"}, "Big map": "Roads"})
    me, go = agent(page)
    said, note = go(["Birch Bay", "Stone Bridge"], "")
    assert said == "2 of 2" and page.at[0] == "List" and "Adult 10.00" in me._file_sink[0], note
    assert "Rules" not in [n for n, _ in page.asked] and 'tabs "Rules"' in me._file_sink[0]


@pytest.mark.parametrize("what", ["window", "steer", "job"])
def test_it_stops_when_the_user_does_something_else(monkeypatch, what):
    page = Page(monkeypatch, CAMPS)
    me, _ = agent(page)
    page.at, me.job_id, me.steer_notes = ("Birch Bay", 0, ()), 1, []
    ask = page.ask

    async def then(job, seconds):
        got = await ask(job, seconds)
        if job["do"] == "open":
            if what == "window":
                page.window = 8
            elif what == "steer":
                me.steer_notes.append("no, the other one")
            else:
                me.job_id = 2
        return got

    monkeypatch.setattr(pageact, "_ask", then)
    got = asyncio.run(folds.open_all(me, asyncio.run(page.read())[1], "", set(), 9000, 1e12))
    assert len(page.asked) == 1 and got.stopped


def test_no_back_is_pressed_in_the_window_that_came_up(monkeypatch):
    page = Page(monkeypatch, CAMPS)
    me, go = agent(page)
    ask = page.ask

    async def then(job, seconds):
        got = await ask(job, seconds)
        page.window += job["do"] == "open"
        return got

    monkeypatch.setattr(pageact, "_ask", then)
    said, note = go(["Birch Bay", "Stone Bridge"], "")
    assert said == "1 of 2" and "press alt+left" not in me.ran and "another window" in note and "A quiet place" in me._file_sink[0]


def test_of_details_and_its_summary_the_one_that_opens_counts():
    some = parts(fold("Fees", id="1", type="Group", said="details"), fold("Fees", id="2", y=2010, said=DISCLOSURE))
    assert [p.id for p in folds.folds(some)] == ["2"] and folds.line(some).count("Fees") == 1


def test_a_page_that_does_not_answer_is_not_asked_for_ever(monkeypatch):
    calls = []

    async def none(job, seconds):
        calls.append(job)

    monkeypatch.setattr(pageact, "on", lambda: True)
    monkeypatch.setattr(pageact, "_ask", none)
    a = SimpleNamespace()
    assert [asyncio.run(folds.look(a)) for _ in range(5)] == [[]] * 5 and len(calls) == 2


# ------------------------------------------------------------------ a plain read


def reader(monkeypatch, page):
    from freefall.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    a.s = SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0))
    a._file_sink, a.trace, a.recipe, a._pages, a._looked = [], [], None, (), ""
    return a, lambda *lines: asyncio.run(a._run_lines_in_turn(list(lines)))


def test_a_read_ends_with_what_is_not_open_and_says_so_once(monkeypatch):
    page = Page(monkeypatch, CAMPS)
    page.at = ("Birch Bay", 0, ())
    a, run = reader(monkeypatch, page)
    out = run("read")
    assert a._file_sink[-1].endswith('[not open, so not in this text: tabs "Prices", "Rules"]\n>>>') and folds.NOTE in out["replan_note"]
    assert "not open" not in a._read_texts[-1]
    again = run("read")
    assert again["replan_note"] == ahead.KNOWN and "not open" in a._file_sink[-1]
    assert not page.asked  # a read never opens anything


def test_nothing_new_is_not_said_of_a_page_with_closed_parts_never_named(monkeypatch):
    page = Page(monkeypatch, CAMPS)
    page.at = ("Birch Bay", 0, ())
    a, run = reader(monkeypatch, page)
    ahead.remember_shown(a, *asyncio.run(page.read()))  # all of its text is known
    out = run("read")
    assert ahead.KNOWN not in out["replan_note"] and folds.NOTE in out["replan_note"]
    b, run = reader(monkeypatch, page)
    ahead.remember_shown(b, *asyncio.run(page.read()))
    monkeypatch.setattr(type(b), "_run_plan_lines", lambda *x, **k: None, raising=False)
    said = asyncio.run(folds.also(b, "Birch Bay"))
    assert '"Prices", "Rules"' in said and asyncio.run(folds.also(b, "Birch Bay")) == ""


# ------------------------------------------------------------------ the script


def test_the_script_opens_only_tabs_and_what_is_folded_up():
    ps = Path(pageact.__file__).with_name("pageact.ps1").read_text(encoding="utf-8")
    body = ps[ps.index("function Open-Part"):ps.index("function Invoke-Act")]
    assert body.count("$tab -and") == 3 and "-not $tab -and" in body and "$doc.FindAll" in ps
    assert ps.count(".Invoke()") == ps.count(".Expand()") == 1 and ps.count("$p.Select()") == 1


@pytest.mark.parametrize("runs", [True, False])
def test_a_clock_is_no_change_but_one_number_more_is(monkeypatch, runs):
    page = Page(monkeypatch, {"List": "Site", "Site": {"Day 1": "Price 8", "Day 2": "Price 9"}}, dead=("Day 2",) if runs else ())
    page.at, seconds, read = ("Site", 0, ()), [10], page.read

    async def with_clock(limit=None):
        title, text = await read()
        seconds[0] += runs
        return title, f"{text}\n{seconds[0]} s"

    me, _ = agent(page)
    monkeypatch.setattr(pagetext, "read_front", with_clock)
    got = asyncio.run(folds.open_all(me, asyncio.run(with_clock())[1], "", set(), 9000, 1e12))
    assert ("[tab Day 2]\nPrice 9" in got.text) is not runs and ('tabs "Day 2"]' in got.text) is runs
