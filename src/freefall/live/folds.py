"""Echo: what a page has but does not show: tabs inside it that are not open, and closed fold-outs.

2026-12-23: of eight campsites three had their prices and rules in tabs, and one named an extra fee in a closed "What is not
included". A read gave "Welcome / Prices / Rules" as three plain lines, so nobody knew that there was text behind them: a tax
was missing from the table and a site that was full was taken.

`read` names them in one line after the text. `read each` opens the tabs of each item's page one after the other (and a fold-out
that Windows knows as one) and puts their text under the item. pageact.ps1 lists and opens them through UI Automation, inside
the page's document only, so the browser's own tabs never count."""
from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from dataclasses import dataclass

from . import pageact

NAMED = 8  # names in the line
OPENED = 6  # for each item of `read each`
PIECE = 800  # characters of one tab
EDGE = 8  # lines after what changed that may still belong to the tab: "Dog", "2.00" in both
SHORT = 600  # a tab this short is given whole, whatever words were asked for: "tourist tax" was not among them
ALL_S = 20.0  # for all tabs of one `read each`
WAIT_S, LOAD_S = 1.2, 4.0  # for a tab's text to come; when the page says that it loads
NOTE = "its last line names what is not open yet"

# What Chromium calls <summary>, in its languages: "disclosure triangle". A button that only says that it is folded is not one.
_DISCLOSURE = re.compile(r"disclos|triang|trekant|dreieck|driehoek|tr\u00f3jk|\u00fc\u00e7gen|\u0442\u0440\u0435\u0443\u0433|\u0442\u0440\u0438\u043a\u0443\u0442|\u4e09\u89d2", re.I)
_MENU = re.compile(r"\bmen[u\u00fa\u00fc]s?\b|\bpop-?\s?up\b|\boptions$", re.I)
_NO_FOLD = {"menu", "menuitem", "menubar", "combobox", "edit", "tabitem", "splitbutton"}


AS_BEFORE = "[... from here on as before]"


@dataclass(frozen=True)
class Part:
    kind: str  # tab, fold
    id: str
    holder: str  # what the tabs of one row have in common
    type: str
    said: str
    open: bool
    x: int  # ten-thousandths of the page, as the next three
    y: int
    w: int
    h: int
    how: tuple[str, ...]
    name: str


def parse(got: list[str] | None) -> list[Part]:
    out = []
    for field in (got or [])[1:] if (got or [""])[0] == "ok" else []:
        f = field.split("\x1f")
        try:
            out.append(Part(f[0], f[1], f[2], f[3].lower(), f[4], f[5] == "1", *(int(v) for v in f[6:10]), tuple(f[10].split()), f[11].strip()))
        except (IndexError, ValueError):
            continue
    return out


def tabs(parts: list[Part]) -> list[list[Part]]:
    """The rows of tabs. A single one has nothing beside it that could be open instead."""
    by: dict[str, dict[str, Part]] = {}
    for p in parts:
        if p.kind == "tab" and re.search(r"\w", p.name):
            by.setdefault(p.holder, {}).setdefault(p.name, p)
    return [list(row.values()) for row in by.values() if len(row) >= 2]


def folds(parts: list[Part]) -> list[Part]:
    """Closed fold-outs, without menus, the buttons that open one in each row of a list, and a navigation."""
    some = [p for p in parts if p.kind == "fold" and p.type not in _NO_FOLD and len(re.findall(r"\w", p.name)) >= 2
            and not _MENU.search(p.name) and not _MENU.search(p.said)]
    often = Counter(p.name for p in some)
    some = [p for p in some if often[p.name] < 3]
    once: dict[str, Part] = {}
    for p in some:  # <details> and its <summary> may both say it: the one that can be opened counts
        if p.name not in once or _DISCLOSURE.search(p.said) and not _DISCLOSURE.search(once[p.name].said):
            once[p.name] = p
    some = list(once.values())

    def beside(p: Part) -> int:
        return sum(q is not p and abs(q.y + q.h / 2 - p.y - p.h / 2) < min(p.h, q.h) / 2 for q in some)

    level = {id(p): beside(p) for p in some}
    pairs = sum(k == 1 for k in level.values())
    known = {id(p) for p in some if _DISCLOSURE.search(p.said)}
    # Three beside each other, or the only two, are the drop-downs of a header. Questions in two columns have more such pairs.
    some = [p for p in some if id(p) in known or level[id(p)] == 0 or level[id(p)] == 1 and pairs > 2]
    tree = [p for p in some if p.type in ("treeitem", "listitem", "link", "hyperlink", "dataitem")]
    side = [p for p in some if id(p) not in known and p.w < 3000]
    for many in (tree, side):  # a tree, or a narrow column of them: the way through a site
        if len(many) >= 10:
            some = [p for p in some if p not in many]
    return some


def hidden(parts: list[Part]) -> tuple[list[list[str]], list[list[str]], list[str]]:
    """(rows of tabs that are not open, rows of which nobody says which one is open, fold-outs)"""
    sure, unsure = [], []
    for row in tabs(parts):
        closed = [p.name for p in row if not p.open]
        (sure if len(closed) < len(row) else unsure).append(closed)
    return [r for r in sure if r], unsure, [p.name for p in folds(parts)]


