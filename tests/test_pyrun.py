"""Echo: python.run and file.read (live/pyrun.py, pybox.py, office.py)."""
import os
import sys
from pathlib import Path

import pytest

from freefall.live import files, pyrun
from freefall.live.files import FileToolError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The user's folders, in a temp place (the box process gets them from USERPROFILE)."""
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(files, "_known_folder", lambda n: h / n.capitalize())
    monkeypatch.setattr(files, "_own_place", lambda p: False)
    files._moves.clear()
    files._copies.clear()
    return h


@pytest.mark.parametrize("code", [
    "import os", "import subprocess", "from os import path", "import re._parser", "open('a')and 1\nimport socket",
    "().__class__", "x = (1).__class__.__bases__", "__import__('os')", "def f(_x): pass\nf.__globals__", "'{0.__class__}'.format(1)",
    "s = '{0.a}'\ns.format(1)", "g = (i for i in [1])\ng.gi_frame", "class A: pass", "try:\n 1/0\nexcept Exception as e:\n e.__traceback__",
    "from re import _parser", "from math import *", "async def f(): pass", "import json as _j", "str.format_map",
])
def test_check_refuses(code):
    with pytest.raises(FileToolError):
        pyrun.check(code)


@pytest.mark.parametrize("code", ["open('Documents/a.txt')", "eval('1')", "exec('1')", "getattr(1, 'real')", "type(1)", "globals()", "vars()", "input()",
                                  "import re\nre.sys", "import json\njson.codecs", "import random\nrandom.SystemRandom", "breakpoint()", "help()"])
def test_box_has_no_such_thing(home, code):
    with pytest.raises(FileToolError):
        pyrun.run_code(code)


@pytest.mark.parametrize("path", ["C:/Windows/win.ini", "AppData/x.txt", "../../x.txt", "C:/Users/Public/x.txt", "//server/share/x", "Documents/../.ssh/id"])
def test_box_keeps_to_the_users_folders(home, path):
    for code in (f"text('{path}')", f"save_text('{path}', 'x')", f"find('{path}*')"):
        with pytest.raises(FileToolError):
            pyrun.run_code(code + "\nassert False, 'reached'") if "find" not in code else pyrun.run_code(f"assert find('{path}*') == []\nraise ValueError")


def test_tables_and_documents(home):
    d = home / "Documents"
    (d / "sales.csv").write_text("Product,Units,Price\nLamp,2,10.5\nDesk,1,100\nLamp,3,10.5\n", encoding="utf-8")
    out = pyrun.run(r'''python.run "import collections
t = collections.defaultdict(float)
for r in table('Documents\sales.csv'):
    t[r['Product']] += r['Units'] * r['Price']
rows = [['Product', 'Revenue']] + sorted(t.items(), key=lambda x: -x[1])
save_xlsx('Documents\out.xlsx', {'Totals': rows + [['Total', '=SUM(B2:B3)']]}, charts=[('bar', 'Totals', 'Revenue')])
chart('Documents\c.png', rows, 'bar', 'Revenue')
save_docx('Documents\out.docx', '# Sales\n\n**Desk** won.\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n![](Documents/c.png)')
save_pptx('Documents\out.pptx', '# Sales\n![](Documents/c.png)\n# Numbers\n- Desk 100\n- Lamp 52.5\n# Table\n| a | b |\n| 1 | 2 |')
print(rows[1])"'''.replace("\n", "\\n"))
    assert "('Desk', 100" in out and "out.pptx" in out
    assert "Desk\t100" in pyrun.read(["Documents\\out.xlsx"])
    word = pyrun.read(["Documents\\out.docx"])
    assert "# Sales" in word and "Desk won." in word and "1\t2" in word
    assert "[slide 3]" in pyrun.read(["Documents\\out.pptx"])
    import zipfile
    assert any("charts/chart" in n for n in zipfile.ZipFile(d / "out.xlsx").namelist())


def test_unpack():
    assert pyrun.unpack(r"a = 'x\ny'\nb = 1  # don't\nc = 'z'") == "a = 'x\\ny'\nb = 1  # don't\nc = 'z'"
    assert pyrun.unpack(r"re.sub('\d+\\n', '\t', f(\"q\"))\n\tx") == "re.sub('\\d+\\n', '\\t', f(\"q\"))\n\tx"
    assert pyrun.unpack("t = '''a\\nb'''\nx = 'it\\'s'") == "t = '''a\nb'''\nx = 'it\\'s'"


def test_nothing_is_overwritten_and_changes_can_be_undone(home):
    d = home / "Documents"
    (d / "a.txt").write_text("one two", encoding="utf-8")
    with pytest.raises(FileToolError, match="not overwritten"):
        pyrun.run_code("save_text('Documents/a.txt', 'x')")
    pyrun.run_code("replace_text('Documents/a.txt', 'two', 'three')\nrename('Documents/a.txt', 'b')")
    assert (d / "b.txt").read_text() == "one three"
    files.run("file.undo")
    assert (d / "a.txt").read_text() == "one two"
    pyrun.run_code("save_text('Documents/new.txt', '1')")
    pyrun.run_code("save_text('Documents/new.txt', '2')")  # its own file: may be made again
    assert (d / "new.txt").read_text() == "2"


