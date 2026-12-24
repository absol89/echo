"""Echo: forms (live/forms.py). Click-and-type pairs are set at once where that is the same thing, and typed where it is not."""

import asyncio

import pytest

from freefall.elements import parse_table
from freefall.live import forms
from freefall.live.forms import Typed, group
from test_echo_true_results_1222 import _env, box, field, play  # noqa: F401
from test_live_plan_recovery import _ScriptedCloud


@pytest.fixture(autouse=True)
def _as_shipped(monkeypatch):
    monkeypatch.setenv("ECHO_RISK_MODEL", "off")  # conftest turns it on; with it every typed line is judged, and typed


PAIRS = ['click @"First name"', 'type "Ana"', 'click @"City"', 'type "Rome"', 'click @"Save contact"']


def app(**more):
    """A made-up form. The client's own way of setting fields, and typing for those that are clicked."""
    pages = {"Contacts": [field("First name", 100), field("City", 140), box("combobox", "Group", 180, value="Other"),
                          box("button", "Save contact", 220), box("text", "0 contacts saved", 260)]}
    pages["Contacts"][1].update(more.pop("city", {}))
    asked = []

    async def ax_fill(fields):
        asked.append(fields)
        out = []
        for name, text, *_ in fields:
            c = next((c for c in pages["Contacts"] if c["title"] == name), None)
            if c is None or c["role"] != "field":
                out.append((name, "missing" if c is None else "focus", "" if c is None else c["role"]))
                continue
            out.append((name, "same" if c["value"] == text else "value", "field"))
            c["value"] = text if not more.get("stubborn") else ""
        return out

    def on_line(line, state):
        for c in pages["Contacts"]:
            if line == f"click {c['x'] + c['w'] // 2} {c['y'] + c['h'] // 2}":
                state["focus"] = c["title"]
        if line.startswith("type "):
            c = next(c for c in pages["Contacts"] if c["title"] == state["focus"])
            c["value"] = line[6:-1]

    return pages, asked, ax_fill, on_line


def run(monkeypatch, lines, **more):
    how = {k: more.pop(k) for k in ("cloud", "pushed") if k in more}
    pages, asked, ax_fill, on_line = app(**more)
    out, prompts, sent = play(monkeypatch, ["\n".join(lines), 'done "Done"'], pages, "Contacts", on_line=on_line, ax_fill=ax_fill, **how)
    return {c["title"]: c.get("value") for c in pages["Contacts"]}, asked, sent, prompts


def test_two_fields_are_set_in_one_call_and_told_in_the_planners_words(monkeypatch):
    now, asked, sent, prompts = run(monkeypatch, PAIRS)
    assert now["First name"] == "Ana" and now["City"] == "Rome"
    assert asked[0] == [("First name", "Ana"), ("City", "Rome")] and not any(s.startswith("type") for s in sent)
    assert len(sent) == 1, sent  # the button, by a real click
    assert 'click @"First name" / type "Ana" / click @"City" / type "Rome" / click @"Save contact"' in prompts[1]


@pytest.mark.parametrize("lines", [
    ['click @"City"', 'type "Rome"', "press enter"],  # the key needs the keyboard in that field
    ['click @"City"', 'type "Rome"'],  # and so may the next look
    ['click @"City"', 'type "Rome"', 'click @"Rome, Italy"'],  # a suggestion that only typing brings up
    ['click @"Group"', 'type "Work"', 'click @"Save contact"'],  # a list
    ['click @"City"', 'type "{{password}}"', 'click @"Save contact"'],
    ['click @"City"', 'type "rm -rf /"', 'click @"Save contact"'],  # Echo asks the user about that
    ['click @"City"', 'type "a\\nb"', 'click @"Save contact"'],
])
def test_what_is_not_the_same_is_typed(monkeypatch, lines):
    _, asked, _, _ = run(monkeypatch, lines)
    assert not asked


def test_text_that_stands_there_is_only_replaced_after_ctrl_a(monkeypatch):
    lines = ['click @"City"', 'type "Rome"', 'click @"Save contact"']
    assert not run(monkeypatch, lines, city={"value": "Old "})[1]
    assert run(monkeypatch, [lines[0], "press ctrl+a", *lines[1:]], city={"value": "Old "})[1]


