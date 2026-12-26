"""Offline bridge tests. No UI, network, or Echo processes."""
import asyncio
import json
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from freefall_service import BrainJob


class Controls(unittest.TestCase):
    def test_a_spoken_request_says_that_the_model_is_loading(self):
        import bridge

        async def run():
            hub = Mock(bar_left=None, live_working=True, busy=False, paused=False, told_loading=False, ff=Mock(live=True), broadcast=AsyncMock())
            hub.broadcast_local = AsyncMock()
            for detail in ("Echo's screen model is still loading. Your request starts after that.", "Thinking…", "Opening Notepad"):
                await bridge.Hub.on_ff_event(hub, {"ev": "label", "label": "Thinking", "detail": detail})
            return [c.args[0]["label"] for c in hub.broadcast_local.await_args_list]

        said = asyncio.run(run())
        self.assertEqual(len(said), 2)
        self.assertIn("still loading", said[0])
        self.assertEqual(said[1], "Working")

    def test_the_bar_is_told_the_next_steps(self):
        import bridge

        async def run(busy):
            hub = Mock(bar_left=None, live_working=True, busy=busy, paused=False, told_loading=False, ff=Mock(live=True), broadcast=AsyncMock())
            hub.broadcast_local = AsyncMock()
            for detail in ("Next: Opening Notepad, then typing", "Opening Notepad"):
                await bridge.Hub.on_ff_event(hub, {"ev": "label", "label": "Working", "detail": detail})
            return [c.args[0] for c in hub.broadcast_local.await_args_list if c.args[0]["type"] == "understood"]

        for busy in (False, True):
            self.assertEqual(asyncio.run(run(busy)), [{"type": "understood", "text": "Next: Opening Notepad, then typing"}])

    def test_a_request_does_not_end_while_its_question_waits(self):
        import bridge

        async def run():
            idle = asyncio.create_task(asyncio.sleep(60))  # from the "Listening" just before the question
            hub = Mock(live_working=True, busy=False, paused=False, told_loading=False, ff=Mock(live=True), _live_idle=idle,
                       broadcast=AsyncMock(), broadcast_local=AsyncMock())
            await bridge.Hub.on_ff_event(hub, {"ev": "label", "label": "Waiting for you"})
            await asyncio.sleep(0)
            return idle.cancelled(), hub._live_idle, hub.live_working, hub._quiet_hold.call_count

        self.assertEqual(asyncio.run(run()), (True, None, True, 1))

    @unittest.skipUnless(sys.platform == "win32", "Windows job objects")
    def test_client_death_kills_brain(self):
        job = BrainJob()
        processes = []
        try:
            for _ in range(2):
                processes.append(subprocess.Popen(
                    [sys.executable, "-I", "-B", "-c", "import time; time.sleep(60)"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                ))
            brain, client = processes
            job.assign(brain.pid)
            job.transfer(client.pid)
            self.assertIsNone(brain.poll())
            client.kill()
            client.wait(timeout=5)
            brain.wait(timeout=5)
        finally:
            job.close()
            for p in processes:
                p.kill()
                p.wait()

    def test_controls(self):
        import bridge

        async def run():
            async def messages():
                for msg in ({"type": "live.cancel_turn"}, {"type": "live.undo"},
                            {"type": "live.undo", "steps": 3}, {"type": "live.undo", "steps": True}):
                    yield json.dumps(msg)

            hub = Mock(bar_left=None, clients=set(), live_other=None)
            hub.ff.live = True
            hub.ff.send = AsyncMock(return_value=True)
            client = Mock(send=AsyncMock())
            with patch.object(bridge, "Client", return_value=client):
                await bridge.Hub.handler(hub, messages())
            self.assertEqual([call.args[0] for call in hub.ff.send.await_args_list],
                             [{"op": "live.cancel_turn"}, {"op": "live.undo", "steps": 1},
                              {"op": "live.undo", "steps": 3}])
            self.assertEqual(client.send.await_args.args[0]["type"], "error")

        asyncio.run(run())


    def test_features_ask_and_pause_resume_expiry(self):
        import bridge

        self.assertIn("screen.quality", bridge.FEATURES)
        self.assertIn("ask", bridge.FEATURES)
        self.assertIn("task.pause", bridge.FEATURES)

        async def run():
            hub = Mock(bar_left=None, end_live_task=AsyncMock(), typed_done=AsyncMock(), clients=set(), live_other=None, task_id="t-1", busy=True, paused=False, last_say="")
            hub.broadcast = AsyncMock()
            hub.publish_status = AsyncMock()
            hub._schedule_pause_expiry = lambda tid, ttl_s=600.0: bridge.Hub._schedule_pause_expiry(hub, tid, ttl_s)
            hub._cancel_pause_expiry = lambda: bridge.Hub._cancel_pause_expiry(hub)

            # (b) Agent question broadcasts both live.transcript and ask
            await bridge.Hub.on_ff_event(hub, {"ev": "transcript", "role": "agent", "text": "Save to Desktop or Documents?"})
            sent = [c.args[0] for c in hub.broadcast.await_args_list]
            self.assertEqual(sent[0]["type"], "live.transcript")
            self.assertEqual(sent[1]["type"], "ask")
            self.assertEqual(sent[1]["text"], "Save to Desktop or Documents?")

            # (c) Pause -> task.update(state=paused); Resume -> task.update(state=running)
            hub.broadcast.reset_mock()
            await bridge.Hub.on_ff_event(hub, {"ev": "label", "label": "Paused", "detail": "Paused · say continue"})
            sent = [c.args[0] for c in hub.broadcast.await_args_list]
            self.assertTrue(any(m.get("type") == "task.update" and m.get("state") == "paused" for m in sent))

            hub.broadcast.reset_mock()
            await bridge.Hub.on_ff_event(hub, {"ev": "label", "label": "Thinking", "detail": "Resuming…"})
            sent = [c.args[0] for c in hub.broadcast.await_args_list]
            self.assertTrue(any(m.get("type") == "task.update" and m.get("state") == "running" for m in sent))

            # (c) Expiry emits task.done
            hub.broadcast.reset_mock()
            hub.paused = True
            bridge.Hub._schedule_pause_expiry(hub, "t-1", ttl_s=0.05)
            await asyncio.sleep(0.12)
            sent = [c.args[0] for c in hub.broadcast.await_args_list]
            self.assertTrue(any(m.get("type") == "task.done" and m.get("ok") is False for m in sent))

        asyncio.run(run())

    def test_the_bar_says_why_echo_paused(self):
        import bridge

        takeover = "Paused · say continue"
        self.assertEqual(bridge.paused_words(takeover, False), "Paused: you used the mouse or keyboard · say continue")
        self.assertEqual(bridge.paused_words(takeover, True), "Paused: you used the mouse or keyboard · press play")
        self.assertEqual(bridge.paused_words(None, False), "Paused · say continue")

    def test_duplicate_task_start_and_short_done_summary(self):
        import bridge

        self.assertEqual(bridge._short_done_summary("Opened https://mail.google.com in Chrome", "open Gmail"), "Done.")
        self.assertEqual(bridge._short_done_summary("Done", "open YouTube"), "Done.")
        self.assertIn("Tokyo", bridge._short_done_summary("Tokyo is the capital of Japan.", "What is the capital of Japan?"))

        async def run():
            hub = Mock(bar_left=None, planner=None, first_run=None, start_typed=AsyncMock(return_value=False), when_planner_up=Mock(return_value=False), clients=set(), live_other=None, task_id=None, busy=False, last_say="")
            hub._last_task_text = ""
            hub._last_task_t = 0.0
            hub._last_task_ok = False
            hub._is_duplicate_task = lambda text: bridge.Hub._is_duplicate_task(hub, text)
            hub.broadcast = AsyncMock()
            hub.publish_status = AsyncMock()
            hub.ff = Mock(live=False, task_running=False)
            hub.ff.send = AsyncMock(return_value=True)
            c = Mock(local=False, send=AsyncMock())  # asking again on the PC itself means it

            # First task starts normally
            await bridge.Hub.start_task(hub, c, {"id": "t1", "text": "open Gmail"})
            self.assertEqual(hub.ff.send.await_count, 1)

            # Complete it
            hub._last_task_ok = True
            hub.busy = False

            # Near-identical duplicate within 15s is suppressed and acked Done.
            await bridge.Hub.start_task(hub, c, {"id": "t2", "text": "open Gmail please"})
            self.assertEqual(hub.ff.send.await_count, 1)
            c.send.assert_awaited_with({"type": "task.done", "id": "t2", "ok": True, "summary": "Done."})

        asyncio.run(run())

    def test_self_control_commands_in_bridge(self):
        import bridge

        self.assertEqual(bridge.classify_self_control("hide yourself"), "hide_bar")
        self.assertEqual(bridge.classify_self_control("show the orb"), "show_bar")
        self.assertEqual(bridge.classify_self_control("stop listening"), "stop_live")
        self.assertEqual(bridge.classify_self_control("be quiet"), "mute_voice")
        self.assertEqual(bridge.classify_self_control("clear that"), "clear_ui")
        self.assertIsNone(bridge.classify_self_control("open Gmail"))
