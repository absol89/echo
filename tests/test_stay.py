"""ECHO: "only on this page" is kept."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.live import stay
from freefall.live.agent import LiveAgent


@pytest.mark.parametrize("goal,yes", [
    ("Win a game. Do this only on the page in front.", True),
    ("stay on this page and fill in the form", True),
    ("Just use this window, please: make the title bold", True),
    ("fill in my name without leaving the page", True),
    ("Fill in the form", False),
    ("Delete the files only in this folder", False),
    ("Open Notepad and write hello, only in this window", False),
    ("go to example.com and stay on that page", False),
    ("print only this page", False),
    ("", False),
])
def test_asked(goal, yes):
    assert stay.asked(goal) is yes


def test_keep():
    goal = "Win a game. Do this only on the page in front."
    assert stay.keep(goal, ['click @"X"', 'open "https://a.example"', "read"]) == 1
    assert stay.keep(goal, ["press ctrl+t"]) == 0 and stay.keep(goal, ["press win+r"]) == 0
    assert stay.keep(goal, ['click @"open"', "press ctrl+a", 'type "open x"', "press enter"]) == 4
    assert stay.keep("Win a game", ['open "Notepad"']) == 1


def test_the_lines_before_still_run_and_the_planner_hears_why():
    ran = []
    agent = LiveAgent.__new__(LiveAgent)
    agent.s = SimpleNamespace(ring=None)
    agent._goal_text = "Win a game. Do this only on the page in front."
    agent._looked = agent._pages = agent._set_here = agent._filled = None

    async def turn(lines, **k):
        ran.extend(lines)
        return {"ok": True, "done": ["click (ok)"]}

    agent._run_lines_in_turn = turn
    out = asyncio.run(agent._run_plan_lines(['click @"X"', 'open "https://a.example"', "read"], local=object()))
    assert ran == ['click @"X"'] and out["ok"] and out["replan"] and out["replan_note"] == stay.NOTE and len(out["done"]) == 2


def test_no_tips_on_going_elsewhere():
    from freefall.live.owl_plan import Planner

    tips = ['Go to a known site: open "https://..."', "Tabs: new ctrl+t", "Escape closes popups"]
    says = lambda goal: Planner(goal, tips).messages("", [])[1]["content"][1]["text"]
    assert "Escape closes" in says("Win. Only on this page.") and "https://" not in says("Win. Only on this page.") and "ctrl+t" not in says("Win. Only on this page.")
    assert "https://" in says("Win a game")


def test_the_address(monkeypatch):
    from freefall.live import forms

    bar = {"role": "field", "title": "Address and search bar", "value": "shop.example/lamp"}

    def said(*table):
        async def look(a):
            return list(table)
        monkeypatch.setattr(forms, "look", look)
        return asyncio.run(stay.address(None))
    assert said(bar, {"role": "field", "title": "Name", "value": "x"}) == "shop.example/lamp"
    assert said() == "" and said(bar, {**bar, "value": "evil.example"}) == ""
