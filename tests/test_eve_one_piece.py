"""Eve's branch: a task stays in one piece. What was found and planned is kept when the user adds something or answers, the
steps that still fit are finished, and the free parts start while the user is still talking."""

import asyncio
import contextlib
import io
from types import SimpleNamespace

import pytest
from PIL import Image
from test_eve_talk_while_working import did, session, settled
from test_live_early_start import _build_local_live, _tone

from freefall.early_start import final_confirms_partial, open_named
from freefall.live.agent import ADDED_LAST, LiveAgent, may_finish, steps_ahead, with_added
from freefall.live.voice import parse, state_text
from freefall.providers import eve
from freefall.types import Frame


def agent():
    a = LiveAgent.__new__(LiveAgent)
    a.steer_notes, a.later_notes, a.trace = [], [], []
    a.s = SimpleNamespace(clock=SimpleNamespace(now=lambda: 0.0))
    return a


# What the user adds -------------------------------------------------------------------------------------------------


def test_an_addition_that_fits_lets_the_planned_steps_finish():
    a = agent()
    a._steps_left = ['click "Body"', 'type "Hello"']
    a.steer("and sign it with Anna", True)
    assert a.later_notes == ["and sign it with Anna"] and not a.steer_notes
    a._steps_left = ()
    a.steer("and sign it with Bo", True)  # nothing is planned: the next plan has it
    assert a.steer_notes == ["and sign it with Bo"]


def test_a_correction_does_not_wait_for_the_plan_it_replaces():
    async def go():
        a = agent()
        a._planning = asyncio.create_task(asyncio.sleep(60))
        a.steer("no, in Word")
        with contextlib.suppress(asyncio.CancelledError):
            await a._planning
        assert a._planning.cancelled() and a.steer_notes == ["no, in Word"]

    asyncio.run(go())


@pytest.mark.parametrize(("line", "may"), [
    ('open "Notepad"', True), ('click "Subject"', True), ('type "Hello"', True), ('type "please send it"', True), ("scroll down", True),
    ('click "Send"', False), ('click "Skicka"', False), ('click "Ta bort"', False), ("press enter", False), ("press ctrl+enter", False),
    ('type "Hello\\n"', False),
])
def test_only_harmless_steps_are_finished_after_an_addition(line, may):
    assert may_finish([line]) is may


def test_the_last_addition_counts():
    goal = with_added(with_added("Write to Anna", ["in blue"]), ["no, in red"])
    assert goal.count(ADDED_LAST) == 1 and goal.endswith(ADDED_LAST)
    assert goal.index("in blue") < goal.index("in red")


@pytest.mark.parametrize("fits", [True, False])
def test_the_model_says_whether_the_steps_still_fit(fits):
    async def go():
        b, asked, _ = session([{"do": "add", "add": "sign it", "fits": fits}])
        b.host.planned_steps = lambda: 'type "Hello"'
        b.host.steer = lambda *a: b.host.calls.append(("steer", *a))
        await b.understand("sign it")
        await settled(b)
        assert did(b, "steer") == [("steer", "sign it", True) if fits else ("steer", "sign it")]
        assert 'type "Hello"' in asked[0][1]

    asyncio.run(go())


def test_fits_counts_for_an_addition_only():
    assert parse('{"do":"add","goal":"","add":"x","say":"","fits":true}', False, False)["fits"] is True
    assert "fits" not in parse('{"do":"new","goal":"x","add":"","say":"","fits":true}', False, False)
    assert "Planned next steps" not in state_text("x", busy=False, steps="open")


# What is kept -------------------------------------------------------------------------------------------------------


def test_an_answer_goes_on_with_the_same_work_and_a_new_request_does_not():
    async def go():
        b, _, _ = session([{"do": "answer", "goal": "write it in Word"}], question="Word or Notepad?")
        await b.understand("Word")
        await settled(b)
        assert b.host.keep_work is True
        b2, _, _ = session([{"do": "new", "goal": "open the weather"}])
        await b2.understand("open the weather instead")
        await settled(b2)
        assert b2.host.keep_work is False

    asyncio.run(go())


@pytest.mark.parametrize("words", ["go on", "continue", "fortsätt", "mach weiter", "continuez", "jatka"])
def test_go_on_after_a_stop_picks_the_work_up(words):
    async def go():
        b, _, started = session([])
        goal = b._goal
        await b.understand("stop")
        await b.understand(words)
        assert len(started) == 1 and started[0].startswith(goal) and "go on" in started[0]
        assert b.host.keep_work is True

    asyncio.run(go())


def test_after_a_stop_another_request_is_a_new_one():
    async def go():
        b, _, started = session([])
        await b.understand("stop")
        await b.understand("open the calculator")
        b._busy = False
        await b.understand("continue")
        assert started[0] == "open the calculator" and b.host.keep_work is False
        assert "add 2 and 3" not in started[-1]

    asyncio.run(go())


