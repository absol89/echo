"""Echo: bugs found by reading the 2026-12-22 version as a whole before it was frozen."""

import json

import pytest
import test_echo_fill_each_1222 as fill_each
import test_echo_forms_1222 as fields
import test_uimap_agent as in_loop

from freefall.live import forms, uimap, uimap_hook, uimap_keys
from freefall.live.results import new_texts, where_text_went
from freefall.live.uimap_programs import Look
from test_echo_true_results_1222 import _env, box, field, play  # noqa: F401
from test_uimap_hook import PAINT


def test_the_address_bar_that_repeats_a_search_is_no_wrong_field():
    """A search that worked: the page's own box is empty again and the address holds the words."""
    was = [field("Address and search bar", 1, "https://en.wikipedia.org/wiki/Main_Page"), field("Search Wikipedia", 40)]
    now = [field("Address and search bar", 1, "https://en.wikipedia.org/wiki/Oslo"), field("Search Wikipedia", 40)]
    said, wrong = where_text_went(['click @"Search Wikipedia"', 'type "Oslo"', "press enter"], was, now)
    assert not wrong, said
    # Text that really went into the address bar is still told.
    now = [field("Address and search bar", 1, "Oslo"), field("Search Wikipedia", 40)]
    assert where_text_went(['click @"Search Wikipedia"', 'type "Oslo"'], was, now)[1]


@pytest.mark.parametrize("name, pressed", [("Search Wikipedia", True), ("Search", True), ("Write a comment", False), ("", False)])
def test_enter_searches_on_a_page_while_a_recipe_is_followed(name, pressed):
    """No map says anything about most pages: the box's own name has to do, as it does for every task without a map."""
    view = (uimap.Seen("field", uimap.fold(name)), uimap.Seen("field", "address and search bar", "", "en.wikipedia.org/wiki/x"))
    why = uimap_keys.stop_planner("press enter", Look(view, ("field", name, "")), None, "msedge", "find the population of Oslo", address="en.wikipedia.org/wiki/x")
    assert (not why) is pressed, why


def test_a_window_that_asks_or_complains_is_no_saved_record():
    names, record = ["Name", "Phone"], ["Ana", "600100201"]
    form = [field("Name", 1, "Ana"), field("Phone", 2, "600100201"), box("button", "Save", 3), box("button", "Cancel", 4)]
    saved, shows = forms.verdict(names, record, form, [box("text", "Enter a phone number with 10 digits", 5), box("button", "OK", 6)])
    assert saved is None and 'a window came up with "OK"' in shows and "10 digits" in shows
    assert forms.verdict(names, record, form, [box("button", "New contact", 5), box("text", "Ana", 6)])[0] is True


def test_fill_each_says_where_it_stopped_also_when_no_pixel_changed(monkeypatch):
    def on_save(record, page):
        if record[0] == "Cleo":
            page[-1] = box("text", "Phone: this number is not valid", 340)
            return True

    monkeypatch.setattr(fill_each, "play", lambda *a, **k: play(*a, **k, blind=True))
    saved, _, prompts, _ = fill_each.run(monkeypatch, on_save=on_save)
    assert len(saved) == 2 and "saved 2 of 3" in prompts[1]
    assert "Look what is wrong before you click it again." in prompts[1] and "changed nothing" not in prompts[1]


def test_why_it_stopped_is_told_whole_beside_a_dead_click(monkeypatch):
    pages = {"New": [box("button", "Details", 200)]}
    _, prompts, _ = play(monkeypatch, ['click @"Details"\nfill "Name" "Ana" "A field with quite a long name that is not there" "x"', 'done "x"'], pages, "New",
                         on_line=lambda *_: None, blind=True, ax_fill=_nothing_there)
    assert "click and type the missing ones, or use the names shown in the list" in prompts[1] and 'changed nothing on screen: click @"Details"' in prompts[1]


async def _nothing_there(pairs):
    return [(n, "missing", "") for n, *_ in pairs]


def test_a_dead_click_before_a_note_is_told(monkeypatch):
    pages = {"New": [box("button", "Details", 200)]}
    _, prompts, _ = play(monkeypatch, ['click @"Details"\nremember "x is 1"\npress tab', 'done "x"'], pages, "New", on_line=lambda *_: None, blind=True)
    assert 'changed nothing on screen: click @"Details"' in prompts[1]


def test_the_lock_on_programs_holds_whatever_a_map_a_setting_or_a_planner_line_says(monkeypatch, tmp_path):
    folder = tmp_path / "maps"
    folder.mkdir()
    program = {**in_loop.SIZE, "ok": 99, "offered": True, "safe": True}
    (folder / "mspaint.json").write_text(json.dumps({**PAINT, "PROGRAMS": True, "programs": {"size": program}}), encoding="utf-8")
    monkeypatch.setenv("ECHO_MAPS_UNTRIED", "1")
    monkeypatch.setenv("PROGRAMS", "1")
    for arm in (None, {"arm": "right", "maps": str(folder), "unverified": True, "PROGRAMS": True}):
        if arm:
            in_loop.arm(monkeypatch, tmp_path, **arm)
        for line in ('do "size" "640"', 'DO "size" "640"', 'do  "size"', '- do "size" "640"'):
            _, prompts, sent, _ = in_loop.play(monkeypatch, tmp_path, [line, 'done "x"'], maps=folder, ask="resize the picture to a width of 640")
            assert "MAP of Paint" in prompts[0] or not arm
            assert sent == [] and not any("Ready-made" in p for p in prompts), (line, sent)


