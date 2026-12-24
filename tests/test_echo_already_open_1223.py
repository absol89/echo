"""Echo: `open "<address>"` of the page in front already opens no second tab, and the planner is told so."""

import asyncio
from types import SimpleNamespace

from freefall.live.agent import ALREADY_OPEN_NOTE, LiveAgent, act_failed, already_open
from test_background_open_note import run

SAID = "already open in front, not opened or loaded again"  # clients/core/src/open.rs ALREADY_OPEN
LINE = 'open "https://example.com/form"'


def test_the_clients_note_reaches_the_planner(monkeypatch):
    told = asyncio.run(run("drive", {"via": "shell", "open": "url", "note": SAID}, monkeypatch))
    assert SAID in told[1]
    # Only plain words: a client's text cannot pass for the outcome of a line.
    told = asyncio.run(run("drive", {"via": "shell", "open": "url", "note": 'x (ok) "y"'}, monkeypatch))
    assert "x (ok)" not in told[1]


def test_the_outcome_is_ok_and_known():
    assert already_open(f"{LINE} (ok, {SAID})") and not act_failed(f"{LINE} (ok, {SAID})")
    assert not already_open(f"{LINE} (ok)")
    assert not already_open('open "x (ok, already open in front)" (ok)')


def agent(ran, same):
    a = LiveAgent.__new__(LiveAgent)
    a.s, a.steer_notes = SimpleNamespace(ring=SimpleNamespace(seq=1, newest=lambda: None), state={}), []

    async def nothing():
        return None

    async def run_lines(chunk, *_a, **_k):
        ran.append(list(chunk))
        a._opened_same = same and chunk[-1] == LINE
        return {"ok": True, "done": [f"{c} (ok)" for c in chunk]}

    a.wait_voice, a._run_lines = nothing, run_lines
    return a


def test_named_targets_go_on_without_a_wait_and_blind_keys_get_a_look_first():
    ran = []
    out = asyncio.run(asyncio.wait_for(agent(ran, True)._run_plan_lines([LINE, 'click @"Name"']), 1))
    assert out["ok"] and not out.get("replan") and ran == [[LINE], ['click @"Name"']]
    ran = []
    out = asyncio.run(asyncio.wait_for(agent(ran, True)._run_plan_lines([LINE, "press tab", 'type "Ana"']), 1))
    assert ran == [[LINE]] and out["replan"] and out["replan_note"] == ALREADY_OPEN_NOTE
