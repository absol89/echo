"""Eve's branch: a question about a step stays 60 s, and no answer is never a yes (Eric, 2026-12-24)."""
import asyncio
import re
from pathlib import Path

import pytest

from freefall.server.dispatch import ask_user


class Asked:
    """Gives one answer. None: nobody answered in time."""

    def __init__(self, answer):
        self.answer, self.asked, self.closed, self.cmd_id = answer, [], [], "c"

    async def label(self, *a):
        pass

    async def emit(self, kind, **data):
        assert kind == "confirm.voice" and data["approved"] is False
        self.closed.append(data["confirm_id"])

    async def request(self, key, kind, timeout, **data):
        assert kind == "confirm.request" and self.open_confirm == (key, data["summary"])
        self.asked.append((key, timeout, data["countdown_s"]))
        return self.answer


def test_the_brain_waits_longer_than_the_question_stays():
    s = Asked(True)
    assert asyncio.run(ask_user(s, "x")) is True and s.closed == []
    _, timeout, countdown = s.asked[0]
    assert countdown == 60 and timeout >= countdown + 30
    rust = (Path(__file__).parents[1] / "clients/core/src/safety.rs").read_text(encoding="utf-8")
    assert float(re.search(r"CONFIRM_LIMIT_S: f64 = ([\d.]+)", rust)[1]) == countdown


@pytest.mark.parametrize("answer", [None, False, "yes", 1])
def test_only_a_yes_is_a_yes(answer):
    s = Asked(answer)
    assert asyncio.run(ask_user(s, "press return (Send)")) is False and len(s.asked) == 1
    assert s.closed == ([s.asked[0][0]] if answer is None else []), "a question nobody waits for leaves the screen"
