"""Echo: mark exact words, reach an item further down, a key or button several times (pageact.py, pageact.ps1)."""

import asyncio
import base64
import json
import re
from types import SimpleNamespace

import pytest

from freefall.live import agent, owl_plan, pageact, pagetext
from freefall.live.resolve import Found
from freefall.providers import local_planner, local_prompt


@pytest.mark.parametrize("line, keys", [
    ("press down 3", ["down"] * 3), ("press down x3", ["down"] * 3), ("press tab 2 times", ["tab"] * 2), ("press ctrl+shift+right 2", ["ctrl+shift+right"] * 2),
    ("press tab tab enter", ["tab", "tab", "enter"]), ("press down, enter", ["down", "enter"]), ("press 1 2", ["1", "2"]), ("press 5 x2", ["5", "5"]),
    ("press page down", ["pagedown"]), ("press down arrow", ["down"]), ("press ctrl+a", ["ctrl+a"]), ("press enter now", ["enter now"]), ("press down 99", ["down"] * 20),
])
def test_keys_with_a_count_are_that_many_presses(line, keys):
    assert owl_plan.parse(line)[0] == [f"press {k}" for k in keys]


def test_a_click_with_a_count_is_not_taken_for_a_loop():
    lines = owl_plan.parse('click @"Next month" x3\nclick @"14"\nclick @"14"')[0]
    assert lines == ['click @"Next month"'] * 3 + ['click @"14"']
    assert owl_plan._brief(lines) == 'click @"Next month" x3 / click @"14"'
    assert owl_plan.parse('click @"Send message" x3\nclick @"Delete" 2')[0] == ['click @"Send message"', 'click @"Delete"']


def test_the_words_are_found_whatever_stands_between_them():
    find, nth, told = pageact.wanted('select "It\'s the first" to "last - one." 2')
    assert nth == 2 and told == "It's the first ... last - one."
    assert re.fullmatch(find, "It\u2019s  the\nfirst part.\nAnd the last \u2013 one.")
    assert pageact.wanted("select everything") is None and owl_plan.parse("select everything")[0] == []
    assert not re.search(pageact.wanted('select "a.b"')[0], "axb")


class Asked(list):
    def __init__(self, monkeypatch, *answers):
        async def ask(job, seconds):
            self.append(job)
            return answers[min(len(self), len(answers)) - 1]

        monkeypatch.setattr(pageact, "_ask", ask)


def live():
    a = object.__new__(agent.LiveAgent)
    a.s = SimpleNamespace(ring=SimpleNamespace(newest=lambda: None, seq=1), state={"front_program": "chrome"})
    a.steer_notes, a.recipe, a.lookahead, a.job_id, a.trace = [], None, None, 0, []

    async def quiet():
        pass

    a.wait_voice = quiet
    return a


def b64(t):
    return base64.b64encode(t.encode()).decode()


def test_what_is_selected_is_read_back(monkeypatch):
    a = live()
    asked = Asked(monkeypatch, ["ok", "3", b64("Rome ")], ["ok", "1", b64("ome i")], ["ok", "1", ""], ["no", "missing"], ["no", "notext"], None)
    said, why = asyncio.run(pageact.select(a, 'select "Rome" 2'))
    assert said == 'select "Rome" -> selected, 4 characters; these words stand there 3 times, this is number 2' and not why and agent.line_ran(said)
    assert asked[0]["nth"] == 2
    for part in ('now holds "ome i"', "nothing is selected", "letter for letter", "does not share its text", "could not be selected"):
        said, why = asyncio.run(pageact.select(a, 'select "Rome"'))
        assert not said and part in why