def names(parts: list[Part]) -> set[str]:
    sure, unsure, folded = hidden(parts)
    return {n for row in (*sure, *unsure) for n in row} | set(folded)


def line(parts: list[Part], but=()) -> str:
    """One line for what stands on the page but is not in its text. "" when everything is. `but`: opened already."""
    sure, unsure, folded = hidden(parts)
    left, more, said = NAMED, 0, []
    for what, some, tail in (*(("tabs", r, "") for r in sure), *(("tabs", r, " (all but the one that is open)") for r in unsure), ("fold-outs", folded, "")):
        some = [n for n in some if n not in but]
        if some and left:
            said.append(f"{what} " + ", ".join('"' + n[:60].replace('"', "'") + '"' for n in some[:left]) + tail)
        more, left = more + max(0, len(some) - left), max(0, left - len(some))
    return f"[not open, so not in this text: {'; '.join(said)}{f' and {more} more' if more else ''}]" if said else ""


async def _ask(a) -> list[Part] | None:
    """None: no answer. A program that did not answer in time twice is not asked again in this task."""
    if not pageact.on() or getattr(a, "_parts_slow", 0) >= 2:
        return None
    if (got := await pageact._ask({"do": "parts"}, 1.5)) is None:
        a._parts_slow = getattr(a, "_parts_slow", 0) + 1
        return None
    return parse(got)


async def look(a) -> list[Part]:
    """The parts of the page in front, as far as they are known."""
    return await _ask(a) or []


def first_time(a, title: str, parts: list[Part]) -> bool:
    """Has this page something closed that the planner has not been told of?"""
    told = getattr(a, "_parts_told", None)
    if not isinstance(told, dict):
        told = a._parts_told = {}
    now, before = names(parts), told.setdefault(title, set())
    new = not now <= before
    before |= now
    return new


async def also(a, title: str) -> str:
    """For a read that tells nothing new and lets the reply go on: what is closed, when that is new."""
    closed = await look(a)
    return f" {line(closed)}" if first_time(a, title, closed) else ""


# ------------------------------------------------------------------ opened one after the other (read each)


def may_open(p: Part) -> bool:
    """A tab, or what Windows knows as a fold-out. Nothing whose name says that it sends, pays, deletes, adds or starts something."""
    from .agent import may_count_twice

    return bool(p.how) and (p.kind == "tab" or bool(_DISCLOSURE.search(p.said))) and not may_count_twice(p.name)


def rows(parts: list[Part]) -> set[tuple[str, ...]]:
    return {tuple(p.name for p in row) for row in tabs(parts)}


def _front() -> int:
    from . import pagetext

    return pagetext._front_window()


def _shape(line: str) -> str:
    return re.sub(r"\d+", "#", line)


def _clock(before: str, now: str) -> str:
    """The line that counts by itself, without its numbers: nothing was done between these two looks. "" when none does."""
    a, b = before.split("\n"), now.split("\n")
    odd = {_shape(y) for x, y in zip(a, b) if x != y and _shape(x) == _shape(y)} if len(a) == len(b) else set()
    return odd.pop() if len(odd) == 1 else ""


async def _shown(before: str, wait_s: float, clock: str) -> str | None:
    """The page's text once it has changed and rests. None: it did not change. The line of a `clock` does not count; any other
    number does: "Day 1" and "Day 2" may be all that two tabs differ in."""
    from . import pagetext

    def still(text: str) -> list[str]:
        return [ln for ln in text.split("\n") if _shape(ln) != clock]

    t0, last, same = time.monotonic(), before, lambda x, y: x == y or clock and still(x) == still(y)
    while True:
        await asyncio.sleep(0.12)
        _, text = await pagetext.read_front(limit=None)
        now, loads, new = time.monotonic() - t0, bool(pagetext._LOADING.search(text)), not same(before, text)
        if new and same(last, text) and not loads or now > (LOAD_S if new else wait_s):
            return text if new else None
        last = text


async def _open(p: Part, before: str, clock: str) -> str | None:
    """What the page says once it is open. None: it stayed as it was."""
    for how in p.how:
        got = await pageact._ask({"do": "open", "id": p.id, "name": p.name, "how": how}, 2.0)
        if got is None or got[0] != "ok":
            return None  # nobody knows, or it is not there any more
        if (text := await _shown(before, WAIT_S / len(p.how), clock)) is not None:
            return text
    return None


def _behind(before: str, now: str, row: tuple[str, ...] = ()) -> list[str]:
    """The lines that are behind a tab or a fold-out: from the row of tabs on, not only what differs. Two tabs with prices both
    say "Adult", and only the number would be left."""
    was, lines = before.split("\n"), now.split("\n")
    most = min(len(was), len(lines))
    top = next((i for i in range(most) if was[i] != lines[i]), most)
    end = next((i for i in range(most - top) if was[-1 - i] != lines[-1 - i]), most - top)
    if not row:
        return lines[top:len(lines) - end]
    ends = [i + 1 for i in range(top + 1) if i < len(lines) and lines[i].endswith(row[-1])
            and all(any(n in ln for ln in lines[max(0, i - 2 * len(row)):i + 1]) for n in row)]
    start = ends[-1] if ends else max(0, top - EDGE)
    stop = len(lines) - max(0, end - EDGE)
    return lines[start:stop] + ([AS_BEFORE] if end > EDGE else [])


