"""Echo: `scroll down until "May 2026"`: one line for a long list, also one that loads more only at its end; and a row that is
plainly on the screen while a browser's find bar has the keyboard (2026-12-23: 35 looks for the one, eight refusals for the other)."""

import asyncio
import subprocess
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live import agent as agent_module
from freefall.live import inpicture, owl_plan, pageact, pagetext, seek
from freefall.live.agent import LiveAgent
from freefall.live.local import LocalLiveBackend
from freefall.live.resolve import Resolver
from freefall.providers import local_planner, local_prompt
from freefall.types import Frame

W, H, ROW, TOP, SHOWN = 640, 360, 20, 60, 12
META = {"settled": True, "display": 1, "scale": 0.5, "window": "77:5:1:[0, 0, 1280, 720]"}
MONTHS = ["Dec 2026", "Nov 2026", "Oct 2026", "Sep 2026", "Aug 2026", "Jul 2026", "Jun 2026", "May 2026", "Apr 2026"]
LOST = [(f"26-{420 - i:04}", f"{28 - i % 28} {MONTHS[i // 28]}", "Umbrella, blue" if i % 10 == 9 else "Watch") for i in range(len(MONTHS) * 28)]


class Pc:
    """A list in a window. `loaded`: so many rows are there, `per` more come `late` looks after its end was reached. A turn of the wheel
    never goes further than what the list shows, as in Chrome."""

    def __init__(self, rows=LOST, loaded=None, per=40, late=2, sign="Loading more rows...", empty=0, named=True):
        self.rows, self.loaded, self.per, self.late, self.sign = rows, loaded or len(rows), per, late, sign
        self.top = self.wait = self.looks = 0
        self.sent, self.empty, self.blank, self.named, self.after = [], empty, 0, named, None
        self.ring = FrameRing()
        self.push()
        self.s = SimpleNamespace(
            ring=self.ring, clock=SessionClock(), state={"front_program": "app.exe", "front_title": "Found things"}, capabilities={"settled"},
            cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"), emit=self.emit, held=set(),
            displays={1: {"origin": [0, 0], "width_pt": 1280, "height_pt": 720}}, live_turn=lambda: nullcontext(True), live_act=self.live_act)
        self.agent = LiveAgent(self.s, LocalLiveBackend("owl"), Resolver(self.ax_query, None, self.ring.newest, ring=self.ring), None)

    async def emit(self, *a, **k):
        pass

    @property
    def last_top(self):
        return max(0, self.loaded - SHOWN)

    def push(self):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        for k in range(SHOWN):  # every row looks different
            d.rectangle((20, TOP + k * ROW + 3, 40 + (self.top + k) * 37 % 400, TOP + k * ROW + 15), fill="black")
        buf = BytesIO()
        im.save(buf, "JPEG")
        self.ring.push(Frame(buf.getvalue(), W, H, self.ring.seq + 1.0, meta=dict(META)))

    async def live_act(self, todo):
        if hasattr(todo, "check") and (problem := await todo.check()):
            return [problem]
        self.sent.append(todo[0])
        dy = int(todo[0].split()[-1])
        was, n = self.top, max(-SHOWN, min(SHOWN, dy // 60))
        self.top = max(0, min(self.last_top, self.top + n))
        if self.top != was:
            self.blank = self.empty
        elif dy > 0 and self.loaded < len(self.rows) and not self.wait:
            self.wait = self.late
        self.push()
        if self.after:
            self.after(self)
        return [f"{todo[0]} (ok)"]

    async def ax_query(self):
        self.looks += 1
        if self.wait:
            self.wait -= 1
            if not self.wait:
                self.loaded = min(len(self.rows), self.loaded + self.per)
        out = [{"role": "document", "title": "Found things", "x": 0, "y": 40, "w": W, "h": 320}, {"role": "text", "title": "Found on", "x": 100, "y": 42, "w": 60, "h": 14}]
        filled, self.blank = not self.blank, max(0, self.blank - 1)
        for k, (no, day, what) in enumerate(self.rows[self.top:min(self.loaded, self.top + SHOWN)]):
            y = TOP + k * ROW
            if filled:
                out += [{"role": "text", "title": t, "x": x, "y": y + 3, "w": 60, "h": 14} for t, x in ((no, 20), (day, 100), (what, 200)) if self.named]
        if self.sign and self.wait and self.top == self.last_top:
            out.append({"role": "text", "title": self.sign, "x": 100, "y": TOP + SHOWN * ROW + 2, "w": 100, "h": 14})
        return out

    def run(self, *lines):
        return asyncio.run(self.agent._run_lines_in_turn(list(lines)))

    @property
    def on_screen(self):
        return self.rows[self.top:self.top + SHOWN]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(seek, "PAUSE_S", 0.02)
    monkeypatch.setattr(seek, "REST_S", 0.3)
    monkeypatch.setattr(seek, "LOADING_S", 1.0)
    monkeypatch.setattr(seek, "ROWS_S", 0.5)


# ------------------------------------------------------------------ one line for a long list

def test_one_line_goes_on_until_the_words_show_and_leaves_them_on_the_screen():
    pc = Pc()
    out = pc.run('scroll down until "May 2026"')
    assert out["ok"] and '"May 2026" is on the screen now: "26-' in out["replan_note"] and "28 May 2026" in out["replan_note"]
    assert any("May 2026" in day for _, day, _ in pc.on_screen) and len(pc.sent) > 10 and pc.agent._uncertain_input is None
    assert agent_module.line_ran(out["done"][0]) and "dead" not in out


def test_the_list_of_a_named_item_is_scrolled_when_that_item_is_long_gone():
    pc = Pc()
    out = pc.run('scroll @"26-0418" down until "Jul 2026"')
    assert "is on the screen now" in out["replan_note"]
    assert {ln.split()[1] for ln in pc.sent} == {"50"}, "always over the same list"


def test_rows_that_load_only_at_the_end_are_waited_for():
    for sign in ("Loading more rows...", ""):  # it says so, or it does not
        pc = Pc(loaded=30, sign=sign)
        out = pc.run('scroll down until "Oct 2026"')
        assert "is on the screen now" in out["replan_note"], sign
        assert pc.loaded > 60 and any("Oct 2026" in day for _, day, _ in pc.on_screen)


def test_the_end_is_told_and_where_it_is():
    pc = Pc(rows=LOST[:60])
    out = pc.run('scroll down until "May 2026"')
    assert "this is the end" in out["replan_note"] and LOST[59][0] in out["replan_note"] and out["replan"]
    assert "the end is reached" in out["done"][0] and agent_module.line_ran(out["done"][0]) and "dead" not in out


def test_still_loading_is_not_the_end():
    pc = Pc(rows=LOST, loaded=30, late=10 ** 6)
    out = pc.run('scroll down until "May 2026"')
    assert "still loading" in out["done"][0] and "Loading more rows" in out["replan_note"] and "this is the end" not in out["replan_note"]


def test_a_bar_that_stood_there_all_the_time_is_no_sign_of_loading():
    pc = Pc(rows=LOST[:60])
    rows = pc.ax_query

    async def with_bar():
        return [*await rows(), {"role": "progressbar", "title": "Storage used", "x": 500, "y": 20, "w": 60, "h": 8}]

    pc.agent.resolver.ax_query = with_bar
    out = pc.run('scroll down until "May 2026"')
    assert "this is the end" in out["replan_note"] and "loading" not in out["done"][0]


def test_the_time_is_a_limit_and_a_second_line_goes_on_from_there():
    pc = Pc()
    first = pc.run('scroll down until "May 2026" 1')
    assert "did not show in" in first["replan_note"] and "last line on the screen now" in first["replan_note"] and 0 < pc.top
    at = pc.top
    assert "is on the screen now" in pc.run('scroll down until "May 2026"')["replan_note"] and pc.top > at


def test_up_and_one_of_several_words():
    pc = Pc()
    pc.top = 200
    pc.push()
    out = pc.run('scroll up until "Sep 2026 | Oct 2026"')
    assert "Sep 2026" in out["replan_note"] and any("Sep 2026" in d for _, d, _ in pc.on_screen) and pc.sent[0].endswith("-1200")


def test_what_is_there_already_is_told_and_the_same_line_again_finds_the_next():
    pc = Pc()
    out = pc.run('scroll down until "Umbrella, blue"')
    assert "on the screen already" in out["replan_note"] and not pc.sent and "26-0411" in out["replan_note"]
    out = pc.run('scroll down until "Umbrella, blue"')
    assert "26-0401" in out["replan_note"] and "26-0411" not in out["replan_note"] and pc.sent


def test_the_only_one_is_not_said_to_be_missing_and_another_task_finds_it_again():
    pc = Pc(rows=[(a, b, "Lantern" if k == 4 else "Watch") for k, (a, b, _) in enumerate(LOST[:60])])
    assert "on the screen already" in pc.run('scroll down until "Lantern"')["replan_note"]
    out = pc.run('scroll down until "Lantern"')
    assert "is not there" not in out["replan_note"] and "26-0416" in out["replan_note"] and "No other one is there: this is the end" in out["replan_note"]
    pc.top = 0
    pc.push()
    pc.agent.open_job(new_request=True)
    n = len(pc.sent)
    assert "on the screen already" in pc.run('scroll down until "Lantern"')["replan_note"] and len(pc.sent) == n


def test_no_row_goes_by_unseen():
    """A turn of the wheel that leaves nothing of what stood there may have passed something."""
    for i in range(12, 60, 5):
        rows = [(a, b, "Lantern" if k == i else "Watch") for k, (a, b, _) in enumerate(LOST[:80])]
        pc = Pc(rows=rows)
        assert "is on the screen now" in pc.run('scroll down until "Lantern"')["replan_note"], i


def test_rows_that_are_not_filled_in_yet_are_waited_for():
    rows = [(a, b, "Lantern" if k == 40 else "Watch") for k, (a, b, _) in enumerate(LOST[:120])]
    pc = Pc(rows=rows, empty=3)
    assert "is on the screen now" in pc.run('scroll down until "Lantern"')["replan_note"] and pc.top < 60


def test_the_user_stops_it_at_once():
    pc = Pc()
    pc.after = lambda pc: len(pc.sent) == 3 and pc.agent.steer_notes.append("wait, the other list")
    out = pc.run('scroll down until "May 2026"')
    assert len(pc.sent) == 3 and "is on the screen" not in str(out)


def test_another_window_in_front_stops_it():
    pc = Pc()

    def other(pc):
        if len(pc.sent) == 3:
            pc.s.state["front_program"] = "mail.exe"

    pc.after = other
    out = pc.run('scroll down until "May 2026"')
    assert len(pc.sent) == 3 and "another window" in out["replan_note"]


def test_what_the_client_refuses_ends_it():
    pc = Pc()

    async def refused(todo):
        pc.sent.append(todo[0])
        return [f"{todo[0]} (stopped: the user moved the mouse)"]

    pc.s.live_act = refused
    out = pc.run('scroll down until "May 2026"')
    assert not out["ok"] and len(pc.sent) == 1


def test_lines_after_it_run_only_when_it_was_found(monkeypatch):
    ran = []

    async def wait_for(self, line):
        ran.append(line)
        return f"{line} -> yes, after 0.0 s"

    monkeypatch.setattr(LiveAgent, "_wait_for", wait_for)
    assert not Pc().run('scroll down until "Nov 2026"', 'wait for "x"').get("replan") and len(ran) == 1
    assert Pc(rows=LOST[:20]).run('scroll down until "May 2026"', 'wait for "x"')["replan"] and len(ran) == 1


def test_what_the_page_has_further_down_is_brought_into_view_at_once(monkeypatch):
    pc = Pc()
    asked = []

    async def read_front(limit=None):
        return "Found things", "\n".join(w for r in LOST for w in r) + "\nFields and choices on the page:\nfield: Lantern = x"

    async def ask(job, seconds):
        asked.append(job)
        k = next((i for i, r in enumerate(LOST) if job.get("names", [""])[0] in r), None)
        if job["do"] == "places" and k is not None:
            y = TOP + (k - pc.top) * ROW
            return ["ok", f"1500 {y * 10000 // H} 2500 {(y + 14) * 10000 // H} 1"]
        if job["do"] == "show" and k is not None:
            pc.top = k - 3
            pc.push()
            return ["ok", "shown"]
        return ["no", "missing"]

    monkeypatch.setattr(pagetext, "read_front", read_front)
    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(pageact, "on", lambda: True)
    out = pc.run('scroll down until "3 May 2026"')
    assert " 3 May 2026" not in out["replan_note"].replace("| 3 May", "") and "| 3 May 2026 |" in out["replan_note"] and not pc.sent
    pc.top = 240
    pc.push()
    assert not asyncio.run(seek._Search(pc.agent, seek.LINE.match('scroll down until "3 May 2026"')).bring([{"y": 180}])), "that is further up"


def test_a_program_that_does_not_answer_is_asked_once_and_a_word_of_the_user_ends_it(monkeypatch):
    pc, asked = Pc(), []

    async def read_front(limit=None):
        return "Found things", "\n".join(f"{k} May 2026" for k in range(1, 7))

    async def ask(job, seconds):
        asked.append(job["do"])
        return answer(job)

    monkeypatch.setattr(pagetext, "read_front", read_front)
    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(pageact, "on", lambda: True)
    search = lambda: asyncio.run(seek._Search(pc.agent, seek.LINE.match('scroll down until "May 2026"')).bring([{"y": 180}]))  # noqa: E731
    answer = lambda job: None  # noqa: E731
    assert not search() and asked == ["places"]
    asked.clear()

    def answer(job):
        pc.agent.steer_notes.append("wait")
        return ["ok", "1500 20000 2500 20400 1"]

    assert not search() and asked == ["places"]


def test_how_the_line_can_be_written():
    for line, item, way, words in (
        ('scroll down until "May 2026"', None, "down", "May 2026"), ('scroll until "May 2026"', None, "down", "May 2026"), ('scroll up until @"Ana"', None, "up", "Ana"),
        ('scroll @"26-0163" down until "a | b" 20', "26-0163", "down", "a | b"), ('scroll down 10 until "Ana" shows', None, "down", "Ana"), ('scroll down @"Bea" until "Ana"', "Bea", "down", "Ana")):
        s = seek._Search(Pc().agent, seek.LINE.match(line))
        assert (s.item, s.way, s.words) == (f'@"{item}" ' if item else "", way, words) and owl_plan.parse(line)[0] == [line]
    for line in ("scroll down 10", 'scroll to @"until Monday"', 'scroll @"until" down 5', 'drag @"x" until 37', 'wait for "x"'):
        assert not seek.is_seek(line)
    assert seek._Search(Pc().agent, seek.LINE.match('scroll down until "x" 900')).limit == seek.MOST_S


def test_words_are_whole_numbers_and_loading_is_no_place():
    (p,) = seek.patterns("1 May 2026")
    assert all([x.pattern for x in seek.patterns(seek.LINE.match(f'scroll down until {w}')[5])] == ["Ana", "Bea"] for w in ('"Ana | Bea"', '"Ana" | "Bea"', '"Ana" or "Bea"'))
    assert p.search("Fri 1 May  2026") and not p.search("11 May 2026") and not p.search("1 May 20261")
    said = lambda name: seek.loading([{"name": name, "role": "text"}])  # noqa: E731
    assert all(map(said, ("Loading...", "Loading more rows\u2026", "Please wait", "Cargando m\u00e1s"))) and not any(map(said, ("Loading dock", "Updating Windows Server 2025", "Watch")))


def test_the_browsers_own_bar_and_what_is_typed_are_not_the_page():
    cands = [{"role": "field", "title": "Address and search bar", "value": "x", "x": 90, "y": 10, "w": 300, "h": 16}, {"role": "tab", "title": "May 2026", "x": 5, "y": 0, "w": 80, "h": 10},
             {"role": "document", "title": "May 2026", "x": 0, "y": 40, "w": W, "h": 320}, {"role": "field", "title": "Find", "value": "May 2026", "x": 400, "y": 50, "w": 90, "h": 16},
             {"role": "combobox", "title": "Month", "value": "Apr 2026", "x": 10, "y": 90, "w": 90, "h": 16}]
    table = seek.things(cands)
    assert not seek.hits(table, seek.patterns("May 2026")) and seek.hits(table, seek.patterns("Apr 2026"))


def test_the_planner_knows_the_line_in_both_prompts():
    whole = owl_plan.system_for("Turn on bluetooth")
    assert 'scroll down until "' in whole and " down until " in local_prompt.system(whole)
    assert '" until " str' in next(ln for ln in local_planner.LINES.splitlines() if ln.startswith("scroll ::="))


# ------------------------------------------------------------------ a row on the screen that Windows does not list now

BAR = [{"role": "field", "title": "Find", "value": "May 2026", "x": 1060, "y": 45, "w": 90, "h": 16}, *(
    {"role": "button", "title": t, "x": x, "y": 45, "w": 16, "h": 16} for t, x in (("Previous", 1180), ("Next", 1198), ("Close find bar", 1216)))]


class FindBar:
    def __init__(self, rows):
        labels = [("No.", 21, 105), ("Found on", 76, 105), ("Status", 409, 105)] + [
            (t, x, 160 + 23 * k) for k, r in enumerate(rows) for t, x in zip((*r, "On the shelf"), (21, 76, 161, 408))]
        im = Image.new("RGB", (1280, 720), "white")
        d = ImageDraw.Draw(im)
        for t, x, y in labels:
            d.text((x, y), t, fill="black")
        buf = BytesIO()
        im.save(buf, "JPEG", quality=90)
        self.lines = []
        for t, x, y in labels:
            line = []
            for w in t.split():
                line.append([w, x, y, 6 * len(w), 11])
                x += 6 * len(w) + 4
            self.lines.append(line)
        ring = FrameRing()
        ring.push(Frame(buf.getvalue(), 1280, 720, 1.0, meta={}))

        async def ax_query():
            return [dict(c) for c in BAR]

        async def capture_words(frame, rect, timeout=0.7):
            return self.lines

        s = SimpleNamespace(ring=ring, capabilities={"capture.text"}, displays={}, state={}, capture_words=capture_words)
        self.agent = SimpleNamespace(s=s, resolver=Resolver(ax_query, None, ring.newest, ring=ring), trace=[])

    def find(self, target):
        return asyncio.run(inpicture.find(self.agent, target))


def test_a_drawn_row_has_its_own_button():
    bar = FindBar(LOST[:9])
    for target in ("On the shelf next to 26-0417", "Status of 26-0417", "Status next to 26-0417"):
        hit = bar.find(target)
        assert hit is not None and hit.shows == "On the shelf" and (hit.via, abs(hit.y - (160 + 23 * 3 + 5)) <= 2) == ("words", True), target


def test_a_drawn_row_that_is_not_there_or_not_certain_is_not_guessed():
    bar = FindBar(LOST[:9])
    assert bar.find("On the shelf next to 26-0163") is None  # not here: another row's button is never taken
    assert bar.find("On the shelf next to 26-041") is None and bar.find("On the shelf next to Watch") is None  # eight rows say so
    assert bar.find("Reserved next to 26-0417") is None and bar.find("On the shelf") is None


@pytest.mark.parametrize("no, words", [("26-0417", "is on the screen, but Windows does not list"), ("26-0163", "is not on the screen now")])
def test_the_refusal_says_what_is_so(monkeypatch, no, words):
    bar = FindBar(LOST[:9])
    me = SimpleNamespace(**vars(bar.agent))
    me.resolver.several = ""

    async def nowhere(*a, **k):
        me._shown = "missing"

    monkeypatch.setattr(pageact, "in_view", nowhere)
    assert asyncio.run(LiveAgent._at_item(me, f"menu next to {no}", no, by_look=object())) is None
    assert words in me.resolver.several and "nothing was clicked" in me.resolver.several


def test_the_whole_way_of_a_click_takes_that_row(monkeypatch):
    """As in the recording: the page's text was read from the picture, and only the find bar is listed."""
    bar = FindBar(LOST[:9])
    pc = Pc()
    pc.s.ring, pc.s.capabilities, pc.s.capture_words = bar.agent.s.ring, {"capture.text"}, bar.agent.s.capture_words

    class Guess:
        kind = name = "points at something"

        async def locate(self, *a, **k):
            return 430, 170

    a = LiveAgent(pc.s, LocalLiveBackend("owl"), Resolver(bar.agent.resolver.ax_query, Guess(), pc.s.ring.newest, ring=pc.s.ring), None)
    a._read_texts = ["\n".join([*(w for r in LOST[:9] for w in (*r, "On the shelf")), "26-0163"])]
    hit = asyncio.run(a._find("On the shelf next to 26-0417"))
    assert hit is not None and (hit.via, hit.shows) == ("words", "On the shelf") and abs(hit.y - 234) <= 2, a.resolver.several
    assert asyncio.run(a._find("On the shelf next to 26-0163")) is None and "is not on the screen now" in a.resolver.several


# ------------------------------------------------------------------ the script: a small window does not hide the one it belongs to

STUB = r"""
Add-Type 'using System; public class Box { public string BoundingRectangle; } public class Win { public Box Current = new Box(); public static Win FromHandle(IntPtr h) { var w = new Win(); w.Current.BoundingRectangle = "box of " + h; return w; } }'
$A = [Win]
function Get-Behind([IntPtr]$w) { if ([int]$w -eq 7 -and $Owned) { [IntPtr]77 } }
function Get-Places([IntPtr]$f, $ask) { if ([int]$f -eq 7 -and $ask.names[0] -ne 'Next') { "no`tmissing" } else { "ok`t$([int]$f)`t$(Get-Box ($A::FromHandle($f)))" } }
foreach ($Owned in $true, $false) { foreach ($n in 'Next', 'Row') {
  $job = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((@{ do = 'places'; names = @($n); window = 7 } | ConvertTo-Json -Compress)))
  Invoke-Act ([IntPtr]7) $job
} }
# A tab that was opened in the small window is not looked for behind it as well; a page without tabs there has none.
$Owned = $true
function Open-Part([IntPtr]$f, $ask) { if ([int]$f -eq 7) { 'ok' } else { "no`tmissing" } }
function Get-Parts([IntPtr]$f) { if ([int]$f -eq 7) { 'ok' } else { "ok`tbehind" } }
function Get-Areas([IntPtr]$f, $ask) { if ([int]$f -eq 7) { 'ok' } else { "ok`tbehind" } }
foreach ($do in 'open', 'parts', 'areas') { Invoke-Act ([IntPtr]7) ([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((@{ do = $do; window = 7 } | ConvertTo-Json -Compress)))) }
"""


@pytest.mark.skipif(not pageact.sys.platform == "win32", reason="PowerShell")
def test_the_script_looks_in_the_window_behind_a_find_bar(tmp_path):
    ps = Path(pageact.__file__).with_name("pageact.ps1").read_text(encoding="utf-8")
    body = "$Over = $null\nfunction Get-Box" + ps.split("function Get-Box", 1)[1].split("\n", 1)[0] + "\nfunction Invoke-One" + ps.split("function Invoke-One", 1)[1]
    script = tmp_path / "t.ps1"
    script.write_text(body + STUB, encoding="utf-8-sig")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, text=True, timeout=60,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    assert out.stdout.split("\n")[:4] == ["ok\t7\tbox of 7", "ok\t77\tbox of 7", "ok\t7\tbox of 7", "no\tmissing"], out.stderr
    assert out.stdout.split("\n")[4:7] == ["ok", "ok", "ok\tbehind"], out.stdout
