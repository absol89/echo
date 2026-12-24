"""A line must still belong to this request and this target after the final await."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw
from test_live_agent_refs import _session

from freefall.types import Frame


def push(session, change=None, window="a"):
    image = Image.new("RGB", (1280, 831))
    if change:
        ImageDraw.Draw(image).rectangle(change, fill="white")
    buf = BytesIO()
    image.save(buf, "JPEG")
    return session.ring.push(Frame(buf.getvalue(), *image.size, session.clock.now(), meta={"window": window}))


@pytest.mark.parametrize("event", ["target", "foreground", "bounds", "job", "elsewhere"])
def test_after_gate_and_label(event):
    async def run():
        s = _session()
        s.local = False
        s.state["front_program"] = "editor"
        source = push(s)
        sent = []

        async def label(value):
            if value != "Working":
                return
            if event == "foreground":
                s.state["front_program"] = "other"
            elif event == "bounds":
                push(s, window="moved")
            elif event == "job":
                s.live.open_job(new_request=True)
            elif event == "target":
                push(s, (1190, 558, 1210, 575))
            else:
                push(s, (0, 0, 500, 300))

        async def request(key, kind, timeout, **data):
            assert kind == "computer.commands"
            sent.extend(data["cmds"])
            return {"ok": True}

        s.label, s.request = label, request
        await s.live_start()
        try:
            a = s.live
            a.open_job()
            ref = (await a.tool_find("Search button"))["ref"]
            assert a.refs[ref].frame_seq == source.seq
            out = await a.tool_act("click @" + ref)
            assert bool(sent) == (event == "elsewhere"), out
            assert out["ok"] == bool(sent), out
            if sent:
                assert sent[0]["window"] == "a"
            a.agent_text = "Hello!"  # still being spoken
            a.open_job(new_request=True)
            assert a.agent_text == ""
            assert not a.refs and not a.ref_targets
            assert not (await a.tool_act("click @" + ref))["ok"]
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_speech_during_resolution_pauses_and_steering_discards():
    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            query = a.resolver.ax_query
            started = asyncio.Event()
            sent = []

            async def interrupt():
                a.hold(True)
                started.set()
                return await query()

            async def record(lines):
                sent.extend(lines)
                return ["click (ok, simulated)"]

            a.resolver.ax_query, s.live_act = interrupt, record
            task = asyncio.create_task(a.tool_act('click @"Search button"'))
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.sleep(0)
            assert not sent and not task.done()
            a.steer("instead, go back")
            a.hold(False)
            assert (await task)["replan"] and not sent
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_local_scroll_is_bound_to_one_frame_and_does_not_authorize_raw_points():
    from freefall.live.local import LocalLiveBackend

    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            backend = LocalLiveBackend()
            backend.host = a
            lines = backend._instant_lines("scroll down")
            assert not (await a.tool_act(list(lines)))["ok"]
            push(s)
            assert not (await a.tool_act(lines))["ok"]
            lines = backend._instant_lines("scroll down")
            out = await a.tool_act(lines)
            assert out["ok"] and "scroll 640 415 0 360" in out["done"][0]
            assert s.last_live_brain.timings  # went through raw and the normal gate
            assert not (await a.tool_act(["click 640 415"]))["ok"]
        finally:
            await s.live_stop()

    asyncio.run(run())
