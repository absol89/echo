"""End-to-end Live mode tests for speculative early-start:
- Reversible steps run while the user is still speaking (negative end->first-action ms).
- Irreversible steps (type, enter, delete, send, save) hold until final confirmation.
- Diverged or cancelled finals drop held steps (no stray input) and Escape open menus.
- Exact early instant commands never run twice.
- Cloud/realtime tool calls before final transcript honor the same reversibility gate.
"""

import array
import asyncio
import math
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

from PIL import Image

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live.agent import LiveAgent
from freefall.live.base import LiveEvent
from freefall.live.local import LocalLiveBackend
from freefall.live.resolve import Resolver
from freefall.types import Frame, ToolSpec


def _frame(w=1280, h=720):
    buf = BytesIO()
    Image.new("RGB", (w, h), (220, 220, 220)).save(buf, "JPEG")
    return Frame(buf.getvalue(), w, h, 0.0)


def _tone(ms, amp, rate=16000):
    n = rate * ms // 1000
    return array.array("h", (int(amp * math.sin(i / 5)) for i in range(n))).tobytes()


def _build_local_live(stt, cloud_steps=(), cands=(), *, early_start=True):
    ring = FrameRing()
    ring.push(_frame())
    executed: list[str] = []
    act_events: list[asyncio.Event] = []

    @contextmanager
    def live_turn():
        yield True

    async def live_act(lines):
        for ln in lines:
            executed.append(ln)
        for ev in act_events:
            ev.set()
        ring.push(_frame())
        return [f"{lines[-1]} (ok, simulated)"]

    async def ax_query():
        return list(cands)

    session = SimpleNamespace(
        ring=ring,
        clock=SessionClock(),
        state={"front_program": "msedge", "front_title": "Home"},
        capabilities=set(),
        cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"),
        emit=AsyncMock(),
        emit_media=AsyncMock(),
        live_turn=live_turn,
        live_act=live_act,
        live=None,
    )
    backend = LocalLiveBackend(stt=stt, early_start=early_start)
    resolver = Resolver(ax_query, None, ring.newest, ring=ring)
    agent = LiveAgent(session, backend, resolver, None)
    session.live = agent
    session.stop = AsyncMock(side_effect=lambda *a, **k: agent.cancel_tools())

    step_iter = iter(cloud_steps)

    class FakeCloud:
        vendor = "fake"
        model = "fake"

        async def stream(self, messages, images=(), max_tokens=200):
            yield next(step_iter, 'done "ok"\n')

    agent._plan_cloud_provider = lambda: FakeCloud()
    return session, backend, agent, executed, act_events


