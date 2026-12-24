"""`read` before the lines that act: they were thrown away although the planner had the whole page in front of it."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.live import ahead, pagetext
from freefall.live.agent import LiveAgent
from freefall.live.pagetext import _only_ticks, read_settled

PAGE = "Delete a file ending with .png\nWelcome! Type help for a list.\nuser$\nTime left: 55 / 65sec\nFields and choices on the page:\nfield: = (empty)"
LIST = {"Delete a file ending with ", ".png", "Welcome! Type help for a list.", "user$", "Time left:", "58 / 65sec", "OK"}


def test_what_the_list_says_is_nothing_new():
    a = SimpleNamespace(_told=LIST)
    assert ahead.nothing_new(a, "T", PAGE, True)
    assert not ahead.nothing_new(a, "T", PAGE, False)  # something ran: the number may be the answer
    assert not ahead.nothing_new(a, "T", PAGE + "\nfield: = 7", True) and not ahead.nothing_new(a, "T", "The price is 9 euros\n" + PAGE, True)
    assert not ahead.nothing_new(a, "T", "this window does not share its text", True)


def test_what_was_read_before_is_nothing_new_as_long_as_it_is_the_same():
    a = SimpleNamespace(_told=set())
    ahead.remember_shown(a, "T", "Total: 12\nPay")
    assert ahead.nothing_new(a, "T", "Total: 12\nPay", False)
    assert not ahead.nothing_new(a, "T", "Total: 13\nPay", False) and not ahead.nothing_new(a, "Other", "Total: 12\nPay", False)


def test_a_clock_does_not_keep_a_page_from_resting():
    assert _only_ticks("a\nleft 61 / 65", "a\nleft 60 / 65") and _only_ticks("12:59", "13:00")
    for a, b in (("total 5", "total 7"), ("5\n6", "4\n5"), ("a", "b"), ("5 found", "4 left")):
        assert not _only_ticks(a, b)
    now, n = [0.0], [90.0]

    async def read():
        return "T", f"Quiz\nTime left: {int(n[0] - now[0])}"

    async def sleep(s):
        now[0] += s
    asyncio.run(read_settled(read, sleep=sleep, clock=lambda: now[0]))
    assert now[0] < 1.5


@pytest.mark.parametrize("page, lines, ran, ends", [
    (PAGE, ["read", 'click @"user$"', "press enter"], ['click @"user$"', "press enter"], False),
    ("Your total is 99\n" + PAGE, ["read", 'click @"user$"'], [], True),
    (PAGE, ["read"], [], True)])
def test_the_lines_after_it_run(monkeypatch, page, lines, ran, ends):
    async def front(limit=None):
        return "T", page

    did = []
    monkeypatch.setattr(pagetext, "read_front", front)
    monkeypatch.setattr(pagetext, "read_settled", front)
    a = SimpleNamespace(_told=LIST, recipe=None, s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0), ring=SimpleNamespace(seq=0)), _file_sink=[], trace=[],
                        _user_rests=lambda _lines: asyncio.sleep(0))
    turn = LiveAgent._run_lines_in_turn

    async def inner(batch, **k):
        did.extend(batch)
        return {"ok": True, "done": list(batch)}

    a._run_lines_in_turn = inner
    a._run_batch = inner
    a._settle_between_chunks = lambda *x: asyncio.sleep(0)
    out = asyncio.run(turn(a, lines))
    assert did == ran and bool(out.get("replan")) is ends
    if lines == ["read"]:
        assert out["replan_note"] == ahead.KNOWN
