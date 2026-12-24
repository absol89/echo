"""A table whose times cannot be typed over: they are moved with a button that waits for ticked rows. Echo double clicked, pressed
ctrl+a and typed, 60 times into nothing, was told "ok" each time and never heard of the greyed out buttons (seen by the user, 2026-12-23)."""
from __future__ import annotations

import pytest
from test_echo_controls_1222 import el
from test_live_plan_recovery import _make_agent

import test_echo_true_results_1222 as true_results
from freefall.live.owl_plan import NAMES, names_from
from freefall.providers import local_prompt

LINES = '\npress ctrl+a\ntype "0:20.5"\npress tab\nclick @"Other"'


@pytest.mark.parametrize("line, focus, typed", [
    ('double @"0:22.0"', "document", False), ('double @"0:22.0"', "field", True), ('double @"0:22.0"', "cell", True),
    ('click @"0:22.0"', "document", True)])  # one click marks a cell of a sheet, whose page takes the keys
def test_nothing_is_typed_after_a_double_click_that_opened_no_field(monkeypatch, line, focus, typed):
    held = {}

    def made(act):
        got = _make_agent(act)
        held["s"] = got[1]
        return got

    def act(ln, state):
        held["s"].state["ax_focus"] = {"role": focus, "title": "Film", "settled": True}

    monkeypatch.setattr(true_results, "_make_agent", made)
    page = {"Film": [true_results.box("cell", "0:22.0", 100), true_results.box("button", "Other", 200)]}
    _, prompts, sent = true_results.play(monkeypatch, [line + LINES, 'done "ok"'], page, "Film", on_line=act)
    assert ('type "0:20.5"' in sent) is typed
    assert ("no text field has the keyboard" in prompts[1]) is not typed


def test_a_field_that_only_takes_keys_is_filled_after_a_button(monkeypatch):
    """Its keys are sent after ctrl+a, which no longer makes the button before it forgotten; such a list tells itself as a button."""
    async def ax_fill(fields):
        return [(n, "focus", "field") for n, *_ in fields]

    held = {}

    def made(act):
        got = _make_agent(act)
        held["s"] = got[1]
        return got

    monkeypatch.setattr(true_results, "_make_agent", made)
    page = {"Film": [true_results.box("button", "Add row", 100), true_results.box("button", "Size", 200)]}
    _, prompts, sent = true_results.play(monkeypatch, ['click @"Add row"\nfill "Size" "Large"', 'done "ok"'], page, "Film", ax_fill=ax_fill,
                                         on_line=lambda *_: held["s"].state.update(ax_focus={"role": "button", "title": "Size", "settled": True}))
    assert 'type "Large"' in sent, prompts[1]


def table():
    cells = [el("cell", f"0:{n:02d}.0", 80, 40 + 25 * n) for n in range(NAMES + 5)]
    return [el("button", "Save", 560, 20), *cells, el("button", "Shift times", 110, 20, enabled=False), el("button", "Make one line", 140, 20, enabled=False)]


def test_greyed_out_buttons_are_told_however_long_the_table_is():
    names = names_from(table())
    assert len(names) <= NAMES
    assert names[-1] == "greyed out until something is ticked, chosen or filled in: 'Shift times' | 'Make one line'"
    assert not any("greyed" in n for n in names_from([c for c in table() if c.get("enabled") is not False]))


def test_the_local_model_reads_it_as_a_line_of_its_own():
    got = local_prompt.screen(", ".join(names_from([el("button", "Save", 560, 20), el("button", "Shift times", 110, 20, enabled=False)])), 'In front: chrome "Film"')
    assert "buttons: Save\n" in got and got.endswith("filled in: 'Shift times'")


def test_a_greyed_out_button_is_not_looked_for_by_sight(monkeypatch):
    """Windows' list for clicks leaves it out, and the click model points at something in any case: at "Delete row" beside it."""
    class Guess:
        kind = name = "points at something"

        async def locate(self, *a, **k):
            return 160, 212

    def made(act):
        got = _make_agent(act)
        got[0].resolver.grounder = Guess()
        return got

    monkeypatch.setattr(true_results, "_make_agent", made)
    page = {"Film": [*(true_results.box("cell", f"0:2{n}.0", 300 + 30 * n) for n in range(6)), true_results.box("button", "Delete row", 200), 
                     *({**true_results.box("button", n, 240 + 30 * i), "enabled": False} for i, n in enumerate(("Shift times", "Make one line")))]}
    _, prompts, sent = true_results.play(monkeypatch, ['click @"Shift times"', 'done "ok"'], page, "Film", on_line=lambda *_: None)
    assert "greyed out until" in prompts[0] and not sent
    assert "'Shift times' is greyed out now and nothing was clicked" in prompts[1]
