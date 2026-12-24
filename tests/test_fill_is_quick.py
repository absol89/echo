"""Echo: `fill` on fields that are not there answers in about 2 s, whatever their number, and looks do not pile up.

"Hours", "Minutes" and "AM/PM" in a busy window: 20 s until "NOT found" (2026-12-22)."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from freefall.live import agent as live_agent
from freefall.live.agent import LiveAgent


class Clock:
    """Time that only passes when somebody waits."""

    def __init__(self, monkeypatch):
        self.now = 100.0
        monkeypatch.setattr(live_agent, "time", SimpleNamespace(monotonic=lambda: self.now, time=time.time, perf_counter=time.perf_counter))
        real = asyncio.sleep

        async def sleep(s, *a):
            self.now += s
            await real(0)

        monkeypatch.setattr(live_agent.asyncio, "sleep", sleep)


def form(monkeypatch, fields=(), *, answer_s=0.0, look_s=0.0, late=None):
    """An agent in front of a form with these fields. `late`: (seconds, name) of one that comes later."""
    clock, asked, looks = Clock(monkeypatch), [], []
    t0 = clock.now

    async def ax_fill(pairs):
        clock.now += answer_s
        asked.append([p[0] for p in pairs])
        there = [*fields, *([late[1]] if late and clock.now - t0 >= late[0] else [])]
        return [(n, "value", "slider") if n in there else (n, "missing", "") for n, *_ in pairs]

    async def look(a):
        clock.now += look_s
        looks.append(clock.now)
        return []

    async def quiet():
        return None

    monkeypatch.setattr(live_agent.forms, "look", look)
    a = object.__new__(LiveAgent)
    a.s, a.steer_notes, a.job_id, a.last_act_t = SimpleNamespace(state={"front_program": "msedge"}, ax_fill=ax_fill), [], 1, 5.0
    a.wait_voice = quiet
    return a, clock, asked, looks


LINE = 'fill "Hours" "7" "Minutes" "49" "AM/PM" "PM"'


def test_missing_fields_wait_once_together(monkeypatch):
    a, clock, asked, looks = form(monkeypatch)
    out = asyncio.run(a._fill(LINE))
    assert clock.now - 100 <= 2.1 and len(asked) == 6
    assert "NOT found or not fillable: Hours, Minutes, AM/PM" in out["done"][0]
    assert 'click @"the box next to Hours", then type' in out["replan_note"]


def test_a_busy_window_is_not_asked_again_and_again(monkeypatch):
    a, clock, asked, looks = form(monkeypatch, answer_s=1.5, look_s=1.5)
    asyncio.run(a._fill(LINE))
    assert len(asked) == 1 and len(looks) <= 2 and clock.now - 100 <= 4.6  # it was 20 s


def test_the_same_fill_again_answers_at_once_unless_something_was_done(monkeypatch):
    a, clock, asked, _ = form(monkeypatch)
    asyncio.run(a._fill(LINE))
    before, n = clock.now, len(asked)
    asyncio.run(a._fill(LINE))
    assert clock.now == before and len(asked) == n + 1
    a.last_act_t = 6.0  # a click: the fields may be on their way now
    asyncio.run(a._fill(LINE))
    assert clock.now - before > 1


def test_a_field_that_comes_late_is_still_filled(monkeypatch):
    a, clock, _, _ = form(monkeypatch, late=(1.0, "Hours"))
    monkeypatch.setattr(live_agent.controls, "after_fill", none_wrong)
    out = asyncio.run(a._fill('fill "Hours" "7"'))
    assert out["done"] == ['fill: Hours = "7" -> ok'] and a._no_fields == ()


async def none_wrong(*a):
    return {}, {}, {}


def test_a_name_with_its_kind_before_it_is_the_name(monkeypatch):
    a, clock, asked, _ = form(monkeypatch, fields=("Hours", "Minutes"))
    monkeypatch.setattr(live_agent.controls, "after_fill", none_wrong)
    out = asyncio.run(a._fill('fill "slider Hours" "7" "slider \'Minutes\'" "49"'))
    assert out["ok"] and not out.get("replan") and out["done"] == ['fill: Hours = "7", Minutes = "49" -> ok']
    a, *_ = form(monkeypatch)
    assert "slider Hours" in asyncio.run(a._fill('fill "slider Hours" "7"'))["done"][0]  # told as it was written


# ------------------------------------------------------------------ looks that nobody waits for any more

@pytest.fixture
def session(monkeypatch):
    from freefall.config import Config
    from freefall.server.session import Session

    s, sent = Session(Config(decider="fake")), []

    async def emit(kind, **data):
        sent.append(data["query_id"])

    s.emit = emit
    yield s, sent
    s.tasks.close()


async def answer(s, key):
    await s.receive(json.dumps({"type": "ax.result", "data": {"query_id": key, "elements": [{"title": key}]}}))


def test_a_look_that_was_given_up_is_answered_before_the_next_is_asked(session):
    s, sent = session

    async def go():
        for _ in range(3):  # three impatient looks at a window that is busy
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.02):
                    await s.ax_query()
        assert len(sent) == 1
        look = asyncio.create_task(s.ax_query())
        await asyncio.sleep(0.01)
        assert len(sent) == 1
        await answer(s, sent[0])
        await asyncio.sleep(0.01)
        assert len(sent) == 2 and not look.done()
        await answer(s, sent[1])
        assert (await look)[0]["title"] == sent[1] and s._ax_late is None  # its own answer, not the old one

    asyncio.run(go())


def test_an_answer_that_never_comes_blocks_nothing_for_long(session, monkeypatch):
    from freefall.server import session as server

    s, sent = session
    monkeypatch.setattr(server, "AX_LATE_S", 0.05)

    async def go():
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.02):
                await s.ax_query()
        look = asyncio.create_task(s.ax_query())
        await asyncio.sleep(0.1)
        assert len(sent) == 2
        await answer(s, sent[1])
        assert await look

    asyncio.run(go())


def test_looks_that_are_answered_in_time_are_not_held_up(session):
    s, sent = session

    async def go():
        both = [asyncio.create_task(s.ax_query()) for _ in range(2)]
        await asyncio.sleep(0.01)
        assert len(sent) == 2
        for key in list(sent):
            await answer(s, key)
        assert all(await asyncio.gather(*both))

    asyncio.run(go())
