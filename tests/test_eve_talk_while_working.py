"""Eve's branch: talk near the PC leaves a running task alone, and what the user adds or answers is followed."""

import asyncio

import pytest
from test_live_voice import Host

from freefall.live import voice
from freefall.live.local import LocalLiveBackend


def session(moves, *, busy=True, question="", confirm=None, slow=0.0):
    """A backend with Eve's slow interpreter: `moves` are its answers in turn (an exception is raised)."""
    asked, started = [], []
    left = list(moves)

    async def interpreter(text, state, confirm_open, question_open):
        asked.append((text, state))
        await asyncio.sleep(slow)
        move = left.pop(0)
        if isinstance(move, Exception):
            raise move
        return {"goal": "", "add": "", "say": "", **move}

    interpreter.hold_max_s = 480.0
    b = LocalLiveBackend(interpreter=interpreter)
    b.host = Host(confirm)
    b._busy, b._goal, b._question = busy, "add 2 and 3 in Calculator and write the result in a document", question

    async def start(goal):
        started.append(goal)
        b._busy = True

    b._start = start
    return b, asked, started


def did(b, what):
    return [c for c in b.host.calls if c[0] == what]


async def settled(b):
    if b._asking is not None:
        await b._asking


@pytest.mark.parametrize("answer", [{"do": "continue"}, RuntimeError("usage limit")])
def test_talk_nearby_changes_nothing_and_the_task_goes_on_meanwhile(answer):
    async def go():
        b, asked, started = session([answer], slow=0.05)
        await b.understand("did you feed the cat already")
        assert b.host.calls == [("hold", False)]  # the next step does not wait for the answer
        await settled(b)
        assert len(asked) == 1 and not started and b._busy
        assert not did(b, "steer") and not did(b, "stop")
        await b.understand("okay")
        await settled(b)
        assert len(asked) == 1  # and this is not worth a question

    asyncio.run(go())


def test_words_said_meanwhile_go_into_one_question():
    async def go():
        b, asked, _ = session([{"do": "continue"}, {"do": "continue"}], slow=0.05)
        for text in ("the train leaves at nine", "or was it ten", "ask your sister"):
            await b.understand(text)
            await asyncio.sleep(0)
        await settled(b)
        assert [t for t, _ in asked] == ["the train leaves at nine", "or was it ten / ask your sister"]

    asyncio.run(go())


def test_stop_never_waits_for_the_planner():
    async def go():
        b, asked, _ = session([])
        await b.understand("stop")
        assert not asked and did(b, "stop") and b._busy is False

    asyncio.run(go())


@pytest.mark.parametrize("move", [
    {"do": "add", "add": "a Notepad document is fine"},
    {"do": "reply", "say": "No document is needed."},  # what was said on 2026-12-24
])
def test_what_the_user_adds_is_followed_and_not_argued_away(move):
    async def go():
        b, _, _ = session([move])
        await b.understand("a Notepad document is fine")
        await settled(b)
        assert did(b, "steer") == [("steer", "a Notepad document is fine")]

    asyncio.run(go())


def test_a_question_about_the_task_is_answered_and_adds_nothing():
    async def go():
        b, _, _ = session([{"do": "reply", "say": "Almost done."}])
        await b.understand("how is it going?")
        await settled(b)
        assert not did(b, "steer")

    asyncio.run(go())


def test_typed_words_are_for_echo_even_when_the_model_doubts_it():
    async def go():
        b, asked, _ = session([{"do": "continue"}])
        await b.typed("a Notepad document is fine")
        await settled(b)
        assert "meant for Echo" in asked[0][1]
        assert did(b, "steer") == [("steer", "a Notepad document is fine")]

    asyncio.run(go())


@pytest.mark.parametrize("move", [
    {"do": "answer", "goal": "open Notepad"}, {"do": "new", "goal": "open Notepad"}, {"do": "add", "add": "Notepad"},
])
def test_an_answer_keeps_every_word_of_the_request(move):
    async def go():
        b, _, started = session([move], busy=False, question="Which document should I use?")
        await b.understand("a Notepad document is fine")
        await settled(b)
        assert started[0].startswith(b._goal) and "a Notepad document is fine" in started[0]
        assert "Which document should I use?" in started[0]

    asyncio.run(go())


def test_an_answer_that_is_typed_or_said_with_the_key_needs_no_model():
    async def go():
        for how in ("typed", "key"):
            b, asked, started = session([], busy=False, question="Which document should I use?")
            b.for_echo = how == "key"
            await (b.typed if how == "typed" else b.understand)("a new one in Notepad")
            assert not asked and "a new one in Notepad" in started[0]

    asyncio.run(go())


def test_what_was_added_too_late_is_done_after_the_task():
    async def go():
        b, _, started = session([{"do": "add", "add": "write it in Notepad"}], slow=0.05)
        await b.understand("and write it in Notepad")
        b._busy = False
        await settled(b)
        assert "write it in Notepad" in started[0] and "done already" in started[0]

    asyncio.run(go())


def test_a_yes_counts_only_for_the_question_it_was_said_to():
    async def go():
        b, _, _ = session([{"do": "approve"}], confirm=("c1", "Send the mail?"), slow=0.05)
        await b.understand("yes, go ahead")
        await asyncio.sleep(0)
        b.host.confirm = ("c2", "Delete the folder?")
        await settled(b)
        assert not did(b, "confirm")
        b, _, _ = session([{"do": "approve"}], confirm=("c1", "Send the mail?"))
        await b.understand("yes, go ahead")
        await settled(b)
        assert did(b, "confirm") == [("confirm", True)]

    asyncio.run(go())


def test_the_model_hears_that_the_key_was_held():
    assert "meant for Echo" in voice.state_text("x", True, meant=True)
    assert "meant for Echo" not in voice.state_text("x", True)
