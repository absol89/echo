"""Eve's branch: a question stays 60 s, and a step nobody answered for is kept, never done (Eric, 2026-12-24)."""
import asyncio
import json
import re
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.live.agent import LiveAgent
from freefall.server import dispatch
from freefall.server.dispatch import ask_user
from freefall.server.session import Session

ROOT = Path(__file__).parents[1]


class Asked:
    """Answers the questions in turn; None: nobody answered in time."""

    def __init__(self, *answers):
        self.answers, self.asked, self.waits, self.closed, self.cmd_id = list(answers), [], [], [], "c"

    async def label(self, *a):
        pass

    async def emit(self, kind, **data):
        assert kind == "confirm.voice" and data["approved"] is False
        self.closed.append(data["confirm_id"])

    async def request(self, key, kind, timeout, **data):
        assert kind == "confirm.request" and self.open_confirm == (key, data["summary"])
        self.asked.append((key, data["summary"]))
        self.waits.append((timeout, data["countdown_s"]))
        return self.answers.pop(0) if self.answers else None


def test_the_brain_waits_longer_than_the_question_stays():
    s = Asked(True)
    assert asyncio.run(ask_user(s, "x"))
    timeout, countdown = s.waits[0]
    assert countdown == 60 and timeout >= countdown + 30
    rust = (ROOT / "clients/core/src/safety.rs").read_text(encoding="utf-8")
    assert float(re.search(r"CONFIRM_LIMIT_S: f64 = ([\d.]+)", rust)[1]) == countdown


@pytest.mark.parametrize("answer", [None, False, "yes", 1])
def test_only_a_yes_is_a_yes(answer):
    s = Asked(answer)
    assert asyncio.run(ask_user(s, "press return (Send)")) is False
    assert len(s.asked) == 1, "a step on the screen is asked about once"


@pytest.mark.parametrize("answer", [True, False])
def test_a_kept_step_is_asked_about_again_until_the_user_answers(answer):
    s = Asked(None, None, answer)
    assert asyncio.run(ask_user(s, "x", keep=True)) is answer
    assert len({k for k, _ in s.asked}) == 3 and {w for _, w in s.asked} == {"x"}
    assert s.closed == [k for k, _ in s.asked[:2]] and s.open_confirm is None


def test_a_kept_step_is_refused_in_the_end():
    s = Asked()
    assert asyncio.run(ask_user(s, "x", keep=True)) is False and len(s.asked) == dispatch.KEEP_ASKING


def test_files_are_kept_and_the_plan_goes_on_without_a_new_one():
    a = LiveAgent.__new__(LiveAgent)
    a.s, a.denials, a.job_id = Asked(None, True), 0, 1
    assert asyncio.run(a._file_line_allowed(r'file.write "Desktop\\n.txt" "hi"')) and len(a.s.asked) == 2


def test_stopping_the_request_ends_the_asking():
    async def go():
        s = Asked()
        s.request = lambda *a, **kw: asyncio.sleep(60)
        t = asyncio.create_task(ask_user(s, "x", keep=True))
        await asyncio.sleep(0.01)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        assert s.open_confirm is None

    asyncio.run(go())


@pytest.mark.parametrize("reply, want", [
    ({"approved": True}, True), ({"approved": False}, False), ({"approved": False, "by": "timeout"}, None),
    ({"approved": "yes", "by": "timeout"}, None), ({"approved": 1}, False)])
def test_the_client_says_when_nobody_answered(reply, want):
    async def go():
        s = Session(Config(decider="fake"))
        try:
            s.pending["k"] = got = asyncio.get_running_loop().create_future()
            await s.receive(json.dumps({"type": "confirm.reply", "data": {"confirm_id": "k", **reply}}))
            return await asyncio.wait_for(got, 1)
        finally:
            s.tasks.close()

    assert asyncio.run(go()) is want
