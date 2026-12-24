"""Tries a map's programs on the real app: each from a fresh start, on throwaway files, twice. Only then may a planner
be offered it. The explorer never runs programs; this never explores.

    python -m freefall.live.uimap_tester ../maps/draft/mspaint.json        what it would do, line by line; does nothing

There is no command that starts a real run. `test` needs a Desk: something that opens the app on a throwaway file and
runs one Echo line behind Echo's own safety gate. Only fakes exist so far; the real one is made of Echo's line runner,
and may be used only when the user has given the screen for it.

Tried: programs that change nothing or only the open document, and new files inside the temporary folder.
Never tried: anything that sends, changes settings, touches an app where the user is signed in or that can send, opens
addresses or other programs, runs code, deletes, prints, or cannot show its result by more than text on the screen.
"""

from __future__ import annotations

import copy
import dataclasses
import re
import struct
import wave
import zlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Protocol

from . import uimap, uimap_keys
from . import uimap_programs as programs
from .app_maps import canonical_app
from .uimap import fold

PASSES = 2
OTHER = "echo trial"  # the folder and the second file that a program may be told to open


@dataclasses.dataclass(frozen=True)
class Bench:
    """How an app is opened with nothing of the user's in it. {tmp}: an empty folder, {file}: the throwaway file."""

    start: tuple[str, ...]
    file: str  # its name; the ending says what is made
    remains: str = ""  # what the app still writes outside the temporary folder


# Only these. None has a sign-in, none can send. Not Notepad: it opens the user's unsaved tabs again.
BENCHES = {
    "mspaint": Bench(("mspaint.exe", "{file}"), "picture.png", "Paint's own settings and its list of recent files"),
    "explorer": Bench(("explorer.exe", "{tmp}"), "notes.txt", "the temporary folder can appear under Recent"),
    "code": Bench(("%LOCALAPPDATA%/Programs/Microsoft VS Code/Code.exe", "--new-window", "--user-data-dir={tmp}/profile", "--extensions-dir={tmp}/ext", "--skip-welcome",
                   "--skip-release-notes", "--disable-telemetry", "--force-renderer-accessibility", "{file}"), "notes.txt", "the list of recent files in the taskbar menu"),
    "vlc": Bench(("%ProgramFiles%/VideoLAN/VLC/vlc.exe", "--no-one-instance", "--no-qt-privacy-ask", "--no-qt-updates-notif", "--config={tmp}/vlcrc", "{file}"), "tone.wav",
                 "VLC's window layout file and its list of recent media"),
    "calculator": Bench(("calculator:",), "notes.txt", "Calculator remembers its last mode"),
}
# A value for each usual kind of argument. A program can give its own: "try": {"width": "640"}.
VALUES = (
    (r"(?:^|_)width", "640"), (r"(?:^|_)height", "480"), (r"percent|scale|zoom|quality", "50"), (r"(?:^|_)(?:page|line|row|number|count|column|minutes?|seconds?)(?:_|$)", "2"),
    (r"new_?name|(?:^|_)name(?:_|$)|title", "echo trial"), (r"text|words?|content|note|query|find|search", "echo trial words"),
)
_ENDING = re.compile(r"\bends? (?:in|with) \.?(\w{2,5})\b|\.(\w{2,5})\b", re.I)
_STRONG = {"file", "equals", "window", "window_any", "screen", "reopen"}


@dataclasses.dataclass(frozen=True)
class Case:
    app: str
    name: str
    why_not: str = ""  # "" = it can be tried
    changes: str = "none"
    call: str = ""  # do "name" "value" ...
    lines: tuple[str, ...] = ()
    proof: str = ""


@dataclasses.dataclass
class Result:
    app: str
    name: str
    said: str  # worked, failed, unknown, proves nothing, stopped, not tried
    why: str = ""
    passes: int = 0
    changed: tuple[str, ...] = ()  # settings that are different now


class Desk(Protocol):
    """One fresh start of the app on a throwaway file."""

    def guard(self) -> str: ...  # why to stop everything right now, or ""
    async def send(self, line: str) -> str: ...  # one Echo line through Echo's gate, "" or why not
    async def look(self) -> programs.Look: ...
    def changed(self) -> list[str]: ...  # watched settings of Windows and of the app that differ from the start
    def now(self) -> float: ...  # the clock of file times
    async def sleep(self, seconds: float) -> None: ...


class Stop(Exception):
    pass


