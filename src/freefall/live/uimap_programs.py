"""Checked programs of an app map: 2 to 8 normal Echo lines with a name, what must be true before, and how to see
afterwards that it worked. Everything here is pure: it reads a map and a list of controls and gives back text.

    "set_canvas": {"args": ["width", "height"], "needs": {"screen": "main"},
      "lines": ["press ctrl+e", "wait for \\"Image properties\\" 5", "fill \\"Width\\" \\"{width}\\" ...", "click @\\"OK\\""],
      "after": {"reopen": "props", "equals": {"Width": "{width}"}}, "changes": "document"}

These rules hold for every program, whatever its author wrote (2026-12-22):
- "changes": "file" has to prove that this run made the file. `expand` refuses when the file is there already, or when
  `after` is true before anything ran; `proof` wants the file to be newer than the start and no Yes/No question open.
  Nothing ever answers a question about replacing a file: while a Yes/No question is open, no line is run.
- Only what was not so before the first line shows that a program worked. Text it typed itself never does.
- A value the planner gives cannot leave its place: no quote, line break or scheme of its own in a name, a path or an
  address, and an address is checked like one of Echo's own `open` lines. A line break is only typed or pasted into a
  document or written to a file, by a program that lists the value under "multiline": in a chat it would send the
  message, in a terminal run the line, in a playlist add an instruction.
- `run` types nothing until the keyboard is known to be where the text is meant to go: in a field that did not have it
  before, or, for a program that writes a document, in the document.

The planner writes `do "set_canvas" "1200" "800"`. Echo makes its lines from it (`expand`) and runs them through the
same safety gate and checks as any other line; nothing here skips a question to the user.

Conditions (`needs`, `after`, a fact's `check`): screen, reopen (a screen to open again first), equals {field: value},
see (all of these texts), see_any, gone, window (text in a window's title), window_any, app, file (it exists). Each gives
"holds", "fails" or "unknown". Any other word is a note for people: Echo cannot check it, so it is always "unknown".
"""
from __future__ import annotations

import dataclasses
import os
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from typing import Any
from urllib.parse import quote as url_quote
from urllib.parse import urlsplit

from ..commands import quote
from ..open_links import SCHEME, link_error
from .uimap import TRUST_AFTER, Mark, Seen, current_screen, find, fold, link_key, link_names, mark, usable

CHANGES = ("none", "document", "file", "app-setting", "sends")
CONDITIONS = ("screen", "reopen", "equals", "see", "see_any", "gone", "window", "window_any", "app", "file")
_SAME = {"title_has": "window", "title_has_any": "window_any", "shows": "see", "shows_any": "see_any", "not_shows": "gone",
         "file_exists": "file", "front_program": "app", "app_in_front": "app", "field": "equals"}
MIN_LINES, MAX_LINES = 1, 8
MAX_ARG = 400
_SLOT = re.compile(r"\{([a-z_]\w*)\}", re.I)
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_DO = re.compile(r'\s*do\s+"((?:[^"\\]|\\.)*)"((?:\s+"(?:[^"\\]|\\.)*")*)\s*', re.I)
# The lines a program may be made of, by their shape. No coordinates, and no line that needs the planner to look.
_LINE = re.compile(
    r'(?:open\s+"[^"]+"|(?:click|double)\s+@"[^"]+"(?:\s+(?:left|right|middle))?|drag\s+@"[^"]+"\s+@"[^"]+"|'
    r'type\s+"(?:[^"\\]|\\.)*"|press\s+[^\s"]+(?:\s*\+\s*[^\s"]+)*|(?:paste|fill)(?:\s+"(?:[^"\\]|\\.)*")+|'
    r'wait\s+(?:for|gone)\s+"[^"]+"(?:\s+\d+)?|wait\s+\d+|scroll\s+(?:up|down)\s+\d+|scroll\s+@"[^"]+"\s+(?:up|down)\s+\d+|'
    r'read(?:\s+"[^"]+")?|file\.\w+(?:\s+"(?:[^"\\]|\\.)*")*|pc\.info|premiere\.timeline(?:\s+"(?:[^"\\]|\\.)*")+|'
    r'(?:python|photoshop|blender|aftereffects)\.run(?:\s+"(?:[^"\\]|\\.)*")+)', re.I)
FileTime = Callable[[str], "float | None"]  # when the file at this path was last written, None when there is none
# Buttons that agree to replace what is there. Pressing one is never part of a program.
_AGREES = re.compile(r"(?:yes|si|ja|oui|sim|replace|overwrite|reemplazar|sobrescribir|sustituir|ersetzen|uberschreiben|remplacer|ecraser|substituir|sostituisci|"
                     r"sovrascrivi|replace the file in the destination|yes to all|replace existing)")
# Keys and controls the tester never tries, and that no value and no name read from the screen may pick.
NO_KEYS = {frozenset(x.split("+")) for x in ("ctrl+p", "alt+f4", "ctrl+shift+delete", "ctrl+alt+delete", "ctrl+alt+del", "shift+delete", "shift+del", "delete", "del", "ctrl+shift+esc",
                                              "printscreen", "prtsc", "ctrl+shift+p", "ctrl+shift+x")}  # the last two: any command, and a search on the internet
NO_CLICKS = re.compile(r"\b(?:delet|remov|uninstal|install|updat|upgrad|buy|purchas|pay|subscri|sign|log ?in|log ?out|account|send|share|publish|upload|print|sync|reset|format|erase|"
                        r"clear all|set as|don['\u2019]?t save|discard|empty|shut ?down|restart|store|yes|replace|overwrite|allow|agree|accept|run|setting|preference|option|default)\w*", re.I)
