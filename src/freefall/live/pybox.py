"""Echo: the small locked process that reads documents and runs a planner's `python.run` script.

Started by pyrun.py as `python -I pybox.py`, one job per process: JSON on stdin, JSON on stdout.
The script was checked by pyrun.check first. Here it gets no imports, no open(), no other programs:
only the plain functions below, and every path they are given goes through files.resolve (the user's
own folders) at the moment it is used. Nothing is deleted. A file that exists is only changed by
replace_text / set_cells / add_rows, after a copy of it was put in Echo's backup folder."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"echo_{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class NS:
    """A module with only its harmless functions."""

    def __init__(self, **k):
        self.__dict__.update(k)


def modules() -> dict:
    import collections
    import csv
    import datetime
    import functools
    import itertools
    import json as js
    import math
    import random
    import re
    import statistics
    import string
    import textwrap

    def some(mod, names):
        return NS(**{n: getattr(mod, n) for n in names.split() if hasattr(mod, n)})

    public = lambda mod: NS(**{n: getattr(mod, n) for n in dir(mod) if not n.startswith("_")})  # noqa: E731
    return {
        "math": public(math), "itertools": public(itertools),
        "re": some(re, "sub subn match search fullmatch findall finditer split escape compile I IGNORECASE M MULTILINE S DOTALL X VERBOSE"),
        "datetime": some(datetime, "date datetime time timedelta timezone"),
        "statistics": some(statistics, "mean median mode stdev pstdev variance quantiles fmean harmonic_mean correlation linear_regression"),
        "random": some(random, "random randint choice choices sample shuffle uniform gauss seed randrange"),
        "collections": some(collections, "Counter defaultdict OrderedDict deque"),
        "functools": some(functools, "reduce"),
        "json": some(js, "loads dumps"),
        "string": some(string, "ascii_letters ascii_lowercase ascii_uppercase digits punctuation"),
        # They read and write what the script hands them (lines, open(), a list), never a file by name.
        "csv": some(csv, "reader DictReader writer DictWriter QUOTE_ALL QUOTE_MINIMAL QUOTE_NONE QUOTE_NONNUMERIC"),
        "textwrap": some(textwrap, "wrap fill shorten dedent indent"),
    }


def _stamp(path) -> list:
    try:
        s = os.stat(path)
        return [s.st_size, s.st_mtime_ns]
    except OSError:
        return []


class Tools:
    """What a script can do to files."""

    def __init__(self, job: dict):
        self.files, self.office = _load("files"), _load("office")
        self.ours = {x for x, *how in job.get("ours", []) if _stamp(x) == how}  # changed since by someone else: no longer ours
        self.backup = Path(job["backup"])
        self.made: list[str] = []
        self.moved: list[list[str]] = []  # [where it was, where it is]
        self.changed: list[list[str]] = []  # [file, its copy]
        self.pdfs: list[list[str]] = []  # [html file, pdf wanted]
        self.notes: list[str] = []
        self.texts: list[str] = []  # how the texts it wrote begin: shown when the script prints nothing itself
        self.sources: list[str] = []  # the texts it read
        self.code = str(job.get("code") or "")
        self.used = 0

    def _path(self, raw) -> Path:
        self.used += 1
        if self.used > 20_000:
            raise self.files.FileToolError("too many files in one script")
        return self.files.resolve(str(raw))

    def _in(self, raw) -> Path:
        p = self._path(raw)
        if not p.exists():
            raise self.files.FileToolError(f"not found: {self.files._short(p)}")
        return p

    def _out(self, raw, *kinds) -> Path:
        p = self._path(raw)
        self.files.check_new(p)
        if kinds and p.suffix.lower() not in kinds:
            raise self.files.FileToolError(f"{raw}: the name must end in {' or '.join(kinds)}")
        if p.exists() and str(p).lower() not in self.ours:
            raise self.files.FileToolError(f"already exists, not overwritten: {self.files._short(p)} (pick another name; when the user wants "
                                          "this very file changed: rewrite(path, words) or replace_text, its old version is kept)")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _did(self, p: Path, what: str = "") -> str:
        self.ours.add(str(p).lower())
        if str(p) not in self.made:
            self.made.append(str(p))
        if what:
            self.notes.append(f"{self.files._short(p)}: {what}")
        return str(p)

    def _keep_copy(self, p: Path) -> None:
        """Before a file of the user's is changed."""
        if str(p).lower() in self.ours or any(a == str(p) for a, _ in self.changed):
            return
        self.backup.mkdir(parents=True, exist_ok=True)
        to = self.backup / f"{time.strftime('%Y%m%d-%H%M%S')}-{len(self.changed)}-{p.name}"
        shutil.copy2(p, to)
        self.changed.append([str(p), str(to)])

    # ---- looking
    def find(self, pattern, inside=None):
        return [str(p) for p in self.files.matches(str(pattern) if inside is None else f"{inside}\\{pattern}")]

    def exists(self, path):
        return self._path(path).exists()

    def text(self, path):
        got = self.office.read_text(self._in(path))
        self.sources.append(str(got))
        return got

    def _not_glued(self, text) -> str:
        """Seven chapters were put into one document as "This is the textof chapter 1": cut and joined without the space (2026-12-23)."""
        known = {w for t in self.sources for w in re.findall(r"[^\W\d_]+", t)}
        out = re.findall(r"[^\W\d_]{5,}", str(text))
        # A word the script writes itself is meant ("web site" -> "website"); Chinese, Japanese and Thai lines are joined without a space.
        new = {w for w in out if w not in known and w not in self.code and not re.search(r"[\u0e00-\u0eff\u2e80-\ua4cf\uf900-\uffef]", w)}
        # Only a space or a line break between the two can get lost: "user_name", "well-known" and "informa-" at a line's end are joined on purpose.
        if new and (bad := sorted({m[1] + m[2] for t in self.sources for m in re.finditer(r"(?<![^\W\d_])([^\W\d_]+)\s+(?=([^\W\d_]+))", t) if m[1] + m[2] in new})) and sum(map(out.count, bad)) > 1:  # one may be meant: "note book", "notebook"
            raise self.files.FileToolError(f"nothing was saved: words of the text that was read are stuck together ({', '.join(bad[:4])}). Keep the space or the line break where you cut and join, and run it again")
        return text

    def rows(self, path, sheet=None):
        return self.office.read_rows(self._in(path), sheet)

    def table(self, path, sheet=None):
        rows = self.office.read_rows(self._in(path), sheet)
        head = [str(h if h is not None else f"col{i + 1}").strip() for i, h in enumerate(rows[0])] if rows else []
        return [dict(zip(head, r)) for r in rows[1:]]

    def info(self, path):
        import datetime

        p = self._in(path)
        s = p.stat()
        when = datetime.datetime.fromtimestamp(s.st_mtime)
        d = {"path": str(p), "name": p.name, "stem": p.stem, "ext": p.suffix.lower(), "folder": str(p.parent), "size": s.st_size, "changed": when,
             "date": when.date(), "is_folder": p.is_dir()}
        if d["ext"] in self.office.PICTURES:
            from PIL import Image

            with Image.open(p) as im:
                d["width"], d["height"] = im.size
        return d

    # ---- making
    def save_text(self, path, text):
        self._not_glued(text)
        p = self._out(path)
        p.write_text(str(text), encoding="utf-8")
        self.texts.append(f"[{p.name} begins] {str(text)[:500]}")
        return self._did(p)

    def rewrite(self, path, text):
        """New content for a text file that exists; what stood there is kept for file.undo."""
        self._not_glued(text)
        p = self._in(path)
        self.files.check_new(p)
        if p.is_dir() or p.suffix.lower() in (".docx", ".xlsx", ".pptx", ".pdf", ".zip") or p.suffix.lower() in self.office.PICTURES:
            raise self.files.FileToolError("rewrite is for text files (notes, code, csv)")
        raw = p.read_bytes()
        self.office.plain(p)  # a file that is no text is not touched
        self._keep_copy(p)
        words = str(text)
        if b"\r\n" in raw:
            words = words.replace("\r\n", "\n").replace("\n", "\r\n")
        p.write_bytes(words.encode("utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "utf-8"))
        self.texts.append(f"[{p.name} begins] {str(text)[:500]}")
        self.notes.append(f"{self.files._short(p)}: rewritten")
        return str(p)

    def open(self, path, mode="r", *_, **__):
        """What scripts are used to; it only reads."""
        import io

        if set(str(mode)) & set("wax+b"):
            raise self.files.FileToolError("open() only reads text here: write with save_text (a new file) or rewrite (one that exists)")
        return io.StringIO(self.office.plain(self._in(path)))

    def fingerprint(self, path):
        """The same for two files with the same content, whatever their names."""
        import hashlib

        with open(self._in(path), "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()[:24]

    def _cells(self, rows):
        """Rows for a CSV file: a text that Excel would run as a formula gets a ' in front."""
        return [["'" + c if isinstance(c, str) and re.match(r"\s*[=@+\-].*[(|!]", c, re.S) else c for c in r] for r in self.office.as_rows(rows)]

    def save_csv(self, path, rows):
        import csv

        p = self._out(path, ".csv", ".tsv")
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f, delimiter="\t" if p.suffix.lower() == ".tsv" else ",").writerows(self._cells(rows))
        return self._did(p)

    def save_xlsx(self, path, sheets, charts=()):
        p = self._out(path, ".xlsx")
        return self._did(p, self.office.save_xlsx(p, sheets, charts))

    def save_docx(self, path, markdown):
        self._not_glued(markdown)
        p = self._out(path, ".docx")
        return self._did(p, self.office.save_docx(p, markdown, self._in))

    def save_pptx(self, path, markdown, look="light"):
        p = self._out(path, ".pptx")
        return self._did(p, self.office.save_pptx(p, markdown, self._in, look))

    def save_pdf(self, path, markdown):
        self._not_glued(markdown)
        p = self._out(path, ".pdf")
        page = self.office.html_page(markdown, self._in)
        self.pdfs.append([page, str(p)])  # Edge prints it after this process ends
        return self._did(p)

    def picture(self, source, path, size=None, rotate=0, gray=False, crop=None, quality=88):
        # 90 turns right here and left in most libraries: a number does not say which (2026-12-22: a poster came out
        # turned the wrong way), so the side is a word.
        turn = {"right": 90, "left": -90, "180": 180, "-180": 180, "0": 0}.get(str(rotate).strip().lower())
        if turn is None:
            raise self.files.FileToolError("say which way: rotate='right' or rotate='left' (90 degrees), or rotate=180")
        p = self._out(path, *self.office.PICTURES)
        self.office.picture(self._in(source), p, size, turn, gray, crop, quality)
        return self._did(p)

    def chart(self, path, rows, kind="bar", title=""):
        p = self._out(path, ".png")
        return self._did(p, self.office.chart(p, rows, str(kind), str(title)))

    def zip_files(self, path, items):
        p = self._out(path, ".zip")
        what = self.files.zip_to(p, [self._in(i) for i in ([items] if isinstance(items, str) else items)])
        return self._did(p, what)

    # ---- moving
    def folder(self, path):
        p = self._path(path)
        self.files.check_name(p)
        p.mkdir(parents=True, exist_ok=True)
        return str(p)

    def _place(self, src, dst: Path, copy=False):
        p = self._in(src)
        if dst.is_dir():
            dst = dst / p.name
        self.files.check_move(p, dst, copy)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            self.files.copy_to(p, dst)
            return self._did(dst)
        shutil.move(str(p), str(dst))
        if str(p).lower() in self.ours:
            self.ours.add(str(dst).lower())
        self.moved.append([str(p), str(dst)])
        return str(dst)

    def move(self, source, to):
        d = self._path(to)
        if not d.exists() and not d.suffix:
            self.files.check_name(d)
            d.mkdir(parents=True)
        return self._place(source, d)

    def copy(self, source, to, replace=False):
        """replace: over a file of the same name (its old version is kept). 2026-12-23: "bring the stick up to date" left "members (old).txt" beside each."""
        d = self._path(to)
        p = self._in(source)
        there = d / p.name if d.is_dir() else d
        if replace and there.is_file():
            if p.is_dir() or there.samefile(p):
                raise self.files.FileToolError(f"{p.name} is not copied over itself")
            self.files.check_new(there)
            self._keep_copy(there)
            shutil.copy2(p, there)
            return str(there)
        if not d.exists() and not d.suffix:
            self.files.check_name(d)
            d.mkdir(parents=True)
        return self._place(source, d, copy=True)

    def rename(self, source, name):
        return self._place(source, self.files.new_name(self._in(source), str(name)))

    # ---- changing a file that exists (its old version is kept)
    def replace_text(self, path, old, new=None):
        p = self._in(path)
        pairs = old if isinstance(old, dict) else {old: new}
        kind = p.suffix.lower()
        self.files.check_new(p)
        if kind in (".docx", ".pptx"):
            n = self._in_office(p, pairs)
        elif kind in (".xlsx", ".pdf", ".zip") or kind in self.office.PICTURES:
            raise self.files.FileToolError(f"replace_text changes text, Word and PowerPoint files, not {kind}")
        else:
            raw = p.read_bytes()
            text = self.office.plain(p)
            n = sum(text.count(str(a)) for a in pairs)
            if n:
                self._keep_copy(p)
                for a, b in pairs.items():
                    text = text.replace(str(a), str(b))
                enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "utf-8"
                p.write_bytes(text.encode(enc))
        if not n:
            raise self.files.FileToolError(f"none of that text is in {p.name}: read it first and copy the exact words")
        self.notes.append(f"{self.files._short(p)}: {n} place(s) changed")
        return n

    def _in_office(self, p: Path, pairs) -> int:
        d, paras = self.office.paragraphs(p)
        n = sum(self.office.swap(q.runs, str(a), str(b)) for q in paras for a, b in pairs.items())
        if n:
            self._keep_copy(p)
            d.save(str(p))
        return n

    def edit_slides(self, path, order=None, add=None):
        """A deck that is there, with its own look: which slides stay and in what order, and lines at the end of a slide."""
        p = self._in(path)
        self.files.check_new(p)
        d, did = self.office.edit_pptx(p, order, add)
        self._keep_copy(p)
        d.save(str(p))
        self.notes.append(f"{self.files._short(p)}: {did}")

    def set_cells(self, path, cells, sheet=None):
        p = self._in(path)
        self._keep_copy(p)
        self.notes.append(f"{self.files._short(p)}: {self.office.edit_xlsx(p, cells, (), sheet)}")

    def add_rows(self, path, rows, sheet=None):
        p = self._in(path)
        self._keep_copy(p)
        if p.suffix.lower() == ".csv":
            import csv
            import io

            out = io.StringIO()
            csv.writer(out, lineterminator="\n").writerows(self._cells(rows))
            old = p.read_bytes()
            p.write_bytes(old + (b"" if not old or old.endswith(b"\n") else b"\n") + out.getvalue().encode())
        else:
            self.notes.append(f"{self.files._short(p)}: {self.office.edit_xlsx(p, None, rows, sheet)}")


HELPERS = ("find fingerprint exists text rows table info save_text save_csv save_xlsx save_docx save_pptx save_pdf picture chart zip_files folder move copy "
           "rename replace_text edit_slides rewrite set_cells add_rows open").split()


_NEVER = ("socket.", "subprocess.", "ctypes.dlopen", "ctypes.dlsym", "ctypes.cdata", "os.system", "os.exec", "os.spawn", "os.startfile", "os.posix_spawn",
          "_winapi.CreateProcess", "_winapi.CreateJunction", "os.link", "os.symlink", "os.chmod", "os.kill", "urllib.Request",
          "http.client.", "ftplib.", "smtplib.", "winreg.SetValue", "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.LoadKey",
          "winreg.SaveKey", "winreg.ConnectRegistry", "msvcrt.locking", "mmap.__new__")


def lock(tools: Tools, job: dict) -> None:
    """The second wall, for a script that got past pyrun.check: from here on this process cannot use the network, load
    a DLL, start a program, or touch files outside the user's own folders. A hook like this cannot be taken off again."""
    import tempfile

    f = tools.files
    f.roots(), f._own_place(Path("C:\\x\\y"))  # they load what they need from Windows now, before that is closed
    norm = lambda p: os.path.normcase(os.path.abspath(p))  # noqa: E731
    temp = [norm(tempfile.gettempdir()), norm(os.path.realpath(tempfile.gettempdir())), norm(tools.backup)]
    program = [norm(p) for p in (sys.prefix, sys.base_prefix, HERE, *sys.path) if p]
    home = norm(Path.home())
    made: set[str] = set()

    def under(p: str, tops) -> bool:
        return any(p == t or p.startswith(t.rstrip("\\") + "\\") for t in tops)

    def ours(p: str) -> bool:
        if under(p, temp):
            return True
        try:
            f.resolve(p)
            return True
        except Exception:  # noqa: BLE001 - not one of the user's folders
            return False

    def refuse(what):
        raise PermissionError(f"not allowed in a script: {what}")

    def hook(event: str, args) -> None:
        if event.startswith(_NEVER):
            refuse(event)
        if event == "open":
            path, mode, flags = args
            if path is None or isinstance(path, int):
                return
            p = norm(os.fsdecode(path))
            write = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(
                (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if write:
                if not ours(p):
                    refuse("writing there")
                if not os.path.exists(p):
                    made.add(p)
            elif under(p, [home]) and not under(p, program) and not ours(p):
                refuse("reading there")
        elif event in ("os.remove", "os.rmdir", "shutil.rmtree"):
            p = norm(os.fsdecode(args[0]))
            if p not in made and not under(p, temp[:2]):  # a library's own temporary file
                refuse("deleting")
        elif event in ("os.rename", "shutil.move"):
            if not all(ours(norm(os.fsdecode(a))) for a in args[:2]):
                refuse("moving there")
        elif event == "os.mkdir" and not ours(norm(os.fsdecode(args[0]))):
            refuse("a folder there")

    sys.addaudithook(hook)


def run_script(job: dict, tools: Tools) -> dict:
    import builtins
    import traceback

    said: list[str] = []

    def out(*a, sep=" ", end="\n", **_):
        if sum(map(len, said)) < 20_000:
            said.append(str(sep)[:200].join(str(x) for x in a)[:8000] + ("" if end == "\n" else str(end)[:200]))

    mods = modules()
    import _strptime  # datetime.strptime asks for it by name, from inside

    def imp(name, g=None, loc=None, names=(), level=0):
        if name == "_strptime":  # the script itself cannot write this name (see check in pyrun.py)
            return _strptime
        if name not in mods or level:
            raise ImportError(f"{name} is not available")
        return mods[name]

    safe = {k: getattr(builtins, k) for k in job["builtins"]}
    safe.update(print=out, __import__=imp)
    env = {"__builtins__": safe, "__name__": "script", **{h: getattr(tools, h) for h in HELPERS}}
    try:
        exec(compile(job["code"], "script", "exec"), env)
    except BaseException as e:  # noqa: BLE001 - told to the planner
        line = next((f.lineno for f in reversed(traceback.extract_tb(e.__traceback__)) if f.filename == "script"), None)
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:600], "line": line, "said": said}
    return {"ok": True, "said": said}


def main() -> None:
    job = json.loads(sys.stdin.buffer.read())
    sys.path[:0] = job.get("paths", [])
    real, sys.stdout = sys.stdout, sys.stderr  # a library that prints must not spoil the answer
    tools = Tools(job)
    lock(tools, job)
    if job["do"] == "pages":  # web pages are parsed here too: a hostile one can cost time and memory
        ans = {"ok": True, "pages": [tools.office.page_text(h) for h in job["pages"]]}
    elif job["do"] == "read":
        texts = []
        for f in job["files"]:
            try:
                texts.append(tools.office.read_text(tools._in(f)))
            except Exception as e:  # noqa: BLE001 - one bad file must not hide the others
                texts.append(f"(could not read it: {e})"[:300])
        ans = {"ok": True, "texts": [t[:400_000] for t in texts]}
    else:
        ans = run_script(job, tools)
        ans.update(made=tools.made, moved=tools.moved, changed=tools.changed, pdfs=tools.pdfs, notes=tools.notes, wrote=[] if ans["said"] else tools.texts[:3])
    real.buffer.write(json.dumps(ans, default=str).encode())
    real.flush()


if __name__ == "__main__":
    main()
