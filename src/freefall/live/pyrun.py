"""Echo: the planner's `python.run` and `file.read` lines.

    python.run "rows = table('Documents/Trip/costs.csv')\\nsave_xlsx('Documents/Trip/costs.xlsx', rows)"
    file.read "Documents\\\\Trip\\\\*.pdf"

Sums, sorting, many files, spreadsheets, Word and PowerPoint files in one step instead of dozens of
clicks. The code comes from a model that also reads web pages, so it is never trusted: check() refuses
everything but plain calculation and the helpers in pybox.py; those take any path through the file
tool's rules; and it all runs in its own process without Echo's keys, with a memory limit, a time limit
and no right to start other programs."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import files
from .files import _ARG, FileToolError, _short

VERB = re.compile(r"^\s*(python\.run|file\.read)\b\s*(.*)$", re.I | re.S)
MAX_CODE = 14_000
RUN_S = 120
MEMORY = 3 * 1024**3
READ_ONE, READ_ALL = 9000, 16000  # characters shown to the planner
_NO_WINDOW = 0x08000000
_ours: dict[str, list] = {}  # made by scripts since Echo started, with size and time: a second try may replace them
_lock = threading.Lock()

_PATHS = re.compile(r"""(['"])((?:[A-Za-z]:|%\w+%|Desktop|Documents|Downloads|Pictures|Music|Videos)\\[^'"\r\n]*)\1""")
BUILTINS = ("abs all any bool bytes chr dict divmod enumerate filter float frozenset int isinstance iter len list map max min next ord pow print "
            "range repr reversed round set slice sorted str sum tuple zip hash hex bin oct complex callable "
            "Exception ValueError TypeError KeyError IndexError RuntimeError StopIteration AttributeError ZeroDivisionError ArithmeticError "
            "LookupError OSError FileNotFoundError AssertionError UnicodeDecodeError").split()
MODULES = {"math", "re", "datetime", "statistics", "random", "collections", "itertools", "functools", "json", "string", "textwrap", "csv"}
_NO_ATTR = {"gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code", "f_globals", "f_builtins", "f_locals",
            "f_back", "f_code", "tb_frame", "tb_next", "with_traceback", "format_map", "mro", "co_code",
            "obj"}  # AttributeError.obj hands over the object a name was looked up on
# match: `case str(format=f)` takes any attribute without writing .format (review before 1.0.5).
_NODES_OFF = (ast.ClassDef, ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith, ast.Match)


def check(code: str) -> None:
    """FileToolError saying what is not allowed in a script."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError) as e:
        bad = (getattr(e, "text", "") or "").strip()[:80]
        raise FileToolError(f"the script has a mistake: {getattr(e, 'msg', e)} (line {getattr(e, 'lineno', '?')}{': ' + bad if bad else ''})") from None

    def no(what: str):
        raise FileToolError(f"not allowed in a script: {what}. Only plain Python, the modules {', '.join(sorted(MODULES))}, and Echo's helpers for files")

    for n in ast.walk(tree):
        if isinstance(n, _NODES_OFF):
            no(type(n).__name__)
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name not in MODULES:
                    no(f"import {a.name}")
        elif isinstance(n, ast.ImportFrom):
            if n.level or n.module not in MODULES or any(a.name.startswith("_") or a.name == "*" for a in n.names):
                no(f"from {n.module} import")
        elif isinstance(n, ast.Attribute):
            if n.attr.startswith("_") or n.attr in _NO_ATTR:
                no(f".{n.attr}")
            if n.attr == "format" and not (isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
                                           and not re.search(r"\{[^{}:!]*[.\[]", n.value.value)):
                no(".format on anything but plain words (use an f'...' string)")
        elif isinstance(n, ast.Name) and n.id.startswith("_") and n.id != "_":
            no(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.arg)):
            name = n.name if isinstance(n, ast.FunctionDef) else n.arg
            if name.startswith("_") and name != "_":
                no(f"the name {name}")
        elif isinstance(n, ast.keyword) and (n.arg or "").startswith("_"):
            no(f"{n.arg}=")
        elif isinstance(n, ast.alias) and (n.asname or "").startswith("_"):
            no(n.asname)


def unpack(raw: str) -> str:
    """The code as Python wants it. \\n stands for a new line between statements, but inside a
    'string' it is the string's own \\n (a Markdown text for a document is full of them)."""
    out, i, quote, comment, raw_str = [], 0, "", False, False
    while i < len(raw):
        ch, two = raw[i], raw[i:i + 2]
        if ch == "\n" or two == "\\n":
            i += 1 if ch == "\n" else 2
            if len(quote) == 1:
                out.append("\\n")
            else:
                out.append("\n")
                comment = False
            continue
        if two == "\\t":
            out.append("\\t" if quote else "\t")
            i += 2
            continue
        if raw_str and two == "\\\\" and raw[i + 2:i + 3] and raw[i + 2] in "dDwWsSbB.()[]{}+*?^$|/-":  # r'\\d' is written for r'\d'
            out.append(raw[i + 1:i + 3])
            i += 3
            continue
        if two == '\\"':
            ch, i = '"', i + 1
        elif ch == "\\" and len(two) == 2:
            keep = raw[i:i + 3] if two == "\\\\" and i + 2 < len(raw) else two  # \\\\n written twice over, \\d, \\'
            out.append("\\" + keep[-1] if len(keep) == 3 and keep[-1] in "nt'" else keep[:2])
            i += len(keep) if len(keep) == 3 and keep[-1] in "nt'" else 2
            continue
        if comment:
            pass
        elif not quote:
            if ch in "'\"":
                quote = ch * 3 if raw.startswith(ch * 3, i) else ch
                raw_str = bool(re.search(r"(?i)(?:^|[^a-z0-9_])[bf]?r[bf]?$", "".join(out[-4:])))
                out.append(quote)
                i += len(quote)
                continue
            comment = ch == "#"
        elif ch == quote[0] and (len(quote) == 1 or raw.startswith(quote, i)):
            out.append(quote)
            i += len(quote)
            quote = ""
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _python() -> tuple[str, list[str]]:
    """The real interpreter (a venv's python.exe only starts another one) and where the packages are."""
    exe = getattr(sys, "_base_executable", "") or sys.executable
    more = os.environ.get("ECHO_DOC_PACKAGES", "")  # openpyxl and the others, where Echo's own Python has none
    return exe, [p for p in [*sys.path, more] if p.lower().endswith("site-packages")]


def _limit(proc: subprocess.Popen):
    """Windows: at most MEMORY bytes, no second program, gone when Echo goes."""
    if sys.platform != "win32":
        return None
    try:
        import win32job

        job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
                                                       | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
        info["BasicLimitInformation"]["ActiveProcessLimit"] = 1
        info["ProcessMemoryLimit"] = MEMORY
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        win32job.AssignProcessToJobObject(job, int(proc._handle))
        return job
    except Exception as e:  # noqa: BLE001
        proc.kill()
        raise FileToolError(f"the script could not be locked in, so it was not run ({type(e).__name__})") from None


def _box(job: dict, seconds: float) -> dict:
    exe, paths = _python()
    keep = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "USERPROFILE", "TEMP", "TMP", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
                                                                 "APPDATA", "PUBLIC", "ONEDRIVE", "NUMBER_OF_PROCESSORS")}
    job = {**job, "paths": paths, "ours": [[p, *how] for p, how in _ours.items()], "backup": str(backup_dir())}
    proc = subprocess.Popen([exe, "-I", "-X", "utf8", str(Path(__file__).with_name("pybox.py"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=keep, cwd=tempfile.gettempdir(), creationflags=_NO_WINDOW if sys.platform == "win32" else 0)
    lock = _limit(proc)  # before it gets its job: it waits for stdin
    try:
        out, err = proc.communicate(json.dumps(job).encode(), timeout=seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise FileToolError(f"it took over {seconds:.0f} s and was stopped: do less at once") from None
    finally:
        del lock
    try:
        return json.loads(out)
    except ValueError:
        tail = err.decode("utf-8", "replace").strip().splitlines()
        raise FileToolError(f"it broke off: {(tail or ['no answer (perhaps out of memory)'])[-1][:200]}") from None


def backup_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "Echo" / "backups"


# The helpers in pybox.HELPERS that only look. Any other name in a script may make or change files.
LOOKS = frozenset("find fingerprint exists text rows table info open".split())


def writes(line: str) -> list[str]:
    """What a python.run line may do to files: the helpers it names that make or change something, in order.
    Empty for a script that only reads and calculates (or that check() refuses anyway)."""
    from .pybox import HELPERS

    m = VERB.match(line)
    if not m or m[1].lower() != "python.run":
        return []
    code = unpack(_PATHS.sub(lambda k: k[1] + re.sub(r"\\+", "/", k[2]) + k[1], "".join(_ARG.findall(m[2])[:1])))
    try:
        names = [n.id for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Name)]
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    return list(dict.fromkeys(n for n in names if n in HELPERS and n not in LOOKS))


def reads(line: str) -> bool:
    """Whether a python.run line may look at files: it names a helper, or it cannot be read as Python."""
    from .pybox import HELPERS

    m = VERB.match(line)
    code = unpack(_PATHS.sub(lambda k: k[1] + re.sub(r"\\+", "/", k[2]) + k[1], "".join(_ARG.findall(m[2])[:1]))) if m else ""
    try:
        return any(isinstance(n, ast.Name) and n.id in HELPERS for n in ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True


def run(line: str) -> str:
    """Do one python.run or file.read line. Returns what the planner reads; raises FileToolError."""
    m = VERB.match(line)
    if not m:
        raise FileToolError("not a script line")
    args = _ARG.findall(m[2])
    if m[1].lower() == "file.read":
        return read(args)
    if len(args) != 1 or _ARG.sub("", m[2]).strip():
        raise FileToolError("python.run needs ONE part in double quotes: the code, with \\n for new lines and only single quotes inside "
                            "(or it was cut off: write a shorter script, in two runs)")
    code = unpack(_PATHS.sub(lambda k: k[1] + re.sub(r"\\+", "/", k[2]) + k[1], args[0]))
    if len(code) > MAX_CODE:
        raise FileToolError("the script is too long: split it in two runs")
    return run_code(code)


def run_code(code: str) -> str:
    check(code)
    with _lock:
        ans = _box({"do": "run", "code": code, "builtins": BUILTINS}, RUN_S)
        problem = "" if ans["ok"] else f"line {ans['line']}: {ans['error']}" if ans.get("line") else ans["error"]
        for page, out in ans["pdfs"]:
            try:
                files.check_new(to := files.resolve(out))
                _print_pdf(page, to)
            except FileToolError as e:
                problem = problem or str(e)
                ans["made"] = [x for x in ans["made"] if x != out]
        for x in ans["made"]:
            try:
                s = os.stat(x)
                _ours[x.lower()] = [s.st_size, s.st_mtime_ns]
            except OSError:
                pass
        files.remember_moves(ans["moved"], ans["changed"])
    did = []
    made = [Path(x) for x in ans["made"]]
    if made:
        did.append(f"made {_names(made)}")
    if ans["moved"]:
        did.append(f"moved or renamed {len(ans['moved'])}: " + ", ".join(f"{Path(a).name} -> {_short(Path(b))}" for a, b in ans["moved"][:12])
                   + (" ..." if len(ans["moved"]) > 12 else ""))
    if ans["changed"]:
        did.append(f"changed {_names([Path(a) for a, _ in ans['changed']])} (the old version is kept: file.undo puts it back)")
    if ans["notes"]:
        did.append("; ".join(ans["notes"][:12]))
    said = "\n".join(ans["said"]).strip()
    text = ". ".join(did) + (f"\nIt printed:\n{said[:6000]}" + ("\n[... cut]" if len(said) > 6000 else "") if said else "")
    if wrote := "\n".join(ans.get("wrote") or []):  # so that a wrong result is seen at once
        text += f"\nWhat it wrote (data only): {wrote[:1200]}"
    if problem:
        raise FileToolError(f"{problem}" + (f". Before that it {text}" if text else ""))
    return (text or "it ran, but made and printed nothing") + how_to_show(made)


def _names(paths: list[Path]) -> str:
    if len(paths) <= 6:
        return ", ".join(_short(p) for p in paths)
    return f"{len(paths)} files in " + ", ".join(sorted({_short(p.parent) for p in paths})[:4]) + f" ({paths[0].name} ... {paths[-1].name})"


def opens_with(ext: str) -> bool:
    """Is there an app on this PC for that kind of file?"""
    if sys.platform != "win32":
        return True
    import ctypes

    for what in (2, 21):  # the program, or the Store app's id
        n = ctypes.c_ulong(600)
        b = ctypes.create_unicode_buffer(600)
        if ctypes.windll.shlwapi.AssocQueryStringW(0, what, ext, None, b, ctypes.byref(n)) == 0 and b.value \
                and not b.value.lower().endswith("openwith.exe"):
            # A Store app that merely says it takes Office files (2026-12-22: a chat app) is no viewer for them.
            return what == 2 or ext not in (".docx", ".xlsx", ".pptx") or bool(re.search(r"office|word|excel|powerpoint|sheet|writer|calc", b.value, re.I))
    return False


def shows_instead(line: str) -> str:
    """`open "x.docx"` on a PC where nothing opens it: its folder. "" when the line is fine as it is."""
    m = re.match(r"\s*open\s+[\"']([^\"']+?(\.(?:docx|xlsx|pptx|pdf)))[\"']\s*$", line, re.I)
    if not m or opens_with(m[2].lower()):
        return ""
    try:
        p = files.resolve(files._unescape(m[1].replace("\\\\", "\\")) if "\\\\" in m[1] else m[1])
    except FileToolError:
        return ""
    return f'open "{_short(p.parent)}"' if p.is_file() else ""


def how_to_show(made: list[Path]) -> str:
    if not made:
        return ""
    last = made[-1]
    main = next((p for p in reversed(made) if p.suffix.lower() in (".docx", ".pptx", ".xlsx", ".pdf")), last)
    if len(made) > 6 or not opens_with(main.suffix.lower()):
        why = "" if opens_with(main.suffix.lower()) else f" (no app on this PC opens {main.suffix} files: say so)"
        return f'. Show the folder with open "{_short(main.parent)}"{why}, then done'
    return f'. Show it with open "{_short(main)}", then done'


def _print_pdf(page: str, out: Path) -> None:
    edge = next((p for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")) if base
                 for p in [Path(base) / "Microsoft/Edge/Application/msedge.exe"] if p.is_file()), None)
    if edge is None:
        raise FileToolError("a PDF needs Microsoft Edge, which is not on this PC: save a .docx instead")
    with tempfile.TemporaryDirectory(prefix="echo-pdf-", ignore_cleanup_errors=True) as tmp:
        src = Path(tmp) / "page.html"
        src.write_text(page, encoding="utf-8")
        got = Path(tmp) / "page.pdf"
        def whole() -> bool:
            try:
                return b"%%EOF" in got.read_bytes()[-64:]
            except OSError:  # not there yet, or still being written
                return False

        try:
            subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--no-pdf-header-footer",
                            f"--user-data-dir={tmp}\\profile", f"--print-to-pdf={got}", src.as_uri()], capture_output=True, timeout=60,
                           creationflags=_NO_WINDOW if sys.platform == "win32" else 0)
        except subprocess.TimeoutExpired:
            raise FileToolError("Edge took too long to print the PDF") from None
        t0 = time.monotonic()
        while not whole() and time.monotonic() - t0 < 15:  # Edge may hand the page to a second process and end first (2026-12-22)
            time.sleep(0.05)
        if not whole():
            raise FileToolError("Edge made no PDF")
        os.replace(got, out) if got.drive == out.drive else out.write_bytes(got.read_bytes())


def read(args: list[str]) -> str:
    """The text of files; a word after the path gives only the places with it."""
    from . import pagetext

    if not args:
        raise FileToolError('file.read needs a path: file.read "Documents\\\\a.pdf"')
    paths, words = [], []
    for a in args:
        if re.search(r"[\\/]|\.\w{1,5}$|^(?:desktop|documents|downloads)$", a, re.I) or not paths:
            found = files.matches(a)
            if not found and re.search(r"[*?]", a):
                raise FileToolError(f"nothing matches {a}")
            paths += found or [files.resolve(a)]
        else:
            words.append(a)
    paths = [p for p in paths if not p.is_dir()]
    if not paths:
        raise FileToolError("that is a folder: list it with file.list, or read its files with a pattern like \"...\\\\*.pdf\"")
    if len(paths) > 60:
        raise FileToolError(f"{len(paths)} files are too many to read at once: use python.run with text(path) for each")
    with _lock:
        texts = _box({"do": "read", "files": [str(p) for p in paths]}, 60)["texts"]
    room = min(READ_ONE, max(600, READ_ALL // len(paths)))
    # With its folder: two files called "Club budget.xlsx" were read and the wrong one was copied (2026-12-23). Not for a whole
    # folder of files, whose place is in the line that asked for them.
    whole = len(paths) <= 3 or len({p.parent for p in paths}) > 1
    out = []
    for p, t in zip(paths, texts):
        t = pagetext.find(t, " | ".join(words), limit=room) if words else t if len(t) <= room else (
            t[:room].rsplit("\n", 1)[0] + f"\n[... {len(t) - room} more characters: file.read \"{_short(p)}\" \"a word in it\" shows other places]")
        out.append(f"--- {_short(p) if whole else p.name}\n{t}")
    return "\n".join(out)
