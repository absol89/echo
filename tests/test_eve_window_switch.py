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


OPEN = [
    {"window": "7:1:1:[]", "app": "calculatorapp", "title": "Calculator", "screen": "left screen", "minimized": False, "front": True},
    {"window": "8:2:1:[]", "app": "notepad", "title": "Shopping - Notepad", "screen": "right screen", "minimized": False, "front": False},
    {"window": "9:3:1:[]", "app": "msedge", "title": "Divorce lawyers with good reviews - Edge", "screen": "", "minimized": True, "front": False},
]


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
        self.shown = data.get("window")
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
        return {"ok": True, "moved": moved, "touched": self.touched, "window": "7:1:1:[]", "open": OPEN if op == "look" else []}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(eve, "_connection", ("http://127.0.0.1:5123/v1/echo/plan", "secret"))
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")


def run(answers=(PRESS,), during=None, results=None, request="close the popup", **client):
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
        agent.request_text = request
        out = await asyncio.wait_for(agent.tool_operate(request), 20)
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


def test_the_planner_knows_the_windows_and_only_the_titles_that_were_spoken_of():
    """2026-12-24: Notepad was open on the other screen, and Echo did not know of it."""
    agent = SimpleNamespace(open_windows=OPEN)
    said = frontwin.others(agent, "write hello in the open Notepad with my name")
    assert 'window 2: notepad (right screen, "Shopping - Notepad")' in said and "window 3: msedge (minimized)" in said
    assert "It is on the left screen, and the picture shows only that screen" in said and "ivorce" not in said
    assert "Shopping" not in frontwin.others(agent, "add 2 and 3")
    assert "Shopping" in frontwin.others(agent, "add milk to my shopping list")
    assert "ivorce" in frontwin.others(agent, "close that page in Edge")
    assert frontwin.others(SimpleNamespace(), "anything") == ""
    one = [{**OPEN[0], "screen": ""}]
    assert frontwin.others(SimpleNamespace(open_windows=one), "anything") == ""


def test_an_open_window_comes_forward_and_nothing_runs_in_it_unseen():
    r = run(({"lines": ['open "window 2"', "press delete"], "end": None, "text": ""}, PRESS))
    assert "window 2: notepad" in r.seen[0]["text"]
    assert "show" in r.pc.asked and r.ran == ["press escape"]  # the client never gets the line, nor what stood after it
    assert frontwin.SHOWN[:30] in r.seen[1]["text"]


def test_a_window_that_is_not_in_the_list_is_said():
    r = run(({"lines": ['open "window 9"'], "end": None, "text": ""}, PRESS))
    assert "show" not in r.pc.asked and r.ran == ["press escape"] and "no such window" in r.seen[1]["text"]


def test_a_window_the_request_names_is_looked_at_whatever_is_in_front():
    """Eric, 2026-12-24: with two screens, what is visible counts, not what is in front."""
    r = run(request="write hello in Notepad on the right screen")
    assert r.pc.asked[:2] == ["look fresh", "show"] and "show" not in r.pc.asked[2:]
    assert "It is on the right screen" in r.seen[0]["text"] and "window 1: calculatorapp (left screen)" in r.seen[0]["text"]


def test_which_window_a_request_names():
    calc, note, edge = OPEN
    left = {**note, "window": "10:2:1:[]", "screen": "left screen"}
    ask = frontwin.asked_for
    assert ask(OPEN, "type hello in Notepad") is note
    assert ask([calc, note, left], "type hello in Notepad") is None  # the planner picks, or asks
    assert ask([calc, note, left], "type hello in Notepad on the left screen") is left
    assert ask([calc, {**note, "covered": True}], "type hello in Notepad")["window"] == note["window"]
    assert ask(OPEN, "add 2 and 3 in Calculator and write it in Notepad") is None  # two programs: the planner orders them
    assert ask(OPEN, "add 2 and 3 in Calculator") is None  # in front already
    assert ask(OPEN, "write hello in a new Notepad") is None and ask(OPEN, "write a poem") is None
    assert "mostly covered" in frontwin.others(SimpleNamespace(open_windows=[calc, {**note, "covered": True}]), "x")