_ADDRESS_ARG = re.compile(r"(?:^|_)(?:url|uri|address|link|site|website|domain|web)(?:_|$)", re.I)
_PATH_ARG = re.compile(r"(?:^|_)(?:path|file|folder|directory|dir)(?:_|$)", re.I)
_PATH_ITSELF = re.compile(r"(?:^|_)(?:path|file|folder|directory|dir)$", re.I)  # not file_name or file_type
_FILE_NAME = re.compile(r"(?:^|_)(?:file|folder|directory|dir)_?name$", re.I)
_FILE_BOX = re.compile(r"file name:?|folder:?")  # in Windows' own Open and Save windows; alt+n goes to the first
_ADDRESS_KEYS = re.compile(r"press\s+(?:ctrl\+(?:l|t|n)|alt\+d|f6|ctrl\+shift\+[np])\s*", re.I)
# In Windows' own folder windows these lead to the address bar, which starts whatever command stands in it.
_FOLDER_BAR = re.compile(r"press\s+(?:alt\+d|ctrl\+[ltn]|f4|f6)\s*", re.I)
_TYPES = ("type", "paste", "fill")
# Shortcuts that open nothing: they act on what is there. Every other one is expected to open or focus something.
_STAYS = re.compile(r"(?:enter|return|tab|esc|escape|space|delete|del|backspace|insert|home|end|page ?up|page ?down|up|down|left|right|"
                    r"(?:(?:ctrl|shift)\+)+(?:[acvxzybiu]|home|end|up|down|left|right|enter|tab|delete|backspace)|shift\+tab|alt\+f4)", re.I)
_FORMATS = re.compile(r"ctrl\+(?:alt|shift)\+[0-9]", re.I)  # heading and list styles, in a program that writes a document
_FIELDS = ("field", "axtextfield", "axtextarea", "axsearchfield", "axcombobox", "combobox", "edit", "document", "spinner")
_KEY_WORDS = re.compile(r"\{\{|[{<\[]\s*/?(?:enter|return|tab|esc|escape|space|backspace|delete|del|ctrl|control|alt|shift|win|up|down|left|right|home|end|f\d{1,2})\b[^}>\]]{0,20}[}>\]]", re.I)
_CODE = re.compile(r"(?:python|photoshop|blender|aftereffects)\.run\b", re.I)


@dataclasses.dataclass(frozen=True)
class Expansion:
    ok: bool
    name: str = ""
    lines: tuple[str, ...] = ()
    after: dict = dataclasses.field(default_factory=dict)  # with the arguments filled in
    reopen: tuple[str, ...] = ()  # lines that open the screen `after` is read from
    changes: str = "none"
    error: str = ""
    files: tuple[str, ...] = ()  # what this run must create
    addresses: tuple[str, ...] = ()  # addresses its lines type or open: give each to the same gate as an `open` line


