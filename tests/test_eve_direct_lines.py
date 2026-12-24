"""Eve's branch: file, script and timeline lines act without a click, so they ask the user first."""
import asyncio

import pytest

from freefall.live.agent import LiveAgent, _direct_line_summary


class Session:
    cmd_id = "c1"

    def __init__(self, answer, confirmations=True):
        self.answer, self.confirmations, self.asked, self.labels = answer, confirmations, [], []

    async def label(self, *a):
        self.labels.append(a[0])

    async def emit(self, kind, **data):
        assert kind == "confirm.voice" and data["approved"] is False

    async def request(self, key, kind, timeout, **data):
        assert kind == "confirm.request" and self.open_confirm == (key, data["summary"])
        self.asked.append(data["summary"])
        return self.answer(self) if callable(self.answer) else self.answer


@pytest.fixture
def home(tmp_path, monkeypatch):
    from freefall.live import files

    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(files, "_known_folder", lambda name: tmp_path / name.capitalize())
    for name in ("Desktop", "Documents"):
        (tmp_path / name).mkdir()
    return tmp_path


def agent(session):
    a = LiveAgent.__new__(LiveAgent)
    a.s, a.denials, a.job_id = session, 0, 1
    return a


def run(a, *lines):
    return asyncio.run(a._run_plan_lines(list(lines)))


CHANGES = [
    r'file.mkdir "Desktop\\New"', r'file.write "Desktop\\n.txt" "hi"', r'file.copy "Desktop\\a.txt" "Documents"',
    r'file.move "Desktop\\a.txt" "Documents"', r'file.rename "Desktop\\a.txt" "b.txt"',
    r'''blender.run "new" "Documents\\c.blend" "import bpy"''', r'''photoshop.run "savePng('Pictures/c.png');"''',
    r'''aftereffects.run "new" "Documents\\t.aep" "addText('HI');"''', r'premiere.timeline "Videos\\t.xml" "Videos\\b.mp4"',
    r'file.zip "Desktop\\z.zip" "Desktop\\a.txt" "Documents"', r'file.unzip "Desktop\\z.zip"', "file.undo",
    r"""python.run "rows = table('Documents/a.csv')\nsave_xlsx('Documents/a.xlsx', rows)\nmove('Desktop/b.txt', 'Documents')" """,
    r"""python.run "f = rename\nfor x in find('Desktop/*.txt'): f(x, 'y')" """,
]
LOOKS = ['file.list "Desktop"', r'file.read "Documents\\a.pdf"', 'file.find "invoice"', 'web.read "https://example.com"', "pc.info",
         r"""python.run "print(sum(r[1] for r in rows('Documents/a.csv')))" """, 'python.run "print(2**64)"']


@pytest.mark.parametrize("line", LOOKS)
def test_a_line_that_only_looks_never_asks(line):
    a = agent(Session(False))
    assert asyncio.run(a._file_line_allowed(line)) and a.s.asked == []


def test_every_helper_that_is_not_known_to_only_look_asks():
    from freefall.live import pybox, pyrun

    assert pyrun.LOOKS < set(pybox.HELPERS)
    for name in set(pybox.HELPERS) - pyrun.LOOKS:
        assert pyrun.writes(f'python.run "x = {name}"') == [name]


@pytest.mark.parametrize("answer", [False, None])
@pytest.mark.parametrize("line", CHANGES)
def test_a_line_that_changes_something_runs_only_after_a_yes(home, monkeypatch, line, answer):
    a = agent(Session(answer))
    ran = []

    async def execute(ln):
        ran.append(ln)
        return True, "done"

    monkeypatch.setattr(a, "_exec_file_line", execute)
    out = run(a, line, r'file.mkdir "Desktop\\After"')
    assert ran == [] and len(a.s.asked) == (1 if answer is False else 10)  # nobody answered: the same step is asked about again
    assert out["ok"] is False and "denied" in out["error"] and a.denials == 1 and a.s.open_confirm is None

    a.s.answer = True
    run(a, line)
    assert ran == [line]


def test_a_yes_writes_the_file_and_listing_never_asks(home):
    a = agent(Session(True))
    assert run(a, r'file.write "Desktop\\n.txt" "hi"')["ok"]
    assert (home / "Desktop" / "n.txt").read_text() == "hi"
    assert a.s.asked == [r'Write a new file "Desktop\n.txt"']
    a.s.answer = False
    assert "n.txt" in run(a, 'file.list "Desktop"')["done"][0]
    assert len(a.s.asked) == 1


def test_confirmations_off_and_a_request_that_changed_meanwhile(home):
    a = agent(Session(False, confirmations=False))
    assert run(a, r'file.mkdir "Desktop\\A"')["ok"] and a.s.asked == []

    def changed(_session):
        b.job_id = 2
        return True

    b = agent(Session(changed))
    assert run(b, r'file.mkdir "Desktop\\B"')["replan"] and not (home / "Desktop" / "B").exists()


def test_the_question_names_the_files():
    assert [_direct_line_summary(line) for line in CHANGES] == [
        r'Make the folder "Desktop\New"', r'Write a new file "Desktop\n.txt"', r'Copy "Desktop\a.txt" to "Documents"',
        r'Move "Desktop\a.txt" to "Documents"', r'Rename "Desktop\a.txt" to "b.txt"',
        r'Run a script in Blender and save "Documents\c.blend"', 'Run a script in Photoshop and save "Pictures/c.png"',
        r'Run a script in After Effects and save "Documents\t.aep"', r'Write a video timeline "Videos\t.xml"',
        r'Zip "Desktop\a.txt", "Documents" into "Desktop\z.zip"', r'Unpack "Desktop\z.zip"', "Put the last moved or changed files back",
        'Run a script to make a spreadsheet and move files: "Documents/a.csv", "Documents/a.xlsx", "Desktop/b.txt"',
        'Run a script to rename files: "Desktop/*.txt"',
    ]


def test_cuda_is_only_for_who_asks(monkeypatch):
    import importlib.util
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "installer"))
    spec = importlib.util.spec_from_file_location("wizard", Path(__file__).parents[1] / "installer" / "echo_setup_wizard.py")
    wizard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wizard)
    monkeypatch.delenv("ECHO_GPU_BACKEND", raising=False)
    assert not wizard.cuda_wanted()
    monkeypatch.setenv("ECHO_GPU_BACKEND", "cuda")
    assert wizard.cuda_wanted()


def test_stopping_echo_ends_the_running_script(monkeypatch):
    import sys
    import time

    from freefall.live import scripts

    started, ended = [], []
    popen = scripts.subprocess.Popen
    monkeypatch.setattr(scripts.subprocess, "Popen", lambda *a, **k: started.append(popen(*a, **k)) or started[-1])

    def slow(_code):
        try:
            return scripts._program([sys.executable, "-c", "import time; time.sleep(60)"], 90)
        finally:
            ended.append(True)

    monkeypatch.setattr(scripts, "_photoshop", slow)
    a = agent(Session(True))

    async def go():
        task = asyncio.create_task(a._exec_file_line('photoshop.run "x"'))
        while not started:
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    end = time.monotonic() + 10
    while not ended and time.monotonic() < end:
        time.sleep(0.05)
    assert ended and started[0].poll() is not None
