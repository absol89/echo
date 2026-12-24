"""Eve's branch: the PC is shared. Echo works in its own window, in the user's pauses, and never in the window the user
switched to (live/frontwin.py; the client's half is clients/core/src/front.rs)."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from test_eve_planner import ok, provider
from test_live_plan_recovery import _frame, _make_agent

from freefall.config import Config
from freefall.live import agent as live_agent
from freefall.live import frontwin, steplog
from freefall.providers import eve
from freefall.server.session import Session

PRESS = {"lines": ["press escape"], "end": "done", "text": "Closed"}


class Client:
    """The client's side: whose window is in front, and what it was asked."""

    def __init__(self, ring, busy=0, gone=False):
        self.ring, self.busy, self.gone = ring, busy, gone
        self.front, self.touched, self.asked = "echo", False, []

    async def request(self, key, kind, timeout, **data):
        assert kind == "window.front" and key == data["query_id"] and key.startswith("front_")
        op = data["op"]
        self.asked.append(op + (" fresh" if data["fresh"] else ""))
        if op == "give":
            self.front = "user"
            return {"ok": True}
        if self.gone:
            return {"ok": False, "why": "gone"}
        if self.busy:
            self.busy -= 1
            return {"ok": False, "why": "busy"}
        moved, self.front = self.front != "echo", "echo"
        if moved:
            frame = _frame("white", seq_t=9.0)
            frame.meta["window"] = "7:1:1:[]"
            self.ring.push(frame)
        return {"ok": True, "moved": moved, "touched": self.touched, "window": "7:1:1:[]"}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(eve, "_connection", ("http://127.0.0.1:5123/v1/echo/plan", "secret"))
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")


def run(answers=(PRESS,), during=None, results=None, **client):
    ran, seen, labels = [], [], []

    async def go():
        async def think(request):
            seen.append(json.loads(request.content))
            assert pc.front == "user"  # Echo only thinks: the user has their window
            if during is not None:
                during(pc, agent, len(seen))
            return ok(answers[min(len(seen), len(answers)) - 1])

        async def live_act(lines):
            assert pc.front == "echo"
            ran.append(lines[0])
            ring.push(_frame("gray", seq_t=10.0 + len(ran)))
            return [results.pop(0) if results else f"{lines[0]} (ok)"]

        async def label(name, detail=""):
            labels.append(detail)

        agent, session, ring = _make_agent(live_act, caps=("window.front",))
        pc = Client(ring, **client)
        session.request, session.label = pc.request, label
        planner = provider(None)
        planner.transport = httpx.MockTransport(think)
        agent._plan_cloud_provider = lambda: planner
        agent.request_started()
        out = await asyncio.wait_for(agent.tool_operate("close the popup"), 20)
        agent.request_end()
        await agent._leaving
        return out, pc

    out, pc = asyncio.run(go())
    return SimpleNamespace(out=out, pc=pc, ran=ran, seen=seen, labels=labels)


def test_echo_works_in_its_window_and_the_user_has_theirs_meanwhile(capfd):
    r = run()
    assert r.out["ok"] is True and r.ran == ["press escape"]
    assert r.pc.asked[0] == "look fresh"  # it starts in the window in front
    assert "look fresh" not in r.pc.asked[1:]
    assert r.pc.asked.index("give") < r.pc.asked.index("act")
    assert r.pc.asked[-1] == "give fresh"  # over: Echo has no window any more


def test_a_user_who_goes_on_working_delays_the_step_and_does_not_end_the_task(capfd):
    def during(pc, _agent, turn):
        pc.busy = 3 if turn == 1 else 0

    r = run(during=during)
    assert r.out["ok"] is True and r.ran == ["press escape"]
    assert frontwin.WAITING in r.labels
    log = capfd.readouterr().err
    assert "waiting for the user" in log and "waited" in log


