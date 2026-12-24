"""A click meant for a thing of one window never lands in another program's; a label's box; an icon beside words."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.live import sight
from freefall.live.agent import LiveAgent
from freefall.live.resolve import Found, mac_roles, match_ax
from freefall.types import Frame

W = sight.Win
CHROME = W(1, 10, 0, "Chrome_WidgetWin_1", (700, 250, 1600, 994), "page", "chrome")
CLAUDE = W(2, 20, 0, "Chrome_WidgetWin_1", (0, 0, 2560, 1400), "Claude", "claude")
BAR = W(3, 30, 0, "Shell_TrayWnd", (0, 1380, 2560, 1440), "", "explorer")


@pytest.mark.parametrize("x, y, wins, yes", [
    (389, 480, [CHROME, CLAUDE], False),                                  # in its window
    (389, 500, [CHROME, CLAUDE], True),                                   # three pixels under it: the program behind
    (389, 500, [W(9, 10, 1, "Chrome_WidgetWin_2", (750, 900, 1000, 1100), "", ""), CHROME, CLAUDE], False),  # its own menu hangs out of it
    (389, 500, [W(9, 77, 0, "#32768", (750, 900, 1000, 1100), "", ""), CHROME, CLAUDE], False),              # a menu of Windows
    (600, 710, [BAR, CHROME, CLAUDE], False),                             # the taskbar
    (389, 500, [CHROME], False)])                                         # nothing there
def test_outside(monkeypatch, x, y, wins, yes):
    monkeypatch.setattr(sight, "display_of", lambda f, d: (0, 0, 2560, 1440))
    monkeypatch.setattr(sight, "stamp", lambda f: (1, 10, CHROME.rect))
    assert sight.past_its_window(Frame(b"", 1280, 720, 0.0), {}, x, y, wins) is yes


def text(title, x, y, w=60):
    return {"role": "text", "title": title, "x": x, "y": y, "w": w, "h": 16}


@pytest.mark.parametrize("pt, got", [((150, 120), (150, 120)), ((130, 100), None), ((200, 100), (200, 100)), ((700, 500), None), (None, None)])
def test_the_box_of_a_label(pt, got):
    async def ground(words, frame):
        assert "Password" in words
        return pt

    label = text("Password", 100, 92)
    a = SimpleNamespace(resolver=SimpleNamespace(grounder=object(), _ground=ground), s=SimpleNamespace(ring=SimpleNamespace(newest=lambda: object())))
    assert asyncio.run(LiveAgent._box_beside(a, Found(130, 100, "", "ax", 0, element=label), "Password")) == got
    assert asyncio.run(LiveAgent._box_beside(a, Found(130, 100, "", "ax", 0, element={**label, "role": "button"}), "Password")) is None


def test_reply_next_to_a_post_is_not_the_post():
    post = text("Diam integer pellentesque.", 370, 385, 150)
    assert match_ax("Reply next to Diam integer pellentesque", mac_roles([post])) is None
    assert match_ax("Diam integer pellentesque", mac_roles([post]))[0]["y"] == 385
    named = {"role": "button", "title": "Reply", "x": 370, "y": 410, "w": 20, "h": 16}
    assert match_ax("Reply next to Diam integer pellentesque", mac_roles([post, named]))[0]["title"] == "Reply"


@pytest.mark.parametrize("words, yes", [
    ("ls\nUse the terminal below to delete a file. Do this only on the page in the Chrome window in front.", True),
    ("Submit\nFind the email by Claude and star it", True),                # a name, not the program
    ("the first chat\nopen the first chat in Claude", False),
    ("the send button of the Claude window\nsend it", False),
    ("the icon\nput both windows side by side", False),
    ("page 2\ngo on in Chrome", True)])                                    # that is the one in front
def test_a_place_found_by_its_look_stays_in_the_window_in_front(monkeypatch, words, yes):
    monkeypatch.setattr(sight, "display_of", lambda f, d: (0, 0, 2560, 1440))
    monkeypatch.setattr(sight, "stamp", lambda f: (1, 10, CHROME.rect))
    frame = Frame(b"", 1280, 720, 0.0)
    assert sight.past_its_window(frame, {}, 1133, 537, [CHROME, CLAUDE], words) is yes
    assert not sight.past_its_window(frame, {}, 389, 400, [CHROME, CLAUDE], words)
    assert not sight.past_its_window(frame, {}, 1133, 710, [BAR, CHROME, CLAUDE], words)  # the taskbar


def test_the_agent_drops_such_a_place(monkeypatch):
    told = []
    monkeypatch.setattr(sight, "past_its_window", lambda f, d, x, y, wins=None, words=None: told.append(words) or True)
    a = SimpleNamespace(s=SimpleNamespace(displays={}), _goal_text="do it")
    assert LiveAgent._outside(a, Found(5, 5, "ls", "grounder:x", 0, source=object())) and told == ["ls\ndo it"]
    assert not LiveAgent._outside(a, Found(5, 5, "", "operator", 0, source=object()))
    assert LiveAgent._outside(a, Found(5, 5, "ls", "ax", 0, source=object(), element={"role": "text"})) and told[-1] is None