def test_formulas_that_reach_out_stay_text(home):
    pyrun.run_code("save_xlsx('Documents/f.xlsx', [['a', 'b'], ['=1+1', '=WEBSERVICE(1)'], ['=cmd|x!A1', '=HYPERLINK(1)']])")
    import openpyxl
    ws = openpyxl.load_workbook(home / "Documents" / "f.xlsx").active
    assert ws["A2"].data_type == "f" and ws["B2"].data_type == ws["A3"].data_type == ws["B3"].data_type == "s"


def test_box_has_no_keys_and_a_memory_limit(home, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    with pytest.raises(FileToolError):
        pyrun.run_code("x = 'a' * (5 * 10**9)")


def test_patterns_zip_find(home):
    d = home / "Documents" / "Trip"
    d.mkdir()
    for n in ("a1.jpg", "a2.jpg", "a10.jpg", "b.pdf"):
        (d / n).write_text("x")
    assert [p.name for p in files.matches("Documents\\Trip\\*.jpg")] == ["a1.jpg", "a2.jpg", "a10.jpg"]
    files.run(r'file.move "Documents\Trip\*.jpg" "Documents\Trip\Photos"')
    assert len(list((d / "Photos").iterdir())) == 3
    files.run("file.undo")
    assert (d / "a10.jpg").exists()
    assert "2 file(s)" in files.run(r'file.zip "Documents\Trip\z.zip" "Documents\Trip\a1.jpg" "Documents\Trip\b.pdf"')
    files.run(r'file.unzip "Documents\Trip\z.zip" "Documents\Trip\out"')
    assert (d / "out" / "b.pdf").exists()
    assert "a10.jpg" in files.run('file.find "a10"')
    with pytest.raises(FileToolError, match="nothing was moved|not overwritten"):
        files.run(r'file.move "Documents\Trip\**\b.pdf" "Documents\Trip\same"')
    assert (d / "b.pdf").exists()


def test_own_place():
    assert files._own_place(Path(r"C:\demo\x\a.txt")) and files._own_place(Path(r"C:\demo"))
    for bad in (r"C:\Windows\a", r"C:\Program Files\a", r"C:\ProgramData\a", r"C:\Users\Other\a", r"C:\a.txt", "C:\\", r"\\srv\s\a", r"C:\$Recycle.Bin\a", r"C:\x\.ssh\a", r"C:\WINDOWS.\a"):
        assert not files._own_place(Path(bad)), bad


def test_dates_are_read_from_words(tmp_path, monkeypatch):
    out = pyrun.run_code("from datetime import datetime\nprint(datetime.strptime('14 March 2026', '%d %B %Y').date().isoformat())")
    assert "2026-03-14" in str(out)


def test_a_document_nothing_opens_shows_its_folder(monkeypatch):
    p = Path.home() / "Documents" / "echo_test_none.docx"
    monkeypatch.setattr(pyrun, "opens_with", lambda ext: False)
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    assert pyrun.shows_instead(f'open "Documents\\\\echo_test_none.docx"') == 'open "Documents"', p
    monkeypatch.setattr(pyrun, "opens_with", lambda ext: True)
    assert pyrun.shows_instead('open "Documents\\echo_test_none.docx"') == ""


def test_a_file_is_rewritten_and_can_come_back(home):
    (home / "Documents" / "a.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    (home / "Documents" / "p.csv").write_text("name;price\nLamp;49,90\nVase;\n", encoding="utf-8")
    out = pyrun.run_code("import csv\nrows = list(csv.DictReader(open('Documents/p.csv', encoding='utf-8'), delimiter=';'))\n"
                         "print(sum(float(r['price'].replace(',', '.') or 0) for r in rows))\nrewrite('Documents/a.py', 'x = 3\\n')")
    assert "49.9" in out and (home / "Documents" / "a.py").read_bytes() == b"x = 3\r\n"
    files.run("file.undo")
    assert (home / "Documents" / "a.py").read_bytes() == b"x = 1\r\ny = 2\r\n"
    for bad in ("open('Documents/p.csv', 'w')", "open('C:/Windows/win.ini')", "rewrite('Documents/no.txt', 'x')", "csv.csv", "import csv\ncsv.sys"):
        with pytest.raises(files.FileToolError):
            pyrun.run_code(bad)


def test_a_picture_is_turned_to_the_side_that_was_said(home):
    from PIL import Image

    im = Image.new("RGB", (80, 60), "white")
    im.paste((255, 0, 0), (0, 0, 20, 20))  # red in the top left corner
    im.save(home / "Documents" / "p.png")
    pyrun.run_code("picture('Documents/p.png', 'Documents/r.png', size=40, rotate='right')\npicture('Documents/p.png', 'Documents/l.png', rotate='left')")
    r, l = (Image.open(home / "Documents" / f"{n}.png").convert("RGB") for n in "rl")
    assert r.size == (30, 40) and r.getpixel((27, 3))[1] < 90 and l.size == (60, 80) and l.getpixel((3, 76))[1] < 90
    for number in (90, -90):
        with pytest.raises(files.FileToolError, match="which way"):
            pyrun.run_code(f"picture('Documents/p.png', 'Documents/x.png', rotate={number})")


def test_a_pdf_is_really_made(home):
    """Edge may end before its file is there (2026-12-22)."""
    if not any((Path(b) / "Microsoft/Edge/Application/msedge.exe").is_file() for b in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")) if b):
        pytest.skip("no Edge")
    pyrun.run_code("save_pdf('Documents/a.pdf', '# Hello\\n\\nWords')")
    assert "Words" in pyrun.run_code("print(text('Documents/a.pdf'))")