def test_two_fields_of_one_name_or_a_locked_one_are_left_to_the_click(monkeypatch):
    lines = ['click @"City"', 'type "Rome"', 'click @"Save contact"']
    assert not run(monkeypatch, lines, city={"enabled": False})[1]
    twice = [field("City", 1), field("City", 2)]
    assert forms.one_field(twice, "City") is None
    assert forms.one_field([box("text", "City", 1), field("City", 2)], "city")["role"] == "field"


def test_a_page_that_puts_its_value_back_gets_real_keys_from_then_on(monkeypatch):
    now, asked, sent, _ = run(monkeypatch, PAIRS, stubborn=True)
    assert [s for s in sent if s.startswith("type")] == ['type "Ana"', 'type "Rome"'] and "press ctrl+a" in sent
    assert now["City"] == "Rome" and len(asked) <= 6  # asked once more whether it wants an entry of a list


def test_only_the_field_that_did_not_take_it_is_typed(monkeypatch):
    """A drop-down list in the middle of the form."""
    now, asked, sent, _ = run(monkeypatch, [*PAIRS[:2], 'click @"Group"', 'type "Work"', *PAIRS[2:]])
    assert asked[0] == [("First name", "Ana")]
    assert [s for s in sent if s.startswith("type")] == ['type "Work"', 'type "Rome"']


def test_a_button_that_does_nothing_afterwards_gets_the_fields_typed_and_is_not_pressed_twice(monkeypatch):
    pages, asked, ax_fill, on_line = app()
    dead = {"ok": True, "done": ['click 160 232 (ok)'], "dead": ['click @"Save contact"']}
    from types import SimpleNamespace

    typed = []

    async def run_plan(lines):
        typed.extend(lines)
        return {"ok": True, "done": list(lines)}

    async def ax_query():
        return pages["Contacts"]

    pages["Contacts"][1]["value"] = "Rome"
    a = SimpleNamespace(_set_here=(("City", "Rome", ('click @"City"', 'type "Rome"')),), _keys_only=frozenset(), _run_plan_lines=run_plan, steer_notes=[],
                        s=SimpleNamespace(state={"front_title": "Contacts"}), resolver=SimpleNamespace(ax_query=ax_query, elements=None))
    out = asyncio.run(forms.after_press(a, ['click @"Save contact"'], dead))
    assert typed == ['click @"City"', "press ctrl+a", 'type "Rome"'] and "Contacts" in a._keys_only
    assert out["replan"] and "press it again only if that is missing" in out["replan_note"]
    # The form is empty again: it did work, whatever the picture says.
    typed.clear()
    pages["Contacts"][1]["value"] = ""
    a._set_here = (("City", "Rome", ('click @"City"', 'type "Rome"')),)
    assert asyncio.run(forms.after_press(a, ['click @"Save contact"'], dead)) is dead and not typed


class Typist(_ScriptedCloud):
    """Writes its reply a few letters at a time, as a real model does."""

    async def stream(self, messages, images=(), max_tokens=200):
        self.prompts.append(messages[-1].content)
        text = next(self._replies)
        for i in range(0, len(text), 6):
            await asyncio.sleep(0.004)
            yield text[i:i + 6]


@pytest.mark.parametrize("lines", [PAIRS, ["press escape", *PAIRS], [*PAIRS[:2], 'click @"City"', "press ctrl+a", 'type "Rome"', PAIRS[4]]])
def test_a_reply_that_is_still_being_written_sets_the_fields_too(monkeypatch, lines):
    now, asked, sent, prompts = run(monkeypatch, lines, cloud=Typist, pushed=True)
    assert now["First name"] == "Ana" and now["City"] == "Rome" and not any(s.startswith("type") for s in sent), sent
    assert len([s for s in sent if s.startswith("click")]) == 1
    assert " / ".join(lines) in prompts[1]


@pytest.mark.parametrize("last", ["press enter", ""])
def test_a_reply_that_ends_in_the_field_is_typed_while_it_is_written(monkeypatch, last):
    lines = ['click @"City"', 'type "Rome"', *([last] if last else [])]
    now, asked, sent, _ = run(monkeypatch, lines, cloud=Typist, pushed=True)
    assert not asked and sent == ["click 160 152", 'type "Rome"', *([last] if last else [])] and now["City"] == "Rome"


def test_group_keeps_every_line_and_its_order():
    lines = ["press escape", *PAIRS, 'click @"City"', 'type "Oslo"', "press tab"]
    out = group(lines)
    assert [x for ln in out for x in (ln.lines if isinstance(ln, Typed) else [ln])] == lines
    assert [type(x) is Typed for x in out] == [False, True, False, False, False, False]
    assert group(out) == out
    assert isinstance(group(PAIRS[:2], after=PAIRS[2])[0], Typed) and not isinstance(group(PAIRS[:2])[0], Typed)