def test_reversible_prefix_runs_before_speech_ends_and_extends_without_repeating(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            # First call: at mid-utterance pause after "Open Notepad"
            if len(stt_calls) == 1:
                return "Open Notepad"
            return "Open Notepad and type hello world"

        session, backend, agent, executed, _ = _build_local_live(
            stt,
            cloud_steps=['type "hello world"\ndone "typed"\n'],
        )
        await agent.start()
        try:
            # 500 ms room tone + 600 ms "Open Notepad" + 300 ms mid-sentence pause
            for c in [_tone(100, 50)] * 5 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 3:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)
            # Let early reversible instant open execute BEFORE user finishes speaking!
            for _ in range(30):
                if any(line.startswith('open "Notepad"') for line in executed):
                    break
                await asyncio.sleep(0.01)
            assert executed == ['open "Notepad"'], executed
            early_t = session.clock.now()

            # Now user finishes saying "... and type hello world" + 700 ms silence to end
            for c in [_tone(100, 6000)] * 5 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(80):
                if any('type "hello world"' in line for line in executed):
                    break
                await asyncio.sleep(0.01)

            # Open ran ONCE (not repeated after final), and typing ran AFTER final confirmation!
            assert executed.count('open "Notepad"') == 1, executed
            assert any('type "hello world"' in line for line in executed), executed
            # End-of-speech -> first visible action was logged and is negative (acted before speech ended!)
            assert agent.metrics.end_to_first_ms, agent.trace
            assert agent.metrics.end_to_first_ms[0] < 0, agent.metrics.end_to_first_ms
            assert early_t > 0
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_irreversible_steps_hold_until_final_confirms_then_release(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        cands = [{"role": "field", "title": "Search field", "x": 100, "y": 100, "w": 200, "h": 40}]
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            return "Click the search field and type Jev"

        session, backend, agent, executed, _ = _build_local_live(
            stt,
            cloud_steps=['click @"Search field"\ntype "Jev"\npress enter\ndone "searched"\n'],
            cands=cands,
        )
        await agent.start()
        try:
            # Start speech + 300ms pause (before 600ms END_MS!) -> early start triggers
            for c in [_tone(100, 50)] * 4 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 3:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            # Wait for reversible click into field to execute while type/enter are HELD
            for _ in range(500):  # a slow PC takes longer than half a second
                if agent.speculative is not None and agent.speculative.held_lines:
                    break
                await asyncio.sleep(0.01)

            assert len(executed) == 1 and executed[0].startswith("click "), executed
            assert agent.speculative is not None
            assert agent.speculative.held_lines == ['type "Jev"']
            assert not any("type " in ln or "press enter" in ln for ln in executed)

            # Now finish the silence hangover -> final transcript confirms exact intent
            for c in [_tone(100, 50)] * 5:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(80):
                if any("press enter" in ln for ln in executed):
                    break
                await asyncio.sleep(0.01)

            assert any('type "Jev"' in ln for ln in executed), executed
            assert any("press enter" in ln for ln in executed), executed
            assert len(stt_calls) == 1  # early transcript reused for final!
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_diverged_final_drops_held_action_escapes_open_menu_and_runs_new_intent(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        cands = [
            {"role": "menuitem", "title": "File menu", "x": 40, "y": 20, "w": 50, "h": 24},
            {"role": "menuitem", "title": "Delete", "x": 40, "y": 80, "w": 80, "h": 24},
        ]
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            if len(stt_calls) == 1:
                return "Open File menu"
            return "Open File menu, actually no, open Calculator"

        session, backend, agent, executed, _ = _build_local_live(
            stt,
            cloud_steps=[
                'click @"File menu"\nclick @"Delete"\n',
                'open "Calculator"\ndone "opened calculator"\n',
            ],
            cands=cands,
        )
        await agent.start()
        try:
            # First clause + 300ms pause -> opens File menu (reversible) and HOLDS Delete!
            for c in [_tone(100, 50)] * 4 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 3:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(60):
                if agent.speculative is not None and agent.speculative.held_lines:
                    break
                await asyncio.sleep(0.01)

            assert len(executed) == 1 and executed[0] == "click 65 32", executed
            assert agent.speculative.opened_menus == 1
            assert agent.speculative.held_lines == ['click @"Delete"']

            # User corrects themselves and finishes utterance
            for c in [_tone(100, 6000)] * 5 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(80):
                if any('open "Calculator"' in ln for ln in executed):
                    break
                await asyncio.sleep(0.01)

            # Delete NEVER ran; press escape dismissed the open File menu; Calculator opened!
            assert "click 80 92" not in executed, executed
            assert "press escape" in executed, executed
            assert 'open "Calculator"' in executed, executed
            assert executed.index("press escape") < executed.index('open "Calculator"')
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_exact_early_instant_scroll_never_runs_twice():
    async def run():
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            return "scroll down"

        session, backend, agent, executed, _ = _build_local_live(stt)
        await agent.start()
        try:
            for c in [_tone(100, 50)] * 4 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)
            for _ in range(50):
                if any(e.get("agent") == "Done." for e in agent.trace):
                    break
                await asyncio.sleep(0.01)
            assert len(executed) == 1 and executed[0].startswith("scroll "), executed
            assert len(stt_calls) == 1
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_realtime_tool_call_before_final_holds_irreversible_and_escapes_on_cancel():
    """A realtime/duplex backend sending tool_call mid-utterance runs reversible
    steps at once, holds irreversible ones, and rolls back menus on cancel."""

    async def run():
        ring = FrameRing()
        ring.push(_frame())
        executed: list[str] = []

        @contextmanager
        def live_turn():
            yield True

        async def live_act(lines):
            executed.extend(lines)
            return [f"{lines[-1]} (ok, simulated)"]

        cands = [
            {"role": "menuitem", "title": "File menu", "x": 30, "y": 20, "w": 40, "h": 20},
            {"role": "button", "title": "Send", "x": 100, "y": 200, "w": 60, "h": 30},
        ]

        async def ax_query():
            return list(cands)

        class StubRealtime:
            max_fps = 1.0
            prefers_crops = False
            name = "fake:rt"
            model = "fake"

            def __init__(self):
                self.q: asyncio.Queue[LiveEvent] = asyncio.Queue()
                self.results = []

            async def connect(self, system, tools):
                pass

            async def send_audio(self, pcm, rate):
                pass

            async def send_frame(self, frame, note=""):
                return True

            async def send_text(self, text):
                pass

            async def send_tool_result(self, cid, name, res):
                self.results.append((cid, res))

            async def events(self):
                while True:
                    ev = await self.q.get()
                    yield ev
                    if ev.kind == "closed":
                        return

            async def close(self):
                await self.q.put(LiveEvent("closed"))

        session = SimpleNamespace(
            ring=ring,
            clock=SessionClock(),
            state={"front_program": "mail", "front_title": "Compose"},
            capabilities=set(),
            cfg=SimpleNamespace(operator="", provider="fake:plan"),
            emit=AsyncMock(),
            emit_media=AsyncMock(),
            live_turn=live_turn,
            live_act=live_act,
            live=None,
        )
        backend = StubRealtime()
        resolver = Resolver(ax_query, None, ring.newest, ring=ring)
        agent = LiveAgent(session, backend, resolver, None)
        session.live = agent
        session.stop = AsyncMock(side_effect=lambda *a, **k: agent.cancel_tools())
        await agent.start()
        try:
            await backend.q.put(LiveEvent("activity", active=True))
            await backend.q.put(LiveEvent("transcript_in", text="open file menu", final=False))
            await backend.q.put(
                LiveEvent("tool_call", call_id="c1", name="act", args={"lines": ['click @"File menu"', 'click @"Send"']})
            )
            for _ in range(500):  # a slow PC takes longer than half a second
                if agent.speculative is not None and agent.speculative.held_lines:
                    break
                await asyncio.sleep(0.01)

            # File menu opened immediately; Send is HELD!
            assert executed == ["click 50 30"], executed
            assert agent.speculative.held_lines == ['click @"Send"']

            # User says "never mind" -> Send never runs, Escape closes the File menu!
            await backend.q.put(LiveEvent("transcript_in", text="never mind", final=True))
            for _ in range(50):
                if "press escape" in executed:
                    break
                await asyncio.sleep(0.01)

            assert "click 130 215" not in executed, executed
            assert "press escape" in executed, executed
            await backend.q.put(
                LiveEvent("tool_call", call_id="late", name="act", args={"lines": ["press enter"]})
            )
            async with asyncio.timeout(1):
                while not any(cid == "late" for cid, _ in backend.results):
                    await asyncio.sleep(0.01)
            assert "press enter" not in executed
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 5.0))


