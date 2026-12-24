"""Text typed while no field of the page has the keyboard."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.live import forms, keysto
from freefall.live.skills import shows_a_way


def f(title, y, role="field", value=""):
    return {"role": role, "title": title, "x": 100, "y": y, "w": 200, "h": 24, "value": value}


BAR = f("Address and search bar", 10, value="localhost")


def run(monkeypatch, lines, table, focus="document", app="chrome", acted=False, **more):
    async def look(_):
        return table
    monkeypatch.setattr(forms, "look", look)
    a = SimpleNamespace(s=SimpleNamespace(state={"ax_focus": {"role": focus, "title": ""}} if focus else {}), _app=lambda: app, last_act_t=5 if acted else None, _step_act=None, **more)
    return asyncio.run(keysto.first(a, lines)), a


SEND = ['type "Keli"', 'click @"Submit"']


def test_the_only_field_is_clicked_first(monkeypatch):
    (lines, why), _ = run(monkeypatch, SEND, [BAR, f("tt", 100), f("Submit", 140, "button")])
    assert lines == ['click @"tt"', *SEND] and not why


def test_two_fields_or_a_hidden_password_box_are_asked_about_once(monkeypatch):
    for table in ([BAR, f("Name", 100), f("City", 140)], [BAR, f("Submit", 140, "button")]):
        (lines, why), a = run(monkeypatch, SEND, table)
        assert not lines and "no text field" in why
        assert ('"Name", "City"' in why) == (len(table) == 3)
        assert asyncio.run(keysto.first(a, SEND)) == (SEND, "")  # a game that takes the keys itself


@pytest.mark.parametrize("how", [
    {"focus": "field"}, {"focus": None}, {"focus": "custom"}, {"app": "winword"}, {"acted": True},
])
def test_otherwise_it_is_left_alone(monkeypatch, how):
    (lines, why), _ = run(monkeypatch, SEND, [BAR, f("tt", 100)], **how)
    assert lines == SEND and not why


def test_text_that_stands_there_and_single_keys(monkeypatch):
    (lines, why), _ = run(monkeypatch, SEND, [BAR, f("tt", 100, value="Old")])
    assert not lines and why
    (lines, why), _ = run(monkeypatch, ['type "w"'], [BAR, f("tt", 100)])
    assert lines == ['type "w"'] and not why


@pytest.mark.parametrize("lines,good", [
    (['type "..."', 'type "..."', 'type "..."', 'click @"Hours Time"', 'type "..."'], False), (['type "240*15"'], False), ([], False),
    (['open "Notepad"', 'type "Hello"'], True), (['press ctrl+n', 'type "a"', 'press ctrl+s', 'type "b"', "press enter"], True), (['click @"Save"'], True)])
def test_a_remembered_way_without_its_clicks_is_not_told(lines, good):
    assert shows_a_way(lines) is good


def test_a_password_never_goes_into_the_only_field_that_is_listed(monkeypatch):
    """Windows' list leaves password boxes out: on a login page the only field in it is the e-mail."""
    login = [BAR, f("Email", 100), f("Sign in", 180, "button")]
    (lines, why), _ = run(monkeypatch, ['type "{{password}}"', "press enter"], login)
    assert not lines and "password box" in why
    (lines, _), _ = run(monkeypatch, ['type "{{username}}"'], login)
    assert lines[0] == 'click @"Email"'
