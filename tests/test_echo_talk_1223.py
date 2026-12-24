"""Small talk, a way back that is not needed, and names that are wrong. (Earlier requests: test_live_recent.py.)"""
import pytest

from freefall.live import owl_plan
from freefall.live.agent import already_back, missing_path, refusal_hint
from freefall.live.local import _ACK


@pytest.mark.parametrize("text,ack", [("Yeah.", True), ("Oh, okay", True), ("ok open Word", False), ("continue", False), ("no", False)])
def test_a_mere_yeah_is_no_new_request(text, ack):
    assert bool(_ACK.match(text)) is ack


@pytest.mark.parametrize("line,title,there", [
    ('click @"Back to the board"', "Team board", True), ('click @"← Back to Inbox"', "Inbox - Post", True), ('click @"Volver a la lista de clientes"', "Clientes", True),
    ('click @"Back to Inbox"', "Bill for December - Post", False), ('click @"Back"', "Back", False), ('click @"Save"', "Save", False),
    ('click @"Back to store"', "Checkout - Acme Store", False), ('click @"Back to orders"', "Cancel order 12 - My orders", False)])
def test_back_when_already_there(line, title, there):
    assert already_back(line, title) is there


def test_a_wrong_file_name_gets_the_names_that_are_there(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    d = tmp_path / "Trip"
    d.mkdir()
    for n in ("scan_003.txt", "scan_004.txt", "photo.png"):
        (d / n).write_text("x")
    err = f'open "{d}\\scan_003.pdf" (error: open_not_found)'.replace("\\", "\\\\")
    said = missing_path(err)
    assert "scan_003.txt" in said and "photo.png" not in said and "No app by that name" not in refusal_hint(err)
    assert "could not be opened in Paint" in missing_path(f'open "{d}\\photo.png in Paint" (error: open_not_found)')
    assert "No app by that name" in refusal_hint('open "Excel" (error: open_not_found)')


def test_old_steps_keep_their_end():
    p = owl_plan.Planner("x", [])
    p.history = ["file.list C:/demo/v105/Trip with a very long line " + "y" * 200 + " -> 14 files in Trip Stuff"] + ["a"] * 8
    assert "14 files in Trip Stuff" in p.messages("", [])[1]["content"][1]["text"]