def test_what_the_user_did_in_echos_window_means_a_new_look_before_keys():
    def during(pc, _agent, turn):
        pc.touched = turn == 1

    r = run(({"lines": ["press delete"], "end": None, "text": ""}, PRESS), during=during)
    assert r.ran == ["press escape"] and "worked in this window" in r.seen[1]["text"]


def test_nothing_runs_when_echos_window_is_gone():
    def during(pc, _agent, turn):
        pc.gone = turn == 1

    r = run(({"lines": ["press delete"], "end": None, "text": ""}, PRESS), during=during)
    assert r.ran == ["press escape"] and "closed or did not come" in r.seen[1]["text"]


def test_after_two_steps_that_did_not_run_the_bar_says_what_echo_needs(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(frontwin.asyncio, "sleep", lambda s: real(min(s, 0.01)))
    r = run(({"lines": ["press escape"], "end": None, "text": ""},) * 2 + (PRESS,),
            results=["press escape (stale_target)", "press escape (stale_target)", "press escape (ok)"])
    assert r.ran == ["press escape"] * 3
    assert frontwin.NEEDED in r.labels


def test_an_older_client_is_never_asked():
    async def go():
        agent, session, _ = _make_agent(None)
        session.request = None
        assert await frontwin.look(agent) == (False, "") and await frontwin.act(agent) == ""
        await frontwin.give(agent)

    asyncio.run(go())


def test_the_answer_reaches_whoever_asked():
    async def go():
        sent = []

        async def send(raw):
            sent.append(json.loads(raw))
            if sent[-1]["type"] == "window.front":
                key = sent[-1]["data"]["query_id"]
                asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(session.receive(json.dumps(
                    {"type": "window.front.result", "data": {"query_id": key, "ok": True, "moved": False, "touched": False, "waited_ms": 0}}))))

        session = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        session.capabilities = {"window.front"}
        try:
            return await frontwin.act(SimpleNamespace(s=session))
        finally:
            await session.close()

    assert asyncio.run(go()) == ""


def test_the_log_names_kinds_and_never_what_was_on_the_screen():
    assert steplog.kind('type "my secret"') == "type"
    assert steplog.reason("could not find 'Anna's salary' on screen; visible: Bob, Carl") == "could not find (name) on screen"
    assert "hello" not in steplog.reason('keys refused: "hello" is in front')
    assert live_agent._NO_WINDOW.match('open "Notepad"') and not live_agent._NO_WINDOW.match('click @"OK"')


SENTENCE = 'type "I want to buy something next week."'
CUT = f"{SENTENCE} (error: stale_target: typed 23 of 34 characters, then the user went on using the mouse or keyboard)"


def test_the_rest_of_a_sentence_waits_for_the_user_and_needs_no_new_plan():
    """2026-12-24: the sentence was cut when Eric used the mouse, and a new plan opened a second Notepad for " next week."."""
    r = run(({"lines": [SENTENCE], "end": "done", "text": "Written"}, PRESS), results=[CUT, f"{SENTENCE} (ok)"])
    assert r.ran[:2] == [SENTENCE, SENTENCE]  # the second goes out with go_on: the client types only the rest
    assert not any(line.startswith("open") for line in r.ran)
    assert len([a for a in r.seen if "typed only" in a["text"]]) == 0


def test_a_new_plan_for_the_rest_knows_the_window_and_the_words():
    part = live_agent.typed_part("stale_target: typed 23 of 34 characters, then the user clicked or typed in that window",
                                 SENTENCE, "Untitled - Notepad")
    assert '"Untitled - Notepad"' in part and "do not open the app again" in part
    assert '" next week."' in part


def test_only_the_rest_is_marked_for_the_client():
    from freefall.live.pending import PendingLine

    assert PendingLine.go_on is False and PendingLine.new_window is False
    assert live_agent._ANOTHER_WINDOW.search("write it in a new Notepad window")
    assert not live_agent._ANOTHER_WINDOW.search("write the result in a Notepad document")