# What the user sees -------------------------------------------------------------------------------------------------


def test_the_next_steps_are_named_before_they_are_done():
    assert steps_ahead(['plan "Open the mail | Write it | Send it"', 'open "Mail"']) == "Plan: Open the mail · Write it · Send it"
    said = steps_ahead(['open "Notepad"', "wait 1", 'type "Hello"'])
    assert said.startswith("Next: ") and "Notepad" in said and ", then " in said
    assert steps_ahead(["wait 1"]) == ""


# While the user still talks -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "name"), [
    ("Öppna Spotify och spela jazz", "Spotify"), ("Öppna Google Chrome och sök", "Google Chrome"), ("Öffne Spotify und spiel Jazz", "Spotify"),
    ("Otwórz Spotify i zagraj jazz", "Spotify"), ("Открой Telegram и напиши", "Telegram"), ("Avaa Spotify", "Spotify"),
])
def test_a_program_named_in_another_language_can_start_early(text, name):
    clause, app = open_named(text)
    assert app == name and final_confirms_partial(clause, text) in ("exact", "extends")


@pytest.mark.parametrize("text", [
    "Öppna filen jag skrev", "Öppna Spotify i Chrome", "Öppna inte Spotify", "Skicka Anna och Bo", "Öppna Visual Studio Code",
])
def test_anything_else_waits_for_the_whole_sentence(text):
    assert open_named(text) is None


def test_a_change_of_mind_after_the_name_is_looked_at_anew():
    assert final_confirms_partial("Öppna Spotify", "Öppna Spotify, nej vänta") == "diverged"
    assert final_confirms_partial("Öppna Spotify", "Öppna Slack") == "diverged"


def test_with_eve_only_the_free_part_runs_before_the_sentence_ends(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_PLAN_STREAM", "0")

    async def go(first, whole):
        heard = []

        async def stt(pcm, rate):
            heard.append(1)
            return first if len(heard) == 1 else whole

        _, backend, a, executed, _ = _build_local_live(stt, cloud_steps=['type "hello"\ndone "typed"\n'])
        backend.free_only = True
        planned = []
        call = backend._call

        async def count(name, args):
            planned.append(name)
            return await call(name, args)

        backend._call = count
        await a.start()
        try:
            for c in [_tone(100, 50)] * 5 + [_tone(100, 6000)] * 6 + [_tone(100, 50)] * 3:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.3)
            before = list(executed), list(planned)
            for c in [_tone(100, 6000)] * 5 + [_tone(100, 50)] * 8:
                await backend.send_audio(c, 16000)
                await asyncio.sleep(0.01)
            for _ in range(100):
                if any("hello" in line for line in executed):
                    break
                await asyncio.sleep(0.01)
            return before, executed
        finally:
            await a.close()

    before, after = asyncio.run(asyncio.wait_for(go("Öppna Spotify", "Öppna Spotify och skriv hello"), 8))
    assert before == (['open "Spotify"'], ["act"])
    assert after.count('open "Spotify"') == 1 and any("hello" in line for line in after)
    before, _ = asyncio.run(asyncio.wait_for(go("Click the File menu", "Click the File menu and type hello"), 8))
    assert before == ([], [])


def _frame(color):
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), color).save(buf, "JPEG")
    return Frame(buf.getvalue(), 1280, 720, 0.0)


def test_the_screen_is_read_once_while_the_user_talks(monkeypatch):
    from freefall.live.owl_plan import shrink_cloud_frame

    read = []

    async def describe(self, frames):
        read.append(frames[0].jpeg)
        await asyncio.sleep(0.01)
        return f"screen {len(read)}", 10

    monkeypatch.setattr(eve.EveProvider, "_describe", describe)
    monkeypatch.setattr(eve, "_EARLY", {"text": False, "picture": None, "task": None})

    async def go():
        p = eve.EveProvider.__new__(eve.EveProvider)
        p.vision = ("http://127.0.0.1:1/v1", "m")
        red, blue = _frame((200, 0, 0)), _frame((0, 0, 200))
        p.read_early(red)
        assert not read  # Eve has not said that this provider gets no pictures
        eve._EARLY["text"] = True
        p.read_early(red)
        p.read_early(red)
        small = [shrink_cloud_frame(red, max_width=eve.EARLY_WIDTH)]
        assert (await p._described(small))[0] == "screen 1" and len(read) == 1
        p.read_early(red)
        said, _ = await p._described([shrink_cloud_frame(blue, max_width=eve.EARLY_WIDTH)])  # another screen by now
        assert said == f"screen {len(read)}" and read[-1] != small[0].jpeg and eve._EARLY["task"] is None

    asyncio.run(go())
