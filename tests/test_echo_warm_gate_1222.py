"""Echo: the click model is not warmed on the card a local planner reads its screen on (2026-12-22)."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from freefall.capture.ring import FrameRing
from freefall.live.lookahead import PlannerLookahead
from freefall.live.resolve import SwoopGrounder
from freefall.live.screen_stream import warm_clicks
from freefall.types import Frame
from test_live_plan_recovery import _make_agent, _frame, _ScriptedCloud


def _push(ring, color):
    buf = BytesIO()
    Image.new("RGB", (640, 360), color).save(buf, "JPEG")
    return ring.push(Frame(buf.getvalue(), 640, 360, 0))


def _grounder(bodies):
    async def handler(request):
        bodies.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "500 500"}}]})

    return SwoopGrounder("minicpm:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)


@pytest.mark.parametrize("here, reads", [(True, 0), (False, 1)])
def test_neither_the_planning_call_nor_the_lookahead_warms_beside_a_local_planner(monkeypatch, here, reads):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")

    async def go():
        for starter in ("call", "lookahead"):
            ring, bodies, entry = FrameRing(), [], {}
            g = _grounder(bodies)
            g.warmer.planner_here = here
            frame = _push(ring, "red")
            if starter == "call":
                with warm_clicks(g, ring, entry):
                    await asyncio.sleep(0.15)
                assert bool(entry["grounder_cache"].get("skipped")) is here
            else:
                look = PlannerLookahead(ring, SimpleNamespace(grounder=g, ax_query=None))
                look._start_click_prewarm()
                await asyncio.sleep(0.15)
                look.cancel()
            assert len(bodies) == reads, starter
            assert await g.locate("Search", frame)  # a click it has to find still works, warm or not
            assert len(bodies) > reads

    asyncio.run(asyncio.wait_for(go(), 5))


def test_a_read_from_before_is_stopped_when_the_local_planner_starts(monkeypatch):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")

    async def go():
        ring = FrameRing()
        begun, dropped = asyncio.Event(), asyncio.Event()

        async def handler(request):
            begun.set()
            try:
                await asyncio.Event().wait()
            finally:
                dropped.set()

        g = SwoopGrounder("minicpm:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        _push(ring, "red")
        g.warmer.start(ring, {})  # while the user spoke
        await begun.wait()
        g.warmer.planner_here = True
        with warm_clicks(g, ring, {}):
            await asyncio.wait_for(dropped.wait(), 2)

    asyncio.run(asyncio.wait_for(go(), 5))


@pytest.mark.parametrize("vendor, here", [("local-planner", True), ("anthropic", False)])
def test_the_task_says_whose_card_the_planner_uses(monkeypatch, vendor, here):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")

    async def live_act(lines):
        ring.push(_frame("gray", seq_t=5.0))
        return [f"{lines[0]} (ok)"]

    agent, _, ring = _make_agent(live_act)
    g = agent.resolver.grounder = _grounder([])
    seen = []

    class Cloud(_ScriptedCloud):
        async def stream(self, messages, images=(), max_tokens=200):
            seen.append(g.warmer.planner_here)
            async for piece in super().stream(messages, images, max_tokens):
                yield piece

    cloud = Cloud(["press tab", 'done "Moved on"'])
    cloud.vendor = vendor
    agent._plan_cloud_provider = lambda: cloud
    assert asyncio.run(agent.tool_operate("go to the next field"))["ok"]
    assert seen == [here, here]
    assert g.warmer.planner_here is False  # and nobody's afterwards