def _condition(value: Any, screens: dict | None = None) -> dict:
    """A condition from a file; plain text that names a screen is that screen, other text cannot be checked."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            name = _SAME.get(k, k)
            if name == "equals" and not isinstance(v, dict):
                name = k  # `field` without a value to compare: a note
            if name == "equals" and isinstance(out.get(name), dict):
                v = {**out[name], **v}
            out[k if name in out and name != "equals" else name] = v
        return out
    if isinstance(value, str) and value.strip():
        return {"screen": value} if value in (screens or {}) else {"note": value}
    return {}


def notes(value: Any, screens: dict | None = None) -> list[str]:
    """The parts of a condition Echo cannot check."""
    return [k for k in _condition(value, screens) if k not in CONDITIONS]


def condition_errors(value: Any, screens: dict, args: Iterable[str]) -> list[str]:
    out = []
    c = _condition(value, screens)
    if value and not isinstance(value, (dict, str)):
        return ["must be an object"]
    for k, v in c.items():
        if k not in CONDITIONS:
            continue
        if k in ("screen", "reopen") and v not in screens:
            out.append(f"{k} {v!r} is not one of the screens")
        elif k == "equals" and not (isinstance(v, dict) and all(isinstance(x, (str, int, float)) for x in v.values())):
            out.append("equals must be {field: value}")
        elif k in ("see", "see_any", "gone", "window", "window_any") and not isinstance(v, (str, list)):
            out.append(f"{k} must be text or a list of texts")
        elif k in ("app", "file") and not isinstance(v, str):
            out.append(f"{k} must be text")
    known = set(args)
    out += [f"{{{s}}} is not one of the args" for s in sorted({s for t in _strings(c) for s in _SLOT.findall(t)} - known)] if known else []
    return out


def _strings(v: Any) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [t for k, x in v.items() for t in (_strings(k) + _strings(x))]
    return [t for x in v for t in _strings(x)] if isinstance(v, list) else []


def arg_names(program: dict) -> list[str]:
    a = program.get("args") or []
    if isinstance(a, dict):
        return [str(k) for k in a]
    return [str(x.get("name") if isinstance(x, dict) else x) for x in a] if isinstance(a, list) else []


def checks_itself(program: dict, screens: dict | None = None) -> list[str]:
    """The arguments that `after` looks for though the program typed them itself, when nothing else tells that it worked.
    That text is on screen in the wrong field too: such a program is never offered, whatever its status says."""
    after = _condition(program.get("after"), screens)
    lines = [ln for ln in program.get("lines") or [] if isinstance(ln, str)]
    typed = {s for ln in lines if ln.split(None, 1)[:1] and ln.split(None, 1)[0].lower() in _TYPES for s in _SLOT.findall(ln)}
    needs = _condition(program.get("needs"), screens)  # what has to be so before it starts tells nothing afterwards
    if any(k in after and after[k] != needs.get(k) for k in ("screen", "reopen", "equals", "window", "window_any", "file", "gone")):
        return []
    return sorted({s for k in ("see", "see_any") for t in _strings(after.get(k) or []) for s in _SLOT.findall(t)} & typed)


def _only_written(args: set[str], lines: list[str]) -> bool:
    """Do these arguments stand nowhere but in the text that file.write puts into a file?"""
    return not any(args & set(_SLOT.findall(q)) for ln in lines for i, q in enumerate(_QUOTED.findall(ln)) if i == 0 or not ln.lower().startswith("file.write"))


def _never_tried(line: str) -> str:
    """The key or control of this line that the tester never presses, or ""."""
    from .uimap_keys import keys_of

    keys = keys_of(line)
    if frozenset(keys) in NO_KEYS or set(keys) & {"win", "windows", "meta", "super", "cmd"}:
        return f"a key that is never tried: {line[:40]}"
    for target in re.findall(r'@"([^"]+)"', line) if line.split(None, 1)[0].lower() in ("click", "double", "drag") else ():
        if m := NO_CLICKS.search(fold(target)):
            return f"a control that is never tried: {target[:40]!r} ({m[0]})"
    return ""


def problems(name: str, program: dict, screens: dict) -> tuple[list[str], list[str]]:
    where, err, warn = f"program {name}", [], []
    args, lines = arg_names(program), program.get("lines")
    if not re.fullmatch(r"[a-z]\w{1,40}", name, re.I):
        err.append(f"{where}: the name must be one word")
    if len(set(args)) != len(args) or any(not re.fullmatch(r"[a-z_]\w*", a, re.I) for a in args):
        err.append(f"{where}: args must be different single words")
    if program.get("changes") not in CHANGES:
        err.append(f"{where}: changes {program.get('changes')!r} is none of {', '.join(CHANGES)}")
    if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines) or not MIN_LINES <= len(lines) <= MAX_LINES:
        return [*err, f"{where}: lines must be a list of {MIN_LINES} to {MAX_LINES} texts"], warn
    if len(lines) < 2:
        warn.append(f"{where}: one line only")
    used = set()
    for before, ln in zip(["", *lines], lines):
        slots = set(_SLOT.findall(ln)) if not _CODE.match(ln) else {s for s in _SLOT.findall(ln) if s in args}
        used |= slots
        if _CODE.match(ln) and slots:
            err.append(f"{where}: {ln[:60]!r} puts an argument into code: what the user says would run as code")
        elif slots - set(args):
            err.append(f"{where}: {ln[:60]!r} uses {', '.join(sorted(slots - set(args)))}, which is not in args")
        if any(_AGREES.fullmatch(fold(n)) for n in re.findall(r'@"([^"]+)"', ln)) or re.fullmatch(r"press\s+(?:alt\+)?[ysj]\s*", ln.strip(), re.I) \
                and program.get("changes") == "file" and not re.fullmatch(r"press\s+ctrl\+k\s*", before, re.I):  # ctrl+k, then s, is one shortcut
            err.append(f"{where}: {ln[:60]!r} agrees to a question: a program never replaces a file or says yes")
        if not _LINE.fullmatch(ln.strip()):
            err.append(f"{where}: {ln[:60]!r} is not an Echo line a program may use")
    if risky := list(dict.fromkeys(ln[:60] for ln in lines if _never_tried(ln))):
        warn.append(f"{where}: {', '.join(map(repr, risky))}: the tester never presses that, so this program is never tried and never offered")
    many = program.get("multiline", [])
    if not isinstance(many, list) or set(map(str, many)) - set(args):
        err.append(f"{where}: multiline must be a list of its args")
    elif many and program.get("changes") != "document" and not (program.get("changes") == "file" and _only_written(set(map(str, many)), lines)):
        err.append(f"{where}: multiline is only for text typed into a document (\"changes\": \"document\") or written by file.write: elsewhere a line break may send")
    after = _condition(program.get("after"), screens)
    if own := checks_itself(program, screens):
        warn.append(f"{where}: `after` looks for {', '.join(own)}, which it typed itself: that is on screen in the wrong field too, so it is never offered")
    used |= {s for t in _strings(after) for s in _SLOT.findall(t)}
    if set(args) - used:
        warn.append(f"{where}: {', '.join(sorted(set(args) - used))} is never used")
    for key in ("needs", "after"):
        err += [f"{where}: {key}: {e}" for e in condition_errors(program.get(key), screens, args or ("",))]
        if n := notes(program.get(key), screens):
            warn.append(f"{where}: {key}: Echo cannot check {', '.join(n)}: the program is never offered")
    if program.get("changes") == "file" and after:
        if not set(after) & {"file", "see", "see_any", "equals", "window", "window_any", "gone"}:
            err.append(f"{where}: `after` proves nothing about the file: it is as true before the program as after it")
        elif "file" not in after:
            if any(_PATH_ARG.search(a) for a in args):
                err.append(f"{where}: it is given a path to write, so `after` must have \"file\": the path of the new file")
            elif not set(after) - {"gone", "app", "screen"}:
                warn.append(f"{where}: only `gone` tells that it worked: Echo refuses it when that is already gone at the start")
    if not after:
        (err if program.get("changes") not in (None, "none") else warn).append(f"{where}: no `after`, so nobody would know it worked")
    return err, warn


def check(value: Any, app_map: dict, view: list[Seen], *, app: str = "", file_time: FileTime | None = None,
          trusted: bool = True) -> str:
    """"holds", "fails" or "unknown" for all parts of a condition together: one part that fails decides."""
    from .app_maps import canonical_app

    c, said = _condition(value, app_map.get("screens")), []
    exe = app_map.get("exe") or []
    names = {canonical_app(app)}
    if canonical_app(app) == canonical_app(str(app_map.get("app") or "")):  # its programs' names mean the same app
        names |= {canonical_app(x) for x in ([exe] if isinstance(exe, str) else exe)}
    if not c:
        return "unknown"
    for k, v in c.items():
        if k in ("screen", "reopen"):
            here = current_screen(app_map, view, trusted=trusted)
            said.append("holds" if here == v else "fails" if here else "unknown")
        elif k in ("window", "window_any"):
            titles = [s.name for s in view if s.role in ("window", "axwindow", "dialog")]
            there = [any(fold(x) in t for t in titles) for x in ([v] if isinstance(v, str) else v)]
            said.append("unknown" if not titles else "holds" if (any if k == "window_any" else all)(there) else "fails")
        elif k == "equals":
            said += [_equals(find(_field(n), view), str(want)) for n, want in v.items()]
        elif k in ("see", "see_any", "gone"):
            there = [any(fold(x) in s.name or fold(x) in fold(s.value) for s in view) for x in ([v] if isinstance(v, str) else v)]
            good = any(there) if k == "see_any" else all(there) if k == "see" else not any(there)
            # A list with hardly anything in it did not come through: nothing is known.
            said.append("fails" if k == "gone" and not good else "unknown" if len(view) < 5 else "holds" if good else "fails")
        elif k == "app":
            said.append("unknown" if not app else "holds" if canonical_app(v) in names else "fails")
        elif k == "file":
            said.append("unknown" if file_time is None else "holds" if file_time(v) is not None else "fails")
        else:
            said.append("unknown")
    return "fails" if "fails" in said else "unknown" if "unknown" in said else "holds"


def _parts(condition: Any) -> list[dict]:
    """A condition taken apart, so that each part can be asked about alone."""
    out = []
    for k, v in _condition(condition).items():
        if k == "equals":
            out += [{k: {n: x}} for n, x in v.items()]
        else:
            out += [{k: x} for x in v] if k in ("see", "gone", "window") and isinstance(v, list) else [{k: v}]
    return out


def telling(exp: "Expansion", app_map: dict, view: list[Seen], *, app: str = "", file_time: FileTime | None = None, trusted: bool = True) -> list[dict]:
    """The parts of `after` that can show that the lines did something: not what is so before the first of them (`view`),
    not the screen they open only to read the result, and not text on screen that they typed themselves."""
    typed = [fold(t) for ln in exp.lines if (verb := ln.split(None, 1)[0].lower()) in _TYPES for i, t in enumerate(_QUOTED.findall(ln)) if verb != "fill" or i % 2]
    out = []
    for part in _parts(exp.after):
        k, v = next(iter(part.items()))
        if k in ("reopen", "app") or k == "see" and any(fold(v) in t for t in typed):
            continue
        before = check(part, app_map, view, app=app, file_time=file_time, trusted=trusted)
        if before == "fails" or before == "unknown" and k in ("equals", "screen", "file"):
            out.append(part)
    return out


def _field(name: str) -> Mark:
    m = mark(name) if name.split(" ")[0].lower() in ("field", "list", "checkbox", "slider", "text", "radio") else None
    return m or Mark("", "", (("", fold(name)),))


def _equals(el: Seen | None, want: str) -> str:
    if el is None or not el.value and want:
        return "unknown"
    a, b = fold(el.value), fold(want)
    if a == b:
        return "holds"
    # "1200 px" holds 1200, and "1,200" too
    num = [re.fullmatch(r"([-+]?[\d.,\s]*\d)\s*[a-z%\u00b0\"]{0,6}", t) for t in (a, b)]
    if all(num):
        x, y = (re.sub(r"[\s,]", "", m[1]) for m in num)
        return "holds" if x == y or _number(x) == _number(y) is not None else "fails"
    return "fails"


def _number(t: str) -> float | None:
    try:
        return float(t)
    except ValueError:
        return None


def _put(text: str, args: dict[str, str]) -> str:
    """The arguments in a line: inside quotes they are escaped like any typed text, outside only a plain word fits."""
    def inside(m: re.Match) -> str:
        body = _SLOT.sub(lambda s: quote(args[s[1]])[1:-1] if s[1] in args else s[0], m[1])
        return f'"{body}"'

    parts, last = [], 0
    for m in _QUOTED.finditer(text):
        parts += [_bare(text[last:m.start()], args), inside(m)]
        last = m.end()
    return "".join([*parts, _bare(text[last:], args)])


def _bare(text: str, args: dict[str, str]) -> str:
    def one(m: re.Match) -> str:
        v = args.get(m[1], m[0])
        if m[1] in args and not re.fullmatch(r"[\w+.-]{1,40}", v):
            raise ValueError(f"{m[1]} must be one plain word here")
        return v

    return _SLOT.sub(one, text)


def _fill_in(value: Any, args: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _SLOT.sub(lambda m: args.get(m[1], m[0]), value)
    if isinstance(value, dict):
        return {k: _fill_in(v, args) for k, v in value.items()}
    return [_fill_in(v, args) for v in value] if isinstance(value, list) else value


def offered(app_map: dict | None, view: list[Seen], *, app: str = "", lang: str = "en", file_time: FileTime | None = None) -> list[str]:
    """The programs whose `needs` is true now, for the planner's grammar: it cannot name any other. Programs that send
    something are never offered: those lines are the planner's own, one by one, with the user's yes."""
    out = []
    for name, p in ((app_map or {}).get("programs") or {}).items():
        # A program that needs nothing opens its own window first.
        ready = check(p["needs"], app_map, view, app=app, file_time=file_time) == "holds" if p.get("needs") \
            else p["lines"][0].lower().startswith("open ")
        if ready and tried(p, lang) and _late_names(p, app_map, view) is not None and p.get("changes") != "sends" \
                and not notes(p.get("after"), app_map.get("screens")) and not checks_itself(p, app_map.get("screens")):
            out.append(name)
    return out


def tried(program: dict, lang: str) -> bool:
    """Did this program work here, more than once and in this display language? The word "verified" alone is only its
    author's: it needs the passes that were counted (`note_result`)."""
    try:
        return usable(program, lang) and int(program.get("ok") or 0) >= TRUST_AFTER and bool(program.get("langs"))
    except (TypeError, ValueError):
        return False


