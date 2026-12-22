"""Echo: moving the mouse pauses the running Live task with the scope the Windows client really sends,
"user-input" (it was compared with "user_input", so "continue" had nothing to go on with, 2026-12-22)."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.config import Config
from freefall.server.session import Session


class Live:
    def __init__(self, running, paused=None):
        self.running, self.paused, self.calls = running, paused, []

    def can_pause(self):
        return self.running

    def active_paused_task(self):
        return self.paused

    def pause_task(self, reason):
        self.calls.append("pause")
        self.running, self.paused = False, "task"
        return "task"

    def note_user_activity(self):
        self.calls.append("activity")

    def clear_paused(self):
        self.calls.append("clear")
        self.paused = None

    def cancel_tools(self, **_):
        return []


def nack(live, scope="user-input"):
    async def run():
        labels = []

        async def send(raw):
            event = json.loads(raw)
            if event["type"] == "computer.label.updated":
                labels.append(event["data"]["label"] + (" (over)" if event["data"].get("detail") == "over" else ""))

        s = Session(Config(provider="fake", decider="fake", stt="fake"), ws=SimpleNamespace(send=send))
        s.live = live
        await s.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": scope, "cmd_ids": [], "released": []}}))
        s.live = None
        await s.close()
        return labels

    return asyncio.run(run())


@pytest.mark.parametrize("scope", ["user-input", "user_input"])
def test_a_takeover_pauses_and_keeps_the_task(scope):
    live = Live(running=True)
    assert nack(live, scope)[-1] == "Paused"
    assert live.paused == "task" and "clear" not in live.calls


def test_moving_again_keeps_it_paused():
    live = Live(running=False, paused="task")
    nack(live)
    assert live.calls == ["activity"]


def test_nothing_running_never_stays_paused():
    labels = nack(Live(running=False))
    assert labels == ["Paused (over)", "Listening"]  # the client gets its receipt, the bar shows nothing


def test_an_answered_task_cannot_be_paused():
    from freefall.live.agent import LiveAgent

    a = SimpleNamespace(backend=SimpleNamespace(_busy=False), _active_goal="how tall is it", user_text="", job_open=True, tasks={1})
    assert not LiveAgent.can_pause(a)
    a.backend._busy = True
    assert LiveAgent.can_pause(a)