def test_what_a_step_did_stands_with_that_step_when_a_send_is_held_back(monkeypatch):
    pages = {"New": [box("button", "Bold", 200), box("text", "off", 300)]}

    def act(line, state):
        pages["New"] = [pages["New"][0], box("text", "Bold is on", 300)]

    _, prompts, _ = play(monkeypatch, ['click @"Bold"\nclick @"Send"', 'done "x"'], pages, "New", on_line=act, blind=True, goal="make the text bold and send it")
    assert '[click @"Bold"], result: ok New on screen: "Bold is on".' in prompts[1] and "changed nothing" not in prompts[1] and "2. held [" in prompts[1]


def test_a_clock_with_am_and_pm_is_no_result_of_a_click():
    for a, b in (("10:31 PM", "10:32 PM"), ("9:59:58 a.m.", "9:59:59 a.m.")):
        assert new_texts([box("text", a, 1)], [box("text", b, 1)]) == []
    assert new_texts([box("text", "0 pm", 1)], [box("text", "Meeting at 3 PM", 1)]) == ["Meeting at 3 PM"]


@pytest.mark.parametrize("counts", [True, False])
def test_records_typed_and_saved_are_not_said_to_have_never_arrived(monkeypatch, counts):
    """The form is empty before and after, and "2 saved" is too small for the pixels: the planner was told that nothing
    was typed, and would have saved both once more."""
    pages = {"People": [field("Name", 100), box("button", "Save contact", 200), box("text", "0 saved", 300)]}
    saved = []

    def act(line, state):
        if line.startswith("type"):
            pages["People"][0]["value"] = line[6:-1]
        elif line == "click 160 212":
            saved.append(pages["People"][0]["value"])
            pages["People"][0]["value"] = ""
            pages["People"][2] = box("text", f"{len(saved) if counts else 0} saved", 300)

    _, prompts, _ = play(monkeypatch, ['click @"Name"\ntype "Ana"\nclick @"Save contact"\nclick @"Name"\ntype "Ben"\nclick @"Save contact"', 'done "x"'],
                         pages, "People", on_line=act, blind=True)
    assert saved == ["Ana", "Ben"]
    assert "did not arrive" not in prompts[1] and "NOT right" not in prompts[1]
    assert ('New on screen: "2 saved"' if counts else "look for its result first") in prompts[1]


def test_a_map_with_nothing_to_say_takes_no_reviewed_route_away(tmp_path):
    """24 of the 29 routes of app_maps_library.json were gone as soon as the maps, mostly not tried yet, lay in their folder."""
    recipe = {"goal": "resize a picture", "steps": [{"do": "open Resize", "check": "it is open"}]}
    (tmp_path / "mspaint.json").write_text(json.dumps({"app": "mspaint", "seen_version": "1", "recipes": [recipe]}), encoding="utf-8")
    for untried in (False, True):
        t = uimap_hook.TaskMaps("resize the picture", lambda: uimap.MapLibrary(tmp_path), untried=untried)
        t.step("mspaint", [])
        assert bool(t.log) is untried and t.old_hints("mspaint") is not untried and t.old_hints("vlc")


def test_enter_goes_to_the_next_row_of_a_sheet_while_a_recipe_is_followed():
    view = (uimap.Seen("field", "address and search bar", "", "docs.google.com/spreadsheets/d/1"), uimap.Seen("field", ""))
    stop = lambda focus: uimap_keys.stop_planner("press enter", Look(view, focus), None, "msedge", "make a budget table", address="docs.google.com/spreadsheets/d/1")  # noqa: E731
    assert not stop(("cell", "A1", "")) and stop(("field", "", "")) and stop(None)


def test_fields_that_were_set_without_an_answer_do_not_get_their_text_twice(monkeypatch):
    """A slow page: the client's answer came too late, but the text stands there. Typing adds to it."""
    monkeypatch.setenv("ECHO_RISK_MODEL", "off")
    pages, _, ax_fill, on_line = fields.app()
    replaces = []

    def act(line, state):
        if line == "press ctrl+a":
            replaces.append(True)
        elif line.startswith("type "):
            c = next(c for c in pages["Contacts"] if c["title"] == state["focus"])
            c["value"] = ("" if replaces else c["value"]) + line[6:-1]
            replaces.clear()
        else:
            on_line(line, state)

    async def late(pairs):
        await ax_fill(pairs)

    play(monkeypatch, ["\n".join(fields.PAIRS), 'done "x"'], pages, "Contacts", on_line=act, ax_fill=late)
    assert [c["value"] for c in pages["Contacts"][:2]] == ["Ana", "Rome"]