def _late_names(program: dict, app_map: dict, view: list[Seen]) -> dict[str, str] | None:
    """Names nobody has a word for in this language, read from the screen by the control's Windows id. None: one is not there."""
    out = {}
    for name in program.get("missing_names") or []:
        e = next((v for k, v in (app_map.get("names") or {}).items() if fold(k) == fold(name)), {})
        el = next((s for s in view if e.get("id") and s.id == e["id"] and s.shown), None)
        if el is None:
            return None
        out[name] = el.shown
    return out


def expand(line: str, app_map: dict | None, view: list[Seen], *, app: str = "", lang: str = "en", file_time: FileTime | None = None,
           trusted: bool = True) -> Expansion:
    """`do "name" "arg" ...` as normal Echo lines, or why not. Runs nothing."""
    from .files import _unescape

    m = _DO.fullmatch(line)
    if not m:
        return Expansion(False, error='write it as: do "name" "first value" "second value"')
    name, given = _unescape(m[1]), [_unescape(a) for a in _QUOTED.findall(m[2])]
    programs = (app_map or {}).get("programs") or {}
    p = programs.get(name)
    if p is None:
        return Expansion(False, name, error=f"there is no program {name[:40]!r} for this app")
    if checks_itself(p, app_map.get("screens")) or p.get("changes") == "sends":
        return Expansion(False, name, error=f"{name} cannot show that it worked, or it sends something: do it step by step")
    late = _late_names(p, app_map, view)
    if late is None:
        return Expansion(False, name, error=f"{name} cannot be used in this display language: do it step by step")
    if trusted and not tried(p, lang):
        return Expansion(False, name, error=f"{name} was not tried on this app yet: do it step by step")
    args = arg_names(p)
    if len(given) != len(args):
        return Expansion(False, name, error=f"{name} needs {len(args)} values: {', '.join(args) or 'none'}")
    if any(len(a) > MAX_ARG or any(ord(c) < 32 and c not in "\n\t" for c in a) for a in given):
        return Expansion(False, name, error=f"a value for {name} is too long or has control characters")
    needs = check(p.get("needs"), app_map, view, app=app, file_time=file_time, trusted=trusted) if p.get("needs") else "holds"
    if needs != "holds":
        here = current_screen(app_map, view, trusted=trusted)
        return Expansion(False, name, error=f"{name} starts from {_said(p['needs'])}; " + (f"the screen in front is {here}" if here else "Echo cannot tell which screen is in front"))
    values = dict(zip(args, given))
    try:
        folders: list[str] = []
        lines, addresses = _lines(p, values, late, app, folders)
        if missing := next((x for x in folders if not os.path.isdir(x)), None):
            raise ValueError(f"there is no folder {missing[:120]!r}")
    except ValueError as e:
        return Expansion(False, name, error=f"{name}: {e}")
    after = _fill_in(_condition(p.get("after"), app_map.get("screens")), values)
    files: tuple[str, ...] = ()
    if p.get("changes") == "file":
        files = tuple(dict.fromkeys([after["file"]] if after.get("file") else []))
        if files and file_time is None:
            return Expansion(False, name, error=f"{name} cannot be checked here: do it step by step")
        if there := next((f for f in files if file_time(f) is not None), None):
            return Expansion(False, name, error=f"{name}: {there[:120]} is there already and is never replaced: use another name")
        if not files and check(after, app_map, view, app=app, trusted=trusted) == "holds":
            return Expansion(False, name, error=f"{name}: what would show that it worked is already so before it starts: do it step by step")
    return Expansion(True, name, lines, after, tuple(open_lines(app_map, after.get("reopen", ""), lang)), p.get("changes", "none"), files=files, addresses=addresses)