def test_while_a_reply_is_written_only_a_click_on_a_listed_field_waits(monkeypatch):
    from types import SimpleNamespace

    table = parse_table({"table": "t1", "frame_seq": 1, "frame": [1280, 800], "elements": [
        {"id": 1, "n": 1, "role": "field", "title": "City", "x": 1, "y": 1, "w": 9, "h": 9, "value": ""},
        {"id": 2, "n": 2, "role": "field", "title": "Search", "x": 1, "y": 20, "w": 9, "h": 9, "value": ""}]})
    a = SimpleNamespace(s=SimpleNamespace(ax_fill=1, state={}), _app=lambda: "msedge", _keys_only=frozenset(),
                        resolver=SimpleNamespace(ax_query=1, elements=SimpleNamespace(latest=table)))
    assert forms.held(a, ['click @"City"']) == 0
    assert forms.held(a, ["press escape", 'click @"City"', "press ctrl+a", 'type "x"']) == 1
    for now in (['click @"Save"'], ['click @"Search"'], ['click @"City"', 'type "x"', "press enter"], ['type "x"'], ['click @"Search"', 'type "x"'],
                ['click @"City"', 'type "{{pw}}"']):
        assert forms.held(a, now) is None, now


def test_a_field_that_only_keeps_an_entry_of_its_list_gets_one(monkeypatch):
    # 2026-12-23: a map emptied "From" each time "To" got the keyboard; its one entry was a plain line of text.
    places = ["Train station", "Old Mill", "Old Mill Café"]
    pages = {"Map": [field("From", 100), field("To", 140), box("button", "Bicycle", 400)]}
    chosen = {"From": "", "To": ""}

    def turn_to(name):
        for c in pages["Map"][:2]:
            if c["title"] != name:
                c["value"] = chosen[c["title"]]
        pages["Map"] = [c for c in pages["Map"] if c.get("of") is None]
        if name in chosen:
            f = next(c for c in pages["Map"] if c["title"] == name)
            hits = [p for p in places if f["value"] and f["value"].lower() in p.lower()]
            pages["Map"] += [{**box("text", p, f["y"] + 40 + 30 * i), "x": f["x"], "of": name} for i, p in enumerate(hits)]

    async def ax_fill(fields):
        out = []
        for name, text, *_ in fields:
            c = next(c for c in pages["Map"] if c["title"] == name)
            out.append((name, "same" if c["value"] == text else "value", "field"))
            if c["value"] != text:
                c["value"] = text
                turn_to(name)
        return out

    def on_line(line, state):
        for c in reversed(list(pages["Map"])):
            if line == f"click {c['x'] + c['w'] // 2} {c['y'] + c['h'] // 2}":
                if of := c.get("of"):
                    chosen[of] = next(f for f in pages["Map"] if f["title"] == of)["value"] = c["title"]
                    pages["Map"] = [x for x in pages["Map"] if x.get("of") is None]
                else:
                    state["focus"] = c["title"]
                    turn_to(c["title"])
                return

    lines = ['click @"From"', 'type "Train station"', 'click @"To"', 'type "Old Mill"', 'click @"Bicycle"']
    play(monkeypatch, ["\n".join(lines), 'done "Done"'], pages, "Map", on_line=on_line, ax_fill=ax_fill)
    assert chosen == {"From": "Train station", "To": "Old Mill"}


@pytest.mark.parametrize("said,role", [("Invite Ana Lopez", "button"), ('Create task "Ana Lopez"', "button"), ("View profile of Ana Lopez", "link"), ("Ana Lopez", "text")])
def test_what_comes_up_under_a_field_is_not_pressed_unasked(monkeypatch, said, role):
    pages = {"Form": [field("Name", 100), box("button", "Next", 600)]}

    async def ax_fill(fields):
        f = pages["Form"][0]
        out = [("Name", "same" if f["value"] == fields[0][1] else "value", "field")]
        f["value"] = fields[0][1]
        if len(pages["Form"]) == 2:
            pages["Form"].append({**box(role, said, 140), "x": f["x"]})
        return out

    _, _, sent = play(monkeypatch, ['click @"Name"\ntype "Ana Lopez"\nclick @"Next"', 'done "Done"'], pages, "Form", on_line=lambda line, state: None, ax_fill=ax_fill)
    assert len(sent) == 1, sent  # Next