def refused(app: str, app_map: dict, name: str, p: dict) -> str:
    """Why a program is never tried, or ""."""
    if app not in BENCHES:
        return "no way is known to open this app without the user's own things in it"
    if uimap_keys.can_send(app_map, app):
        return "this app can send"
    if p.get("changes") not in ("none", "document", "file"):
        return f"it changes {p.get('changes') or 'something it does not name'}"
    if own := programs.checks_itself(p, app_map.get("screens")):
        return f"it looks for {', '.join(own)}, which it typed itself"
    after = programs._condition(p.get("after"), app_map.get("screens"))
    if programs.notes(p.get("after"), app_map.get("screens")) or programs.notes(p.get("needs"), app_map.get("screens")):
        return "Echo cannot check its conditions"
    if not set(after) & _STRONG:
        return "its result is only text on the screen: it needs a file, a value, a window title or a screen in `after`"
    if p.get("changes") == "file" and not re.fullmatch(r"\{\w+\}", str(after.get("file") or "")):
        return "it writes a file whose path is not given to it"
    for ln in p["lines"]:
        verb = ln.split(None, 1)[0].lower()
        if programs._CODE.match(ln) or "." in verb:
            return f"it runs code or a file tool: {ln[:40]}"
        if verb == "open":
            return f"it opens something else: {ln[:60]}"
        if why := programs._never_tried(ln):
            return why
    return ""


def value_for(arg: str, p: dict, folder: Path, file: Path, name: str = "") -> str | None:
    """What is given for an argument, or None. Every path lies in the temporary folder. The program's name says best
    whether it wants a folder or a file, then its description."""
    own = (p.get("try") or {}).get(arg) if isinstance(p.get("try"), dict) else None
    if programs._PATH_ARG.search(arg):
        if p.get("changes") == "file":
            end = next((x for m in _ENDING.finditer(str(p.get("does") or "")) if (x := (m[1] or m[2]).lower())), file.suffix[1:])
            return str(folder / f"echo-trial-new.{end}")
        said = next((kinds for t in (arg, name, str(p.get("does") or "")) if len(kinds := {k.lower() for k in re.findall(r"folder|file|dir(?=ectory|_|\b)", t, re.I)}) == 1), set())
        is_folder = bool(said & {"folder", "dir"})
        return str(folder / OTHER if is_folder else second(file))  # not what is open already: that would prove nothing
    if own is not None:
        return str(own) if re.fullmatch(r"[\w .,%-]{1,60}", str(own)) else None
    return next((v for rx, v in VALUES if re.search(rx, arg, re.I)), None)


def second(file: Path) -> Path:
    return file.with_name(f"{OTHER} 2{file.suffix}")


def plan(app_map: dict, folder: Path, only: str = "") -> list[Case]:
    """What would be tried and what not, and why. Touches nothing."""
    from ..commands import quote

    app = canonical_app(app_map["app"])
    file = folder / (BENCHES[app].file if app in BENCHES else "notes.txt")
    out = []
    for name, p in app_map["programs"].items():
        if only and name != only:
            continue
        why, args = refused(app, app_map, name, p), programs.arg_names(p)
        values = {a: value_for(a, p, folder, file, name) for a in args}
        if not why and (unknown := [a for a, v in values.items() if v is None]):
            why = f"no test value for {', '.join(unknown)}: give one in \"try\""
        call = " ".join(["do", quote(name), *(quote(v or "") for v in values.values())])
        lines: tuple[str, ...] = ()
        if not why:
            try:
                folders: list[str] = []
                lines = programs._lines(p, {a: str(v) for a, v in values.items()}, {}, app, folders)[0]
                if any(Path(x) != folder / OTHER for x in folders):  # a file there would be opened in another app
                    why, lines = "it needs a folder, and its name and description do not say so", ()
            except ValueError as e:
                why = str(e)
        proof = ", ".join(sorted(set(programs._condition(p.get("after"), app_map.get("screens"))) & _STRONG))
        out.append(Case(app, name, why, p.get("changes", ""), "" if why else call, lines, proof))
    return out


async def test(app_map: dict, cases: list[Case], open_desk: Callable[[Case, Path], AbstractAsyncContextManager[Desk]], new_folder: Callable[[], Path], *, lang: str = "en",
               passes: int = PASSES, yes_no: tuple[str, str] = ("Yes", "No")) -> tuple[dict, list[Result]]:
    """(the map with what was learned, one result for each case). Two good passes in a row, each from a fresh start, make
    a program verified. The first touch of mouse or keyboard, and the first changed setting, end everything."""
    out, results, over = copy.deepcopy(app_map), [], ""
    for case in cases:
        if case.why_not or over:
            results.append(Result(case.app, case.name, "not tried", case.why_not or over))
            continue
        r = Result(case.app, case.name, "worked")
        p = out["programs"][case.name]
        p["ok"] = 0  # only passes of this run count towards its status
        for _ in range(passes):
            try:
                said, why, changed = await _once(out, case, open_desk, new_folder(), yes_no)
            except Stop as e:
                r.said, r.why, over = "stopped", str(e), f"the run was stopped: {e}"
                break
            r.passes += 1
            if changed:
                p["status"], p["ok"], p["bad"] = "refuted", 0, int(p.get("bad") or 0) + 1
                r.said, r.why, r.changed, over = "failed", "it changed settings", tuple(changed), f"the run was stopped: {case.name} changed settings"
                break
            if said == "holds":
                programs.note_result(p, True, lang)
                continue
            r.said, r.why, p["ok"] = {"fails": "failed"}.get(said, said), why, 0
            if said != "fails":
                break  # nothing was learned: a second try would not say more
            programs.note_result(p, False, lang)
        results.append(r)
    return out, results


