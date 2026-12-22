"""Offline tests: Eve as the planner in the bridge. No UI, network, or Echo processes."""
import asyncio
import json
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
            self.assertIn("not started by Eve", bridge.eve_blocker(True))

    def run_task(self, live):
        bridge.ensure_config()
        hub = Mock(busy=False, first_run=Mock(saved_names=Mock(return_value=[]), vision_missing=Mock(return_value=False)))
        hub.ff.live = live
        hub.ff.send = AsyncMock(return_value=True)
        hub.set_live = AsyncMock()
        hub._is_duplicate_task = Mock(return_value=False)
        client = Mock(send=AsyncMock())
        asyncio.run(bridge.Hub.start_task(hub, client, {"text": "open Notepad", "id": "1"}))
        hub.set_live.assert_not_called()
        return hub.ff.send, client.send

    def test_a_typed_task_asks_for_live_and_never_turns_it_on(self):
        sent, told = self.run_task(live=False)
        sent.assert_not_called()
        self.assertIn("Turn on Live", told.await_args.args[0]["summary"])

    def test_with_live_on_it_goes_to_live(self):
        sent, _ = self.run_task(live=True)
        sent.assert_awaited_once_with({"op": "live_text", "text": "open Notepad"})

    def test_push_to_talk_and_the_tray_ask_for_live_too(self):
        bridge.ensure_config()
        hub, client = Mock(busy=False), Mock(send=AsyncMock())
        hub.ff.live = False
        hub.ff.send = AsyncMock()
        hub.broadcast_local = AsyncMock()
        asyncio.run(bridge.Hub.local_request(hub, client, "voice.talk", {}))
        self.assertIn("Turn on Live", client.send.await_args.args[0]["text"])
        asyncio.run(bridge.Hub.start_local_task(hub, "open Notepad"))
        self.assertIn("Turn on Live", hub.broadcast_local.await_args.args[0]["text"])
        hub.ff.send.assert_not_called()

    def live_start(self, msg):
        """What the hub does with one live.start from the bar."""
        bridge.ensure_config()

        class Socket:
            remote_address = ("127.0.0.1", 1)

            async def __aiter__(self):
                yield json.dumps({"type": "live.start", "speak": False, **msg})

        hub = Mock(clients=set(), live_phone=None, set_live=AsyncMock(return_value=True))
        hub.ff.live = hub.ff.quiet = False
        client = Mock(send=AsyncMock(), local=True)
        with patch.object(bridge, "Client", Mock(return_value=client)):
            asyncio.run(bridge.Hub.handler(hub, Socket()))
        return hub.set_live, client.send

    def test_the_bar_cannot_open_the_microphone_by_itself(self):
        set_live, told = self.live_start({"auto": True})
        set_live.assert_not_called()
        self.assertFalse(told.await_args.args[0]["on"])

    def test_the_user_still_turns_live_on(self):
        set_live, _ = self.live_start({"source": "pc"})
        set_live.assert_awaited_once()

    def test_first_run_asks_for_no_key(self):
        import freefall_service
        with patch.object(freefall_service, "EVE_ENV", EVE):
            self.assertTrue(first_run.has_key())


if __name__ == "__main__":
    unittest.main()
