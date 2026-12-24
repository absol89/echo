"""The maps in the real planner loop: what stands in the prompt in each arm, and Enter in a chat while a recipe is followed."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from test_live_plan_recovery import _frame, _make_agent, _ScriptedCloud
from test_uimap_hook import PAINT, RECIPE

from freefall.live import uimap, uimap_hook, uimap_text

MAIN = [{"role": "button", "title": t, "x": 10 + 60 * i, "y": 10, "w": 50, "h": 20} for i, t in enumerate(("Brushes", "Fill", "Resize", "Home", "View"))]
ASK = "resize the picture and keep the proportions"


def play(monkeypatch, tmp_path, replies, *, app="mspaint", title="picture.png - Paint", cands=MAIN, maps=None, focus=None, ask=ASK):
    for k, v in (("ECHO_PLAN_CLOUD", "always"), ("ECHO_PLAN_STREAM", "0"), ("ECHO_STEP_CHECK", "off")):
        monkeypatch.setenv(k, v)
    sent = []

    async def live_act(lines):
        sent.append(lines[0])
        ring.push(_frame("gray" if len(sent) % 2 else "white", seq_t=len(sent) + 1.0))
        return [f"{lines[0]} (ok)"]

    agent, session, ring = _make_agent(live_act, cands=cands)
    session.state = {"front_program": app + ".exe", "front_title": title}

    async def fresh():
        return focus

    session.last_live_brain = SimpleNamespace(_fresh_focus=fresh, timings=[])
    agent.map_library = uimap.MapLibrary(maps or tmp_path / "none")
    agent.maps_tried = tmp_path / "tried.json"
    old = agent.app_maps.hints
    agent.app_maps.hints = lambda *a, **k: ["OLD HINT", *old(*a, **k)]
    cloud = _ScriptedCloud(replies)
    agent._plan_cloud_provider = lambda: cloud
    out = asyncio.run(agent.tool_operate(ask))
    return agent, cloud.prompts, sent, out


@pytest.fixture
def maps(tmp_path):
    d = tmp_path / "maps"
    d.mkdir()
    (d / "mspaint.json").write_text(json.dumps({**PAINT, "recipes": [RECIPE]}), encoding="utf-8")
    chat = {"app": "slack", "title": "Slack", "seen_version": "1", "sends_with_enter": True, "search_fields": ["field Search"],
            "recipes": [{**RECIPE, "goal": "find a message about a budget", "status": "verified", "langs": ["en"]}]}
    (d / "slack.json").write_text(json.dumps(chat), encoding="utf-8")
    return d


def arm(monkeypatch, tmp_path, **data):
    f = tmp_path / "arm.json"
    f.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv(uimap_hook.VARIABLE, str(f))


TWO = ["press ctrl+z", 'done "ok"']


def test_the_log_line_stays_where_it_is_and_the_steps_lines_stand_last(monkeypatch, tmp_path, maps):
    agent, prompts, _, out = play(monkeypatch, tmp_path, TWO, maps=maps)
    assert out["ok"] and len(prompts) == 2
    line = next(x for x in prompts[0].splitlines() if x.startswith("MAP of Paint: "))
    for p in prompts:
        parts = p.split("\n\n")
        assert parts[0].startswith("Request:") and line in parts[1] and p.count("MAP of Paint") == 1  # the same text at the same place
        assert parts[-2].startswith("Map: You are in: main window") and parts[-1].startswith("Write the next lines.") and "OLD HINT" not in p
    assert any((x.get("maps") or {}).get("log") == [line] for x in out["trace"])


def test_without_a_map_nothing_changes(monkeypatch, tmp_path):
    agent, prompts, _, out = play(monkeypatch, tmp_path, TWO)
    assert "MAP of" not in prompts[0] and "Map:" not in prompts[0] and "OLD HINT" in prompts[0] and not any("maps" in x for x in out["trace"])


def test_the_three_arms(monkeypatch, tmp_path, maps):
    arm(monkeypatch, tmp_path, arm="right", maps=str(maps), app="mspaint", log=None, now=[], unverified=True)
    _, prompts, _, out = play(monkeypatch, tmp_path, TWO)
    assert "MAP of Paint" in prompts[0] and uimap_text.UNTRIED in prompts[0] and "OLD HINT" not in prompts[0] and out["trace"][0]["maps"]["arm"] == "right"
    arm(monkeypatch, tmp_path, arm="wrong", maps=None, app="mspaint", log="MAP of Paint: wrong.", now=["Go left."])
    _, prompts, _, out = play(monkeypatch, tmp_path, TWO, maps=maps)
    assert prompts[1].split("\n\n")[1].endswith("MAP of Paint: wrong.") and prompts[1].split("\n\n")[-2] == "Map: Go left." and "OLD HINT" not in prompts[0]
    assert out["trace"][0]["maps"] == {"arm": "wrong", "log": ["MAP of Paint: wrong."], "now": ["Go left."]}
    arm(monkeypatch, tmp_path, arm="none", maps=None, app="mspaint", log=None, now=[])
    agent, prompts, _, out = play(monkeypatch, tmp_path, TWO, maps=maps)
    assert "MAP of" not in "".join(prompts) and "Map:" not in "".join(prompts) and "OLD HINT" not in "".join(prompts) and out["trace"][0]["maps"]["arm"] == "none"
    assert not agent.task_maps.learns


CHAT = [{"role": "field", "title": "Message to general", "x": 10, "y": 600, "w": 500, "h": 30}, *MAIN]


@pytest.mark.parametrize("focus", [{"role": "field", "title": "Message to general"}, None, {"role": "field"}])
def test_no_enter_in_a_chat_while_it_follows_a_recipe(monkeypatch, tmp_path, maps, focus):
    kw = dict(app="slack", title="general - Slack", cands=CHAT, maps=maps, ask="find the message about the budget")
    _, prompts, sent, _ = play(monkeypatch, tmp_path, ['press ctrl+g\ntype "budget"\npress enter', 'fail "no search"'], focus=focus, **kw)
    assert "How to find a message" in prompts[0] and "press enter" not in sent and any(x.startswith("type") for x in sent)
    assert "not known to be a search field" in prompts[1]


def test_enter_is_pressed_in_the_search_field(monkeypatch, tmp_path, maps):
    _, _, sent, out = play(monkeypatch, tmp_path, ['press ctrl+g\ntype "budget"\npress enter', 'done "found"'], app="slack", title="general - Slack", cands=CHAT, maps=maps,
                           ask="find the message about the budget", focus={"role": "field", "title": "Search"})
    assert "press enter" in sent and out["ok"]


def test_without_a_recipe_echo_works_as_before(monkeypatch, tmp_path):
    _, _, sent, _ = play(monkeypatch, tmp_path, ['type "budget"\npress enter', 'done "x"'], app="slack", title="general - Slack", cands=CHAT, ask="find the message about the budget")
    assert "press enter" in sent  # Echo's own gate decides there, as it always did


def test_a_map_that_fails_costs_nothing(monkeypatch, tmp_path, maps):
    monkeypatch.setattr(uimap_text, "entries_for", lambda *a, **k: 1 / 0)
    _, prompts, _, out = play(monkeypatch, tmp_path, TWO, maps=maps)
    assert out["ok"] and "MAP of" not in prompts[0] and out["trace"][0]["maps_error"] == "ZeroDivisionError"


# ---------------------------------------------------------------- do "program" lines

SIZE = {"does": "resizes the picture to a width", "args": ["width"], "lines": ["press ctrl+w", 'wait for "Resize picture" 2', "press tab"], "needs": {"screen": "main"},
        "after": {"screen": "size"}, "changes": "document", "status": "verified", "ok": 2, "langs": ["en"], "from": "docs"}
SIZED = [{"role": "window", "title": "Resize picture", "x": 1, "y": 1, "w": 90, "h": 90}, {"role": "field", "title": "Horizontal", "x": 10, "y": 40, "w": 50, "h": 20}, *MAIN]


def with_programs(maps, **programs):
    (maps / "mspaint.json").write_text(json.dumps({**PAINT, "programs": programs}), encoding="utf-8")


def play_do(monkeypatch, tmp_path, maps, replies, works=True, ask="resize the picture to a width of 640"):
    """Paint whose ctrl+w opens the Resize window, or does nothing."""
    monkeypatch.setattr("freefall.live.uimap_hook.PROGRAMS", True)
    from freefall.live import resolve

    state = {"open": False}
    query = resolve.Resolver.__init__

    def init(self, ax_query, *a, **k):
        async def ax():
            return SIZED if state["open"] and works else MAIN

        query(self, ax, *a, **k)
        run = self.ax_query
        self.ax_query = run

    monkeypatch.setattr(resolve.Resolver, "__init__", init)
    import test_live_plan_recovery as rig

    make = rig._make_agent

    def made(live_act, **k):
        async def act(lines):
            state["open"] |= "press ctrl+w" in lines[0]
            return await live_act(lines)

        return make(act, **k)

    monkeypatch.setitem(play.__globals__, "_make_agent", made)
    return play(monkeypatch, tmp_path, replies, maps=maps, ask=ask)


def test_a_program_runs_its_lines_and_is_checked(monkeypatch, tmp_path, maps):
    with_programs(maps, set_width=SIZE)
    agent, prompts, sent, out = play_do(monkeypatch, tmp_path, maps, ['do "set_width" "640"\npress ctrl+z', 'done "ok"'])
    assert 'do "set_width" "width"   resizes the picture to a width' in prompts[0] and prompts[0].split("\n\n")[-1].startswith("Write the next lines.")
    assert sent == ["press ctrl+w", "press tab"] and "set_width: done and checked" in prompts[1]  # what came after it waits for the next look
    assert any(x.get("map_program") == "set_width" and x["result"] == "holds" for x in agent.trace)


def test_a_program_that_fails_says_what_is_there(monkeypatch, tmp_path, maps):
    with_programs(maps, set_width=SIZE)
    _, prompts, sent, _ = play_do(monkeypatch, tmp_path, maps, ['do "set_width" "640"', 'fail "no"'], works=False)
    assert sent == ["press ctrl+w"] and "set_width stopped" in prompts[1]


@pytest.mark.parametrize("change", [{"status": "unverified"}, {"changes": "sends"}, {"after": {"see": "{width}"}, "lines": ["press ctrl+w", 'type "{width}"']}, {"needs": {"screen": "size"}},
                                    {"langs": ["es"]}])
def test_what_is_not_offered_is_not_run(monkeypatch, tmp_path, maps, change):
    with_programs(maps, set_width={**SIZE, **change})
    monkeypatch.setenv("ECHO_MAPS_UNTRIED", "1")  # that setting is for words, never for programs
    _, prompts, sent, _ = play_do(monkeypatch, tmp_path, maps, ['do "set_width" "640"', 'fail "no"'])
    assert 'do "set_width"' not in prompts[0] and sent == [] and "nothing ran" in prompts[1]


def test_a_program_about_something_else_is_not_named(monkeypatch, tmp_path, maps):
    with_programs(maps, set_width=SIZE)
    _, prompts, _, _ = play_do(monkeypatch, tmp_path, maps, ['done "x"'], ask="save the drawing as a file")
    assert 'do "' not in prompts[0]


def test_the_local_grammar_knows_only_what_is_offered():
    from freefall.live.uimap_hook import READY, in_prompt
    from freefall.providers.local_planner import LINES, with_ready

    parts = ["Request: x", "Done so far:\nnothing yet", "Write the next lines."]
    said = "\n\n".join(in_prompt(parts, [], [], ['do "set_width" "width"   resizes', 'do "show_size"   shows it']))
    g = with_ready(LINES, said)
    assert 'line ::= "do " ("\\"set_width\\"" " " str | "\\"show_size\\"") | one' in g and with_ready(LINES, "\n\n".join(parts)) == LINES
    assert with_ready(LINES, f"{READY}\n(no lines)") == LINES and with_ready(LINES, 'On screen: do "evil" "x"') == LINES


def test_programs_of_the_maps_are_locked_for_now():
    """Until the safety review of 2026-12-22 is finished."""
    from freefall.live import uimap_hook

    assert uimap_hook.PROGRAMS is False
