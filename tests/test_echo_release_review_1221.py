"""Bugs found by the review before 1.0.4 (2026-12-21)."""
import os
from pathlib import Path

import pytest

from freefall.live import files
from freefall.live.agent import _answer_in_read


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(files, "_known_folder", lambda n: tmp_path / n.capitalize())
    for n in ("Desktop", "Documents", "Downloads"):
        (tmp_path / n).mkdir()
    return tmp_path


def refused(line):
    with pytest.raises(files.FileToolError) as e:
        files.run(line)
    return str(e.value)


def test_a_folder_never_goes_inside_itself(home):
    (home / "Documents" / "P" / "Backup").mkdir(parents=True)
    assert "inside itself" in refused(r'file.copy "Documents\P" "Documents\P\Backup"')
    assert "inside itself" in refused(r'file.move "Documents\P" "Documents\P\Backup"')
    assert not (home / "Documents" / "P" / "Backup" / "P").exists()


def test_a_link_into_appdata_is_off_limits(home):
    target = home / "AppData" / "Roaming" / "Startup"
    target.mkdir(parents=True)
    if os.system(f'mklink /J "{home / "Start Menu"}" "{target}" >nul') != 0:
        pytest.skip("no junctions here")
    (home / "Desktop" / "a.txt").write_text("x")
    assert "not allowed" in refused(r'file.copy "Desktop\a.txt" "Start Menu"')
    assert not list(target.iterdir())


def test_the_folder_that_holds_the_main_folders_stays(home, monkeypatch):
    one = home / "OneDrive"
    (one / "Desktop").mkdir(parents=True)
    monkeypatch.setattr(files, "_known_folder", lambda n: one / n.capitalize())
    assert "main user folder" in refused(r'file.rename "~\OneDrive" "Old"')


def test_a_text_file_does_not_become_a_program(home):
    (home / "Desktop" / "a.txt").write_text("x")
    assert "won't make" in refused(r'file.rename "Desktop\a.txt" "a.bat"')
    assert "won't make" in refused(r'file.write "Desktop\b.hta" "x"')


def test_a_name_can_change_only_its_case_and_dots_are_no_name(home):
    (home / "Desktop" / "a.txt").write_text("x")
    files.run(r'file.rename "Desktop\a.txt" "A.txt"')
    assert [p.name for p in (home / "Desktop").iterdir()] == ["A.txt"]
    assert "plain new name" in refused(r'file.rename "Desktop\A.txt" "."')


def test_paths_in_written_text_survive(home):
    files.run(r'file.write "Desktop\n.txt" "C:\\new and C:\\temp\nline 2"')
    assert (Path(home) / "Desktop" / "n.txt").read_text() == "C:\\new and C:\\temp\nline 2"


def test_an_answer_needs_its_whole_numbers_on_the_page():
    page = ["The laptop costs $1,299.00, weighs 1.24 kg and lasts 18 hours."]
    assert _answer_in_read("How much is the laptop?", "It costs $1,299", page)
    assert not _answer_in_read("How much is the laptop?", "It costs $500", page)
    assert not _answer_in_read("How heavy is it?", "It weighs 9 kg", page)
    assert not _answer_in_read("Which laptop is it? Download the PDF", "Downloaded, 18 hours", page)


def test_a_bare_done_is_not_shown_to_the_final_check():
    """125 x 8 = 1,000 was on screen, and the check refused it because the summary only said "Done."."""
    import asyncio
    from types import SimpleNamespace as N

    from freefall.live import agent

    cls = next(c for c in vars(agent).values() if isinstance(c, type) and "_screen_shows_done" in vars(c))
    asked = []

    class Decider:
        async def decide(self, questions, images=()):
            asked.append(questions[0].instructions)
            return [N(probability=1.0)]

    frame = N(t=9.0, seq=2, jpeg=b"", meta={"settled": True})
    session = N(ring=N(newest=lambda: frame), capabilities=("settled",), clock=N(now=lambda: 10.0), state={})
    me = N(s=session, last_act_t=5.0, decider=Decider(), request_text="multiply 125 by 8", metrics=N(decisions=0))
    for summary in ("Done.", "", "125 times 8 is 1,000."):
        assert asyncio.run(cls._screen_shows_done(me, summary)) == 1.0
    assert "'Done.'" not in asked[0] and "Judge the screen itself" in asked[0] and asked[0] == asked[1]
    assert "125 times 8 is 1,000." in asked[2]


def test_a_doubt_from_an_old_picture_is_looked_at_again():
    """The files were sorted, but the picture was from before the folder window was drawn (2026-12-23)."""
    import asyncio
    from types import SimpleNamespace as N

    from freefall.live import agent

    cls = next(c for c in vars(agent).values() if isinstance(c, type) and "_screen_shows_done" in vars(c))
    old, new = (N(t=9.0, seq=i, jpeg=j, meta={"settled": True}) for i, j in ((1, b"loose files"), (2, b"four folders")))

    def look(frames, says):
        looked = []

        class Decider:
            async def decide(self, questions, images=()):
                looked.append(images[-1].jpeg)
                return [N(probability=says[images[-1].jpeg])]

        ring = N(newest=lambda: frames.pop(0) if len(frames) > 1 else frames[0])
        me = N(s=N(ring=ring, capabilities=("settled",), clock=N(now=lambda: 10.0), state={}), last_act_t=5.0,
               decider=Decider(), request_text="sort this folder", metrics=N(decisions=0))
        return asyncio.run(cls._screen_shows_done(me, "Done.")), looked

    says = {old.jpeg: 0.0, new.jpeg: 0.9}
    assert look([old, new], says) == (0.9, [old.jpeg, new.jpeg])
    assert look([old, old], says) == (0.0, [old.jpeg])  # nothing changed: the doubt stands, at no extra cost
    assert look([new, old], says) == (0.9, [new.jpeg])
    assert look([old, new], {old.jpeg: 0.0, new.jpeg: 0.1}) == (0.1, [old.jpeg, new.jpeg])


def test_the_planner_knows_todays_date():
    import time

    from freefall.live.owl_plan import today

    assert time.strftime("%Y-%m-%d") in today() and time.strftime("%A") in today()
