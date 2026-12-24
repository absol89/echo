"""The name a click was written with counts when Windows only knows the page around the spot."""
import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.live.pending import PendingLine
from freefall.server.dispatch import WireGate
from freefall.server.session import Session

BOX = {"x": 0, "y": 0, "w": 600, "h": 300}


def verdict(monkeypatch, aim, role, title, line="click 50 50", state=None, **more):
    as_brain_host(monkeypatch, "windows")

    async def go():
        s = Session(Config(decider="fake"))
        try:
            s.mode, s.platform, s.cmd_id, s.aimed_name, s.state = "drive", "windows", "c", aim, state or {}
            els = [{"n": 1, "role": role, "title": title, **BOX, **more}] if role else []
            return (await WireGate(s, FakeDecider({"risk": 0})).assess(parse_line(line), targets=els)).action
        finally:
            s.tasks.close()

    return asyncio.run(go())


@pytest.mark.parametrize("aim,role,title,want", [
    ("Winter in the Alps", "document", "Inbox - Post", "allow"),  # 2026-12-23: a mail behind this title asked
    ("", "document", "Inbox - Post", "confirm"),  # nobody said what was meant
    ("Send", "document", "Inbox - Post", "confirm"),
    ("Send", "document", "Inbox", "confirm"),  # drawn on the page, not listed by Windows: asked nothing before
    ("Delete account", "", "", "confirm"),
    ("Archive", "document", "Inbox", "allow"),
    ("Winter in the Alps", "button", "Send", "confirm"),  # what Windows names there comes first
    ("Send", "button", "Close", "allow"),
])
def test_page_title_and_aimed_name(monkeypatch, aim, role, title, want):
    assert verdict(monkeypatch, aim, role, title) == want


def test_keys_are_judged_as_before(monkeypatch):
    assert verdict(monkeypatch, "Winter in the Alps", "document", "Inbox - Post", "press space") == "confirm"


def test_editor_panels_are_drawn_and_stay_quiet(monkeypatch):
    assert verdict(monkeypatch, "Delete", "pane", "Blender", state={"front_program": "blender.exe"}) == "allow"


def test_a_line_carries_the_name_it_was_written_with():
    assert PendingLine("click 5 5", None, 1, None, None, (), 'click @"Send" right').aim == "Send"
    assert PendingLine("click 5 5", None, 1, None, None, ()).aim == ""


@pytest.mark.parametrize("program,window,name,want", [
    ("msedge.exe", "Letter - Google Docs", "Format", "allow"),
    ("msedge.exe", "Flyer - Fernhill", "format", "confirm"),  # nobody said what the click is after: see below
    ("winword.exe", "Letter - Word", "Format", "allow"),
    ("winword.exe", "Letter - Word", "Format Painter", "allow"),
    ("explorer.exe", "This PC", "Format...", "confirm"),
    ("explorer.exe", "Format STICK (E:)", "Start format", "confirm"),
    ("msedge.exe", "Storage - NAS", "Format", "confirm"),
    ("msedge.exe", "Router", "Format USB drive", "confirm"),
    ("msedge.exe", "Flyer", "Format and send", "confirm"),
    ("", "", "Format", "confirm"),
])
def test_format_over_text_is_no_disk(monkeypatch, program, window, name, want):
    assert verdict(monkeypatch, "", "button", name, state={"front_program": program, "front_title": window}) == want


@pytest.mark.parametrize("aim,window,more,want", [
    ("bold icon", "Flyer - Fernhill", {}, "allow"),  # 2026-12-23: every button of a page's toolbar was called "format"
    ("Highlight", "Flyer - Fernhill", {}, "allow"),
    ("Format", "IP Camera - Configuration", {}, "confirm"),
    ("Format", "Reolink", {}, "confirm"),
    ("Format", "Setup", {"dialog": "Format SD card? All recordings will be lost."}, "confirm"),
    ("bold icon", "Setup", {"dialog": "Format SD card? All recordings will be lost."}, "confirm"),
    ("Format", "DiskStation", {"help": "Delete all data"}, "confirm"),
    ("bold icon", "Notes", {"help": "Delete all data"}, "confirm"),
])
def test_format_asks_unless_the_click_is_after_the_look_of_text(monkeypatch, aim, window, more, want):
    assert verdict(monkeypatch, aim, "button", "format", state={"front_program": "msedge.exe", "front_title": window}, **more) == want