def test_a_select_line_runs_in_its_place_and_a_miss_stops_the_rest(monkeypatch):
    a, sent = live(), []

    async def run_lines(lines, *args, **kw):
        sent.extend(lines)
        return {"ok": True, "done": [f"{ln} (ok)" for ln in lines]}

    a._run_lines = run_lines
    Asked(monkeypatch, ["ok", "1", b64("Rome")], ["no", "missing"])
    out = asyncio.run(a._run_lines_in_turn(['select "Rome"', "press ctrl+b"]))
    assert out["done"] == ['select "Rome" -> selected, 4 characters', "press ctrl+b (ok)"] and sent == ["press ctrl+b"]
    out = asyncio.run(a._run_lines_in_turn(['select "Oslo"', 'type "Bergen"']))
    assert out["replan"] and "Oslo" in out["replan_note"] and sent == ["press ctrl+b"]


def finding(a, *hits):
    seen = []

    async def find(target, **kw):
        seen.append(kw)
        return hits[min(len(seen), len(hits)) - 1]

    a.resolver = SimpleNamespace(find=find, prefetched=1)
    return seen


def test_an_item_further_down_is_scrolled_to_instead_of_guessed_at(monkeypatch):
    guess, there = Found(5, 5, "Bob", "grounder:x", 0), Found(9, 9, "text 'Bob'", "ax", 0)

    async def still(ring, timeout=0):
        return True

    monkeypatch.setattr("freefall.live.settle.wait_still", still)
    a = live()
    seen = finding(a, guess, there)
    asked = Asked(monkeypatch, ["ok", "shown"])
    assert asyncio.run(a._find("Bob button")) is there and seen[1]["uia_only"]
    assert asked[0]["names"] == ["Bob button", "Bob"]
    # nowhere under that name, on the screen already, or not clear which one: what the click model says
    for answer in (["no", "missing"], ["ok", "here"], ["no", "many", "3"], None):
        a = live()
        finding(a, guess)
        Asked(monkeypatch, answer)
        assert asyncio.run(a._find("Bob")) is guess
    # listed on the screen: nobody is asked
    a = live()
    finding(a, there)
    asked = Asked(monkeypatch, ["ok", "shown"])
    assert asyncio.run(a._find("Bob")) is there and not asked


def test_a_program_that_answers_slowly_is_not_asked_for_ever(monkeypatch):
    asked, now = Asked(monkeypatch, ["no", "missing"]), iter([0, 1, 2, 3, 4, 4.1, 5, 5.1])
    monkeypatch.setattr(pageact, "time", SimpleNamespace(monotonic=lambda: next(now)))
    b = pageact.Below()
    for app in ("excel", "excel", "excel", "chrome", "chrome"):
        asyncio.run(b.show("Total", app))
    assert len(asked) == 4


def test_a_small_list_moves_by_less_than_its_height(monkeypatch):
    a = live()
    frame = SimpleNamespace(width=1280, height=720, seq=1, meta={})
    a.s.ring.newest = lambda: frame
    a.refs, a.ref_targets, a._ref_serial = {}, {}, 0
    finding(a, Found(90, 300, "link 'x'", "ax", 0))
    a.resolver.last_cands = []

    def down(line, high):
        async def box(target):
            return high

        monkeypatch.setattr(pageact, "box_notches", box)
        return asyncio.run(a._scroll_line(line)).split()[-1]

    assert down('scroll @"x" down 10', 1.5) == "120" and down('scroll @"x" down 10', 4) == "360"
    assert down('scroll @"x" down 3', 4) == "360" and down('scroll @"x" down 10', 0) == "1200"
    assert down('scroll @"x" down 30', 4) == "3600"  # to the end of it


def test_scroll_to_and_its_answers(monkeypatch):
    async def still(ring, timeout=0):
        return True

    monkeypatch.setattr("freefall.live.settle.wait_still", still)
    a = live()
    Asked(monkeypatch, ["ok", "shown"], ["no", "many", "4"], ["no", "missing"])
    out = asyncio.run(a._run_lines_in_turn(owl_plan.parse('scroll to @"Bob"')[0]))
    assert out == {"ok": True, "done": ['scroll to "Bob" -> in view now']} and agent.line_ran(out["done"][0])
    assert "4 things" in asyncio.run(a._run_lines_in_turn(['scroll to "Bob"']))["replan_note"]
    assert "not further down" in asyncio.run(a._run_lines_in_turn(['scroll down to @"Bob"']))["replan_note"]


