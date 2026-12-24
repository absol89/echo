"""Planner lookahead: speech prewarm, inter-step capture+AX+prewarm overlap,
stale-frame rejection, and intra-batch target pre-grounding."""

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace

import httpx
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live.lookahead import PlannerLookahead
from freefall.live.resolve import OwlGrounder, Resolver
from freefall.types import Frame


def _frame(color="white", rect=None, size=(1280, 720), seq_t=0.0):
    im = Image.new("RGB", size, color)
    if rect:
        ImageDraw.Draw(im).rectangle(rect, fill="black")
    buf = BytesIO()
    im.save(buf, "JPEG")
    return Frame(buf.getvalue(), size[0], size[1], seq_t)


def test_warm_for_speech_prefetches_ax_and_prewarms_grounder(monkeypatch):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")
    monkeypatch.setenv("ECHO_LOOKAHEAD", "1")

    async def run():
        ring = FrameRing()
        ring.push(_frame("red"))
        ax_calls = []
        warm_started = asyncio.Event()

        async def ax_query():
            ax_calls.append(1)
            await asyncio.sleep(0.02)
            return [{"role": "button", "title": "Search", "x": 100, "y": 100, "w": 80, "h": 30}]

        async def handler(request):
            body = json.loads(request.content)
            if body.get("max_tokens") == 1:
                warm_started.set()
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"coordinate":[500,500]}'}}]})

        grounder = OwlGrounder("owl:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        resolver = Resolver(ax_query, grounder, ring.newest, ring=ring)
        la = PlannerLookahead(ring, resolver)

        la.warm_for_speech()
        await asyncio.wait_for(warm_started.wait(), 2.0)
        ready = await la.take(min_seq=1)
        assert ready is not None
        assert ready.names == ["button 'Search'"]
        assert len(ax_calls) == 1
        assert la.stats["speech_prewarms"] == 1
        assert la.stats["hits"] == 1
        la.cancel()

    asyncio.run(run())


def test_prepare_next_overlaps_post_action_frame_and_drops_stale_changes():
    async def run():
        ring = FrameRing()
        f1 = ring.push(_frame("white"))
        ax_calls = []

        async def ax_query():
            ax_calls.append(ring.seq)
            await asyncio.sleep(0.02)
            return [{"role": "field", "title": f"Field {ring.seq}", "x": 20, "y": 20, "w": 100, "h": 30}]

        resolver = Resolver(ax_query, None, ring.newest, ring=ring)
        la = PlannerLookahead(ring, resolver)

        la.prepare_next(after_seq=f1.seq, wait_s=1.0)
        await asyncio.sleep(0.01)
        f2 = ring.push(_frame("gray"))
        ready = await la.take(min_seq=f2.seq)
        assert ready is not None
        assert ready.frame.seq == f2.seq
        assert ready.names == [f"field 'Field {f2.seq}'"]
        assert la.stats["hits"] == 1

        # If another changed frame lands after lookahead captured, take() rejects it as stale.
        la.prepare_next(after_seq=f2.seq, wait_s=1.0)
        await asyncio.sleep(0.01)
        ring.push(_frame("blue"))
        await asyncio.sleep(0.05)  # let lookahead finish on blue
        ring.push(_frame("green"))  # newer change invalidates it
        assert await la.take(min_seq=f2.seq) is None
        assert la.stats["stale"] == 1
        la.cancel()

    asyncio.run(run())


def test_preground_upcoming_reuses_valid_target_and_drops_on_patch_change():
    async def run():
        ring = FrameRing()
        f1 = ring.push(_frame("white", rect=(200, 200, 260, 230)))
        find_calls = []

        async def ax_query():
            find_calls.append(1)
            await asyncio.sleep(0.01)
            return [
                {"role": "button", "title": "Search", "x": 200, "y": 200, "w": 60, "h": 30},
                {"role": "field", "title": "Query", "x": 10, "y": 10, "w": 100, "h": 30},
            ]

        resolver = Resolver(ax_query, None, ring.newest, ring=ring)
        la = PlannerLookahead(ring, resolver)
        session = SimpleNamespace(ring=ring, state={"front_program": "edge", "front_title": "Home"})

        # Pre-ground next target while current line runs
        la.preground_upcoming(['type "hello"', 'click @"Search"'], session, job_id=7)
        hit = await la.take_pregrounded("Search", session, job_id=7)
        assert hit is not None and (hit.x, hit.y) == (230, 215)
        assert la.stats["preground_hits"] == 1

        # Never pre-ground across a disruptive open/scroll
        la.preground_upcoming(['open "Notepad"', 'click @"Search"'], session, job_id=7)
        assert await la.take_pregrounded("Search", session, job_id=7) is None

        # If pixels around the pre-grounded target changed, drop it cleanly
        la.preground_upcoming(['click @"Search"'], session, job_id=8)
        await asyncio.sleep(0.03)
        ring.push(_frame("red"))  # pixels at (230, 215) changed from black to red
        assert await la.take_pregrounded("Search", session, job_id=8) is None
        la.cancel()

    asyncio.run(run())


def test_an_icon_said_by_its_number_is_not_looked_for_on_the_whole_screen():
    async def run():
        ring = FrameRing()
        ring.push(_frame("white"))
        asked = []

        class Finder:
            grounder = None

            async def find(self, target, **k):
                asked.append(target)

        la = PlannerLookahead(ring, Finder())
        session = SimpleNamespace(ring=ring, state={"front_program": "edge", "front_title": "Home"})
        for line in ('click @"#7 (highlighter)"', 'click @"icon #3"', 'click @"Search"'):
            la.preground_upcoming([line], session, job_id=7)
            await asyncio.sleep(0.01)
        assert asked == ["Search"]
        la.cancel()

    asyncio.run(run())


def test_operate_plan_uses_lookahead_between_steps(monkeypatch):
    """End-to-end check on LiveAgent._operate_plan: step 1 uses speech prewarm
    and step 2 uses inter-step lookahead without waiting for a serial ax_query."""
    from contextlib import contextmanager
    from unittest.mock import AsyncMock

    from freefall.live.agent import LiveAgent

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_LOOKAHEAD", "1")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        ring = FrameRing()
        ring.push(_frame("white", seq_t=1.0))
        ax_calls = 0

        async def ax_query():
            nonlocal ax_calls
            ax_calls += 1
            await asyncio.sleep(0.03)
            return [{"role": "field", "title": "Search field", "x": 100, "y": 100, "w": 200, "h": 40}]

        @contextmanager
        def live_turn():
            yield True

        async def live_act(lines):
            # Simulate client applying the action and producing a fresh frame shortly after
            await asyncio.sleep(0.01)
            ring.push(_frame("gray", seq_t=2.0))
            return [f"{lines[-1]} (ok, simulated)"]

        session = SimpleNamespace(
            ring=ring,
            clock=SessionClock(),
            state={"front_program": "edge", "front_title": "Search"},
            capabilities=set(),
            cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"),
            emit=AsyncMock(),
            live_turn=live_turn,
            live_act=live_act,
        )

        class FakeBackend:
            max_fps = 1.0
            prefers_crops = False
            name = "fake:live"

            async def send_text(self, text):
                pass

            async def send_tool_result(self, cid, name, res):
                pass

        steps = iter(['click @"Search field"\n', 'done "focused"\n'])

        class FakeCloud:
            vendor = "fake"
            model = "fake"

            async def stream(self, messages, images=(), max_tokens=200):
                yield next(steps)

        resolver = Resolver(ax_query, None, ring.newest, ring=ring)
        agent = LiveAgent(session, FakeBackend(), resolver, None)
        agent._plan_cloud_provider = lambda: FakeCloud()

        # Prewarm while user speaks, then open_job must preserve the speech lookahead!
        agent.prewarm_for_speech()
        await asyncio.sleep(0.05)
        agent.open_job(new_request=True)

        out = await agent.tool_operate("focus the search field")
        assert out["ok"] is True, out
        assert len(out["trace"]) == 2
        assert out["trace"][0].get("lookahead") is True and out["trace"][0]["ax_ms"] == 0
        assert out["trace"][1].get("lookahead") is True and out["trace"][1]["ax_ms"] == 0
        assert agent.lookahead.stats["hits"] == 2

    asyncio.run(asyncio.wait_for(run(), 5.0))


def test_change_during_ax_read_never_relabels_the_old_frame_as_current():
    async def run():
        ring = FrameRing()
        ring.push(_frame("white"))

        async def ax_query():
            ring.push(_frame("red"))
            return [{"role": "field", "title": "Search"}]

        resolver = Resolver(ax_query, None, ring.newest, ring=ring)
        la = PlannerLookahead(ring, resolver)
        la.warm_for_speech()
        assert await la.take() is None
        assert resolver.prefetched is None
        assert await la.take() is None
        la.prepare_next(ring.seq, wait_s=0.01)
        assert await la.take() is None
        la.cancel()

    asyncio.run(run())