def _piece(new: list[str], query: str, room: int) -> str:
    from .pagetext import find

    text = "\n".join(new)
    if query and len(text) > SHORT:
        text = said if not (said := find(text, query)).startswith(f'"{query}" is not on') else text[:SHORT]
    room = min(PIECE, room)
    return text if len(text) <= room else text[:room].rsplit("\n", 1)[0] + "\n[... more in it]"


@dataclass
class Opened:
    text: str = ""
    count: int = 0
    been: tuple[str, ...] = ()  # the addresses the page went through: one more Back for each after the first
    left: bool = False  # a tab led to another page
    stopped: bool = False  # the user did something else, or another window came up: nothing more is pressed


class _Row:
    """One row of tabs, also when a name in it changes: "Basket (1)"."""

    def __init__(self, row: list[Part]):
        self.names = tuple(p.name for p in row)
        self.known = any(p.open for p in row)  # else Windows calls none of them the open one
        self.found = ""  # the one that then turned out to be it
        self.first = next((p.name for p in row if p.open), row[0].name)
        self.tried: set[str] = set()
        self.back = False

    def is_(self, row: list[Part]) -> bool:
        return 2 * len(set(self.names) & {p.name for p in row}) >= len(self.names)


async def open_all(a, text: str, query: str, on_list: set, room: int, until: float) -> Opened:
    """The text behind each tab and fold-out of the page in front, and one line for those that stay closed. `text`: what it
    says as it is; `on_list`: rows of tabs that the page before it had as well, those of the whole site."""
    from . import pagetext, stay

    out, job, window, base = Opened(), getattr(a, "job_id", None), _front(), set(text.split("\n"))
    said: list[str] = []

    def mine(got: list[Part]) -> list[Part]:
        site = {p.id for row in tabs(got) if tuple(q.name for q in row) in on_list for p in row}
        return [p for p in got if p.id not in site]

    def goes_on() -> bool:
        return (getattr(a, "job_id", None) == job and _front() == window and not getattr(a, "steer_notes", None)
                and not getattr(a, "heard_stop", False))

    def more() -> bool:
        return out.count < OPENED and time.monotonic() < until and room - sum(map(len, said)) > 200

    parts = mine(await look(a))
    if not names(parts):
        return out
    clock = _clock(text, (await pagetext.read_front(limit=None))[1])
    every, unfolded, opened = list(parts), set(), set()
    rows_: list[_Row] = [_Row(r) for r in tabs(parts)]
    been = [address] if rows_ and (address := await stay.address(a)) else []

    def which(row: list[Part]) -> _Row:
        if (r := next((r for r in rows_ if r.is_(row)), None)) is None:
            rows_.append(r := _Row(row))
        return r

    def next_one() -> tuple[Part | None, _Row | None]:
        """What is opened next. At the end the tab that was open, or else the first."""
        if more():
            for p in folds(parts):
                if p.name not in unfolded and may_open(p):
                    return p, None
            for row in tabs(parts):
                r = which(row)
                for p in row:
                    if p.name != r.first and p.name not in r.tried and not p.open and may_open(p):
                        return p, r
        for row in tabs(parts):
            r = which(row)
            p = next((p for p in row if p.name == r.first), None)
            if r.tried and not r.back and p is not None and may_open(p):
                return p, r
        return None, None

    while not out.stopped:
        p, r = next_one()
        if p is None:
            break
        back = r is not None and p.name == r.first
        if back:
            r.back = True
        elif r is not None:
            r.tried.add(p.name)
        else:
            unfolded.add(p.name)
        now = await _open(p, text, clock) if goes_on() else None
        if not goes_on():
            out.stopped = True
            break
        if now is None:
            if r is not None and not r.known and not r.found and not back:
                r.found = p.name  # pressed and nothing changed: what it says stands above
            continue
        opened.add(p.name)
        new = _behind(text, now, r.names if r else ())
        text = now
        out.count += not back
        if not back or not r.known and not set(new) - {AS_BEFORE} <= base:
            said.append(f"[{'tab' if r else 'fold-out'} {p.name[:60]}]\n" + _piece(new, query, room - sum(map(len, said))))
        if r is not None and been and (address := await stay.address(a)) and address != been[-1]:
            been.append(address)
        if (got := await _ask(a)) is None:
            break
        parts = mine(got)
        if r is not None and not any(r.is_(row) for row in tabs(parts)):
            out.left = True
            break
        had = {(q.kind, q.name) for q in every}
        every += [q for q in parts if (q.kind, q.name) not in had]
    out.been = tuple(been)
    if rest := line(every, opened | ({r.found for r in rows_} if out.count else set())):
        said.append(rest)
    out.text = "\n".join(said)
    return out
