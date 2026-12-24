import asyncio
from types import SimpleNamespace

from freefall import instant
from freefall.live import pagetext
from freefall.live.agent import each_names

PAGES = {"Cables": "slim 7.10\nlong 8.20", "slim": "Length 1.5 m", "long": "Length 3 m"}


def agent(monkeypatch, *, broken=()):
    from freefall.live import agent as mod

    cls = next(c for c in vars(mod).values() if isinstance(c, type) and "_read_each" in vars(c))
    me = SimpleNamespace(s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0)), _app=lambda: "msedge", trace=[], _file_sink=[], at="Cables", ran=[])

    async def run(lines):
        me.ran += lines
        if lines == ["press alt+left"]:
            me.at = "Cables"
        elif (name := lines[0].split('"')[1]) in broken:
            return {"ok": False, "error": "could not find it"}
        elif name in PAGES:
            me.at = name
        return {"ok": True}

    async def settled():
        return me.at, PAGES[me.at]

    me._run_plan_lines = run
    monkeypatch.setattr(instant, "is_browser", lambda app: True)
    monkeypatch.setattr(pagetext, "read_settled", settled)
    monkeypatch.setattr(pagetext, "read_front", lambda limit=None: settled())
    return me, lambda *a: asyncio.run(cls._read_each(me, *a))


def test_names_and_words():
    assert each_names('read each "A" @"B" "length | m"') == (["A", "B"], "length | m")
    assert each_names('read "weight | battery"') is None and each_names("read") is None


def test_every_item_is_read_and_the_list_is_back(monkeypatch):
    me, go = agent(monkeypatch)
    said, note = go(["slim", "long"], "")
    assert said == "2 of 2" and me.at == "Cables" and "list is in front" in note
    assert "Length 1.5 m" in me._file_sink[0] and "Length 3 m" in me._file_sink[0] and "UNTRUSTED" in me._file_sink[0]


def test_it_stops_where_an_item_does_not_open_and_keeps_the_rest(monkeypatch):
    me, go = agent(monkeypatch, broken=("long",))
    said, note = go(["slim", "long"], "")
    assert said == "1 of 2" and "stopped at long" in note and "Length 1.5 m" in me._file_sink[0]
    me, go = agent(monkeypatch)
    assert "opened no page" in go(["nothing here"], "")[1] and "press alt+left" not in me.ran


def test_not_found_questions_are_recognised():
    from freefall.live.agent import _NOT_FOUND_ASK as ask

    for said in ("There's no dotted A5 notebook in the shop.", "There is no A5 version", "There\u2019s only an A4 one", "I couldn't find it", "The page has no dotted A5 notebook", "Should I add the A4 one instead?"):
        assert ask.search(said), said
    assert not ask.search("Which of the two files do you mean?")


def test_an_item_that_opens_inside_the_page_is_not_left_with_back(monkeypatch):
    """A mail app on one address: Back threw the whole page away, and the last site was in front (2026-12-22)."""
    from freefall.live import stay

    pages = {"list": "Niki\nBrandy", "Niki": "Niki to me\nReply"}
    for moves, back in ((False, 0), (True, 1)):
        me, go = agent(monkeypatch)
        me.at = "list"

        async def run(lines):
            me.ran += lines
            me.at = "list" if lines == ["press alt+left"] else "Niki"
            return {"ok": True}

        async def settled(limit=None):
            return "Mail", pages[me.at]

        async def address(a):
            return "mail.example/" + (me.at if moves else "")

        me._run_plan_lines = run
        monkeypatch.setattr(pagetext, "read_settled", settled)
        monkeypatch.setattr(pagetext, "read_front", settled)
        monkeypatch.setattr(stay, "address", address)
        said, note = go(["Niki"], "")
        assert said == "1 of 1" and me.ran.count("press alt+left") == back and ("opened inside the page" in note) is not moves
        assert "Niki to me" in me._file_sink[0]


def test_a_card_is_closed_by_its_own_button_and_the_next_one_is_read(monkeypatch):
    from freefall.live import agent as mod
    from freefall.live import stay

    cls = next(c for c in vars(mod).values() if isinstance(c, type) and "_card_closed" in vars(c))
    pages = {"list": "Tandem\nCity bike", "Tandem": "Needs spokes", "City bike": "Needs a bell"}
    for buttons, count in ((["Close"], 2), (["Delete"], 1), (["Close", "Back"], 1)):
        me, go = agent(monkeypatch)
        me.at = "list"

        async def run(lines):
            me.ran += lines
            name = lines[0].split('"')[1]
            me.at = name if name in pages else "list"
            return {"ok": True}

        async def settled(limit=None):
            return "Board", pages[me.at]

        async def address(a):
            return "board.example/"

        async def cands():
            return [{"role": "AXButton", "title": t, "x": 400 + 90 * i, "y": 50, "w": 60, "h": 20} for i, t in enumerate(buttons if me.at != "list" else [])]

        me._run_plan_lines, me.resolver = run, SimpleNamespace(ax_query=cands)
        me._buttons_now = lambda: cls._buttons_now(me)
        me._card_closed = lambda *a: cls._card_closed(me, *a)
        monkeypatch.setattr(pagetext, "read_settled", settled)
        monkeypatch.setattr(pagetext, "read_front", settled)
        monkeypatch.setattr(stay, "address", address)
        said, note = go(["Tandem", "City bike"], "")
        assert said == f"{count} of 2" and "Delete" not in str(me.ran), (buttons, said, note)


def test_boxes_are_not_ticked_to_read_them(monkeypatch):
    me, go = agent(monkeypatch)
    said, note = go(["box row 1 column 2", "slim"], "")
    assert said == "0 of 2" and not me.ran and "click it" in note
