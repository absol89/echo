"""Eve's branch: one question at start covers reading files and closing programs until Echo closes (Eric, 2026-12-24)."""
import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.live.agent import LiveAgent
from freefall.safety.gate import CLOSE_REASON, Verdict
from freefall.server import session_ok
from freefall.server.dispatch import WireGate
from freefall.server.session import Session

ROOT = Path(__file__).parents[1]
READS = [r'file.read "Documents\\a.pdf"', 'file.find "invoice"', r"""python.run "print(sum(r[1] for r in rows('Documents/a.csv')))" """]
LOOKS = ['file.list "Desktop"', 'web.read "https://example.com"', "pc.info", 'python.run "print(2**64)"']
CHANGES = [r'file.write "Desktop\\n.txt" "hi"', r'file.move "Desktop\\a.txt" "Documents"', r"""python.run "move('Desktop/b.txt', 'Documents')" """]


class Asked:
    """A session as far as the questions need it. `said` answers the question at start, `each` every other one."""

    def __init__(self, said=None, each=False, **kw):
        self.said, self.each, self.at_start, self.others, self.cmd_id = said, each, [], [], "c"
        self.owner, self.platform, self.modes, self.confirmations = True, "windows", {"drive", "dry-run"}, True
        vars(self).update(kw)

    async def label(self, *a):
        pass

    async def emit(self, *a, **kw):
        pass

    async def request(self, key, kind, timeout, **data):
        assert kind == "confirm.request"
        if key.startswith(session_ok.ID):
            self.at_start.append(data)
            return await self.said() if callable(self.said) else self.said
        self.others.append(data["summary"])
        return self.each


@pytest.fixture(autouse=True)
def not_asked_yet(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    session_ok.answer(None)


def allowed(s, line):
    a = LiveAgent.__new__(LiveAgent)
    a.s, a.denials, a.job_id = s, 0, 1
    return a._file_line_allowed(line)


def start(s):
    async def go():
        session_ok.ask_at_start(s)
        if session_ok.is_open():
            await session_ok._asking

    asyncio.run(go())


@pytest.mark.parametrize("said, granted", [(True, True), (False, False), ("yes", False)])
def test_it_asks_once_and_keeps_the_answer(said, granted):
    s = Asked(said)
    start(s)
    start(s)
    assert len(s.at_start) == 1 and session_ok.granted() is granted
    q = s.at_start[0]
    assert "read files" in q["summary"] and "close programs" in q["summary"] and "AI provider" in q["summary"]
    assert len(q["summary"]) <= 240, "the pill shows no more"
    assert q["countdown_s"] == session_ok.WAIT_S


@pytest.mark.parametrize("kw", [{"owner": False}, {"platform": "macos"}, {"platform": "linux"}, {"modes": {"dry-run"}}, {"confirmations": False}])
def test_only_the_echo_app_asks(kw):
    s = Asked(True, **kw)
    start(s)
    assert s.at_start == [] and not session_ok.granted()


def test_a_session_that_ended_first_leaves_it_to_the_next_one():
    start(Asked(None))
    assert not session_ok.granted()
    s = Asked(True)
    start(s)
    assert len(s.at_start) == 1 and session_ok.granted()


@pytest.mark.parametrize("line", READS)
@pytest.mark.parametrize("answer", [False, None])
def test_without_a_yes_each_read_asks(line, answer):
    session_ok.answer(answer)
    s = Asked(each=False)
    assert asyncio.run(allowed(s, line)) is False and len(s.others) == 1
    assert "AI provider" in s.others[0]
    s = Asked(each=True)
    assert asyncio.run(allowed(s, line)) and asyncio.run(allowed(s, line)) and len(s.others) == 2, "a yes to one is for one"
    assert not session_ok.granted()


@pytest.mark.parametrize("line", READS)
def test_after_a_yes_reads_do_not_ask(line):
    session_ok.answer(True)
    s = Asked()
    assert asyncio.run(allowed(s, line)) and s.others == []


@pytest.mark.parametrize("line", LOOKS)
def test_what_reads_no_file_never_asks(line):
    s = Asked()
    assert asyncio.run(allowed(s, line)) and s.others == []


@pytest.mark.parametrize("line", CHANGES)
def test_changes_ask_also_after_a_yes(line):
    session_ok.answer(True)
    s = Asked(each=False)
    assert asyncio.run(allowed(s, line)) is False and len(s.others) == 1


@pytest.mark.parametrize("code", ["f = open_text\nprint(1)", "[r for r in rows('a.csv')]", "print(find('*.txt'))", "this is not Python ("])
def test_a_script_that_may_read_counts_as_one(code):
    from freefall.live import pybox, pyrun

    if "open_text" in code:  # any helper by name, also without calling it
        code = code.replace("open_text", sorted(pyrun.LOOKS)[0])
    assert pyrun.LOOKS < set(pybox.HELPERS) and pyrun.reads(f'python.run "{code}"')
    assert not pyrun.reads('python.run "print(2**64)"')


def test_a_task_waits_for_the_question_that_is_still_open():
    async def go():
        clicked = asyncio.Event()

        async def later():
            await clicked.wait()
            return True

        s = Asked(later)
        session_ok.ask_at_start(s)
        await asyncio.sleep(0)
        read = asyncio.create_task(allowed(s, READS[0]))
        await asyncio.sleep(0.01)
        assert not read.done() and s.others == []
        clicked.set()
        assert await read and s.others == []

    asyncio.run(go())


def verdict(line, *, name="", at=(0, 0), el_id=None, state=None, choice="risky", role="button"):
    async def go():
        s = Session(Config(decider="fake", ask_first=choice))
        try:
            s.mode, s.platform, s.cmd_id, s.aimed_name, s.state, s.confirmations = "drive", "windows", "c", name, state or {}, True
            s.live = SimpleNamespace(request_text="")
            gate = WireGate(s, FakeDecider({"risk": 0}))
            els = [{"n": 1, "role": role, "title": name, "x": at[0], "y": at[1], "w": 46, "h": 30, **({"id": el_id} if el_id else {})}] if name else []
            cmd = parse_line(line)
            frame = SimpleNamespace(width=1920, height=1080)
            return gate.ordered_verdict(cmd, await gate.assess(cmd, frame, targets=els)).action
        finally:
            s.live = None
            s.tasks.close()

    return asyncio.run(go())


@pytest.mark.parametrize("case", [
    dict(line="press alt+f4"), dict(line="press ctrl+w"), dict(line="press ctrl+q"),
    dict(line="click 5 5", name="Exit"), dict(line="click 5 5", name="Close window"),
    dict(line="click 5 5", name="Close", el_id="Close"), dict(line="click 5 5", name="Close", at=(1874, 0)),
])
def test_closing_a_program_asks_without_a_yes(case):
    for answer in (None, False):
        session_ok.answer(answer)
        assert verdict(**case) == "confirm"
    session_ok.answer(True)
    assert verdict(**case) == "allow"


def test_closing_a_banner_is_not_closing_a_program():
    assert verdict("click 5 5", name="Close", at=(900, 400)) == "allow"


@pytest.mark.parametrize("name", ["Pay now", "Place order", "Delete", "Send", "Don't save"])
def test_a_yes_covers_nothing_else(name):
    session_ok.answer(True)
    assert verdict("click 5 5", name=name) == "confirm"


def test_a_yes_does_not_change_ask_me_before_more():
    session_ok.answer(True)
    assert verdict("press ctrl+w", choice="more") == "confirm"
    assert verdict("press alt+f4", state={"front_title": "Program Manager"}) == "confirm"


def test_the_question_is_not_the_one_a_spoken_yes_answers():
    s = Asked(True, open_confirm=None)
    start(s)
    assert s.open_confirm is None


@pytest.mark.parametrize("value, granted", [("yes", True), ("no", False), ("", False), ("1", False)])
def test_a_new_brain_gets_the_answer_and_does_not_pass_it_on(value, granted):
    code = "import os; from freefall.server import session_ok as s; print(s.granted(), s._answer is None, s.ENV in os.environ)"
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, session_ok.ENV: value, "PYTHONPATH": str(ROOT / "src")},
                         capture_output=True, text=True, check=True).stdout.split()
    assert out == [str(granted), str(value not in ("yes", "no")), "False"]


