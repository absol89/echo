"""Echo: fill each, many records of one form in one line, with a check after each (2026-12-22)."""

import pytest

from freefall.live import owl_plan
from freefall.live.forms import each_parts, verdict
from freefall.providers.local_planner import LINES
from test_echo_true_results_1222 import _env, box, field, play  # noqa: F401

LINE = 'fill each "Save" "Name | Phone" "Ana | 600100201" "Ben | 600100202" "Cleo | 600100203"'


def run(monkeypatch, line=LINE, *, on_save=None, dialog=False, fields=("Name", "Phone"), act_status=None):
    """A form that keeps what is saved. `on_save(record, page)` may do something else and return True."""
    saved, pressed = [], []
    page = [*(field(n, 100 + 40 * i) for i, n in enumerate(fields)), box("button", "Save", 300), box("text", "0 saved", 340)]
    rest = [box("button", "New contact", 20), box("text", "0 saved", 340)]
    pages = {"People": page}

    async def ax_fill(pairs):
        out = []
        for name, text, *_ in pairs:
            c = next((c for c in pages["People"] if c["title"] == name), None)
            out.append((name, "missing" if c is None else "same" if c["value"] == text else "value", "field" if c else ""))
            if c is not None:
                c["value"] = text
        return out

    def on_line(ln, state):
        x, y = map(int, ln.split()[1:3])
        c = next(c for c in pages["People"] if c["x"] + c["w"] // 2 == x and c["y"] + c["h"] // 2 == y)
        pressed.append(c["title"])
        if c["title"] == "New contact":
            pages["People"] = page
        elif c["title"] == "Save":
            record = tuple(e["value"] for e in page if e["role"] == "field")
            if on_save and on_save(record, page):
                return
            saved.append(record)
            for e in page:
                if e["role"] == "field":
                    e["value"] = ""
            page[-1] = rest[-1] = box("text", f"{len(saved)} saved", 340)
            if dialog:
                pages["People"] = rest

    out, prompts, _ = play(monkeypatch, [line, 'done "Added"'], pages, "People", on_line=on_line, ax_fill=ax_fill, goal="Add all these people")
    return saved, pressed, prompts, out


def test_every_record_is_saved_once(monkeypatch):
    saved, pressed, prompts, out = run(monkeypatch)
    assert saved == [("Ana", "600100201"), ("Ben", "600100202"), ("Cleo", "600100203")] and pressed == ["Save"] * 3
    assert out["ok"] and len(prompts) == 2
    assert 'fill each: saved 3 of 3 ("Ana", "Ben", "Cleo"); the form is empty again; new on the page: "3 saved"], result: ok' in prompts[1]


def test_a_form_behind_a_button_is_opened_again_but_not_after_the_last(monkeypatch):
    saved, pressed, prompts, _ = run(monkeypatch, LINE.replace('"Save"', '"Save > New contact"'), dialog=True)
    assert len(saved) == 3 and pressed == ["Save", "New contact", "Save", "New contact", "Save"]
    assert "saved 3 of 3" in prompts[1] and "the form closed" in prompts[1]


def test_it_stops_at_the_first_record_the_page_does_not_take(monkeypatch):
    def on_save(record, page):
        if record[0] == "Ben":
            page[-1] = box("text", "Phone: this number is not valid", 340)
            return True

    saved, pressed, prompts, _ = run(monkeypatch, on_save=on_save)
    assert [r[0] for r in saved] == ["Ana"] and pressed == ["Save", "Save"]  # Ben is not pressed again
    assert "saved 1 of 3" in prompts[1] and 'record 2 ("Ben | 600100202")' in prompts[1] and "this number is not valid" in prompts[1]


def test_a_button_that_shows_no_result_counts_as_not_saved(monkeypatch):
    saved, pressed, prompts, _ = run(monkeypatch, on_save=lambda r, p: True)
    assert not saved and pressed == ["Save"]
    assert "saved 0 of 3" in prompts[1] and "the form still holds it" in prompts[1] and "before you click it again" in prompts[1]


def test_a_missing_field_stops_before_anything_is_saved(monkeypatch):
    saved, pressed, prompts, _ = run(monkeypatch, LINE.replace("Phone", "Fax"))
    assert not saved and not pressed and "Fax" in prompts[1] and "saved 0 of 3" in prompts[1]


@pytest.mark.parametrize("button", ["Send", "Submit", "Pay now", "Delete", "Save > Send invitation"])
def test_what_echo_asks_about_is_never_repeated(monkeypatch, button):
    saved, pressed, prompts, _ = run(monkeypatch, LINE.replace('"Save"', f'"{button}"'))
    assert not saved and not pressed and "asks the user each time" in prompts[1]


def test_after_a_question_to_the_user_the_others_wait(monkeypatch):
    from freefall.live.agent import LiveAgent

    monkeypatch.setattr(LiveAgent, "_gate_numbers", lambda self: {"verdict": "confirm"})
    saved, pressed, prompts, _ = run(monkeypatch)
    assert len(saved) == 1 and "after asking the user" in prompts[1] and "saved 1 of 3" in prompts[1]


def test_each_parts():
    assert each_parts('fill "Name" "Ana"') is None
    buttons, names, records, why = each_parts('fill each "Save > New" "Name | City" "Ana | " " | Rome"')
    assert (buttons, names, records, why) == (["Save", "New"], ["Name", "City"], [["Ana", ""], ["", "Rome"]], "")
    for bad in ('fill each "Save" "Name"', LINE.replace("Ben | ", ""), LINE.replace("Ben", "{{password}}")):
        assert each_parts(bad)[3]


def test_verdict():
    names, record = ["Name", "Phone"], ["Ana", "600100201"]
    before = [field("Name", 1, "Ana"), field("Phone", 2, "600100201"), box("button", "Save", 3), box("text", "People", 4)]
    empty = [field("Name", 1), field("Phone", 2), *before[2:]]
    assert verdict(names, record, before, before)[0] is None
    assert verdict(names, record, before, empty)[0] is True
    assert verdict(names, record, before, None)[0] is verdict(names, record, before, [])[0] is None  # nothing was told
    assert verdict(names, record, before, [*empty, box("text", "Phone is required", 5)])[0] is False
    # A form that keeps its text: the whole record has to stand on the page. One value alone may be a complaint.
    assert verdict(names, record, before, [*before, box("text", "Ana bestaat al", 5)])[0] is None
    assert verdict(names, record, before, [*before, box("text", "Ana, 600 100 201", 5)])[0] is True


def test_the_planner_and_the_grammar_know_it():
    lines, end, _ = owl_plan.parse(LINE + "\ndone")
    assert lines == [LINE] and end == "done"
    assert '" each" (" " str){3,60}' in LINES
    assert "fill each" in owl_plan.system_for("Add all the people in Documents\\contacts.csv to the page")
    assert "fill each" not in owl_plan.system_for("open calculator")