def proof(exp: Expansion, app_map: dict, view: list[Seen], *, started: float, app: str = "", file_time: FileTime | None = None,
          yes_no: tuple[str, str] = ("Yes", "No"), trusted: bool = True) -> str:
    """"holds", "fails" or "unknown" after the lines ran. `started`: the clock of file times just before the first line.
    `yes_no`: what those two buttons are called here (uimap_names)."""
    if exp.changes == "file":
        if _asks(view, yes_no):
            return "fails"  # a question is open, such as whether to replace a file: it is for the planner or the user
        for f in exp.files:
            t = file_time(f) if file_time else None
            if file_time is None:
                return "unknown"
            if t is None or t < started - 2:  # some disks count in steps of two seconds
                return "fails"
    return check(exp.after, app_map, view, app=app, file_time=file_time, trusted=trusted)


def _asks(view: Iterable[Seen], yes_no: tuple[str, str]) -> bool:
    """Is a Yes/No question open?"""
    return {fold(x) for x in yes_no} <= {s.name for s in view if s.role in ("button", "axbutton")}


def _question(view: Iterable[Seen], yes_no: tuple[str, str], changes: str) -> bool:
    """The same before a line is run. Where a file is written, a button that agrees to replace something is one too."""
    view = list(view)
    return _asks(view, yes_no) or changes == "file" and any(s.role in ("button", "axbutton") and _AGREES.fullmatch(s.name) for s in view)


