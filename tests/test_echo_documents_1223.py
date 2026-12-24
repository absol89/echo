"""Slides and folders brought up to date, and a day that does not fit its date (the long tasks of 2026-12-23)."""
from datetime import date

import pytest

from freefall.live import office, pybox
from freefall.live.dates import wrong_weekday
from freefall.live.owl_plan import Planner


@pytest.fixture
def tools(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    t = pybox.Tools({"backup": str(tmp_path / "old")})
    monkeypatch.setattr(t, "_in", lambda p: home / "Documents" / p)
    monkeypatch.setattr(t, "_path", lambda p: home / "Documents" / p)
    monkeypatch.setattr(t.files, "check_move", lambda *a: None)
    return t, home / "Documents"


def words(p):
    import pptx

    return [[q.text for sh in s.shapes if sh.has_text_frame for q in sh.text_frame.paragraphs if q.text] for s in pptx.Presentation(str(p)).slides]


def test_a_deck_is_changed_and_keeps_its_look(tools):
    import pptx
    from pptx.util import Pt

    t, docs = tools
    office.save_pptx(docs / "deck.pptx", "# One\nfirst line\nsecond line\n# Two\n- a\n- b\n# Three\nend", None)
    assert words(docs / "deck.pptx") == [["One", "first line", "second line"], ["Two", "a", "b"], ["Three", "end"]]  # each line its own
    d = pptx.Presentation(str(docs / "deck.pptx"))
    q = d.slides[1].placeholders[1].text_frame.paragraphs[1]
    q.runs[0].font.size = Pt(33)
    d.save(str(docs / "deck.pptx"))
    t.edit_slides("deck.pptx", order=[3, 2], add={2: "c"})
    assert t.replace_text("deck.pptx", {"end": "The end", "Two": "Number two"}) is not False
    assert words(docs / "deck.pptx") == [["Three", "The end"], ["Number two", "a", "b", "c"]]
    paras = pptx.Presentation(str(docs / "deck.pptx")).slides[1].placeholders[1].text_frame.paragraphs
    assert paras[2].runs[0].font.size == Pt(33)
    assert t.changed[0][0].endswith("deck.pptx")  # the old one is kept
    with pytest.raises(Exception, match="no slide 7"):
        t.edit_slides("deck.pptx", order=[7])
    with pytest.raises(Exception, match="twice"):
        t.edit_slides("deck.pptx", order=[1, 1])


class R:
    def __init__(self, text):
        self.text = text


@pytest.mark.parametrize("runs,old,new,want,n", [
    (["on the 2", "1st of ", "May"], "21st", "28th", ["on the 28th", " of ", "May"], 1),
    (["a b a"], "a", "aa", ["aa b aa"], 2),
    (["ab", "cab", "c"], "abc", "x", ["x", "x", ""], 2),
    (["nothing"], "z", "y", ["nothing"], 0),
])
def test_words_spread_over_runs(runs, old, new, want, n):
    rs = [R(x) for x in runs]
    assert office.swap(rs, old, new) == n and [r.text for r in rs] == want


def test_an_older_file_is_replaced_and_kept(tools):
    t, docs = tools
    for d, v in (("a", "new"), ("b", "old")):
        (docs / d).mkdir()
        (docs / d / "x.txt").write_text(v)
    t.copy("a/x.txt", "b", replace=True)
    assert (docs / "b" / "x.txt").read_text() == "new" and [p.name for p in (docs / "b").iterdir()] == ["x.txt"]
    from pathlib import Path
    assert Path(t.changed[0][1]).read_text() == "old"
    with pytest.raises(Exception, match="over itself"):
        t.copy("a/x.txt", "a", replace=True)


NOW = date(2026, 12, 23)


@pytest.mark.parametrize("text,want", [
    ("dinner on Thursday 12 March 2027 at 8 pm", "12 March 2027 is a Friday, not a Thursday"),
    ("dinner on Friday 12 March 2027", ""),
    ("Friday, March 12th, 2027", ""),
    ("Monday, March 12, 2027", "12 March 2027 is a Friday, not a Monday"),
    ("el jueves 12 de marzo de 2027", "12 March 2027 is a Friday, not a Thursday"),
    ("el miércoles, 23 de diciembre", ""),
    ("the bill of Saturday 14 March", ""),  # it was one this year
    ("Tuesday the 25th of December", "25 December 2026 is a Friday, not a Tuesday"),
    ("Thursday at 8, 12 people", ""), ("", ""), ("Saturday 31 February 2027", ""),
])
def test_a_day_that_does_not_fit_its_date(text, want):
    assert wrong_weekday(text, NOW) == want


def test_the_planner_is_told():
    p = Planner("Invite them for Thursday 12 March 2027")
    assert p.goal and wrong_weekday(p.goal)


def test_short_lines_stay_lines_in_a_letter():
    assert office.blocks("Ana Ruiz\nCalle Mayor 5\n\nDear Ana") == [("p", "Ana Ruiz\nCalle Mayor 5"), ("p", "Dear Ana")]
    long = "This sentence was wrapped by the one who wrote it, somewhere behind here"
    assert office.blocks(long + "\nand goes on.") == [("p", long + " and goes on.")]


def test_words_glued_while_joining_are_not_saved(tools):
    t, docs = tools
    for n in (1, 2):
        (docs / f"{n}.txt").write_text(f"Chapter {n}\n\nThis is the text of chapter {n}. A note book.", encoding="utf-8")
    parts = [t.text(f"{n}.txt").split("This is the text") for n in (1, 2)]
    with pytest.raises(Exception, match="textof"):
        t.save_docx("book.docx", "\n".join("# " + a.strip() + "\nThis is the text" + b.strip() for a, b in parts))
    assert not (docs / "book.docx").exists()
    t.save_docx("book.docx", "\n".join("# " + a.strip() + "\nThis is the text" + b for a, b in parts) + "\nMy notebook")
    assert (docs / "book.docx").exists()
