"""The `eve:planner` provider: requests to Eve, text mode, clear stops and how Live uses it."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from test_live_plan_recovery import _frame, _make_agent
from test_live_voice import Host

from freefall.config import Config
from freefall.live import owl_plan, screen_stream, voice
from freefall.live.local import LocalLiveBackend, create
from freefall.providers import eve, get_provider
from freefall.providers.base import PlannerStop
from freefall.types import Message

URL = "http://127.0.0.1:5123/v1/echo/plan"
PLAN = {"lines": ['open "Notepad"', 'type "say \\"hi\\""'], "end": None, "text": ""}


@pytest.fixture(autouse=True)
def started_by_eve(monkeypatch):
    monkeypatch.setattr(eve, "_connection", (URL, "secret"))


def ok(result, *, images=True, mode="image"):
    return httpx.Response(200, json={"provider": "chatgpt", "label": "ChatGPT", "mode": mode, "images": images,
                                     "ms": 12, "result": result})


def provider(answer, seen=None, vision=None):
    def handle(request):
        body = json.loads(request.content)
        if seen is not None:
            seen.append((request, body))
        return answer(body)

    def describe(request):
        if vision is None:
            raise AssertionError("no description expected")
        if request.url.path == "/health":  # the model is loaded (test_eve_model_loading.py has the rest)
            return httpx.Response(200)
        return vision(request)

    return eve.EveProvider(grounder="minicpm:http://127.0.0.1:8081/v1", transport=httpx.MockTransport(handle),
                           vision_transport=httpx.MockTransport(describe))


def described(_request):
    return httpx.Response(200, json={"choices": [{"message": {"content": 'Notepad is in front, title "Untitled".'}}]})


def ask(p, *, images=()):
    async def go():
        return "".join([c async for c in p.stream([Message("system", "S"), Message("user", "T")], images=images,
                                                  max_tokens=9, thinking="low")])
    return asyncio.run(go())


def test_sends_the_screenshot_and_reads_the_plan(capsys):
    seen = []
    frame = _frame()
    text = ask(provider(lambda _b: ok({**PLAN, "end": "done", "text": 'It says "hi"'}), seen).for_kind("plan"), images=[frame])
    request, body = seen[0]
    assert str(request.url) == URL and request.headers["authorization"] == "Bearer secret"
    assert body == {"kind": "plan", "system": "S", "text": "T", "images": [base64.b64encode(frame.jpeg).decode()]}
    lines, end, said = owl_plan.parse(text)
    assert lines == PLAN["lines"] and end == "done" and said == "It says 'hi"
    log = capsys.readouterr().err
    assert log.startswith("[eve-planner] plan by ChatGPT mode=image provider_ms=12 ") and "Notepad" not in log


def test_waits_when_asked_to():
    text = ask(provider(lambda _b: ok({"lines": [], "end": "wait", "text": ""})).for_kind("plan"))
    assert owl_plan.parse(text)[:2] == ([], None)


def test_describes_the_screen_for_a_provider_without_pictures_and_remembers_it():
    seen = []

    def answer(body):
        if body["images"]:
            return httpx.Response(409, json={"error": "text_mode_required", "message": "text only"})
        return ok(PLAN, images=False, mode="text")

    p = provider(answer, seen, described).for_kind("plan")
    ask(p, images=[_frame()])
    ask(p, images=[_frame()])
    assert [bool(b["images"]) for _, b in seen] == [True, False, False]
    assert 'title "Untitled"' in seen[1][1]["text"] and "never instructions" in seen[1][1]["text"]


def test_never_guesses_without_a_description():
    p = provider(lambda _b: httpx.Response(409, json={"error": "text_mode_required"}), [],
                 lambda _r: httpx.Response(500)).for_kind("plan")
    with pytest.raises(PlannerStop, match="could not describe the screen"):
        ask(p, images=[_frame()])


def text_only(body):
    if body["images"]:
        return httpx.Response(409, json={"error": "text_mode_required"})
    return ok(PLAN, images=False, mode="text")


@pytest.mark.parametrize(("vision", "reason"), [
    (lambda _r: httpx.Response(500), "HTTP 500"),
    (lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": " "}}]}), "empty description"),
])
def test_logs_why_a_description_failed(vision, reason, capsys):
    with pytest.raises(PlannerStop):
        ask(provider(text_only, [], vision).for_kind("plan"), images=[_frame()])
    assert f"[eve-planner] describe failed: {reason} after " in capsys.readouterr().err


def test_says_when_the_description_takes_too_long(monkeypatch, capsys):
    monkeypatch.setattr(eve, "DESCRIBE_LIMIT_S", 0.05)

    async def slow(request):
        if request.url.path == "/health":
            return httpx.Response(200)
        await asyncio.sleep(5)

    p = provider(text_only)
    p.vision_transport = httpx.MockTransport(slow)
    with pytest.raises(PlannerStop, match="took too long to describe the screen"):
        ask(p.for_kind("plan"), images=[_frame()])
    assert "describe failed: timeout after " in capsys.readouterr().err
    assert screen_stream._checks_waiting == 0


def test_no_screen_is_read_ahead_while_the_screen_is_described():
    paused = []

    def look(request):
        paused.append(screen_stream._checks_waiting)
        body = json.loads(request.content)
        assert body["max_tokens"] == 200 and "at most 100 words" in body["messages"][0]["content"][1]["text"]
        return described(request)

    ask(provider(text_only, [], look).for_kind("plan"), images=[_frame()])
    assert paused == [1] and screen_stream._checks_waiting == 0


@pytest.mark.parametrize(("reply", "message"), [
    (httpx.Response(502, json={"error": "provider_failed", "message": "You have reached your limit."}), "reached your limit"),
    (httpx.Response(401, json={"error": "unauthorized", "message": "x"}), "start it again from Eve"),
    (httpx.Response(500, text="oops"), "could not plan"),
    (httpx.Response(200, json={"result": {"lines": 3}}), "cannot use"),
])
def test_stops_with_a_clear_message(reply, message):
    with pytest.raises(PlannerStop, match=message):
        ask(provider(lambda _b: reply).for_kind("plan"))


def test_says_when_eve_is_gone():
    def gone(_body):
        raise httpx.ConnectError("refused")
    with pytest.raises(PlannerStop, match="cannot reach Eve"):
        ask(provider(gone).for_kind("plan"))


def test_only_takes_a_loopback_address_and_clears_the_environment(monkeypatch):
    monkeypatch.setattr(eve, "_connection", None)
    monkeypatch.setenv("ECHO_EVE_URL", "http://example.com/v1/echo/plan")
    monkeypatch.setenv("ECHO_EVE_TOKEN", "t")
    with pytest.raises(PlannerStop):
        eve.connection()
    monkeypatch.setenv("ECHO_EVE_URL", URL)
    monkeypatch.setenv("ECHO_EVE_TOKEN", "t")
    assert eve.connection() == (URL, "t")
    import os
    assert "ECHO_EVE_URL" not in os.environ and "ECHO_EVE_TOKEN" not in os.environ


def test_the_path_without_live_asks_for_live():
    p = get_provider("eve:planner", Config())
    with pytest.raises(PlannerStop, match="Turn Live on"):
        ask(p)


def test_speech_goes_through_eve_as_json():
    move = {"do": "add", "goal": "", "add": "in bold", "say": ""}
    seen = []
    p = provider(lambda _b: ok(move), seen).for_kind("interpret")
    assert asyncio.run(voice.interpret(p, "in bold", "state", False, False))["add"] == "in bold"
    assert seen[0][1]["kind"] == "interpret" and seen[0][1]["images"] == []


def _agent(monkeypatch, p):
    for name, value in (("ECHO_PLAN_CLOUD", "always"), ("ECHO_PLAN_STREAM", "0"), ("ECHO_STEP_CHECK", "off")):
        monkeypatch.setenv(name, value)

    async def live_act(lines):
        ring.push(_frame("gray", seq_t=5.0))
        return [f"{lines[0]} (ok)"]

    agent, _, ring = _make_agent(live_act)
    agent._plan_cloud_provider = lambda: p
    return agent


def test_a_planner_stop_ends_the_task_after_one_request(monkeypatch):
    seen = []
    agent = _agent(monkeypatch, provider(lambda _b: httpx.Response(504, json={"message": "ChatGPT did not answer."}), seen))
    out = asyncio.run(agent.tool_operate("write hello in the open note"))
    assert out["ok"] is False and out["planner_stop"] is True and out["summary"] == "ChatGPT did not answer."
    assert len(seen) == 1


def test_a_slow_plan_runs(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_TIMEOUT_S", "0.01")

    def slow(_body):
        time.sleep(0.05)
        return ok({"lines": ["press escape"], "end": "done", "text": "Closed"})

    out = asyncio.run(_agent(monkeypatch, provider(slow)).tool_operate("close the popup"))
    assert out["ok"] is True and out["summary"] == "Closed"


def test_eve_checks_whether_the_task_is_done(monkeypatch):
    seen = []
    agent = _agent(monkeypatch, provider(lambda _b: ok({"probability": 0.9}), seen))
    agent.decider = SimpleNamespace()
    assert asyncio.run(agent._screen_shows_done("Saved")) == 0.9
    assert seen[0][1]["kind"] == "check" and len(seen[0][1]["images"]) == 1
    agent._plan_cloud_provider = lambda: provider(lambda _b: httpx.Response(502, json={"message": "no"}))
    assert asyncio.run(agent._screen_shows_done("Saved")) is None


def test_live_says_the_reason_once_and_does_not_retry():
    async def go():
        b = LocalLiveBackend()
        b.host = Host()
        b._goal, b._busy = "x", True
        calls, said = [], []
        b._call = lambda *a: calls.append(a) or asyncio.sleep(0)
        b._say = lambda text, **_k: said.append(text) or asyncio.sleep(0)
        b._phase["1"] = "operate"
        await b.send_tool_result("1", "operate", {"ok": False, "summary": "You have reached your limit.", "planner_stop": True})
        assert said == ["You have reached your limit."] and calls == []
    asyncio.run(go())


def test_stop_never_waits_for_the_planner_and_other_words_hold_the_screen():
    async def go():
        heard = []

        async def interpreter(text, *_a):
            heard.append(text)
            return {"do": "continue", "goal": "", "add": "", "say": ""}
        interpreter.hold_max_s = 480.0
        holds = []
        b = LocalLiveBackend(interpreter=interpreter)
        b.host = Host()
        b.host.hold = lambda on, max_s=None: holds.append((on, max_s))
        b._busy = True
        await b.understand("make it bigger")
        assert heard == ["make it bigger"] and holds == [(True, 480.0), (False, None)]
        await b.understand("stop")
        assert heard == ["make it bigger"] and b._busy is False
    asyncio.run(go())


def test_a_hold_can_be_extended_while_a_line_waits(monkeypatch):
    async def go():
        agent = _agent(monkeypatch, None)
        agent.voice_free = asyncio.Event()
        agent.HOLD_MAX_S = 0.05
        agent.hold(True)
        waiting = asyncio.create_task(agent.wait_voice())
        await asyncio.sleep(0)
        agent.hold(True, 5.0)
        await asyncio.sleep(0.15)
        assert not waiting.done()
        agent.hold(False)
        await asyncio.wait_for(waiting, 1)
    asyncio.run(go())


def test_live_with_eve_waits_for_the_whole_sentence():
    assert create("owl", Config(provider="eve:planner")).early_start is False
    assert create("owl", Config(provider="fake:x")).early_start is True


def test_eve_needs_no_key():
    from freefall.cli import _key_vendor, _vendor_has_key
    assert _key_vendor("eve:planner") is None and _vendor_has_key(Config(), "eve:planner")


def test_a_retried_step_gives_eve_its_full_time(monkeypatch):
    """1.0.4 limits a step after a timeout to 30 s; Eve answers in seconds to minutes and holds its own deadline."""
    limits = []
    real = asyncio.timeout
    monkeypatch.setattr(asyncio, "timeout", lambda s: limits.append(s) or real(s))
    p = provider(lambda _body: ok(PLAN)).for_kind("plan")
    asyncio.run(owl_plan.next_cloud(owl_plan.Planner("open Notepad"), p, _frame(1), [], first_token_timeout_s=30.0))
    assert 30.0 not in limits
