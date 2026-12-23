"""Eve's planner can think for a minute. Using the PC meanwhile must not throw its request away: the answer
waits until the user rests, and only input while Echo acts is a takeover."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from test_eve_planner import ok, provider
from test_live_plan_recovery import _frame, _make_agent

from freefall.config import Config
from freefall.live import agent as live_agent
from freefall.providers import eve
from freefall.server import session as server
from freefall.server.session import Session

PRESS = {"lines": ["press escape"], "end": "done", "text": "Closed"}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(eve, "_connection", ("http://127.0.0.1:5123/v1/echo/plan", "secret"))
    monkeypatch.setattr(live_agent, "USER_QUIET_S", 0.15)
    monkeypatch.setattr(server, "WATCH_AGAIN_S", 0.02)
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")


def nack(scope="user-input", cmd_ids=()):
    return json.dumps({"type": "computer.input.nack", "data": {"scope": scope, "cmd_ids": list(cmd_ids), "released": []}})


def run(during, *, answers=(PRESS,), acting=None, finish=()):
    """One task. `during(session, agent, turn)` runs while the planner thinks, `acting(session)` while a line runs."""
    seen, ran, sent, cancelled = [], [], [], []

    async def go():
        async def think(request):
            seen.append(json.loads(request.content))
            turn = len(seen)
            try:
                if turn == 1:
                    await during(session, agent, turn)
                await asyncio.sleep(0.02)
            except asyncio.CancelledError:
                cancelled.append(turn)
                raise
            return ok(answers[min(turn, len(answers)) - 1])

        async def live_act(lines):
            ran.append((asyncio.get_running_loop().time(), lines[0]))
            if acting is not None:
                await acting(session, agent)
            ring.push(_frame("gray", seq_t=5.0))
            return [f"{lines[0]} (ok)"]

        async def send(raw):
            sent.append(json.loads(raw))

        agent, _, ring = _make_agent(live_act)
        planner = provider(None)
        planner.transport = httpx.MockTransport(think)
        agent._plan_cloud_provider = lambda: planner
        agent.job_open = True
        agent.backend._busy = True
        session = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        session.live = agent
        task = asyncio.create_task(agent.tool_operate("close the popup"))
        agent.tasks.add(task)
        try:
            out = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 10)
            await asyncio.gather(*finish)
            return out
        finally:
            session.live = None
            await session.close()

    out = asyncio.run(go())[0]
    return SimpleNamespace(out=out, seen=seen, ran=ran, sent=sent, cancelled=cancelled)


def test_using_the_pc_keeps_the_request_and_the_step_waits_for_rest():
    last = []

    async def during(session, _agent, _turn):
        for _ in range(3):
            await session.receive(nack())
            last.append(asyncio.get_running_loop().time())
            await asyncio.sleep(0.05)

    r = run(during)
    assert r.out["ok"] is True and r.out["summary"] == "Closed", r.out
    assert len(r.seen) == 1 and not r.cancelled
    assert r.ran[0][1] == "press escape" and r.ran[0][0] - last[-1] >= 0.14
    labels = [e["data"] for e in r.sent if e["type"] == "computer.label.updated"]
    assert {"label": "Paused", "detail": "over"} in labels  # the client's receipt, not a pause the bar shows
    assert not any("continue" in str(d.get("detail")) for d in labels)
    assert any(e["type"] == "live.activity" and e["data"]["active"] for e in r.sent)  # the client reports input again


def test_another_window_in_front_means_a_new_look_and_nothing_runs_before():
    async def during(session, agent, _turn):
        await session.receive(nack())
        agent.s.state["front_title"] = "Something else"

    r = run(during, answers=({"lines": ["press delete"], "end": None, "text": ""}, PRESS))
    assert [line for _, line in r.ran] == ["press escape"]
    assert len(r.seen) == 2 and "another window" in r.seen[1]["text"]


@pytest.mark.parametrize("first", ["press delete", 'type "hello"'])
def test_keys_never_follow_the_user_into_a_place_the_planner_did_not_see(first):
    async def during(session, agent, _turn):
        await session.receive(nack())
        agent.s.ring.push(_frame("blue", seq_t=1.0))  # same window, but the user typed or clicked in it

    r = run(during, answers=({"lines": [first], "end": None, "text": ""}, PRESS))
    assert [line for _, line in r.ran] == ["press escape"]
    assert len(r.seen) == 2 and "this window meanwhile" in r.seen[1]["text"]


@pytest.mark.parametrize(("lines", "looks_again"), [
    (['click @"Save"', 'type "a"'], False), (['open "notepad"'], False), (['remember "x"', "press tab"], True), (['remember "x"'], False),
])
def test_only_keys_without_a_place_of_their_own_need_a_new_look(lines, looks_again):
    async def go():
        agent, _, ring = _make_agent(None)
        agent._planned_on, agent._planned_changes = live_agent.foreground(agent.s), ring.changes
        agent.user_works()
        ring.push(_frame("blue", seq_t=1.0))
        return await agent._user_rests(lines)

    assert bool(asyncio.run(go())) is looks_again


def test_input_while_a_line_runs_is_still_a_takeover():
    async def nothing(*_):
        pass

    takeovers = []

    async def acting(session, agent):
        assert not agent.planner_waits()
        takeovers.append(asyncio.create_task(session.receive(nack(cmd_ids=["c1"]))))
        await asyncio.sleep(1)  # the line is still running when the pause cancels it

    r = run(nothing, acting=acting, finish=takeovers)
    assert isinstance(r.out, asyncio.CancelledError) or r.out["ok"] is False
    assert any(e["data"].get("detail") == "Paused · say continue" for e in r.sent)


def test_esc_twice_still_stops_a_thinking_planner():
    async def during(session, agent, _turn):
        async def live_stop(*_, **__):
            pass

        session.live_stop = live_stop
        await session.receive(nack("escape"))
        await asyncio.sleep(1)

    r = run(during)
    assert r.cancelled == [1] and not r.ran


def test_a_quick_planner_pauses_as_before(monkeypatch):
    monkeypatch.setattr(eve.EveProvider, "first_token_timeout_s", 5.0)

    async def during(session, agent, _turn):
        assert agent.can_pause() and not agent.planner_waits()
        await session.receive(nack())
        assert agent.paused_task is not None
        await asyncio.sleep(1)

    assert run(during).cancelled == [1]