def test_a_question_nobody_answered_comes_back_once_when_a_request_needs_it():
    s = Asked(None, each=False)
    start(s)
    assert len(s.at_start) == 1 and not session_ok.granted()
    assert asyncio.run(allowed(s, LOOKS[0])) and len(s.at_start) == 1, "what reads no file does not bring it back"
    assert asyncio.run(allowed(s, READS[0])) is False, "no answer is never a yes"
    assert len(s.at_start) == 2 and len(s.others) == 1
    assert asyncio.run(allowed(s, READS[0])) is False and len(s.at_start) == 2 and len(s.others) == 2


def test_a_yes_to_the_question_that_came_back_counts_for_the_session():
    s = Asked(None)
    start(s)
    s.said = True
    assert asyncio.run(allowed(s, READS[0])) and asyncio.run(allowed(s, READS[1]))
    assert session_ok.granted() and len(s.at_start) == 2 and s.others == []


def test_after_a_no_the_question_does_not_come_back():
    s = Asked(False)
    start(s)
    assert asyncio.run(allowed(s, READS[0])) is False and len(s.at_start) == 1 and len(s.others) == 1


def test_closing_a_program_brings_it_back_too():
    s = Asked(None, each=False, state={}, cfg=Config(decider="fake", ask_first="risky"))
    start(s)
    gate = SimpleNamespace(s=s, echo_windows=True, held=set(), _front_title=lambda: "Notepad")
    ask = lambda: WireGate.ask(gate, parse_line("press alt+f4"), Verdict("confirm", CLOSE_REASON + ": alt+f4"))
    assert asyncio.run(ask()) is False and len(s.at_start) == 2 and len(s.others) == 1
    session_ok.answer(None)
    s.said = True
    assert asyncio.run(ask()) is True and len(s.others) == 1


def test_client_brain_and_bridge_name_the_question_alike():
    rust = (ROOT / "clients/core/src/safety.rs").read_text(encoding="utf-8")
    assert re.search(r'SESSION_OK_ID: &str = "([^"]+)"', rust)[1] == session_ok.ID
    assert float(re.search(r"SESSION_OK_LIMIT_S: f64 = ([\d.]+)", rust)[1]) == session_ok.WAIT_S
    bridge = (ROOT / "bridge/freefall_service.py").read_text(encoding="utf-8")
    assert f'"{session_ok.ID}"' in bridge and f'env["{session_ok.ENV}"]' in bridge
