"""Offline tests: Eve as the planner in the bridge. No UI, network, or Echo processes."""
import asyncio
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import bridge
import first_run

EVE = {"ECHO_EVE_URL": "http://127.0.0.1:1/v1/echo/plan", "ECHO_EVE_TOKEN": "t"}


class EvePlanner(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name) / "config.toml"
        for p in (patch.object(bridge, "FREEFALL_CONFIG", self.config), patch.object(bridge, "EVE_ENV", EVE)):
            p.start()
            self.addCleanup(p.stop)

    def read(self):
        return tomllib.loads(self.config.read_text(encoding="utf-8"))

    def test_first_start_from_eve_needs_no_key_and_later_choices_stay(self):
        bridge.ensure_config()
        self.assertEqual((self.read()["provider"], self.read()["decider"]), ("eve:planner", "local"))
        self.assertTrue(self.read()["confirmations"])
        bridge.set_model("haiku")
        self.assertEqual(self.read()["decider"], "openai:gpt-6-luna")
        bridge.ensure_config()
        self.assertEqual(bridge.current_model(), "haiku")
        bridge.set_model("eve")
        self.assertEqual((bridge.current_model(), self.read()["decider"]), ("eve", "local"))

    def test_an_older_config_moves_to_eve_once_and_keeps_the_rest(self):
        self.config.write_text('provider = "anthropic:claude-haiku-5-5"\ndecider = "gemini:x"\nmax_tokens = 7\n[a]\nb = 1\n',
                               encoding="utf-8")
        bridge.ensure_config()
        self.assertEqual((self.read()["provider"], self.read()["max_tokens"], self.read()["a"]), ("eve:planner", 7, {"b": 1}))

    def test_without_eve_nothing_changes(self):
        with patch.object(bridge, "EVE_ENV", {}):
            bridge.ensure_config()
            self.assertEqual(bridge.current_model(), "haiku")
            bridge.set_model("eve")
            self.assertIn("not started by Eve", bridge.eve_blocker())

    def hub(self, live=False, live_works=True):
        """A hub whose client turns Live on when asked, and keeps what it was sent."""
        bridge.ensure_config()
        hub = Mock(busy=False, planner=None, live_working=False, paused=False, _quiet_timer=None, when_planner_up=Mock(return_value=False),
                   first_run=Mock(saved_names=Mock(return_value=[]), vision_missing=Mock(return_value=False)))
        hub.ff = Mock(live=live, quiet=False, recording=False)
        sent = []

        async def send(op):
            sent.append(op)
            if op["op"] == "live":
                hub.ff.live = op["on"] and live_works
                hub.ff.quiet = hub.ff.quiet and (op["on"] or not live_works)
            return True

        hub.ff.send = send
        hub.broadcast = AsyncMock()
        hub.broadcast_local = AsyncMock()
        hub.publish_status = AsyncMock()
        hub._is_duplicate_task = Mock(return_value=False)
        hub.set_live = AsyncMock()
        for name in ("start_typed", "open_quiet", "talk", "start_task", "start_local_task"):
            setattr(hub, name, getattr(bridge.Hub, name).__get__(hub))
        return hub, sent

    QUIET = {"op": "live", "on": True, "speak": False, "source": "phone", "voice": "pc"}  # "phone": this PC's microphone stays closed

    def assert_microphone_closed(self, hub, sent):
        hub.set_live.assert_not_called()  # the only way to Live with the PC's microphone
        for op in sent:
            self.assertNotEqual(op["op"], "talk")
            if op["op"] == "live" and op["on"]:
                self.assertEqual(op["source"], "phone")

    def test_a_typed_request_works_without_live_and_never_opens_the_microphone(self):
        hub, sent = self.hub()
        client = Mock(send=AsyncMock())
        asyncio.run(hub.start_task(client, {"text": "open Notepad", "id": "1"}))
        self.assertEqual(sent, [self.QUIET, {"op": "live_text", "text": "open Notepad"}])
        self.assert_microphone_closed(hub, sent)
        hub, sent = self.hub()
        asyncio.run(hub.start_local_task("open Notepad"))  # from the tray
        self.assertEqual(sent[-1], {"op": "live_text", "text": "open Notepad"})
        self.assert_microphone_closed(hub, sent)

    def test_with_live_on_it_goes_to_live(self):
        hub, sent = self.hub(live=True)
        asyncio.run(hub.start_task(Mock(send=AsyncMock()), {"text": "open Notepad", "id": "1"}))
        self.assertEqual(sent, [{"op": "live_text", "text": "open Notepad"}])

    def test_eve_never_plans_with_pixel_positions(self):
        hub, sent = self.hub(live_works=False)
        client = Mock(send=AsyncMock())
        with patch.object(bridge.asyncio, "sleep", AsyncMock()):
            asyncio.run(hub.start_task(client, {"text": "open Notepad", "id": "1"}))
            asyncio.run(hub.start_local_task("open Notepad"))
        self.assertNotIn("task", [op["op"] for op in sent])
        self.assertEqual(client.send.await_args.args[0]["summary"], bridge.NOT_READY)
        self.assertEqual(hub.broadcast_local.await_args.args[0]["text"], bridge.NOT_READY)

    def test_push_to_talk_works_without_live_only_while_the_key_is_held(self):
        hub, sent = self.hub()

        async def hold():
            await bridge.Hub.local_request(hub, Mock(send=AsyncMock()), "voice.talk", {"on": True, "hold": True})
            await bridge.Hub.local_request(hub, Mock(send=AsyncMock()), "voice.talk", {"on": False, "drop": False})
            while len(sent) < 3:
                await asyncio.sleep(0.01)

        asyncio.run(asyncio.wait_for(hold(), 5))
        # The microphone opens first, and the key going up does not wait for the brain.
        self.assertEqual(sent[0], {"op": "talk", "on": True, "hold": True})
        self.assertIn({"op": "talk", "on": False, "drop": False}, sent)
        self.assertIn(self.QUIET, sent)
        hub.set_live.assert_not_called()
        hub.local_model.start_speech.assert_called_once_with()  # nothing else starts it while Live is off

    def test_push_to_talk_starts_the_speech_service_each_time(self):
        """It ends after 10 minutes of rest, also while the brain is still there from the last request."""
        hub, sent = self.hub()
        asyncio.run(hub.talk({"on": True, "hold": True}))
        asyncio.run(hub.talk({"on": True, "hold": True}))
        self.assertEqual(hub.local_model.start_speech.call_count, 2)
        hub, sent = self.hub()
        asyncio.run(hub.start_local_task("open Notepad"))
        hub.local_model.start_speech.assert_not_called()  # typed: no need

    def voice(self, files: str):
        """A folder of settings and voices, with one file of a voice in it."""
        import local_model

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for p in (patch.object(local_model, "ROOT", Path(d.name)), patch.dict(os.environ, {"ECHO_VOICE_DIR": ""}),
                  patch.object(bridge, "FREEFALL_CONFIG", Path(d.name) / "config.toml")):
            p.start()
            self.addCleanup(p.stop)
        if files:
            path = Path(d.name) / "voices" / files
            path.parent.mkdir(parents=True)
            path.write_bytes(b"x")

    def test_answers_are_spoken_when_a_voice_is_there_until_the_menu_says_no(self):
        self.voice("")
        self.assertFalse(bridge.speak_answers())
        self.assertIsNone(bridge.Hub.settings_msg(Mock(first_run=None))["speak"])
        self.voice("supertonic-3/onnx/vector_estimator.onnx")
        self.assertTrue(bridge.speak_answers())
        hub, sent = self.hub()
        asyncio.run(hub.start_local_task("open Notepad"))
        self.assertEqual(sent[0], {**self.QUIET, "speak": True})
        hub.local_model.start_speech.assert_called_once_with()  # the voice is in the speech service
        self.assert_microphone_closed(hub, sent)
        hub.set_speak = bridge.Hub.set_speak.__get__(hub)
        asyncio.run(hub.set_speak(False))
        self.assertEqual(sent[-1], {"op": "speak", "on": False})
        self.assertFalse(bridge.speak_answers())
        self.assertIs(bridge.Hub.settings_msg(Mock(first_run=None))["speak"], False)
        self.assertEqual(bridge.ask_first(), "risky")  # the other settings are as they were
        for quiet, working in ((True, False), (True, True), (False, False)):  # Live itself, or a request that still runs
            hub.ff.live, hub.ff.quiet, hub.live_working = True, quiet, working
            del sent[:]
            asyncio.run(hub.set_speak(True))
            self.assertTrue(bridge.speak_answers())
            self.assertEqual(sent, [{"op": "speak", "on": True}])  # the session that runs speaks again

    def test_push_to_talk_says_when_speech_cannot_run(self):
        hub, sent = self.hub()
        hub.local_model.start_speech = Mock(return_value=False)
        asyncio.run(hub.talk({"on": True, "hold": True}))
        self.assertEqual(sent, [{"op": "talk", "on": True, "hold": True}, {"op": "talk", "on": False, "drop": True}])
        self.assertEqual(hub.broadcast_local.await_args.args[0]["text"], bridge.NO_SPEECH)

    def test_the_speech_service_runs_again_after_it_ended(self):
        import local_model

        def started(*_a, stdout, **_k):
            stdout.close()  # a real process has its own handle; Windows deletes no folder with an open file
            return Mock(poll=Mock(return_value=None))

        def blocked(*_a, stdout, **_k):
            stdout.close()
            raise OSError("blocked")

        model = local_model.LocalModel()
        with tempfile.TemporaryDirectory() as d, patch.object(local_model, "ROOT", Path(d)), \
                patch.object(local_model, "STT_PY", Path(__file__)), patch.object(local_model, "STT_SCRIPT", Path(__file__)), \
                patch.object(local_model.subprocess, "Popen", side_effect=started) as popen:
            model.off_since = 1.0
            self.assertTrue(model.start_speech() and model.start_speech())
            self.assertEqual((popen.call_count, model.off_since), (1, None))
            model.stop()
            self.assertTrue(model.start_speech())
            self.assertEqual(popen.call_count, 2)
            model.stt.poll.return_value = 1  # it ended by itself
            self.assertTrue(model.start_speech())
            self.assertEqual(popen.call_count, 3)
            popen.side_effect = blocked
            model.stop()
            self.assertFalse(model.start_speech())

    def test_push_to_talk_closes_the_microphone_when_the_brain_does_not_start(self):
        hub, sent = self.hub(live_works=False)
        with patch.object(bridge.asyncio, "sleep", AsyncMock()):
            asyncio.run(hub.talk({"on": True, "hold": True}))
        self.assertEqual(sent[-1], {"op": "talk", "on": False, "drop": True})
        self.assertEqual(hub.broadcast_local.await_args.args[0]["text"], bridge.NOT_READY)

    def test_esc_twice_is_logged_as_that_and_not_as_an_error(self):
        import freefall_service

        class Brain:
            returncode = None

            class stdout:
                @staticmethod
                async def readline():
                    return b""

        for esc in (True, False):
            told = AsyncMock()
            service = Mock(closing=False, brain=Brain, client=Mock(returncode=None), stopped_by_esc=esc, on_event=told)
            with patch.object(freefall_service, "log") as log, patch.object(freefall_service.asyncio, "sleep", AsyncMock()):
                asyncio.run(freefall_service.FreefallService._drain_brain(service, Brain))
            self.assertEqual((log.error.call_count, told.await_count), (0, 0) if esc else (1, 1))

    def test_an_answer_without_its_card_is_in_the_bar(self):
        import freefall_service

        lines = [b"card: no window, at 300 x 90\n", b"card not shown (answer): no window\n", b""]
        told = AsyncMock()
        pipe = Mock(stderr=Mock(readline=AsyncMock(side_effect=lines)))
        asyncio.run(freefall_service.FreefallService._drain_stderr(Mock(on_event=told), pipe))
        told.assert_awaited_once_with({"ev": "answer.lost"})
        hub, _sent = self.hub()
        hub.live_working = False
        hub.typed_done = AsyncMock()

        async def events():
            await bridge.Hub.on_ff_event(hub, {"ev": "transcript", "role": "agent", "text": "Notepad is not open."})
            await bridge.Hub.on_ff_event(hub, {"ev": "answer.lost"})

        asyncio.run(events())
        self.assertEqual(hub.broadcast_local.await_args.args[0], {"type": "note", "text": "Notepad is not open.", "answer": True})

    def test_a_remark_during_a_request_does_not_end_it(self):
        async def run():
            hub, sent = self.hub()
            sleep, waits = asyncio.sleep, []

            async def soon(seconds):
                waits.append(seconds)
                await sleep(0)
                if len(waits) == 4:
                    hub.ff.quiet = False  # the brain closed it at last

            async def send(op):  # the brain is still working: it stays open
                sent.append(op)
                return True

            hub.ff.quiet = hub.ff.live = hub.live_working = True
            hub.ff.send, hub.end_live_task, hub.typed_done = send, AsyncMock(), AsyncMock()
            hub._quiet_hold = bridge.Hub._quiet_hold.__get__(hub)
            await bridge.Hub.on_ff_event(hub, {"ev": "transcript", "role": "agent", "text": "Okay, I'll add that.", "working": True})
            hub.end_live_task.assert_not_awaited()
            hub.typed_done.assert_not_awaited()
            hub._quiet_timer.cancel()
            hub.live_working = False  # the state that the timer sees after the bridge missed that work went on
            with patch.object(bridge.asyncio, "sleep", soon):
                hub._quiet_hold(20.0)
                await hub._quiet_timer
            self.assertEqual(sent, [{"op": "live", "on": False, "idle": True}] * 3)
            self.assertEqual(waits, [20.0] * 4)
            await bridge.Hub.on_ff_event(hub, {"ev": "transcript", "role": "agent", "text": "It's sent."})
            hub.typed_done.assert_awaited_once()

        asyncio.run(run())

    def test_with_live_on_the_key_changes_nothing(self):
        hub, sent = self.hub(live=True)
        asyncio.run(hub.talk({"on": True, "hold": True}))
        self.assertEqual(sent, [])

    def live_start(self, msg, model="eve"):
        """What the hub does with one live.start from the bar."""
        bridge.ensure_config()
        bridge.set_model(model)

        class Socket:
            remote_address = ("127.0.0.1", 1)

            async def __aiter__(self):
                yield json.dumps({"type": "live.start", "speak": False, **msg})

        hub = Mock(clients=set(), bar_left=None, ff=Mock(recording=False), live_phone=None, set_live=AsyncMock(return_value=True))
        hub.ff.live = hub.ff.quiet = False
        client = Mock(send=AsyncMock(), local=True)
        with patch.object(bridge, "Client", Mock(return_value=client)):
            asyncio.run(bridge.Hub.handler(hub, Socket()))
        return hub.set_live, client.send

    def test_the_bar_cannot_open_the_microphone_by_itself(self):
        for model in bridge.MODELS:
            with self.subTest(model=model):
                set_live, told = self.live_start({"auto": True}, model)
                set_live.assert_not_called()
                self.assertFalse(told.await_args.args[0]["on"])

    def test_the_bar_starts_live_only_from_its_menu(self):
        bar = (Path(bridge.__file__).parents[1] / "clients/windows/src/bin/echo/bar.rs").read_text(encoding="utf-8")
        self.assertEqual(bar.count("live.start"), 1)
        menu = bar[bar.index("fn menu_choice("):]
        self.assertIn('"live.start"', menu[menu.index("Act::Live =>"):menu.index("Act::Voice =>")])
        self.assertNotIn("AUTO_LISTEN", bar)

    def restarted(self, live, quiet):
        """What a service sends its new session, and tells the bar, after a restart."""
        import freefall_service

        async def run():
            events = []

            async def on_event(ev):
                events.append(ev["ev"])

            service = freefall_service.FreefallService(on_event)
            service.live, service.quiet = live, quiet
            service.start = AsyncMock()
            await service.restart()
            self.assertFalse(service.live)
            service.send = AsyncMock(return_value=True)
            reader = asyncio.StreamReader()
            reader.feed_data(b'{"ev": "ready"}\n')
            reader.feed_eof()
            errors = asyncio.StreamReader()
            errors.feed_eof()
            client = Mock(stdout=reader, stderr=errors, wait=AsyncMock(return_value=0), returncode=0, pid=1)
            with (patch.object(freefall_service, "CLIENT", Path(__file__)),
                  patch.object(freefall_service.asyncio, "create_subprocess_exec", AsyncMock(return_value=client))):
                await service._run_client(Mock())
                await asyncio.sleep(0)
            return events, service.send

        return asyncio.run(run())

    def test_a_restart_never_turns_live_back_on(self):
        events, sent = self.restarted(live=True, quiet=False)
        sent.assert_not_called()
        self.assertEqual(events, ["stopped", "live.ended_by_restart", "ready"])
        events, sent = self.restarted(live=True, quiet=True)
        sent.assert_not_called()
        self.assertNotIn("live.ended_by_restart", events)

    def session_answer(self, *events, before=""):
        """What the service keeps of the question at start, and what the bar hears, after these client events."""
        import freefall_service

        async def run():
            heard = []

            async def on_event(ev):
                heard.append(ev)

            service = freefall_service.FreefallService(on_event)
            service.session_ok = before
            reader = asyncio.StreamReader()
            for ev in events:
                reader.feed_data(json.dumps(ev).encode() + b"\n")
            reader.feed_eof()
            errors = asyncio.StreamReader()
            errors.feed_eof()
            client = Mock(stdout=reader, stderr=errors, wait=AsyncMock(return_value=0), returncode=0, pid=1)
            with (patch.object(freefall_service, "CLIENT", Path(__file__)),
                  patch.object(freefall_service.asyncio, "create_subprocess_exec", AsyncMock(return_value=client))):
                await service._run_client(Mock())
                await asyncio.sleep(0)
            return service.session_ok, heard

        return asyncio.run(run())

    def test_the_answer_at_start_is_kept_and_the_bar_hears_nothing_of_it(self):
        def said(approved, by, id_="session-ok-1"):
            return {"ev": "confirm.resolved", "confirm_id": id_, "approved": approved, "by": by}

        asked = {"ev": "confirm", "confirm_id": "session-ok-1", "summary": "q"}
        self.assertEqual(self.session_answer(asked, said(True, "pc")), ("yes", []))
        self.assertEqual(self.session_answer(asked, said(False, "pc")), ("no", []))
        self.assertEqual(self.session_answer(asked, said(False, "timeout")), ("no", []))
        self.assertEqual(self.session_answer(asked, said(False, "stop")), ("", []))  # Esc twice: asked again
        for by in ("phone", "voice", "policy", None):
            self.assertEqual(self.session_answer(said(True, by))[0], "")
        kept, heard = self.session_answer(said(True, "pc", "other"))
        self.assertEqual((kept, len(heard)), ("", 1))

    def test_opening_echo_again_asks_again(self):
        import freefall_service

        async def run(before):
            service = freefall_service.FreefallService(AsyncMock())
            service.session_ok, service.restart = before, AsyncMock()
            await service.ask_again()
            return service.session_ok, service.restart.await_count

        self.assertEqual(asyncio.run(run("yes")), ("", 1))
        self.assertEqual(asyncio.run(run("no")), ("", 1))
        self.assertEqual(asyncio.run(run("")), ("", 0))

    def test_only_a_bar_that_was_gone_counts_as_a_new_start(self):
        class Socket:
            remote_address = ("127.0.0.1", 1)

            async def __aiter__(self):
                return
                yield

        async def run(gone_s, local=True):
            hub = Mock(clients=set(), live_other=None, bar_left=None if gone_s is None else bridge.time.monotonic() - gone_s)
            hub.ff.ask_again = AsyncMock()
            with patch.object(bridge, "Client", Mock(return_value=Mock(local=local))):
                await bridge.Hub.handler(hub, Socket())
            await asyncio.sleep(0)
            return hub.ff.ask_again.await_count, hub.bar_left is not None

        self.assertEqual(asyncio.run(run(None)), (0, True))  # Echo just started
        self.assertEqual(asyncio.run(run(1)), (0, True))  # the link broke for a moment
        self.assertEqual(asyncio.run(run(30)), (1, True))
        self.assertEqual(asyncio.run(run(30, local=False))[0], 0)  # a phone

    def test_every_new_brain_gets_the_answer_from_here_only(self):
        import freefall_service

        async def run(kept):
            service = freefall_service.FreefallService(AsyncMock())
            service.session_ok = kept
            start = AsyncMock(side_effect=OSError)
            with (patch.object(freefall_service, "user_env", lambda: {"ECHO_SESSION_OK": "yes"}),
                  patch.object(freefall_service.asyncio, "create_subprocess_exec", start)):
                with self.assertRaises(OSError):
                    await service._start_brain(Mock())
            return start.await_args.kwargs["env"]["ECHO_SESSION_OK"]

        for kept in ("", "no", "yes"):
            self.assertEqual(asyncio.run(run(kept)), kept)

    def test_the_bar_says_that_a_restart_ended_live(self):
        hub = Mock(broadcast_local=AsyncMock())
        asyncio.run(bridge.Hub.on_ff_event(hub, {"ev": "live.ended_by_restart"}))
        self.assertIn("Live is off", hub.broadcast_local.await_args.args[0]["text"])

    def test_the_user_still_turns_live_on(self):
        set_live, _ = self.live_start({"source": "pc"})
        set_live.assert_awaited_once()

    def test_first_run_asks_for_no_key(self):
        import freefall_service
        with patch.object(freefall_service, "EVE_ENV", EVE):
            self.assertTrue(first_run.has_key())


if __name__ == "__main__":
    unittest.main()
