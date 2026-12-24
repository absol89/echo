"""What Echo learned from earlier tasks: what a cloud planner may read of it, when a replay stops and is dropped, and how
the user sees and empties it (2026-12-22). All on fakes and temporary folders."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from test_live_plan_recovery import _frame, _make_agent, _ScriptedCloud

from freefall.live import agent as agent_mod
from freefall.live.local import LocalLiveBackend, about_learning
from freefall.live.pending import PendingLine
from freefall.live.skills import Recipe, Skills, blanked
from freefall.live.workflows import WorkflowStore
from freefall.types import ToolSpec

ASK = "Put the word Alpha in a new note"
STEPS = ["press ctrl+n", 'type "Alpha"']


def store(tmp_path):
    return WorkflowStore(SimpleNamespace(data_dir=tmp_path), win_lang="en-US")


def learn(st, ask=ASK, steps=STEPS, app="notepad"):
    r = Recipe(0)
    for line in steps:
        r.record(app, line)
    assert st.save_trace(ask, r, verified=True, app=app)
    return st


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """(run(goal, act, replies) -> (result, the agent, the lines sent, the prompts), the store)."""
    for k, v in {"ECHO_PLAN_CLOUD": "always", "ECHO_PLAN_STREAM": "0", "ECHO_STEP_CHECK": "off"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ECHO_WORKFLOW_REPLAY", raising=False)
    monkeypatch.setattr(agent_mod, "_window_title", lambda: "")
    st = store(tmp_path)

    def run(goal, act, replies=('done "ok"',), prepare=None):
        sent = []

        async def live_act(lines):
            sent.append(lines)
            return [act(len(sent), lines[0], ring, agent)]

        agent, session, ring = _make_agent(live_act)
        session.state = {"front_program": "notepad.exe", "front_title": "Notepad"}
        agent.workflows, cloud = st, _ScriptedCloud(list(replies))
        agent._plan_cloud_provider = lambda: cloud
        if prepare:
            prepare(agent)
        out = asyncio.run(agent.tool_operate(goal))
        return out, agent, sent, cloud.prompts

    return run, st


def shows(n, line, ring, agent):
    ring.push(_frame("white", rect=(10, 10, 200 + 40 * n, 60), seq_t=n + 1.0))
    return f"{line} (ok)"


def nothing(n, line, ring, agent):
    ring.push(_frame("white", seq_t=n + 1.0))
    return f"{line} (ok)"


# ---------------------------------------------------------------- hints

def test_a_planner_outside_this_pc_reads_no_typed_text_and_no_earlier_wording(tmp_path):
    sk = Skills(SimpleNamespace(data_dir=tmp_path))
    r = Recipe(0)
    for line in ('open "Notepad"', 'click @"Marta Gil"', 'type "happy birthday"', 'click @"Export"', "press ctrl+s", "press h"):
        r.record("notepad", line)
    sk.save("Tell Marta Gil happy birthday and export it", r)
    away = next(t for t in sk.tips("notepad", "say happy birthday to Marta") if t.startswith("Earlier"))
    assert away == ('Earlier, a task like this worked as: open "Notepad"; click @"..."; type "..."; click @"Export"; press ctrl+s; press ...')
    here = next(t for t in sk.tips("notepad", "say happy birthday to Marta", "", True) if t.startswith("Earlier"))
    assert "Marta Gil" in here and "happy birthday" in here


def test_a_personal_route_of_an_older_file_tells_no_typed_text(tmp_path):
    from freefall.live.app_maps import AppMapStore

    (tmp_path / "app_maps.json").write_text(json.dumps({"schema_version": 1, "apps": {"notepad": {
        "win_lang": "en-US", "routes": ['Save a note: press ctrl+s > type "tax letter" > click @"Save"']}}}), encoding="utf-8")
    said = AppMapStore(SimpleNamespace(data_dir=tmp_path), win_lang="en-US").hints("notepad", "save the note", limit=9)
    assert any('press ctrl+s > type "..." > click @"Save"' in r for r in said) and "tax letter" not in str(said)


@pytest.mark.parametrize("line, told", [
    ('open "holiday plans"', 'open "..."'), ('open "ms-settings:display"', 'open "ms-settings:display"'),
    ('drag @"Tax 2025" @"Archive"', 'drag @"..." @"Archive"'), ('click @"Export as PNG" right', 'click @"Export as PNG" right'),
    ("drag", "drag"), ("scroll down", "scroll down")])
def test_blanks_keep_the_form_of_a_step(line, told):
    assert blanked(line, "move Tax 2025 away and export it, then see my holiday plans") == told


def test_only_the_local_planner_on_this_pc_gets_the_words(monkeypatch):
    a = lambda spec: SimpleNamespace(_plan_spec=lambda: spec)  # noqa: E731
    monkeypatch.delenv("ECHO_LOCAL_PLANNER_URL", raising=False)
    assert agent_mod.planner_here(a("local-planner:muse")) and not agent_mod.planner_here(a("anthropic:claude-haiku-5-5"))
    assert not agent_mod.planner_here(SimpleNamespace())
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_URL", "http://192.168.1.20:8095/v1")
    assert not agent_mod.planner_here(a("local-planner:muse"))


# ---------------------------------------------------------------- replays

def test_a_replay_where_every_step_shows_needs_no_planner(rig):
    run, st = rig
    learn(st)
    out, agent, sent, prompts = run(ASK.replace("Alpha", "Beta"), shows)
    assert out["ok"] and not prompts and [x[0] for x in sent] == ["press ctrl+n", 'type "Beta"']
    assert agent.last_replay is not None and len(st.read_personal()) == 1


def test_replayed_steps_pass_the_same_gate_as_planner_lines(rig):
    """Every line goes to session.live_act as a PendingLine: that is where the safety gate asks. A no ends the replay."""
    run, st = rig
    learn(st)
    out, agent, sent, prompts = run(ASK, lambda n, line, ring, a: f"{line} (denied: risk 1.00 (not confirmed))", ['fail "refused"'])
    assert len(sent) == 1 and isinstance(sent[0], PendingLine) and "denied" in prompts[0]
    assert len(st.read_personal()) == 1  # the user's no is not a fault of the entry


@pytest.mark.parametrize("act", [nothing, lambda n, line, ring, a: f"{line} (error: stale_target)"])
def test_a_step_that_shows_nothing_or_fails_stops_the_replay_and_drops_it(rig, act):
    run, st = rig
    learn(st)
    out, agent, sent, prompts = run(ASK, act)
    assert [x[0] for x in sent] == ["press ctrl+n"]  # nothing was typed after it
    assert len(prompts) == 1 and "an earlier way for this was tried first and stopped" in prompts[0]
    assert st.read_personal() == [] and st.match(ASK) is None and agent.last_replay is None


def test_a_replay_the_user_stopped_is_kept_but_not_run_again_unasked(rig):
    run, st = rig
    learn(st)

    def stop(n, line, ring, agent):
        agent.steer_notes = ["wait"]
        return shows(n, line, ring, agent)

    out, agent, sent, _ = run(ASK, stop, ['fail "stopped"'] * 3)
    assert [x[0] for x in sent] == ["press ctrl+n"] and len(st.read_personal()) == 1
    agent.steer_notes = []
    asyncio.run(agent.tool_operate(ASK))  # nobody asked again
    assert len(sent) == 1


def test_an_open_that_brings_nothing_up_is_a_failure_and_one_in_front_already_is_not(rig, monkeypatch):
    run, st = rig
    slow = agent_mod.LiveAgent._replay_opened
    monkeypatch.setattr(agent_mod.LiveAgent, "_replay_opened", lambda self, *a: slow(self, *a, wait_s=0.2))
    learn(st, "Bring up the calculator", ['open "Calculator"'], "notepad")
    learn(st, "Bring up the notes", ['open "Notepad"'], "notepad")
    assert run("Bring up the notes", nothing)[0]["ok"] and len(st.read_personal()) == 2
    prompts = run("Bring up the calculator", nothing)[3]
    assert prompts and st.learned() == ["Bring up the notes"]


def test_a_doubted_result_drops_the_entry(rig, monkeypatch):
    run, st = rig
    learn(st)
    _, agent, _, _ = run(ASK, shows)

    async def no(*a, **k):
        return False

    async def unsure(*a, **k):
        return 0.1

    agent._dialog_left_open, agent._screen_shows_done, agent.job_t = no, unsure, 0.0
    agent.last_act_t = agent.s.clock.now() + 1
    assert not asyncio.run(agent.tool_done("done"))["ok"]
    assert st.read_personal() == []


def test_shipped_recipes_are_switched_off_here_and_survive_a_new_entry(tmp_path):
    st, ask = store(tmp_path), "Make a zip file of the Reports folder in my Desktop"
    st.drop(st.match(ask))
    assert st.match(ask) is None and st.off() == ["explorer.zip_folder_7zip"]
    learn(st)
    assert st.off() == ["explorer.zip_folder_7zip"] and store(tmp_path).match(ask) is None


def test_only_the_same_wording_is_replayed(tmp_path):
    st = learn(store(tmp_path))
    assert st.match("Put the word Gamma in a new note")
    for other in ("Put the word Gamma in a note", "Write the word Gamma in a new note", "Put the word Gamma in a new note and send it",
                  "Put the word Gamma and delete the word Alpha in a new note"):
        assert st.match(other) is None, other
    assert st.match("Make a zip file of the Reports folder and delete the Old folder in my Desktop") is None


def test_a_way_with_steps_that_are_not_in_the_recipe_is_not_kept(tmp_path):
    r = Recipe(0)
    r.record("explorer", 'open "Documents"')
    r.partial = True  # file.mkdir, python.run, fill: done, but no line of the recipe
    assert not store(tmp_path).save_trace("Make a list and show Documents", r, verified=True, app="explorer")


# ---------------------------------------------------------------- see and empty it

@pytest.mark.parametrize("text, want", [
    ("What have you learned?", ("show", "en")), ("what did you learn so far", ("show", "en")), ("¿Qué has aprendido?", ("show", "es")),
    ("que has aprendido", ("show", "es")), ("Forget everything you learned.", ("all", "en")), ("forget everything you've learned", ("all", "en")),
    ("Olvida todo lo que has aprendido", ("all", "es")), ("forget that", ("last", "en")), ("olvida eso", ("last", "es")),
    ("forget that meeting", None), ("write down what you have learned about bees", None), ("forget it", None),
    ("what have you learned about Madrid", None), ("forget everything", None), ("olvida eso y abre Paint", None)])
def test_whole_sentences_only(text, want):
    assert about_learning(text) == want


@pytest.fixture
def talk(tmp_path):
    """say(text, spoken=False) -> what Echo answered, or the tool it called."""
    st, sk = learn(store(tmp_path)), Skills(SimpleNamespace(data_dir=tmp_path))
    r = Recipe(0)
    r.record("notepad", "press ctrl+n")
    sk.save(ASK, r)
    (tmp_path / "app_maps.json").write_text('{"keep": 1}', encoding="utf-8")
    agent = _make_agent(None)[0]
    agent.workflows, agent.skills = st, sk
    b = LocalLiveBackend()
    b.host = agent

    async def say(*texts, spoken=False):
        await b.connect("", [ToolSpec("operate", "", {}), ToolSpec("act", "", {})])
        out = []
        for t in texts:
            await (b.understand(t) if spoken else b.send_text(t))
            got = []
            while not b._q.empty():
                got.append(b._q.get_nowait())
            out.append(next((e.text or e.name for e in got if e.kind in ("transcript_out", "tool_call")), ""))
        return out

    return lambda *t, **k: asyncio.run(say(*t, **k)), st, sk, agent, b


def test_the_user_sees_what_was_learned(talk):
    say, *_ = talk
    en, es = say("what have you learned?", "¿Qué has aprendido?")
    assert en == ("I can repeat 1 task: Put the word ... in a new note. I have hints from earlier tasks for: notepad. "
                  "To clear it, say: forget everything you learned.")
    assert es.startswith("Sé repetir 1 tarea: ") and "Alpha" not in en + es


@pytest.mark.parametrize("spoken", [False, True])
@pytest.mark.parametrize("ask, yes, bye", [("forget everything you learned", "Yes.", "Forgotten."), ("olvida todo lo que has aprendido", "sí", "Olvidado.")])
def test_forget_everything_asks_once_and_empties_two_files(talk, tmp_path, ask, yes, bye, spoken):
    say, st, sk, _, _ = talk
    question, said, after = say(ask, yes, "what have you learned", spoken=spoken)
    assert question.endswith("?") and said == bye and after == "Nothing yet."
    assert not st.path.exists() and not sk.path.exists()
    assert json.loads((tmp_path / "app_maps.json").read_text()) == {"keep": 1}


@pytest.mark.parametrize("spoken", [False, True])
def test_anything_but_yes_keeps_it(talk, spoken):
    say, st, sk, _, _ = talk
    assert say("forget everything you learned", "no", spoken=spoken)[1] == "Okay, I kept it."
    assert say("forget everything you learned", "zip the folder", "yes", spoken=spoken)[1] == "operate"  # and that later yes is no answer
    assert st.read_personal() and sk.read()


def test_a_damaged_file_can_be_emptied_too(talk):
    say, st, sk, _, _ = talk
    st.path.write_text("{broken", encoding="utf-8")
    sk.path.write_text("{broken", encoding="utf-8")
    assert say("forget everything you learned", "yes")[1] == "Forgotten."
    assert not st.path.exists() and not sk.path.exists()


def test_forget_that_drops_the_one_just_replayed(talk):
    say, st, sk, agent, b = talk
    learn(st, "Bring up the notes", ['open "Notepad"'])
    assert say("forget that") == ["There was nothing to forget."] and len(st.read_personal()) == 2
    b._goal, agent.last_replay = ASK, st.match(ASK)
    assert say("forget that", "forget that") == ["Forgotten.", "There was nothing to forget."]
    assert st.learned() == ["Bring up the notes"] and sk.read() == {}
    agent.last_replay = st.match("Bring up the notes")
    say("zip the folder")  # another task came between
    assert say("olvida eso") == ["No había nada que olvidar."] and st.learned() == ["Bring up the notes"]
