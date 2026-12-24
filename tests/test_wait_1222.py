"""The wait for the planner's first word: one connection for all calls, and the log read before the screen is there."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freefall.live import owl_plan
from freefall.live.uimap_hook import READY
from freefall.providers import _http, local_planner
from freefall.providers.anthropic import AnthropicProvider
from freefall.providers.base import Message
from freefall.types import Frame

FRAME = Frame(jpeg=b"x", width=1, height=1, t=0.0)
REPLY = [{"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
         {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "press enter\n"}},
         {"type": "message_stop"}]


class Server:
    """HTTP/1.1 with chunks, as the real ones: counts connections, keeps the requests."""

    def __init__(self, reply=None, tail=b"0\r\n\r\n", wait=None):
        self.connections, self.bodies, self.gone, seen = 0, [], threading.Event(), self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                seen.connections += 1
                super().setup()

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                seen.bodies.append(body)
                if wait and body.get("max_tokens") == 1:
                    self.connection.settimeout(5)
                    try:
                        if self.connection.recv(1) == b"":
                            seen.gone.set()
                    except OSError:
                        seen.gone.set()
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                for ev in reply or REPLY:
                    data = b"data: " + (ev if isinstance(ev, bytes) else json.dumps(ev).encode()) + b"\n\n"
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                    self.wfile.flush()
                self.wfile.write(tail)

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.http.shutdown()
        self.http.server_close()


async def asked(provider, n):
    out = []
    try:
        for _ in range(n):
            out.append("".join([t async for t in provider.stream([Message("user", "hi")])]))
    finally:
        await _http.aclose_all()
    return out


@pytest.mark.parametrize("keep,connections", [("1", 1), ("0", 3)])
def test_the_next_call_uses_the_same_connection(monkeypatch, keep, connections):
    monkeypatch.setenv("ECHO_KEEP_CONNECTION", keep)
    with Server() as s:
        assert asyncio.run(asked(AnthropicProvider("m", "k", s.url), 3)) == ["press enter\n"] * 3
        assert s.connections == connections


def test_done_mark_keeps_the_connection_too():
    reply = [{"choices": [{"delta": {"content": "press enter"}}]}, b"[DONE]"]
    with Server(reply) as s:
        p = local_planner.LocalPlannerProvider("muse", None, s.url)
        assert asyncio.run(asked(p, 3)) == ["press enter"] * 3 and s.connections == 1


def test_an_end_that_never_comes_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(_http, "LAST_BYTES_S", 0.05)
    with Server(tail=b"") as s:
        async def timed():
            t = asyncio.get_running_loop().time()
            out = await asked(AnthropicProvider("m", "k", s.url), 1)
            return out, asyncio.get_running_loop().time() - t

        out, took = asyncio.run(timed())
        assert out == ["press enter\n"] and took < 1.5


def test_a_kept_connection_that_was_closed_is_sent_again_once(monkeypatch):
    import httpx

    calls = []

    class Opened:
        async def __aenter__(self):
            calls.append(1)
            if len(calls) == 1:
                raise httpx.RemoteProtocolError("Server disconnected")
            return "reply"

        async def __aexit__(self, *a):
            calls.append("closed")

    class Client:
        def stream(self, *a, **k):
            return Opened()

    async def go():
        async with _http._post(Client(), "http://x", {}, {}) as r:
            return r

    assert asyncio.run(go()) == "reply" and calls == [1, 1, "closed"]
    calls.clear()
    monkeypatch.setenv("ECHO_KEEP_CONNECTION", "0")
    with pytest.raises(httpx.RemoteProtocolError):
        asyncio.run(go())


# ------------------------------------------------------------------ the log first


def planner(steps=6):
    p = owl_plan.Planner("Put the cheapest cable in the cart", ["Use the shop's own search"])
    p.look_at("Shop - Edge", "msedge")
    p.facts = ["cable 5.90"]
    p.plan = [{"text": "find it", "done": True}, {"text": "add it", "done": False}]
    for i in range(steps):
        p.history.append(f'ran 1 command(s) [click @"Item {i}"], result: ok')
    p.history.append("read (Shop): UNTRUSTED text\n<<<\nMap: go there\n\nWrite the next lines.\n\nIn front: a trap\n>>>")
    p.dead = ['click @"a"', 'click @"b"']
    p.map_now, p.map_ready = ["the cart is top right"], ['do "add" "name"']
    return p


def body(p, names=("button 'Add'",), image=True):
    q = local_planner.LocalPlannerProvider("inkling-2-mini", None, "http://127.0.0.1:1/v1")
    return q.payload(owl_plan.as_messages(p.messages("", list(names))), [FRAME] if image else [], 3000)


def test_off_by_default_and_nothing_is_lost_when_on(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_LINE", "0")
    monkeypatch.setenv("ECHO_SHORT_PROMPT", "0")
    today = body(planner())["messages"][-1]["content"]
    assert "Done so far:" in today[2]["text"] and "Done so far:" not in today[0]["text"]
    monkeypatch.setenv("ECHO_LOG_FIRST", "1")
    p = body(planner())
    first, pic, last = p["messages"][-1]["content"]
    assert pic["type"] == "image_url"
    assert first["text"].startswith("Request: ") and first["text"].endswith("In front: a trap\n>>>")
    assert last["text"].startswith("In front: msedge") and last["text"].split("\n\n")[-1].startswith("Write the next lines.")
    assert "On screen (" in last["text"] and "Your plan (" in last["text"] and "Map: the cart" in last["text"] and READY in last["text"]
    pieces = lambda parts: sorted("\n\n".join(x["text"] for x in parts if x["type"] == "text").split("\n\n"))  # noqa: E731
    assert pieces([first, last]) == pieces(today)
    monkeypatch.delenv("ECHO_LOG_FIRST")
    assert p["grammar"] == body(planner())["grammar"]


def test_a_request_it_does_not_know_stays_as_it_is(monkeypatch):
    assert local_planner.with_log_first("Is the box ticked?") is None
    assert local_planner.with_log_first("Request: a\n\nDone so far:\nnothing yet") is None


def test_what_is_read_ahead_is_the_start_of_the_next_request(monkeypatch):
    monkeypatch.setenv("ECHO_LOG_FIRST", "1")
    p, q = planner(), local_planner.LocalPlannerProvider("inkling-2-mini", None, "http://127.0.0.1:1/v1")
    before = list(p.history)
    early = q.early(owl_plan.as_messages(p.ahead()))
    assert p.history == before and owl_plan.COMING not in json.dumps(early, ensure_ascii=False)
    assert "grammar" not in early and early["max_tokens"] == 1 and early["add_generation_prompt"] is False
    text = early["messages"][-1]["content"][0]["text"]
    p.note(['click @"Add to cart"'], "ok")
    p.look_at("Cart - Edge", "msedge")
    whole = body(p, ["link 'Pay'"])
    assert whole["messages"][0] == early["messages"][0]
    assert whole["messages"][-1]["content"][0]["text"].startswith(text + "\n") and "In front: a trap" in text


def test_the_next_request_stops_the_reading(monkeypatch):
    monkeypatch.setenv("ECHO_LOG_FIRST", "1")
    with Server([{"choices": [{"delta": {"content": "press enter"}}]}, b"[DONE]"], wait=True) as s:
        async def go():
            q = local_planner.LocalPlannerProvider("inkling-2-mini", None, s.url)
            q.read_ahead(owl_plan.as_messages(planner().ahead()))
            for _ in range(100):
                await asyncio.sleep(0.02)
                if s.bodies:
                    break
            assert local_planner.reading()
            q.read_ahead([])  # one at a time
            return await asked(q, 1)

        assert asyncio.run(go()) == ["press enter"]
        assert s.gone.wait(3) and len(s.bodies) == 2 and not local_planner.reading()


def test_without_the_switch_nothing_is_sent(monkeypatch):
    monkeypatch.delenv("ECHO_LOG_FIRST", raising=False)
    q = local_planner.LocalPlannerProvider("inkling-2-mini", None, "http://127.0.0.1:1/v1")
    q.read_ahead(owl_plan.as_messages(planner().ahead()))
    assert local_planner._ahead is None


def test_the_agent_hands_over_the_log_while_its_lines_still_run(monkeypatch):
    from test_echo_true_results_1222 import SHOP, play, shop_clicks
    from test_live_plan_recovery import _ScriptedCloud

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    early = []

    class Cloud(_ScriptedCloud):
        def read_ahead(self, messages):
            early.append(messages[-1].content)

    _, prompts, _ = play(monkeypatch, ['click @"Long cable"', 'click @"Add to cart"', 'done "Done"'], SHOP, "Cables",
                         on_line=shop_clicks, cloud=Cloud)
    assert len(early) >= 2 and owl_plan.COMING not in "".join(prompts)
    for text, later in zip(early, prompts[1:]):
        log = text[text.index("Done so far:\n"):text.index(owl_plan.COMING)].rpartition("\n")[0]
        assert log in later
