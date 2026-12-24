"""Echo: a page is read once it has finished loading (it told the user 526 euros, the page ended at 415)."""

import asyncio

import pytest

from freefall.live.pagetext import read_settled


def _run(pages):
    now, n = [0.0], [0]

    async def read():
        n[0] += 1
        return "Flights", pages[min(n[0] - 1, len(pages) - 1)]

    async def sleep(s):
        now[0] += s

    text = asyncio.run(read_settled(read, sleep=sleep, clock=lambda: now[0]))[1]
    return text, now[0]


def test_waits_for_the_new_prices():
    old = "Cheapest\\nFetching results, 26%\\n526 euros".replace("\\n", "\n")
    assert _run([old, old, old, old.replace("26", "80"), "Cheapest\n415 euros"])[0] == "Cheapest\n415 euros"


def test_a_finished_page_costs_a_short_look():
    story = "A story about loading docks and 20% more"
    assert _run([story]) == (story, 0.8)
    assert _run([story]) == (story, pytest.approx(1.2))  # the text of the last read: the click may only be landing


def test_a_click_that_lands_late_is_waited_for():
    assert _run(["The list"])[0] == "The list"
    assert _run(["The list", "The list", "The list", "The page"])[0] == "The page"


def test_never_waits_for_ever():
    assert _run(["Loading..."])[1] <= 5
    assert _run([f"clock {i}" for i in range(99)])[1] <= 4
    assert _run([f"Loading {i}%" for i in range(99)])[1] <= 16


def test_a_web_answer_is_checked_against_the_finished_page(monkeypatch):
    from types import SimpleNamespace

    from freefall.live import agent, pagetext

    async def settled():
        return "Flights", "Cheapest 415 euros " * 20

    monkeypatch.setattr(pagetext, "read_settled", settled)

    def ask(request="Find the cheapest flight and tell me the price", said="526 euros", app="msedge.exe", read_t=-1.0):
        a = SimpleNamespace(request_text=request, last_act_t=5.0, _read_t=read_t, _file_sink=[], trace=[],
                            _app=lambda: app, s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 6.0)))
        check = agent.LiveAgent._read_before_answer
        return asyncio.run(check(a, said)), a._file_sink, asyncio.run(check(a, said))

    first, sink, again = ask()
    assert first and "415" in sink[0] and not again
    assert not ask(read_t=5.5)[0]
    assert not ask(app="notepad.exe")[0]
    assert not ask(request="Rename the file to 12", said="Renamed to 12")[0]
    # No list to pick from, and the finished page says that very number: it is answered at once (2026-12-23).
    assert not ask(request="How much is the flight?", said="It costs 415 euros")[0]
    assert ask(request="How much is the flight?", said="It costs 526 euros")[0]
    assert ask(said="It costs 415 euros")[0]  # "the cheapest": looked at once more