async def _once(app_map: dict, case: Case, open_desk, folder: Path, yes_no: tuple[str, str]) -> tuple[str, str, list[str]]:
    app = case.app
    file = make_file(folder / BENCHES[app].file)
    make_file(second(file))
    (folder / OTHER).mkdir()
    again = plan(app_map, folder, case.name)[0]  # the same values, in this pass's own folder
    if again.why_not:
        return "unknown", again.why_not, []

    def file_time(path: str) -> float | None:
        full = Path(path).resolve()
        if folder.resolve() not in full.parents:
            raise Stop("a path outside the temporary folder")
        return full.stat().st_mtime if full.exists() else None

    async with open_desk(case, file) as desk:
        def check() -> None:
            if why := desk.guard():
                raise Stop(why)

        async def send(line: str) -> str:
            check()
            return await desk.send(line)

        check()
        first = await desk.look()
        exp = programs.expand(again.call, app_map, list(first.view), app=app, file_time=file_time, trusted=False)
        if not exp.ok:
            return "unknown", exp.error, desk.changed()
        if case.changes != "file" and programs.check(exp.after, app_map, list(first.view), app=app, file_time=file_time, trusted=False) == "holds":
            return "proves nothing", "what would show that it worked is so before it starts", desk.changed()
        started = desk.now()
        got = await programs.run(exp, app_map, send=send, look=desk.look, clock=lambda: started, sleep=desk.sleep, app=app, file_time=file_time, yes_no=yes_no, trusted=False)
        check()
        said, why = got.result, got.said
        if said == "holds":  # a second, separate look: a thing that was there for a moment does not count
            await desk.sleep(1.0)
            check()
            said = programs.proof(exp, app_map, list((await desk.look()).view), started=started, app=app, file_time=file_time, yes_no=yes_no, trusted=False)
            why = "" if said == "holds" else "it did not last"
            if said == "holds" and (bad := next((f for f in exp.files if not whole_file(Path(f))), "")):
                said, why = "fails", f"{Path(bad).name} is empty or not what its ending says"
        return said, why, desk.changed()


_BEGINS = {"png": b"\x89PNG", "jpg": b"\xff\xd8", "jpeg": b"\xff\xd8", "gif": b"GIF8", "bmp": b"BM", "pdf": b"%PDF", "zip": b"PK", "docx": b"PK", "xlsx": b"PK", "wav": b"RIFF", "webp": b"RIFF"}


def whole_file(path: Path) -> bool:
    """Is it there, with something in it, and does it begin as its ending says?"""
    try:
        with path.open("rb") as h:
            top = h.read(8)
    except OSError:
        return False
    return bool(top) and top.startswith(_BEGINS.get(path.suffix[1:].lower(), b""))


def make_file(path: Path) -> Path:
    """The throwaway file the app opens: a small white picture, a second of silence, or three lines of text."""
    kind = path.suffix.lower()
    if kind == ".png":
        def part(name: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

        w, h = 320, 200
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress((b"\0" + b"\xff" * (3 * w)) * h)) + part(b"IEND", b""))
    elif kind == ".wav":
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(8000)
            f.writeframes(b"\0\0" * 8000)
    else:
        path.write_text("first line\nsecond line\nthird line\n", encoding="utf-8")
    return path


def words(cases: list[Case]) -> str:
    """The list for the user: everything that would happen, and what would not and why."""
    out = []
    for app in dict.fromkeys(c.app for c in cases):
        b, mine = BENCHES.get(app), [c for c in cases if c.app == app]
        n = sum(not c.why_not for c in mine)
        out.append(f"{app}: {n} of {len(mine)} programs would be tried, {PASSES} times each, every time with a new temporary folder")
        if b and n:
            out += [f"  opens: {' '.join(b.start)}", f"  left behind: {b.remains}"]
        for c in mine:
            out.append(f"  - {c.name}: not tried, {c.why_not}" if c.why_not else f"  - {c.name} (changes {c.changes}; shown by {c.proof})")
            out += [f"      {ln}" for ln in c.lines]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """Say what a real run would do. It opens nothing, presses nothing and writes nothing."""
    import argparse

    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("map", type=Path, nargs="+")
    ap.add_argument("--program", default="", help="only this one")
    a = ap.parse_args(argv)
    cases: list[Case] = []
    for f in a.map:
        m: Any = uimap.load(f)
        if m is None:
            ap.error(f"{f} cannot be used: check it with python -m freefall.live.uimap")
        cases += plan(m, Path("C:/TEMPORARY"), a.program)
    print(words(cases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