@pytest.mark.parametrize("aim,role,title,more,want", [
    ("OK", "document", "App", {"dialog": "Delete 3 files? This cannot be undone."}, "confirm"),
    ("Winter in the Alps", "document", "App", {"dialog": "Delete 3 files? This cannot be undone."}, "confirm"),
    ("Confirm", "document", "Send money - Bank", {}, "confirm"),
    ("Continue", "document", "Delete account - Bank", {}, "confirm"),
    ("small paper plane icon that sends the message", "document", "Inbox - Post", {}, "confirm"),
    ("bin icon", "group", "Delete", {}, "confirm"),
    ("paper plane icon", "group", "Send message", {}, "confirm"),
    ("Send", "button", "", {}, "confirm"),  # an icon Windows has no name for: the name it was aimed at counts
    ("Delete", "image", "", {"ancestor": "Playlist"}, "confirm"),
    ("heart icon", "button", "", {}, "allow"),
])
def test_a_harmless_name_does_not_open_a_risky_place(monkeypatch, aim, role, title, more, want):
    assert verdict(monkeypatch, aim, role, title, **more) == want


@pytest.mark.parametrize("aim,role,title,dialog,want", [
    ("PNG picture", "menuitem", "PNG picture", "Popup PNG picture JPEG picture BMP picture GIF picture Other format", "allow"),  # Paint, Save as
    ("Number format", "button", "Number format", "", "allow"),
    ("Format", "button", "Format", "Format Local Disk (D:) File system Quick Format", "confirm"),
    ("Start", "button", "Start", "Format USB Drive (E:) File format NTFS", "confirm"),  # a drive in the same dialog
    ("Delete", "button", "Delete", "Delete picture? Other format", "confirm"),
    ("Send", "button", "Send", "File format PDF", "confirm"),
])
def test_a_kind_of_file_is_nothing_that_is_wiped(monkeypatch, aim, role, title, dialog, want):
    assert verdict(monkeypatch, aim, role, title, dialog=dialog) == want


@pytest.mark.parametrize("aim,role,title,more,want", [
    ("Send", "button", "icon", {}, "confirm"),  # a name of the page's code is no name
    ("Send icon", "button", "btn-moon-2", {}, "confirm"),
    ("trash icon", "button", "", {"help": "icon"}, "confirm"),
    ("paper plane", "button", "icon", {}, "confirm"),
    ("Delete", "menuitem", "\ue74d", {}, "confirm"),
    ("heart icon", "button", "icon", {}, "allow"),
    ("Send", "button", "Close", {}, "allow"),
])
def test_a_name_of_the_pages_code_does_not_speak_for_the_button(monkeypatch, aim, role, title, more, want):
    assert verdict(monkeypatch, aim, role, title, **more) == want


def test_what_an_icon_shows_counts_also_where_the_page_has_a_risky_title(monkeypatch):
    """"#7 (highlighter)" is a harmless name, and the icon is a bin."""
    monkeypatch.setattr(Session, "aimed_shows", "trash can", raising=False)
    assert verdict(monkeypatch, "#7 (highlighter)", "document", "Inbox") == "confirm"
    assert verdict(monkeypatch, "#7 (highlighter)", "document", "Inbox - Post") == "confirm"


def test_a_place_found_by_its_look_keeps_the_words_it_was_looked_for_with():
    """`next click` and the live model's find click by reference: `click @t5` has no name in it."""
    from freefall.live.resolve import Found

    seen, listed = Found(5, 5, "Send", "grounder:x", 0), Found(5, 5, "AXButton 'Close'", "ax", 0)
    assert PendingLine("click 5 5", None, 1, None, None, [(seen, 5, 5)], "click @t5").aim == "Send"
    assert PendingLine("click 5 5", None, 1, None, None, [(listed, 5, 5)], "click @t5").aim == ""
    assert PendingLine("click 5 5", None, 1, None, None, [(seen, 5, 5)], 'click @"Post it"').aim == "Post it"