def test_continuous_long_speech_rolling_partial_starts_reversible_step_without_pause(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            dur_s = len(pcm) / 2 / rate
            if dur_s < 1.3:
                return "Open Notepad and type"
            return "Open Notepad and type hello"

        session, backend, agent, executed, _ = _build_local_live(
            stt,
            cloud_steps=['type "hello"\ndone "typed"\n'],
        )
        await agent.start()
        try:
            # 400ms quiet + 1100ms continuous loud speech (no pause at all!)
            for c in [_tone(100, 50)] * 4 + [_tone(100, 6000)] * 11:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(40):
                if 'open "Notepad"' in executed:
                    break
                await asyncio.sleep(0.01)
            # Started opening Notepad mid-sentence with NO pause!
            assert executed == ['open "Notepad"'], executed

            # Finish sentence + silence
            for c in [_tone(100, 6000)] * 4 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(80):
                if any('type "hello"' in ln for ln in executed):
                    break
                await asyncio.sleep(0.01)

            assert executed.count('open "Notepad"') == 1, executed
            assert any('type "hello"' in ln for ln in executed), executed
            assert agent.metrics.end_to_first_ms and agent.metrics.end_to_first_ms[0] < 0
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_cancelled_final_escapes_open_menu_and_never_runs_held_step(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def run():
        cands = [
            {"role": "menuitem", "title": "File menu", "x": 40, "y": 20, "w": 50, "h": 24},
            {"role": "menuitem", "title": "Close", "x": 40, "y": 80, "w": 80, "h": 24},
        ]
        stt_calls = []

        async def stt(pcm, rate):
            stt_calls.append(len(pcm))
            if len(stt_calls) == 1:
                return "Open File menu"
            return "never mind"

        session, backend, agent, executed, _ = _build_local_live(
            stt,
            cloud_steps=['click @"File menu"\nclick @"Close"\n'],
            cands=cands,
        )
        await agent.start()
        try:
            for c in [_tone(100, 50)] * 4 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 3:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(60):
                if agent.speculative is not None and agent.speculative.held_lines:
                    break
                await asyncio.sleep(0.01)
            assert executed == ["click 65 32"]

            for c in [_tone(100, 6000)] * 4 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)

            for _ in range(60):
                if "press escape" in executed:
                    break
                await asyncio.sleep(0.01)

            assert "click 80 92" not in executed
            assert "press escape" in executed
            assert any("cancelled" in str(e.get("agent", "")).lower() for e in agent.trace)
        finally:
            await agent.close()

    asyncio.run(asyncio.wait_for(run(), 8.0))


def test_extension_discards_held_tail_including_enter():
    async def run():
        _, backend, agent, executed, _ = _build_local_live(None)
        agent.open_job()
        spec = agent.begin_speculative("Click the search field")
        task = asyncio.create_task(agent.tool_act(['type "stale"', "press enter"]))
        async with asyncio.timeout(2):
            while not spec.held_lines and not task.done():
                await asyncio.sleep(0)
            assert spec.held_lines
            agent.confirm_speculative("Click the search field and type something else", "extends")
            assert (await task)["replan"]
        assert not executed
        await agent.close()

    asyncio.run(run())


def test_menu_rollback_never_sends_escape_to_another_window():
    async def run():
        session, _, agent, executed, _ = _build_local_live(None)
        agent.open_job()
        spec = agent.begin_speculative("Open File menu")
        assert (await agent.tool_act(["press shift+f10"]))["ok"]
        assert spec.opened_menus == 1
        session.state["front_title"] = "An unrelated dialog"
        assert await agent.abandon_speculative("never mind", "cancelled") == []
        assert executed == ["press shift+f10"]
        await agent.close()

    asyncio.run(run())


def test_late_stt_after_hard_stop_cannot_restart_a_request():
    async def run():
        _, backend, agent, executed, _ = _build_local_live(AsyncMock(return_value="open Calculator"))
        generation = backend._clauses.reset()
        await backend._start_speculative("Open Notepad", generation)
        cid = backend._spec_call_id
        agent.cancel_tools()
        await backend._heard(b"", 16000, gen=generation)
        assert not backend.pending_call(cid)
        assert not backend._phase
        assert not executed
        await agent.close()

    asyncio.run(run())


def test_paused_compound_instant_keeps_the_rest_of_the_request(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")

    async def run():
        text = "Open Notepad and type hello"
        _, backend, agent, executed, _ = _build_local_live(
            AsyncMock(return_value=text), cloud_steps=['type "hello"\ndone "typed"\n']
        )
        await agent.start()
        try:
            gen = backend._clauses.reset()
            await backend._on_partial_text(text, paused=True, gen=gen)
            async with asyncio.timeout(4):
                while not executed:
                    await asyncio.sleep(0.01)
                assert executed == ['open "Notepad"']
                await backend._heard(b"", 16000, gen=gen)
                while len(executed) < 2:
                    await asyncio.sleep(0.01)
                assert executed == ['open "Notepad"', 'type "hello"']
        finally:
            await agent.close()

    asyncio.run(run())
