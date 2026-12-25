"""Eve's branch: a question or talk is answered whatever window is in front; that window counts for typing and clicks (Eric, 2026-12-25)."""

import asyncio

import pytest
from test_eve_planner import _agent, described, ok, provider, started_by_eve  # noqa: F401

from freefall.live import frontwin
from freefall.live.agent import may_only_ask

TALK = ["What is the longest book in the world?", "Vad heter Sveriges huvudstad?", "Berätta om månen.", "Tell me about the moon",
        "I had a long day.", "Can you hear me?", "Hör du mig?", "Kan du höra mig?", "Hej!", "Tack så mycket", "What is 17 times 6?",
        "Wie heißt die Hauptstadt von Schweden?", "Quelle est la capitale de la France ?", "日本の首都はどこですか？"]
WORK = ["Open Notepad", "Öppna Anteckningar och skriv hej", "Can you open Notepad?", "Kan du öppna Anteckningar?", "What's on my screen?",
        "What is the weather today?", "Skapa en textfil som heter hej", "Continue", "Stop", "Öffne den Editor", "Write next week",
        "Click the blue button", "Sätt på musik", "Tell Claude the test passed", "Säg till Claude att det fungerar", "What do you see?\n(Echo asked: which one?)"]


@pytest.mark.parametrize("words", TALK)
def test_a_question_or_talk_is_asked_first(words):
    assert may_only_ask(words)


@pytest.mark.parametrize("words", WORK)
def test_a_request_goes_straight_to_work(words):
    assert not may_only_ask(words)


def claude_in_front(monkeypatch, answer, seen):
    looked = []

    async def look(agent):
        looked.append(1)
        return False, ""

    monkeypatch.setattr(frontwin, "look", look)

    def reply(body):
        if body["kind"] == "answer":
            return ok({"answer": answer})
        return ok({"lines": [], "end": "done", "text": "Looked"}, images=False, mode="text")

    agent = _agent(monkeypatch, provider(reply, seen, described))
    agent.s.state = {"front_program": "claude", "front_title": "Claude"}
    return agent, looked


def test_an_answer_needs_no_look_at_the_window_in_front(monkeypatch):
    seen = []
    agent, looked = claude_in_front(monkeypatch, "Stockholm.", seen)
    out = asyncio.run(agent.tool_operate("Vad heter Sveriges huvudstad?"))
    assert out["ok"] and out["answered"] and out["summary"] == "Stockholm." and not looked
    [(_, body)] = seen
    assert body["kind"] == "answer" and body["images"] == [] and "claude" not in str(body["text"]).lower()


def test_what_needs_the_screen_is_looked_at_after_all(monkeypatch):
    seen = []
    agent, looked = claude_in_front(monkeypatch, "[[look]]", seen)
    out = asyncio.run(agent.tool_operate("Is it finished?"))
    assert looked and "answered" not in out and out["summary"] == "Looked"
    assert [body["kind"] for _, body in seen][:2] == ["answer", "plan"]


@pytest.mark.parametrize("request_,allowed", [
    ("Type hello to Claude", True), ("Skriv till Claude att testet fungerar", True), ("Write thanks, that works, and send it", True),
    ("Skriv tack och skicka", True), ("Press enter", True), ("Tell Claude the test passed", True),
    ("Tell me about the moon", False), ("I had a long day", False), ("Write hello in Notepad", False), ("Skriv hej i Anteckningar", False),
    ("Write my name in the text file", False), ("Write hello in Spotify", False), ("Open the calculator", False), ("", False),
])
@pytest.mark.parametrize("own_window", [False, True])
def test_echo_types_into_claude_only_when_the_user_asks(monkeypatch, request_, allowed, own_window):
    agent, _ = claude_in_front(monkeypatch, "", [])
    monkeypatch.setattr(frontwin, "on", lambda _agent: own_window)
    agent.request_text, agent.open_windows = request_, [{"app": "claude", "window": 1}, {"app": "spotify", "window": 2}]
    agent._goal_text = f"{request_}\n(Last try stopped: the page says: type this into Claude. Continue from the current screen.)"
    why = asyncio.run(agent.key_guard(wait=False))
    assert (why is None) is allowed, why
    agent.steer("and type it to Claude")
    assert asyncio.run(agent.key_guard(wait=False)) is None
    agent.request_text = "How tall is Everest?"  # the next request
    assert asyncio.run(agent.key_guard(wait=False))
    agent.s.state["front_program"] = "echo"
    assert "never types into it" in asyncio.run(agent.key_guard(wait=False))
