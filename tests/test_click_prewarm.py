"""No model: inspect the actual requests and make speculative reads stall."""

import asyncio
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image

from freefall.capture.ring import FrameRing
from freefall.live.resolve import OwlGrounder, SwoopGrounder
from freefall.live.screen_stream import warm_clicks
from freefall.types import Frame


def push(ring, color):
    buf = BytesIO()
    Image.new("RGB", (1920, 1080), color).save(buf, "JPEG")
    return ring.push(Frame(buf.getvalue(), 1920, 1080, 0))


@pytest.mark.parametrize("kind", ["owl", "minicpm"])
def test_warm_prefix_is_the_real_first_pass_and_click_preempts_it(kind, monkeypatch):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")

    async def run():
        ring, entry = FrameRing(), {}
        started, dropped = asyncio.Queue(), asyncio.Queue()
        bodies = []

        async def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            if body["max_tokens"] == 1:
                started.put_nowait(True)
                try:
                    await asyncio.Event().wait()
                finally:
                    dropped.put_nowait(True)
            answer = "500 500" if kind == "minicpm" else '{"coordinate":[500,500]}'
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}],
                                             "timings": {"cache_n": 726, "prompt_n": 15, "prompt_ms": 31}})

        cls = OwlGrounder if kind == "owl" else SwoopGrounder
        g = cls(kind + ":http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        push(ring, "red")
        with warm_clicks(g, ring, entry):
            await started.get()
            push(ring, "green")
            latest = push(ring, "blue")
            await dropped.get()
            await started.get()
            assert await g.locate("Search", latest)
            await dropped.get()
        assert len(bodies) == 3
        assert entry["grounder_cache"]["hits"] == 1
        assert entry["grounder_cache"]["clicks"][0]["cached_tokens"] == 726
        first, warm, real = bodies
        assert first != warm and real.pop("max_tokens") > warm.pop("max_tokens")
        suffix = real["messages"][-1]["content"][-1]["text"]
        prefix = warm["messages"][-1]["content"][-1]["text"]
        assert prefix + "Search" == suffix
        real["messages"][-1]["content"][-1]["text"] = prefix
        assert warm == real  # includes the exact JPEG, template, system and adapter
        if kind == "minicpm":
            assert warm["lora"] == [{"id": 0, "scale": 1.0}]

    asyncio.run(asyncio.wait_for(run(), 5))


def test_sparse_noise_does_not_cancel_prewarm_and_reuses_warm_frame(monkeypatch):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")

    def frame_with_dot(dot_x, dot_y):
        im = Image.new("RGB", (640, 360), (40, 50, 60))
        im.putpixel((dot_x, dot_y), (255, 255, 255))
        buf = BytesIO()
        im.save(buf, "JPEG", quality=90)
        return Frame(buf.getvalue(), 640, 360, 0)

    async def run():
        ring, entry = FrameRing(), {}
        bodies = []
        prewarm_done = asyncio.Event()

        async def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            if body["max_tokens"] == 1:
                await asyncio.sleep(0.05)
                prewarm_done.set()
                return httpx.Response(200, json={"choices": [{"message": {"content": "5"}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "500 500"}}],
                                             "timings": {"cache_n": 470, "prompt_n": 8, "prompt_ms": 17}})

        g = SwoopGrounder("minicpm:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        ring.push(frame_with_dot(10, 10))
        with warm_clicks(g, ring, entry):
            await asyncio.sleep(0.01)
            # Push a frame with only 1 noise pixel changed while prewarm is in flight
            noisy = ring.push(frame_with_dot(600, 340))
            await asyncio.wait_for(prewarm_done.wait(), 2)
            await asyncio.sleep(0.02)
            pt = await g.locate("Cancel", noisy)
        assert pt is not None
        assert len(bodies) == 2  # exactly 1 prewarm + 1 real click (NO cancel-restart spam!)
        assert entry["grounder_cache"]["reads"] == 1
        # Real click sent the exact prewarmed JPEG prefix so llama-server hits 100% KV cache!
        assert bodies[0]["messages"][0]["content"][0] == bodies[1]["messages"][0]["content"][0]

    asyncio.run(asyncio.wait_for(run(), 5))


def test_warm_clicks_exit_lets_inflight_prewarm_finish_for_next_click(monkeypatch):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")

    async def run():
        ring, entry = FrameRing(), {}
        bodies = []
        started = asyncio.Event()
        allow_finish = asyncio.Event()

        async def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            if body["max_tokens"] == 1:
                started.set()
                await allow_finish.wait()
                return httpx.Response(200, json={"choices": [{"message": {"content": "5"}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "500 500"}}],
                                             "timings": {"cache_n": 476, "prompt_n": 8, "prompt_ms": 17}})

        g = SwoopGrounder("minicpm:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        f = push(ring, "navy")
        with warm_clicks(g, ring, entry):
            await asyncio.wait_for(started.wait(), 2)
        # Simulates planner finishing at 1.0 s while prewarm finishes 130 ms later during ax_query
        allow_finish.set()
        await asyncio.sleep(0.03)
        pt = await g.locate("Cancel", f)
        assert pt is not None
        assert entry["grounder_cache"]["reads"] == 1
        assert len(bodies) == 2
        assert bodies[0]["messages"][0]["content"][0] == bodies[1]["messages"][0]["content"][0]

    asyncio.run(asyncio.wait_for(run(), 5))


def test_minicpm_calibrated_confidence_and_early_patch_stable():
    from freefall.live.resolve import MINICPM_DEFAULT_CONFIDENCE, _early_patch_stable

    g = SwoopGrounder("minicpm:http://local/v1", zoom=True)
    assert g.confidence == MINICPM_DEFAULT_CONFIDENCE == 0.145
    assert SwoopGrounder("minicpm:http://local/v1", confidence=0.5).confidence == 0.5

    def make_f(rgb, seq):
        buf = BytesIO()
        Image.new("RGB", (64, 64), rgb).save(buf, "JPEG", quality=90)
        return Frame(buf.getvalue(), 64, 64, 0.0, seq=seq)

    a = make_f((100, 100, 100), 1)
    slight = make_f((104, 102, 98), 2)
    changed = make_f((220, 40, 40), 3)
    assert _early_patch_stable(a, slight, 32, 32) is True
    assert _early_patch_stable(a, changed, 32, 32) is False


def test_file_dialog_barrier_and_unified_hwnd_sync():
    from types import SimpleNamespace
    from freefall.live.agent import LiveAgent, _needs_chunk_barrier

    assert _needs_chunk_barrier('click @"Export to PNG"', "press alt+n") is True
    assert _needs_chunk_barrier('click @"Download PNG"', "press alt+n") is True
    assert _needs_chunk_barrier("press ctrl+s", "press alt+n") is True

    async def run():
        ring = FrameRing()
        f1 = ring.push(Frame(b"a", 100, 100, 0.0, meta={"window": "vscode-hwnd", "settled": True}))
        session = SimpleNamespace(
            ring=ring,
            capabilities=("settled",),
            state={"front_title": "Untitled-1 - Visual Studio Code", "ax_focus": {"role": "document"}},
        )
        ag = LiveAgent.__new__(LiveAgent)
        ag.s = session

        async def open_dialog_later():
            await asyncio.sleep(0.06)
            # WinEvent arrives slightly before WGC frame carries new HWND
            session.state["front_title"] = "Save As"
            await asyncio.sleep(0.06)
            ring.push(Frame(b"b", 100, 100, 0.12, meta={"window": "save-as-hwnd", "settled": True}, changed=True))

        t = asyncio.create_task(open_dialog_later())
        await ag._settle_between_chunks("press ctrl+s", ["press alt+n", 'type "fib.py"'], f1.seq)
        await t
        assert ring.newest().meta["window"] == "save-as-hwnd"

    asyncio.run(asyncio.wait_for(run(), 3))


@pytest.fixture
def unknown_speed(monkeypatch):
    from freefall.live import screen_stream

    monkeypatch.setattr(screen_stream, "_image_s", None)
    return screen_stream


def test_slow_card_finishes_its_reads_while_the_screen_keeps_changing(monkeypatch, unknown_speed):
    monkeypatch.setenv("ECHO_GROUND_STREAM", "1")
    monkeypatch.setattr(unknown_speed, "SLOW_IMAGE_S", 0.15)

    async def run():
        ring, finished = FrameRing(), []

        async def handler(request):
            await asyncio.sleep(0.3)
            finished.append(True)
            return httpx.Response(200, json={"choices": [{"message": {"content": "5"}}]})

        g = SwoopGrounder("minicpm:http://local/v1", transport=httpx.MockTransport(handler), zoom=False)
        push(ring, "red")
        with warm_clicks(g, ring, {}):
            for n in range(20):
                await asyncio.sleep(0.1)
                push(ring, ("green", "blue", "white", "black")[n % 4])
        assert len(finished) >= 2
        assert g.warmer.costly()
        g.warmer.stop()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_look_ahead_timeout_keeps_a_costly_read(unknown_speed):
    async def run():
        g = SwoopGrounder("minicpm:http://local/v1", zoom=False)
        for seconds, kept in ((4.2, True), (0.3, False)):
            unknown_speed.note_image_time(seconds)
            read = g.warmer.read = asyncio.create_task(asyncio.sleep(30))
            g.warmer.release()
            await asyncio.sleep(0)
            assert read.cancelled() is not kept
            read.cancel()

    asyncio.run(run())


def test_patience_changes_only_on_a_slow_card(unknown_speed):
    assert unknown_speed.patience(2.5) == 2.5
    unknown_speed.note_image_time(1.2)
    assert unknown_speed.patience(2.5) == 2.5
    unknown_speed.note_image_time(4.2)
    assert unknown_speed.patience(2.5) == pytest.approx(10.5)
    unknown_speed.note_image_time(60)
    assert unknown_speed.patience(2.5) == unknown_speed.MAX_PATIENCE_S
