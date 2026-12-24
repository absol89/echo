"""Eve's branch: a request made while the vision model loads waits for it (it took 72 s on a GTX 1070, 2026-12-24)."""
import asyncio

import httpx
import pytest
from test_eve_planner import _frame, ask, described, provider, started_by_eve, text_only  # noqa: F401

from freefall.live import resolve, screen_stream, vision_ready
from freefall.providers import eve
from freefall.providers.base import PlannerStop


class Server:
    """llama-server: `before` answers of /health, then it is up. "off" is a closed port."""

    def __init__(self, *before, then=200):
        self.before, self.then, self.health, self.asked = list(before), then, 0, 0

    def __call__(self, request):
        if request.url.path == "/health":
            self.health += 1
            state = self.before.pop(0) if self.before else self.then
            if state == "off":
                raise httpx.ConnectError("refused")
            if state == "slow":
                raise httpx.ReadTimeout("busy")
            return httpx.Response(state, json={})
        self.asked += 1
        assert not self.before, "asked before it was loaded"
        return described(request)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(vision_ready, "POLL_S", 0.01)


@pytest.fixture
def told(monkeypatch):
    said = []

    async def say(text):
        said.append(text)

    monkeypatch.setattr(vision_ready, "say", say)
    return said


def plan(server):
    p = provider(text_only)
    p.vision_transport = httpx.MockTransport(server)
    return ask(p.for_kind("plan"), images=[_frame()])


def test_a_request_waits_for_the_model_and_the_bar_says_so(told, monkeypatch):
    monkeypatch.setattr(eve, "DESCRIBE_LIMIT_S", 0.3)  # loading takes longer than looking may
    monkeypatch.setattr(vision_ready, "POLL_S", 0.1)
    server = Server("off", 503, 503, "slow", 503, 503)
    plan(server)
    assert server.asked == 1 and told == [vision_ready.LOADING, "Thinking…"]
    assert "still loading" in vision_ready.LOADING  # bridge.py looks for these words


def test_nothing_is_said_when_it_is_up(told):
    server = Server()
    plan(server)
    assert (server.health, server.asked, told) == (1, 1, [])


@pytest.mark.parametrize("state, limit, words", [("off", "START_LIMIT_S", "did not start"), (503, "LOAD_LIMIT_S", "still loading after"),
                                                 ("slow", "LOAD_LIMIT_S", "still loading after")])
def test_it_gives_up_with_a_clear_message(state, limit, words, monkeypatch, capsys):
    monkeypatch.setattr(vision_ready, limit, 0.05)
    server = Server(then=state)
    with pytest.raises(PlannerStop, match=words):
        plan(server)
    assert server.asked == 0 and screen_stream._checks_waiting == 0
    assert "describe failed: not loaded after " in capsys.readouterr().err


def test_a_stop_ends_the_wait_at_once():
    async def go():
        server = Server(then=503)
        p = provider(text_only)
        p.vision_transport = httpx.MockTransport(server)
        task = asyncio.create_task(p._describe([_frame()]))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        n = server.health
        await asyncio.sleep(0.05)
        assert n > 1 and server.health == n and screen_stream._checks_waiting == 0

    asyncio.run(go())


def test_only_a_server_on_this_pc_is_waited_for():
    server = Server(then=503)
    assert asyncio.run(vision_ready.until_loaded("https://example.com/v1", httpx.MockTransport(server))) is False
    assert server.health == 0


def test_a_click_waits_too(monkeypatch):
    server = Server(503, 503)
    grounder = resolve.SwoopGrounder("minicpm:http://127.0.0.1:8081/v1", transport=httpx.MockTransport(server))

    async def locate(target, frame, within=None, hide=None):
        assert not server.before
        return 5, 6

    monkeypatch.setattr(grounder, "locate", locate)
    r = resolve.Resolver.__new__(resolve.Resolver)
    r.grounder, r._ground_cache, r.request, r.last_cands = grounder, {}, "", []
    monkeypatch.setattr(r, "_stay_in_page", lambda t, f, pt: pt, raising=False)
    monkeypatch.setattr(r, "_left_page", lambda t, f, pt: None, raising=False)
    assert asyncio.run(r._ground("Save", None)) == (5, 6) and server.health == 3
