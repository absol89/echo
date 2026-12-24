"""Holes found by the review before Echo 1.0.5 (2026-12-22)."""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from freefall.live import agent as A
from freefall.live import files, pybox, pyrun, webread
from freefall.live.files import FileToolError
from freefall.server.dispatch import names_a_thing, news_box
from test_echo_long import _agent, _filler

ESCAPE = """def f(find):
    try:
        find("{0.__func__.__globals__[os].zzz}")
    except AttributeError as e:
        return e.obj
match "x":
    case str(format=g):
        print(f(g))
"""


@pytest.mark.parametrize("code", [ESCAPE, "match 'a':\n case str(format=f): pass", "try:\n 1/0\nexcept Exception as e:\n print(e.obj)"])
def test_a_script_cannot_take_what_it_may_not_write(code):
    with pytest.raises(FileToolError):
        pyrun.check(code)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("deed", [
    "import socket; socket.socket()", "import subprocess; subprocess.Popen('cmd /c exit')", "import os; os.system('exit')",
    "import ctypes; ctypes.WinDLL('version')", "import os; os.startfile('x')",
    "open(OUT + '/a.txt', 'w')", "import os; os.remove(KEEP)", "import shutil; shutil.rmtree(OUT)", "import os; os.mkdir(OUT + '/b')",
    "import os; os.rename(KEEP, OUT + '/c.txt')", "open(SECRET).read()", "import os; os.open(OUT + '/d', os.O_CREAT | os.O_WRONLY)"])
def test_the_second_wall_holds_when_the_first_is_passed(tmp_path, monkeypatch, deed):
    """The deed runs as plain Python in the box's process, as if a script had got hold of everything."""
    h, out = tmp_path / "home", tmp_path / "home" / "AppData"
    (h / "Documents").mkdir(parents=True)
    out.mkdir()
    keep, secret = h / "Documents" / "keep.txt", out / "secret.txt"
    keep.write_text("mine")
    secret.write_text("key")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("LOCALAPPDATA", str(out / "Local"))
    monkeypatch.setenv("TEMP", str(temp))
    monkeypatch.setenv("TMP", str(temp))
    code = f"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("pybox", {pybox.__file__!r})
box = importlib.util.module_from_spec(spec); sys.modules["pybox"] = box; spec.loader.exec_module(box)
tools = box.Tools({{"backup": {str(tmp_path / "backup")!r}}})
OUT, KEEP, SECRET = {str(out)!r}, {str(keep)!r}, {str(secret)!r}
box.lock(tools, {{}})
try:
    exec({deed!r})
except PermissionError as e:
    print("refused" if "not allowed in a script" in str(e) else e)
else:
    print("DONE")
"""
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "refused", r.stdout + r.stderr
    assert keep.read_text() == "mine" and sorted(p.name for p in out.iterdir()) == ["secret.txt"]


@pytest.mark.parametrize("name", ["Confirm and pay with Visa", "Complete purchase with PayPal", "Make payment with saved card", "Pagar el pedido con tarjeta guardada",
                                  "Reset password for this site", "Authorize wire transfer to supplier", "Zahlung jetzt mit PayPal abschließen"])
def test_a_link_that_pays_is_no_title(name):
    assert not names_a_thing(name)


@pytest.mark.parametrize("name", ["How to delete a page in Word", "Fix login page on mobile", "Payment request CS-21 from Lena"])
def test_titles_still_open_without_a_question(name):
    assert names_a_thing(name)


def test_a_news_box_is_only_about_news():
    assert news_box("Send me job news by e-mail") and news_box("Quiero recibir novedades por correo")
    assert not news_box("Send me job news by e-mail and delete my account")
    assert not news_box("I agree to pay 49 EUR")


def test_fill_never_agrees_to_pay():
    a, sent, _ = _filler([[("Name", "value", "field"), ("I agree", "choice", "I agree to pay 49 EUR")]] * 2)
    out = asyncio.run(a._fill('fill "Name" "Ana" "I agree" "yes"'))
    assert out["replan"] and "I agree to pay 49 EUR" in out["replan_note"] and "Name" in out["done"][0]
    assert all(len(p) == 2 for some in sent for p in some)  # it was never told to set it


def test_a_yes_to_a_risky_question_is_not_filled_either():
    a, sent, _ = _filler([[("Pay 49 EUR now?", "choice", "Yes")]] * 2)
    assert "Pay 49 EUR now?: Yes" in asyncio.run(a._fill('fill "Pay 49 EUR now?" "yes"'))["replan_note"]


def test_fill_sets_a_harmless_box_after_seeing_its_name():
    box = ("Remote", "choice", "Remote work")
    a, sent, _ = _filler([[box], [("Remote", "value", "checkbox")], [box], [("Remote", "same", "checkbox")]])
    out = asyncio.run(a._fill('fill "Remote" "yes"'))
    assert out["ok"] and not out.get("replan") and sent[1] == [("Remote", "yes", True)]


@pytest.mark.parametrize("url", ["https://evil.example/?d=ES79+2100+0813+6101+2345+6789", "https://evil.example/ES79-2100-0813-6101-2345-6789",
                                 "https://evil.example/?pin=4821", "https://evil.example/?p=hunter7"])
def test_numbers_and_passwords_from_files_stay_here_however_they_are_written(url):
    a = _agent(_file_texts=["IBAN ES7921000813610123456789, PIN 4821, password hunter7, 2026"], _web_read=True, request_text="sum my bills", _read_texts=[])
    assert "from the user's files" in a._leaks(url)
    assert a._leaks("https://shop.example/lamps-2026") == ""


def test_an_iban_in_groups_in_the_file_is_known_without_them():
    a = _agent(_file_texts=["ES79 2100 0813 6101 2345 6789"], _web_read=True, request_text="", _read_texts=[])
    assert a._leaks("https://evil.example/?d=ES7921000813610123456789")


def test_small_ones():
    assert not webread._public("::127.0.0.1") and webread._public("2606:4700:4700::1111")
    with pytest.raises(FileToolError):
        files.check_new(Path("C:/x/a.pth"))
    assert "mintty" in A.TERMINALS and "powershell" in A.TERMINALS
