"""Closing a tab or an app does not ask (user, 2026-12-23), what costs something still does, and the menu can change it."""

import asyncio
from types import SimpleNamespace

import pytest

from brain_host import as_brain_host
from freefall import config
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.server.dispatch import WireGate
from freefall.server.session import Session


def verdict(line, *, choice="risky", name="", state=None, said="", confirmations=True):
    async def go():
        s = Session(Config(decider="fake", ask_first=choice))
        try:
            s.mode, s.platform, s.cmd_id, s.aimed_name, s.state, s.confirmations = "drive", "windows", "c", name, state or {}, confirmations
            s.live = SimpleNamespace(request_text=said)
            gate = WireGate(s, FakeDecider({"risk": 0}))
            els = [{"n": 1, "role": "button", "title": name, "x": 0, "y": 0, "w": 60, "h": 30}] if name else []
            cmd = parse_line(line)
            return gate.ordered_verdict(cmd, await gate.assess(cmd, targets=els)).action
        finally:
            s.live = None
            s.tasks.close()

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    as_brain_host(monkeypatch, "windows")


CLOSES = ["press ctrl+w", "press alt+f4", "press ctrl+f4", "press ctrl+q", "press ctrl+shift+w", "press win+l"]


@pytest.mark.parametrize("line", CLOSES)
def test_closing_asks_only_when_the_user_chose_so(line):
    assert verdict(line) == "allow"
    assert verdict(line, confirmations=False) == "allow"
    assert verdict(line, choice="more") == "confirm"


@pytest.mark.parametrize("line, name, asks", [
    ("press win+r", None, True), ("press shift+delete", None, True), ("press ctrl+enter", None, True),
    ("click 5 5", "Pay now", True), ("click 5 5", "Send", True), ("click 5 5", "Delete", True), ("click 5 5", "Place order", True),
    ("click 5 5", "Sign in", False), ("click 5 5", "Log in", False), ("click 5 5", "Sign in and pay", True), ("click 5 5", "Close", False),
    ("click 5 5", "Don't save", True), ("click 5 5", "Do&n't Save", True), ("click 5 5", "No guardar", True), ("click 5 5", "Save", False),
])
def test_what_costs_something_still_asks(line, name, asks):
    assert (verdict(line, name=name or "") == "confirm") is asks


def test_unsaved_work_is_dropped_only_when_the_user_said_it():
    assert verdict("click 5 5", name="Don't save", said="close notepad without saving") == "allow"
    assert verdict("click 5 5", name="Don't save", said="close notepad") == "confirm"


def test_alt_f4_on_the_bare_desktop_turns_the_pc_off_so_it_asks():
    assert verdict("press alt+f4", state={"front_title": "Program Manager"}) == "confirm"


def test_the_choice_is_read_from_the_file_each_time(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_ASK_FIRST")
    file = tmp_path / "config.toml"
    monkeypatch.setattr(config, "CONFIG_PATHS", [file])
    assert config.asks_first(config.Config()) == "risky"
    file.write_text('ask_first = "more"\n', encoding="utf-8")
    cfg = config.load_config()
    assert config.asks_first(cfg) == "more"
    file.write_text('ask_first = "risky"\n', encoding="utf-8")
    assert config.asks_first(cfg) == "risky"
    file.write_text("not toml [", encoding="utf-8")
    assert config.asks_first(cfg) == "risky"