def test_a_long_text_is_listed_whole_while_there_is_room():
    para = "The quick brown fox jumps over the lazy dog and then sleeps in the warm sun."
    names = owl_plan.names_from([{"role": "text", "title": para}, {"role": "button", "title": para}] + [{"role": "text", "title": f"{i} " + "word " * 60} for i in range(20)])
    assert names[0] == f"text '{para}'" and len(names[1]) == 50
    assert sum(max(0, len(n) - 50) for n in names) <= owl_plan.LONG_TEXTS


def test_the_help_has_it_when_the_request_is_about_words_and_the_short_one_too():
    want, other = owl_plan.system_for("Make the word Rome bold"), owl_plan.system_for("Turn on bluetooth")
    assert '\nselect "' in want and '\nselect "' not in other
    assert '\nselect "' in local_prompt.system(want) and '\nselect "' not in local_prompt.system(other)
    assert " x3" in other and "scroll to @" in other and " x3" in local_prompt.system(other) and "scroll to @" in local_prompt.system(other)
    assert '"select "' in local_planner.LINES and local_planner._COMMAND.match('select "a" to "b"')
    assert local_prompt._in_words('click @"+" x3') == 'clicked "+" 3 times'


def test_the_worker_is_given_the_window_and_the_job(monkeypatch):
    monkeypatch.delenv("ECHO_PAGE_WORKER", raising=False)
    w = pagetext.PageWorker(front=lambda: 7)
    got = []

    def ask(seconds, job=b""):
        got.append(json.loads(base64.b64decode(job)))
        if len(got) == 2:
            raise pagetext._Odd("too slow")
        return 7, b"no\tmany\t2"

    monkeypatch.setattr(w, "_ask", ask)
    assert w.act({"do": "show"}, 1) == ["no", "many", "2"] and got == [{"do": "show", "window": 7}]
    assert w.act({"do": "show"}, 1) is None and w.why == "too slow" and not w._lock.locked()


def test_a_small_model_can_write_them():
    """LINES has no rule that contains itself, so it can be read as one regular expression."""
    rules = dict(re.split(r"\s*::=\s*", ln, maxsplit=1) for ln in (local_planner.LINES + '\nEND ::= ""').strip().splitlines())
    token = re.compile(r'"(?:[^"\\]|\\.)*"|\[(?:[^\]\\]|\\.)*\]|\{[\d,]+\}|[a-zA-Z]+|[()|?*+]|\s+')

    def regex(rule):
        body, out, at = rules[rule], [], 0
        while at < len(body):
            m = token.match(body, at)
            assert m, f"{rule}: {body[at:at + 30]}"
            t, at = m[0], m.end()
            out.append("" if t.isspace() else "(?:" + re.escape(json.loads(t)) + ")" if t[0] == '"' else f"(?:{regex(t)})" if t.isalpha() else t)
        return "".join(out)

    line = re.compile(regex("line"))
    for ok in ('select "a b" to "c"', 'select "a" 2', 'click @"+" x3', 'click @"+"', "press down x3", 'scroll to @"Bob"', 'scroll @"Bob" down 10', "scroll down 5"):
        assert line.fullmatch(ok), ok
    for bad in ("select a", 'click @"+" three', "scroll to Bob"):
        assert not line.fullmatch(bad), bad


def test_every_one_of_the_copies_is_sent():
    a, sent = live(), []

    async def wait_for(ok, timeout=0):
        return None

    a.s.ring.wait_for = wait_for

    async def run_lines(lines, *args, **kw):
        sent.extend(lines)
        return {"ok": True, "done": [f"{ln} (ok)" for ln in lines]}

    a._run_lines = run_lines
    asyncio.run(a._run_lines_in_turn(owl_plan.parse('click @"+" x3\npress tab tab')[0]))
    assert sent == ['click @"+"'] * 3 + ["press tab"] * 2
