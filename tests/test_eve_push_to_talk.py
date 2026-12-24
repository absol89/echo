"""Eve's branch: push to talk with Live off. Every word between the key going down and up arrives, as one request."""

import array
import asyncio
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from test_live_voice import Host

from freefall.live import local
from freefall.live.local import LocalLiveBackend, http_stt


def tone(seconds, level=6000, rate=24000):
    return array.array("h", [int(level * math.sin(i / 8)) for i in range(int(seconds * rate))]).tobytes()


def quiet(seconds):
    return bytes(int(seconds * 24000) * 2)


def backend(stt, busy=False):
    b = LocalLiveBackend(stt=stt)
    b.host, b._busy, heard = Host(), busy, []

    async def understand(text, **_kw):
        heard.append(text)

    b.understand = understand
    return b, heard


def hold(b, pcm, **end):
    b.talk_key(True)
    for i in range(0, len(pcm), 9600):
        assert b.hear_held(pcm[i : i + 9600], 24000)
    b.talk_key(False, **end)


def said(b):
    return [e.text for e in iter(lambda: None if b._q.empty() else b._q.get_nowait(), None) if e.kind == "transcript_out"]


def test_a_request_with_a_long_pause_is_one_request_and_nothing_is_cut():
    async def go():
        got = []

        async def stt(pcm, rate):
            got.append(len(pcm) / 2 / rate)
            return "open Notepad and write hello"

        b, heard = backend(stt)
        hold(b, tone(3) + quiet(2) + tone(2))
        await b._held_task
        assert heard == ["open Notepad and write hello"] and got == [pytest.approx(7, abs=0.01)]
        assert b.for_echo and not b.hear_held(tone(0.1), 24000)

    asyncio.run(go())


def test_two_requests_keep_their_order_while_speech_starts():
    async def go():
        waits = [0.05, 0]

        async def stt(pcm, rate):
            await asyncio.sleep(waits.pop(0))
            return "first" if waits else "second"

        b, heard = backend(stt)
        hold(b, tone(1))
        hold(b, tone(1))
        await b._held_task
        assert heard == ["first", "second"]

    asyncio.run(go())


def test_a_failure_and_a_silent_microphone_are_said_and_logged_and_the_task_goes_on(capsys):
    async def go():
        async def stt(pcm, rate):
            raise OSError("no service")

        for pcm, word in ((tone(1), "could not turn"), (quiet(1), "heard nothing")):
            for busy in (False, True):
                b, heard = backend(stt, busy)
                hold(b, pcm)
                await b._held_task
                assert not heard and word in said(b)[0] and b._busy is busy
                assert b.host.calls[-1] == ("hold", False)

    asyncio.run(go())
    log = capsys.readouterr().err
    assert "speech was not transcribed: OSError" in log and "the recording was silent" in log


def test_a_tap_and_a_stop_leave_nothing_behind():
    async def go():
        async def stt(pcm, rate):
            await asyncio.sleep(0.02)
            return "open Notepad"

        b, heard = backend(stt)
        hold(b, tone(1), drop=True)
        assert b._held_task is None
        hold(b, tone(1))
        b.discard_partial()  # Esc twice
        await asyncio.sleep(0.05)
        assert not heard and not said(b)

    asyncio.run(go())


def test_the_longest_recording_fits_the_speech_service():
    async def go():
        got = []

        async def stt(pcm, rate):
            got.append(len(pcm))
            return ""

        b, _ = backend(stt)
        hold(b, tone(1) * 61)
        await b._held_task
        assert got == [16_000 * 2 * 60]  # stt_server.MAX_BYTES

    asyncio.run(go())


def test_the_recording_waits_until_the_speech_service_is_there():
    got = []

    class Service(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(len(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"text": "open Notepad"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Service, bind_and_activate=False)
    server.server_bind()  # the port is known, but nobody listens yet
    url = f"http://127.0.0.1:{server.server_address[1]}"

    async def go():
        ask = asyncio.create_task(http_stt(b"\1\0" * 800, 16000, url))
        await asyncio.sleep(0.6)
        assert not ask.done()
        server.server_activate()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return await ask

    try:
        assert asyncio.run(go()) == "open Notepad" and got == [1600]
    finally:
        server.shutdown()
        server.server_close()


def test_a_speech_service_that_never_comes_is_an_error(monkeypatch):
    import httpx

    monkeypatch.setattr(local, "STT_START_S", 0.4)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(http_stt(b"\0\0", 16000, "http://127.0.0.1:9"))