def _lines(p: dict, values: dict[str, str], late: dict[str, str], app: str, folders: list[str] | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The program's lines with the values in them, and the addresses among them. ValueError says what is wrong with one.
    `folders` gets what must be a folder that exists: text for the address bar of a folder window."""
    from .app_maps import canonical_app
    from .skills import BROWSERS

    result = _condition(p.get("after")).get("file") or ""
    made = {a for a in _SLOT.findall(result) if a in values}
    if made and result.startswith("{"):
        _full_path(" and ".join(made), _SLOT.sub(lambda m: values.get(m[1], m[0]), result))
    at_file_box = False
    out, addresses, at_address, at_folder_bar, shell = [], [], False, False, canonical_app(app) == "explorer"
    for raw in p["lines"]:
        ln = _with_names(raw.strip(), late)
        verb = ln.split(None, 1)[0].lower()
        used = [a for a in dict.fromkeys(_SLOT.findall(ln)) if a in values]
        safe = dict(values)
        for a in used:
            v = values[a]
            odd = {c for c in v if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")}
            lines_fine = a in (p.get("multiline") or []) and (verb == "file.write" or verb in ("type", "paste") and p.get("changes") == "document")
            if odd - ({"\n", "\t"} if lines_fine else set()):
                raise ValueError(f"{a} must be one line of plain text")
            if verb in _TYPES and _KEY_WORDS.search(v):  # {{password}} would be filled in, {enter} is no text
                raise ValueError(f"{a} has a key or a placeholder in it")
            if '"' in v and verb in ("click", "double", "drag", "scroll", "open", "wait"):
                raise ValueError(f"{a} cannot have a quote in it here")
            if verb != "wait" and re.match(r"\s*[\\/]{2}", v) and a not in (p.get("multiline") or []):
                raise ValueError(f"{a} must not name another computer")
            if verb not in ("open", "type") and _ADDRESS_ARG.search(a) and SCHEME.match(v) and (error := link_error(v)):
                raise ValueError(f"{a} is not an address Echo opens ({error.split(':')[0]})")
        template = next((m[1] for m in _QUOTED.finditer(ln) if _SLOT.search(m[1])), "") if verb in ("open", "type") else ""
        if used and template:
            typed = verb == "type"
            names_address = any(_ADDRESS_ARG.search(a) for a in used)
            scheme = SCHEME.match(_SLOT.sub("x", template)) if not template.startswith("{") else None
            if scheme or names_address or verb == "open" or (typed and at_address and app.lower().removesuffix(".exe") in BROWSERS):
                safe.update(_address(template, used, values))
                full = _SLOT.sub(lambda m: safe.get(m[1], m[0]), template)
                if scheme and scheme[0].lower() == "file:":
                    pass  # a file of this PC, checked in _address
                elif error := link_error(full if scheme or SCHEME.match(full) or not names_address else "https://" + full):
                    raise ValueError(f"{full[:80]} is not an address or name Echo opens ({error.split(':')[0]})")
                addresses.append(full)
        quoted = _QUOTED.findall(ln)
        if verb in _TYPES or verb.startswith("file."):
            for a in used:
                if _PATH_ARG.search(a):
                    _plain_path(a, values[a])
        # What goes into a file box, by whatever name, and what is called a path: only one way to read it.
        for i, text in enumerate(quoted if verb in _TYPES else ()):
            box = at_file_box if verb != "fill" else i % 2 == 1 and bool(_FILE_BOX.fullmatch(fold(quoted[i - 1])))
            for a in (x for x in dict.fromkeys(_SLOT.findall(text)) if x in values):
                # A box that looks for files by name can take commands too ("ext install NAME" in VS Code): those have several words.
                if verb != "fill" and not box and _FILE_NAME.search(a) and not re.fullmatch(r"\w[\w.+\\/-]*", values[a]):
                    raise ValueError(f"{a} must be a file name without spaces here")
                whole = text.startswith("{" + a + "}")
                if whole and (_PATH_ITSELF.search(a) or box and (_PATH_ARG.search(a) or a in made)):
                    _full_path(a, _SLOT.sub(lambda m: values.get(m[1], m[0]), text))
                elif box and whole and re.match(r"[a-z]:", values[a], re.I):
                    _full_path(a, values[a])
                elif box and (re.search(r"[\\/:]|%[^%]+%", values[a]) or _odd_name(values[a])):
                    raise ValueError(f"{a} must be a full path on this PC or a plain name")
        to_bar = quoted[:1] if at_folder_bar and verb in ("type", "paste") else \
            [v for t, v in zip(quoted[::2], quoted[1::2]) if "address" in fold(t)] if verb == "fill" and shell else []
        for text in (_SLOT.sub(lambda m: values.get(m[1], m[0]), x) for x in to_bar if _SLOT.search(x)):
            _full_path(" and ".join(used), text)
            if folders is not None:
                folders.append(text)
        if verb in ("press", "click", "double"):
            at_file_box = bool(re.fullmatch(r"press\s+alt\+n\s*", ln, re.I) or at_file_box and re.fullmatch(r"press\s+ctrl\+a\s*", ln, re.I)
                               or verb != "press" and _FILE_BOX.fullmatch(fold(next(iter(quoted), ""))))
            at_folder_bar = shell and bool(_FOLDER_BAR.fullmatch(ln) or at_folder_bar and re.fullmatch(r"press\s+ctrl\+a\s*", ln, re.I)
                                           or verb != "press" and "address" in ln.lower())
        if verb == "press":
            at_address = bool(_ADDRESS_KEYS.fullmatch(ln))
        elif verb in ("click", "fill"):
            at_address = False
        done = _put(ln, safe)
        # Whatever the values were: still one line, still the same kind of line.
        if len(done.splitlines()) != 1 or not _LINE.fullmatch(done) or done.split(None, 1)[0].lower() != verb:
            raise ValueError("these values do not fit in its lines")
        if used or ln != raw.strip():
            _picks_nothing_risky(done, verb)
        out.append(done)
    return tuple(out), tuple(addresses)


def _address(template: str, used: list[str], values: dict[str, str]) -> dict[str, str]:
    """The values as they may stand in an address the program itself began, or are one."""
    out = {}
    for a in used:
        v, (head, _, rest) = values[a].strip(), template.partition("{" + a + "}")
        if template.lower().startswith("file:"):
            if head.lower() == "file:///" and template[len(head):].startswith("{" + a + "}"):
                _full_path(a, v)
                v = url_quote(v.replace("\\", "/"), safe="/:")
            else:
                v = url_quote(v, safe="")
        elif re.match(r"https?://", head, re.I) and "/" in head.split("://", 1)[1]:
            v = url_quote(v, safe="" if "?" in head or "#" in head else "/")  # it stays inside the part it is for
        elif re.match(r"https?://", head, re.I) and rest:  # a part of the computer's name: it cannot end that name or bring its own
            if not re.fullmatch(r"\w(?:[\w.-]*\w)?", v):
                raise ValueError(f"{a} must be one plain word here")
        elif head and not SCHEME.match(v) and re.match(r"https?://", head, re.I):
            if not re.fullmatch(r"[\w.-]+(?::\d+)?(?:[/?#][^\s\"\\<>]*)?", v):
                raise ValueError(f"{a} is not an address")
        elif SCHEME.match(v) and urlsplit(v).scheme.lower() not in ("http", "https"):
            raise ValueError(f"{a} is not a web address")
        elif _PATH_ARG.search(a) or v.startswith(("\\\\", "//")):
            _plain_path(a, v)
        out[a] = v
    return out


def _plain_path(arg: str, v: str) -> None:
    """A path on this PC. An address or another computer's folder would be fetched, with the user's name sent along."""
    if SCHEME.match(v) or v.startswith(("\\\\", "//", "\\/", "/\\")) or re.search(r'[<>|?"]|:(?![\\/])', v):
        raise ValueError(f"{arg} must be a path on this PC")


def _picks_nothing_risky(line: str, verb: str) -> None:
    """The author's line was read before a value or a name from the screen stood in it: what it presses now is read again."""
    from .uimap_keys import _SENDS, keys_of

    if verb == "press" and (frozenset(keys_of(line)) in NO_KEYS or re.fullmatch(r"press\s+(?:alt\+)?[ysj]\s*", line, re.I)):
        raise ValueError(f"{line[:40]} is not a key a value may pick")
    for target in map(fold, _QUOTED.findall(line) if verb in ("click", "double", "drag") else ()):
        if _AGREES.fullmatch(target) or _SENDS.fullmatch(target) or NO_CLICKS.search(target):
            raise ValueError(f"{target[:60]!r} is not a control a value may pick: do it step by step")


def _full_path(arg: str, v: str) -> None:
    """A plain full path on a drive of this PC, written the one way that Windows, the app and Echo's own checks all read alike."""
    bad = not re.match(r"[a-z]:[\\/]", v, re.I) or re.search(r'[\x00-\x1f<>|?*":]', v[2:]) or re.search(r"%[^%]+%", v)
    if bad or any(_odd_name(x) for x in re.split(r"[\\/]+", v[3:]) if x):
        raise ValueError(f"{arg} must be a full plain path on this PC, such as C:/Users/name/file.txt")


def _odd_name(x: str) -> bool:
    """.. and names Windows reads as something else: a device, or the same name without its last dot or space."""
    return x != x.rstrip(". ") or bool(re.match(r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|com[\d\u00b9\u00b2\u00b3]|lpt[\d\u00b9\u00b2\u00b3])\s*(?:\.|$)", x))


def _with_names(line: str, names: dict[str, str]) -> str:
    for old, new in names.items():
        line = line.replace(quote(old), quote(new))
    return line


def _said(needs: Any) -> str:
    return ", ".join(f"{k} {v}" for k, v in needs.items()) if isinstance(needs, dict) else str(needs)


def open_lines(app_map: dict, screen: str, lang: str = "en") -> list[str]:
    """Lines that open `screen` from the screen its shortest known link starts at, or []."""
    links = [x for x in app_map.get("links") or [] if screen and x.get("to") == screen and usable(x, lang)]
    for link in sorted(links, key=lambda x: (not link_key(x, lang), len(x.get("how") or []))):
        if key := link_key(link, lang):
            return [f"press {key}"]
        if names := link_names(link, lang):
            return [f"click @{quote(n)}" for n in names]
    return []


@dataclasses.dataclass(frozen=True)
class Look:
    """What is on screen, and which control has the keyboard."""

    view: tuple[Seen, ...] = ()
    focus: tuple[str, str, str] | None = None  # role, name, id


@dataclasses.dataclass(frozen=True)
class Outcome:
    result: str  # holds, fails, unknown
    said: str
    ran: tuple[str, ...] = ()


def _then_enter(rest: Iterable[str]) -> bool:
    """Is a key that can send pressed on the text of this line, before other text is typed?"""
    from .uimap_keys import sending_key

    for ln in rest:
        if ln.split(None, 1)[0].lower() in _TYPES:
            return False
        if sending_key(ln):
            return True
    return False


@dataclasses.dataclass
class _Hands:
    """What a run knows about the keyboard. Only the focus tells where text goes: a new title or a new window does not."""

    start: tuple[str, str, str] | None = None  # the control that had it when the run began: the user's
    before: Look | None = None  # just before the first line since the last text that should move it
    moved_by: str = ""
    clicked: str = ""  # the name that was clicked last
    text_at: tuple[str, str, str] | None = None  # where this run's last text went

    def lands(self, now: Look, app_map: dict, changes: str) -> bool:
        """Is the keyboard where this text is meant to go? Not known means no."""
        from .uimap_keys import TEXT_ROLES, known_field

        if not now.focus or now.focus[0].lower() not in TEXT_ROLES:
            return False
        page = now.focus[0].lower() in ("document", "cell", "axcell")  # the user's own text, not a box
        if page and changes != "document":
            return False
        if known_field(now, app_map) or now.focus == self.text_at and self.before is None:
            return True
        if self.before is None:
            return page
        if self.clicked and fold(self.clicked).rstrip(":") == fold(now.focus[1]).rstrip(":"):
            return True
        return self.before.focus is not None and now.focus not in (self.before.focus, self.start)


async def run(exp: Expansion, app_map: dict, *, send: Callable[[str], Awaitable[str]], look: Callable[[], Awaitable[Look]], clock: Callable[[], float],
              sleep: Callable[[float], Awaitable[None]], app: str = "", file_time: FileTime | None = None, yes_no: tuple[str, str] = ("Yes", "No"),
              site: str = "", address: str = "", trusted: bool = True, open_wait: float = 2.0, result_wait: float = 5.0) -> Outcome:
    """Run an expansion line by line. `send` gives a line to Echo's own way of running lines, with its safety gate, and
    returns "" or why it did not work (a `wait for` that ran out too). The first thing that is not as expected ends it.
    `site`, `address`: the page in a browser. Keys that send and single letters: uimap_keys."""
    from . import uimap_keys

    ran: list[str] = []
    first = await look()
    shows = telling(exp, app_map, list(first.view), app=app, file_time=file_time, trusted=trusted)
    asked = exp.changes != "file" and _asks(first.view, yes_no)  # a program that begins at a question may click its No
    started, typed, hands = clock(), False, _Hands(start=first.focus)

    def stop(why: str, result: str = "fails") -> Outcome:
        return Outcome(result, f"{exp.name} stopped: {why}", tuple(ran))

    for n, line in enumerate(exp.lines):
        verb = line.split(None, 1)[0].lower()
        combo = line.split(None, 1)[1].strip().replace(" ", "") if verb == "press" and " " in line else ""
        if verb in ("click", "double", "open") or combo and (combo.lower() in ("tab", "shift+tab") or not _STAYS.fullmatch(combo)) \
                and not (exp.changes == "document" and _FORMATS.fullmatch(combo)):
            if hands.before is None:
                hands.before = await look()
            hands.moved_by = combo or line[:60]
            hands.clicked = next(iter(_QUOTED.findall(line)), "") if verb in ("click", "double") else ""
        elif combo.lower() in ("enter", "return", "esc", "escape"):
            hands.before = None  # what was open may be gone: the next text goes into a document, or needs a new box
        elif verb in ("type", "paste"):
            waited = 0.0
            while not hands.lands(now := await look(), app_map, exp.changes):
                if waited >= open_wait:
                    why = f"{hands.moved_by} opened nothing to type in, " if hands.before else ""
                    return stop(f"{why}{uimap_keys._where(now)}; nothing was typed")
                await sleep(0.2)
                waited += 0.2
            hands.before, hands.text_at = None, now.focus
        if verb in _TYPES and _then_enter(exp.lines[n + 1:]):  # know the field before anything stands in it
            waited = 0.0
            while uimap_keys.can_send(app_map, app, (now := await look()).view, site=site, address=address, focus=now.focus) and not uimap_keys.known_field(now, app_map) \
                    and verb != "fill":
                if waited >= open_wait:
                    return stop(f"enter comes after this text and can send it here: {uimap_keys._where(now)}, which is not known to be a search field; nothing was typed")
                await sleep(0.2)
                waited += 0.2
        if verb not in ("wait", "read") and not (asked and verb == "click") and _question((await look()).view, yes_no, exp.changes):
            return stop("a Yes/No question is open, which is for the user or the planner to answer; nothing more was pressed")
        if verb in ("press", "hold", "click", "double") and (why := uimap_keys.stop_program(line, await look(), app_map, app, typed=typed, site=site, address=address)):
            return stop(why)
        if error := await send(line):
            return stop(f"{line[:80]}: {error}")
        ran.append(line)
        typed = typed or verb in _TYPES
    for line in exp.reopen:
        if error := await send(line):
            return stop(f"its result could not be read: {error}", "unknown")
        ran.append(line)
    waited, result = 0.0, ""
    while True:
        now = await look()
        result = proof(exp, app_map, list(now.view), started=started, app=app, file_time=file_time, yes_no=yes_no, trusted=trusted)
        if result == "holds" or waited >= result_wait:
            break
        await sleep(0.3)
        waited += 0.3
    if result == "holds" and not shows:
        return Outcome("unknown", f"{exp.name}: its lines ran, but what should show that it worked was so before it started", tuple(ran))
    if result == "holds":
        return Outcome("holds", f"{exp.name}: done and checked", tuple(ran))
    if result == "unknown":
        return Outcome("unknown", f"{exp.name}: its lines ran, but nothing shows whether it worked", tuple(ran))
    return Outcome("fails", failed(exp, app_map, list(now.view)), tuple(ran))


def _shown(text: str) -> str:
    """Text from the screen for the planner. A number is given as it is, other short text in quotes as what it is, and
    long text or several lines not at all: they could pass for Echo's own words or the user's."""
    if re.fullmatch(r"[-+]?[\d.,]{1,20}(?: ?[a-z%\u00b0]{1,6})?", text, re.I):
        return text
    if len(text) > 60 or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text):
        return f"other text ({len(text)} characters)"
    return f"{quote(text)} (text on screen)"


def failed(exp: Expansion, app_map: dict, view: list[Seen]) -> str:
    """What the planner is told when `after` does not hold: facts, no advice."""
    said = []
    for n, want in (_condition(exp.after).get("equals") or {}).items():
        el = find(_field(n), view)
        if _equals(el, str(want)) != "holds":
            said.append(f"{n} is {_shown(el.value) if el.value else 'empty'}, wanted {' '.join(str(want).split())[:60]}" if el else f"{n} is not on screen")
    here = current_screen(app_map, view)
    return f"{exp.name} stopped: {', '.join(said) or 'the result is not on screen'}" + (f"; {here} is open" if here else "")


def note_result(program: dict, worked: bool, lang: str = "") -> None:
    """Count one real run. Two good ones in a row make a program trusted; two bad ones take it away."""
    program["ok" if worked else "bad"] = int(program.get("ok" if worked else "bad") or 0) + 1
    if worked:
        program["bad"] = 0
        if program["ok"] >= TRUST_AFTER:
            program["status"] = "verified"
            if lang and lang not in program.setdefault("langs", []):
                program["langs"].append(lang)
    elif program["bad"] >= 2:
        program["status"], program["ok"] = "refuted", 0
