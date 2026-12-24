"""GitHub issues #4 (an app nobody saw was opened 34 times) and #5 (a Japanese Windows)."""

from types import SimpleNamespace as N

import pytest

from freefall.live.agent import MAX_SAME_OPENS, count_open, opened_enough
from freefall.safety.gate import editor_text_area, return_may_send


def ran(a, *lines):
    for line in lines:
        assert not opened_enough(a, line), line
        count_open(a, line)


def test_the_same_app_is_not_opened_over_and_over():
    a, calc = N(job_t=1.0), 'open "Calculator"'
    ran(a, *[calc] * MAX_SAME_OPENS)
    assert "3 times" in opened_enough(a, calc) and opened_enough(a, 'open "calculator"')
    assert not opened_enough(a, 'open "Notepad"') and not opened_enough(a, "press enter")
    a.job_t = 2.0  # the next request
    assert not opened_enough(a, calc)


def test_going_back_and_forth_between_two_apps_is_no_repeat():
    ran(N(job_t=1.0), *['open "Excel"', 'open "Word"'] * 8)


@pytest.mark.parametrize("line", ['open "https://a.example/"', r'open "Documents\\Trip"', 'open "ms-settings:display"'])
def test_only_apps_are_counted(line):
    a = N(job_t=1.0)
    ran(a, *[line] * 9)
    assert getattr(a, "_app_opens", None) is None


PAGE = {"role": "field", "title": "テキスト エディター", "page": True}


@pytest.mark.parametrize("app", ["win:notepad", "win:wordpad"])
def test_return_on_the_page_runs_in_any_language(app):
    assert editor_text_area(PAGE, app) and not return_may_send(PAGE, app)


@pytest.mark.parametrize("el, app", [
    ({**PAGE, "page": None}, "win:notepad"),  # the find box: no page
    ({**PAGE, "page": "yes"}, "win:notepad"),
    (PAGE, "win:msedge"),
    (PAGE, "win:slack"),
    (PAGE, None),
    ({**PAGE, "title": "Ask Copilot"}, "win:notepad"),
])
def test_everything_else_still_asks(el, app):
    assert return_may_send(el, app)


def test_the_brain_takes_the_sign_from_the_client():
    from freefall.server.dispatch import SessionBrain

    s = N(state={"ax_focus": {"role": "field", "title": "x", "page": True}}, serial=0, state_t=99.0)
    brain = N(executor=N(s=s))
    assert SessionBrain.client_focus(brain) == {"role": "field", "title": "x", "page": True}
    s.state["ax_focus"]["page"] = "true"
    assert SessionBrain.client_focus(brain) == {"role": "field", "title": "x"}
