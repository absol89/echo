"""Eve's branch: the session does not close while Echo works, also when Echo spoke or the planner is slow (Eric's C30 test, 2026-12-25).
He added words to a running request, Echo answered them aloud, and 22 s later the plan for "Send hello" was cancelled."""

import asyncio
import json

from test_live_control import local_session

from freefall.live.local import LocalLiveBackend


def test_words_added_to_a_request_do_not_close_the_session_under_it(capsys):
    async def run():
        s, _ = local_session()
        sent = []

        async def emit(kind, **data):
            sent.append((kind, data))

        s.emit = emit
        await s.live_start()
        live, fake = s.live, s.live.backend
        live.backend = b = LocalLiveBackend()
        b.host, planned, release = live, asyncio.Event(), asyncio.Event()

        async def pump():
            async for ev in b.events():
                await live._on_event(ev)

        async def operate(goal=""):
            planned.set()
            await release.wait()  # a slow planner
            return {"ok": True, "answered": True, "summary": "It's sent.", "steps": 0, "trace": []}

        live.tool_operate = operate
        events = asyncio.create_task(pump())

        async def idle():
            await s.receive(json.dumps({"type": "live.stop", "data": {"idle": True}}))

        try:
            await live.user_text_in("Send hello to Claude")
            await asyncio.wait_for(planned.wait(), 5)
            await b._act_on({"do": "add", "goal": "", "add": "without a full stop", "say": "Okay, without a full stop."}, "without a full stop")
            await asyncio.sleep(0.05)
            said = [d for k, d in sent if k == "live.transcript" and d["role"] == "agent"]
            assert said[-1]["text"] == "Okay, without a full stop." and said[-1]["working"] is True
            await idle()
            assert s.live is live and live.steer_notes and "stays open" in capsys.readouterr().err
            release.set()
            await asyncio.sleep(0.1)
            said = [d for k, d in sent if k == "live.transcript" and d["role"] == "agent"]
            assert said[-1]["text"] == "It's sent." and "working" not in said[-1]
            await idle()
            assert s.live is None and "Live closed: nothing happened for a while\n" in capsys.readouterr().err
        finally:
            events.cancel()
            await fake.close()
            await s.close()

    asyncio.run(run())


def test_turning_it_off_still_stops_a_request_and_the_log_says_so(capsys):
    async def run():
        s, _ = local_session()
        await s.live_start()
        work = asyncio.create_task(asyncio.sleep(60))
        s.live.tasks.add(work)
        await s.receive(json.dumps({"type": "live.stop", "data": {}}))
        assert s.live is None and (work.cancelled() or work.cancelling())
        assert "Live closed: turned off; the request that was running is cancelled" in capsys.readouterr().err
        await s.close()

    asyncio.run(run())


def test_nothing_that_the_log_asks_can_keep_it_from_closing():
    async def run():
        s, _ = local_session()
        await s.live_start()
        live = s.live

        def broken():
            raise RuntimeError("no")

        live.working = broken
        await s.live_stop()
        assert s.live is None and live.closed
        await s.close()

    asyncio.run(run())
