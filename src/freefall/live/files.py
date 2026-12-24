"""Echo's safe file tool: folders and files without clicking.

The planner writes lines like

    file.mkdir "Desktop\\Echo Test"
    file.write "Documents\\Trip\\list.txt" "milk\\neggs"
    file.copy "Downloads\\photo.png" "Pictures"
    file.move "Desktop\\notes.txt" "Documents\\Notes"
    file.rename "Desktop\\a.txt" "b.txt"
    file.move "C:\\Trip\\*.jpg" "C:\\Trip\\Photos"      (a pattern: all of them at once)
    file.zip "Documents\\trip.zip" "Documents\\Trip\\*.pdf"
    file.unzip "Downloads\\a.zip" "Downloads\\a"
    file.find "invoice" "Documents"
    file.list "Downloads"
    file.undo

Everything stays inside the user's own folders (the user profile except AppData)
and folders of theirs elsewhere on a local disk; Windows, installed programs and
network places are off limits. Nothing is ever deleted or overwritten: a name that
exists already is an error, and the planner picks another name or asks. Moves and
renames are remembered, so file.undo puts them back. Plain Python file calls, no shell.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

VERB = re.compile(r"^\s*file\.(mkdir|write|copy|move|rename|list|zip|unzip|find|undo)\b\s*(.*)$", re.I)
_ARG = re.compile(r'"((?:[^"\\]|\\.)*)"')
MAX_WRITE = 200_000
MAX_LIST = 60
MAX_MANY = 5000  # files one pattern may touch

# Windows known folders (they may live in OneDrive).
_KNOWN = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}


class FileToolError(Exception):
    pass


def _known_folder(name: str) -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    if sys.platform == "win32":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

            u = uuid.UUID(_KNOWN[name])
            g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
                out = Path(p.value)
                ctypes.windll.ole32.CoTaskMemFree(p)
                return out
        except Exception:  # noqa: BLE001 - fall back to the usual place
            pass
    return home / name.capitalize()


def roots() -> list[Path]:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return [home] + [_known_folder(n) for n in _KNOWN]


def _plain(raw: str) -> str:
    """Backslashes, and only the variables that name a user folder filled in: the others may hold a key, and
    what a path becomes is shown to the planner."""
    s = raw.strip().strip('"').replace("/", "\\")

    def var(m):
        name = m[1].upper()
        if name not in ("USERPROFILE", "ONEDRIVE", "PUBLIC", "HOMEDRIVE", "HOMEPATH", "USERNAME", "SYSTEMDRIVE"):
            raise FileToolError(f"not allowed in a path: %{m[1]}%")
        return os.environ.get(name, m[0])

    return re.sub(r"%([^%\\]+)%", var, s) if s.count("%") > 1 and re.search(r"%[A-Za-z_()0-9]+%", s) else s


def resolve(raw: str) -> Path:
    """A user path ("Desktop\\X", "%USERPROFILE%\\Documents\\Y", "C:\\Users\\me\\Z") inside the
    user's folders, or FileToolError."""
    s = _plain(raw)
    if s.startswith("\\\\"):
        raise FileToolError(f"not allowed: {raw} (a network place)")
    s = re.sub(r"\\+", r"\\", s)
    if not s:
        raise FileToolError("empty path")
    first, _, rest = s.partition("\\")
    if first.lower() in _KNOWN:
        p = _known_folder(first.lower()) / rest if rest else _known_folder(first.lower())
    elif first.lower() in ("~", "home") or (not os.path.isabs(s) and not re.match(r"^[a-z]:", s, re.I)):
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        p = home / (rest if first.lower() in ("~", "home") else s)
    else:
        p = Path(s)
    p = Path(os.path.abspath(p))
    _check_allowed(raw, p, os.path.abspath)
    # Where it really leads: "Start Menu" in the user's folder is a link into AppData.
    _check_allowed(raw, Path(os.path.realpath(p)), os.path.realpath)
    return p


def _check_allowed(raw: str, p: Path, real) -> None:
    for r in roots():
        try:
            rel = p.relative_to(Path(real(r)))
        except ValueError:
            continue
        parts = [x.lower() for x in rel.parts]
        if parts and parts[0] in ("appdata", "ntuser.dat") or any(x.startswith(".") for x in parts):
            raise FileToolError(f"not allowed: {raw} (app data and hidden folders are off limits)")
        if any(x in ("powershell", "windowspowershell") for x in parts[:-1]) and parts[-1].endswith((".ps1", ".psm1", ".psd1", ".json")):
            raise FileToolError(f"not allowed: {raw} (PowerShell runs what is there by itself)")
        return
    if _own_place(p):
        return
    raise FileToolError(f"not allowed: {raw} (only the user's own folders and files, not Windows, programs or network places)")


_SYSTEM = {"windows", "program files", "program files (x86)", "programdata", "users", "recovery", "perflogs", "boot", "efi", "msocache",
           "$recycle.bin", "$winreagent", "system volume information", "documents and settings", "windows.old", "config.msi", "inetpub", "onedrivetemp"}


def _own_place(p: Path) -> bool:
    """A folder outside the user profile that is still the user's: C:\\Projects\\x, D:\\Photos."""
    if sys.platform != "win32" or not re.fullmatch(r"[A-Za-z]:", p.drive) or len(p.parts) < 2:
        return False
    import ctypes

    if ctypes.windll.kernel32.GetDriveTypeW(p.drive + "\\") not in (2, 3):  # a stick or a disk; not a network drive or CD
        return False
    parts = [x.lower().rstrip(". ") for x in p.parts[1:]]
    if parts[0] in _SYSTEM or any(x.startswith(("$", ".")) or x in ("appdata", "system volume information") for x in parts):
        return False
    return len(parts) > 1 or p.is_dir() or not p.suffix  # loose files in the root of C: are Windows' own


def _unescape(t: str) -> str:
    plain = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
    return re.sub(r"\\(.)", lambda m: plain.get(m[1], m[0]), t)


# Files that run something: Echo does not make them, nor turn another file into one.
_RUNS = (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".com", ".pif", ".lnk", ".url", ".scf",
         ".reg", ".msi", ".scr", ".dll", ".psm1", ".msc", ".cpl", ".jar", ".wsh", ".wsc", ".sct", ".chm", ".xll", ".inf", ".pyw", ".mst", ".msp", ".gadget",
         ".application", ".appref-ms", ".settingcontent-ms", ".library-ms", ".search-ms", ".searchconnector-ms", ".iso", ".img", ".vhd", ".vhdx",
         ".msix", ".appx", ".msixbundle", ".appxbundle", ".appinstaller", ".diagcab", ".theme", ".themepack", ".pth")


def check_name(p: Path) -> None:
    if re.search(r'[\x00-\x1f:*?"<>|]', str(p)[2:]):
        raise FileToolError(f"not a file name: {p.name!r}")
    for x in p.parts[1:]:
        if re.match(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)\s*(?:\.|$)", x) or x != x.rstrip(". "):
            raise FileToolError(f"not a file name: {x!r}")


def check_new(p: Path) -> None:
    if p.suffix.lower() in _RUNS:
        raise FileToolError(f"won't make a {p.suffix} file")
    check_name(p)


def _main_folders() -> list[Path]:
    return [Path(os.path.abspath(r)) for r in roots()]


def new_name(src: Path, name: str) -> Path:
    name = name.strip()
    if not name.strip(". ") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        raise FileToolError("rename takes a plain new name, without \\ / : * ? \" < > |")
    if src.is_file() and src.suffix and not Path(name).suffix:
        name += src.suffix  # "Bill March" for scan1.pdf stays a PDF
    return src.with_name(name)


def check_move(src: Path, dst: Path, copy: bool = False) -> None:
    """May src become dst? (Both are resolved paths.)"""
    check_name(dst)
    if copy and any(r == src or src in r.parents for r in _main_folders()[:1]):
        raise FileToolError("won't copy the whole user folder: name the folders in it")
    if dst.exists() and not (dst.name != src.name and str(dst).lower() == str(src).lower()):  # a.txt -> A.txt is fine
        raise FileToolError(f"already exists, not overwritten: {_short(dst)}")
    if not copy and any(r == src or src in r.parents for r in _main_folders()):
        raise FileToolError("won't move or rename a main user folder")
    if src.is_dir() and src in dst.parents:
        raise FileToolError("can't put a folder inside itself")
    if src.is_file() and dst.suffix.lower() in _RUNS and dst.suffix.lower() != src.suffix.lower():
        raise FileToolError(f"won't make a {dst.suffix} file")


def matches(raw: str) -> list[Path]:
    """The items a path with * or ? stands for ("X\\*.jpg", "X\\**\\*.pdf"), in natural order; a plain path is itself."""
    s = _plain(raw)
    if s.startswith("\\\\"):
        raise FileToolError(f"not allowed: {raw} (a network place)")
    m = re.search(r"[*?\[]", s)
    if not m or (not re.search(r"[*?]", s) and _allowed(s) and resolve(s).exists()):  # "Photos [2024]" is a name
        p = resolve(raw)
        return [p] if p.exists() else []
    head, _, tail = s[:m.start()].rpartition("\\")
    base = resolve(head or "Desktop")
    if not base.is_dir():
        raise FileToolError(f"no such folder: {_short(base)}")
    pattern = (tail + s[m.start():]).replace("\\", "/")
    if ".." in pattern:
        raise FileToolError("no .. in a pattern")
    out = []
    many = re.split(r"[;|]", pattern) if ";" in pattern or "|" in pattern else [pattern]  # *.jpg;*.png
    for pat in many:
        for p in base.glob(pat.strip()):
            if any(x.startswith((".", "$")) for x in p.relative_to(base).parts) or p.name.lower() in ("desktop.ini", "thumbs.db"):
                continue
            out.append(p)
            if len(out) > MAX_MANY:
                raise FileToolError(f"over {MAX_MANY} files match: use a narrower pattern")
    out = [p for p in dict.fromkeys(out) if _allowed(p)]
    return sorted(out, key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(p).lower())])


def _allowed(p: Path) -> bool:
    try:
        resolve(str(p))
        return True
    except FileToolError:
        return False


def _hidden(folder: str, names) -> list[str]:
    """What stays out when a folder is copied or zipped: hidden things, app data, and links that lead elsewhere."""
    return [n for n in names if n.startswith((".", "$")) or os.path.isjunction(q := os.path.join(folder, n)) or os.path.islink(q) or not _allowed(q)]


def copy_to(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, ignore=_hidden)
    else:
        shutil.copy2(src, dst)


def _inside(folder: Path):
    for root, dirs, names in os.walk(folder):
        off = set(_hidden(root, dirs + names))
        dirs[:] = [d for d in dirs if d not in off]
        yield from (Path(root) / n for n in names if n not in off)


def zip_to(dst: Path, items: list[Path]) -> str:
    if not items:
        raise FileToolError("nothing to put in the zip")
    if any(r == it or it in r.parents for it in items for r in _main_folders()[:1]):
        raise FileToolError("won't zip the whole user folder: name the folders in it")
    n, names = 0, set()
    tmp = dst.with_name(dst.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for it in items:
                inside = [it] if it.is_file() else _inside(it)
                for q in inside:
                    name = q.relative_to(it.parent).as_posix()
                    if q == tmp or q == dst:
                        continue
                    if name.lower() in names:
                        raise FileToolError(f"two files are called {name}")
                    names.add(name.lower())
                    z.write(q, name)
                    n += 1
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return f"{n} file(s) inside"


def unzip(src: Path, dst: Path) -> str:
    """Into a folder; nothing may land outside it or over a file that is there."""
    try:
        z = zipfile.ZipFile(src)
    except zipfile.BadZipFile:
        raise FileToolError(f"{src.name} is damaged or not a zip") from None
    with z:
        todo = []
        for i in z.infolist():
            if i.is_dir():
                continue
            parts = [x for x in re.split(r"[\\/]+", i.filename) if x not in ("", ".")]
            if ".." in parts or re.search(r'[:*?"<>|\x00-\x1f]', "".join(parts)):
                raise FileToolError(f"{src.name} holds a file with a bad name: not unpacked")
            if not parts:
                raise FileToolError(f"{src.name} holds a file without a name: not unpacked")
            to = resolve(str(dst.joinpath(*parts)))  # each one, not only the folder: a zip may name AppData or a hidden folder
            check_name(to)
            if to.exists():
                raise FileToolError(f"already exists, not overwritten: {_short(to)}")
            if i.flag_bits & 1:
                raise FileToolError(f"{src.name} is locked with a password: open it in File Explorer")
            todo.append((i, to))
        if len(todo) > 50_000 or sum(i.file_size for i, _ in todo) > min(50e9, .8 * shutil.disk_usage(dst.anchor).free):
            raise FileToolError(f"{src.name} is too big unpacked")
        try:  # Windows' "this came from the internet" mark goes on to what was inside
            mark = Path(str(src) + ":Zone.Identifier").read_bytes()
        except OSError:
            mark = b""
        for i, to in todo:
            to.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as a, open(to, "xb") as b:
                shutil.copyfileobj(a, b)
            if mark:
                try:
                    Path(str(to) + ":Zone.Identifier").write_bytes(mark)
                except OSError:
                    pass
    return f"unpacked {len(todo)} file(s) into {_short(dst)}"


_moves: list[list[tuple[str, str]]] = []  # one list for each line that moved things: [(where it was, where it is)]
_copies: list[list[tuple[str, str]]] = []  # files changed by python.run: [(file, its old copy)]


def remember_moves(moved, changed=()) -> None:
    if moved or changed:
        _moves.append([tuple(x) for x in moved])
        _copies.append([tuple(x) for x in changed])
        del _moves[:-50], _copies[:-50]


def undo() -> str:
    """Put back what the last line moved, renamed or changed."""
    if not _moves:
        raise FileToolError("nothing to undo: Echo has moved or renamed nothing since it started")
    moved, changed = _moves.pop(), _copies.pop()
    back, stuck = 0, []
    for was, now in reversed(moved):
        a, b = Path(was), Path(now)
        if b.exists() and (not a.exists() or str(a).lower() == str(b).lower()):
            a.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(b), str(a))
            back += 1
        else:
            stuck.append(b.name)
    for f, old in changed:
        if Path(old).is_file():
            if Path(f).is_file():  # what is there now may have been edited since
                shutil.copy2(f, Path(old).with_name("undone-" + Path(old).name))
            shutil.copy2(old, f)
            back += 1
        else:
            stuck.append(Path(f).name)
    return f"put back {back} item(s)" + (f"; could not put back {', '.join(stuck[:10])}" if stuck else "")


def find(words: str, where: str = "") -> str:
    """Files and folders whose name holds all the words, newest first."""
    want = [w for w in re.split(r"[\s*]+", words.lower()) if w]
    if not want:
        raise FileToolError("file.find needs part of a name")
    bases = [resolve(where)] if where else [_known_folder(n) for n in _KNOWN]
    hits, seen, t_end = [], set(), time.monotonic() + 6
    for base in bases:
        for root, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith((".", "$")) and d.lower() not in ("appdata", "node_modules", "__pycache__", "site-packages")]
            for n in dirs + names:
                if all(w in n.lower() for w in want) and (q := os.path.join(root, n)).lower() not in seen:
                    seen.add(q.lower())
                    hits.append(Path(q))
            if time.monotonic() > t_end:
                break
    if not hits:
        return f"nothing called {words!r} in " + (_short(bases[0]) if where else "Desktop, Documents, Downloads, Pictures, Music, Videos")

    def age(p):
        try:
            return -p.stat().st_mtime
        except OSError:
            return 0

    hits.sort(key=age)
    return f"{len(hits)} found, newest first: " + ", ".join(_short(p) + ("\\" if p.is_dir() else "") for p in hits[:25])


_PLACE = re.compile(r"(?:\b(?:desktop|documents|downloads|pictures|music|videos)|%userprofile%|\b[a-z]:)[\\/](?=[^\s\\/])", re.I)
_PLAIN = (".txt", ".md", ".csv", ".tsv", ".json", ".log", ".ini", ".yaml", ".yml", ".py", ".js", ".html", ".css", ".xml")
# What is only moved, opened or handed on is not read first, and neither is a file the answer goes to.
_NOT_READ = re.compile(r"\b(?:move|copy|rename|delete|remove|zip|open|show|send|attach|upload|print|share|save|write|make|create|export|put|"
                       r"mueve|copia|renombra|borra|elimina|abre|muestra|env[ií]a|adjunta|sube|imprime|comparte|guarda|escribe|haz|crea|exporta|pon)\b", re.I)


def named_look(request: str) -> str:
    """The look every plan for this request begins with: the one folder or small text file it names by its path. "" when
    there is none, or more than one. On 2026-12-21 and 22 every tenth task spent its first planner call on asking for that."""
    found: dict[str, Path] = {}
    rest = request or ""
    starts = [m.start() for m in _PLACE.finditer(rest)]
    for a, b in reversed(list(zip(starts, [*starts[1:], len(rest)]))):
        words = whole = re.split(r'[\n"<>|*?]|\s(?=https?:)', rest[a:b], maxsplit=1)[0][:200].replace("/", "\\")
        # "Documents\Trip\me.txt. No news": the longest part that is there, but never just the folder above it.
        while words and "\\" not in whole[len(words):].rstrip("\\ .,;:!?)'"):
            words = words.rstrip(" .,;:!?)'\\")
            try:
                p = resolve(words)
                if p.exists():
                    found[str(p).lower()] = p
                    rest = rest[:a] + rest[a + len(words):]
                    break
            except (FileToolError, OSError, ValueError):
                pass
            words = words[:max(words.rfind(c) for c in " .,;:\\")] if re.search(r"[ .,;:\\]", words) else ""
    if len(found) != 1 or len(starts) != 1:
        return ""
    p = next(iter(found.values()))
    if p.is_dir():
        return f'file.list "{_short(p)}"'
    small = p.suffix.lower() in _PLAIN and p.stat().st_size <= 6000
    return f'file.read "{_short(p)}"' if small and not _NOT_READ.search(rest[:starts[0] + 25]) else ""


def listing(p: Path, limit: int = MAX_LIST) -> tuple[int, str]:
    """(how many items, their names with folders first)."""
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    items = [x for x in items if not x.name.startswith(".") and x.name.lower() != "desktop.ini"]
    names = [x.name + ("\\" if x.is_dir() else "") for x in items[:limit]]
    kinds = ""
    if len(items) > limit:
        count: dict[str, int] = {}
        for x in items[limit:]:
            k = "folders" if x.is_dir() else x.suffix.lower() or "no ending"
            count[k] = count.get(k, 0) + 1
        kinds = f" (+{len(items) - limit} more: " + ", ".join(f"{n} {k}" for k, n in sorted(count.items(), key=lambda t: -t[1])[:12]) + ")"
    return len(items), (", ".join(names) or "(empty)") + kinds


def _short(p: Path) -> str:
    for name in _KNOWN:
        r = _known_folder(name)
        try:
            return str(Path(name.capitalize()) / p.relative_to(r))
        except ValueError:
            continue
    return str(p)


def run(line: str) -> str:
    """Do one file.* line. Returns what happened (the planner reads it); raises FileToolError."""
    m = VERB.match(line)
    if not m:
        raise FileToolError("not a file line")
    verb, rest = m.group(1).lower(), m.group(2)
    args = [a for a in _ARG.findall(rest)]
    need = {"mkdir": 1, "list": 1, "write": 2, "copy": 2, "move": 2, "rename": 2, "zip": 2, "unzip": 1, "find": 1, "undo": 0}[verb]
    if len(args) < need:
        raise FileToolError(f"file.{verb} needs {need} quoted argument(s)")
    if verb == "undo":
        return undo()
    if verb == "find":
        return find(args[0], args[1] if len(args) > 1 else "")
    if verb == "mkdir":
        made = []
        for a in args:  # several at once
            p = resolve(a)
            if p.exists():
                made.append(f"already there: {_short(p)}" if p.is_dir() else _fail(f"a file has that name: {_short(p)}"))
                continue
            check_name(p)
            p.mkdir(parents=True)
            made.append(f"made folder {_short(p)}")
        return "; ".join(made)
    if verb == "list":
        p = resolve(args[0])
        if not p.is_dir():
            raise FileToolError(f"no such folder: {_short(p)}")
        n, names = listing(p)
        return f"{_short(p)} has {n} item(s): {names}"
    if verb == "write":
        p = resolve(args[0])
        text = _unescape(args[1])
        if len(text) > MAX_WRITE:
            raise FileToolError("text too long")
        if p.exists():
            raise FileToolError(f"already exists, not overwritten: {_short(p)}")
        check_new(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return f"wrote {_short(p)} ({len(text)} characters)"
    if verb == "zip":
        p = resolve(args[0])
        if p.suffix.lower() != ".zip":
            p = p.with_name(p.name + ".zip")
        if p.exists():
            raise FileToolError(f"already exists, not overwritten: {_short(p)}")
        check_new(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        items = [q for a in args[1:] for q in (matches(a) or _fail(f"nothing matches {a}")) if q != p]
        return f"made {_short(p)}: {zip_to(p, items)}"
    if verb == "unzip":
        p = resolve(args[0])
        if not p.is_file():
            raise FileToolError(f"not found: {_short(p)}")
        return unzip(p, resolve(args[1]) if len(args) > 1 else p.with_suffix(""))
    if verb == "rename":
        src = resolve(args[0])
        if not src.exists():
            raise FileToolError(f"not found: {_short(src)}")
        dst = new_name(src, args[1])
        check_move(src, dst)
        shutil.move(str(src), str(dst))
        remember_moves([(src, dst)])
        return f"renamed {_short(src)} to {_short(dst)}"
    # copy, move: a file, a folder, or a pattern; the last part is where to.
    where = resolve(args[-1])
    todo = []
    several = len(args) > 2 or bool(re.search(r"[*?]", args[0]))
    for a in args[:-1]:
        found = [q for q in matches(a) if q != where]
        if not found:
            raise FileToolError(f"not found: {a}" if re.search(r"[*?]", a) else f"not found: {_short(resolve(a))}")
        todo += found
    into = where.is_dir() or several
    plan = [(q, where / q.name if into else where) for q in todo]
    if len({str(d).lower() for _, d in plan}) < len(plan):
        raise FileToolError("two of them have the same name: nothing was moved")
    for q, d in plan:  # all may go before the first one does
        check_move(q, d, verb == "copy")
    if several and where.exists() and not where.is_dir():
        raise FileToolError(f"a file has that name: {_short(where)}")
    done = []
    try:
        for q, d in plan:
            d.parent.mkdir(parents=True, exist_ok=True)
            if verb == "copy":
                copy_to(q, d)
            else:
                shutil.move(str(q), str(d))
            done.append((q, d))
    except OSError as e:
        left = f" ({len(done)} of {len(plan)} were done before it)" if len(plan) > 1 else ""
        raise FileToolError(f"{q.name}: {e.strerror or e}{left}") from None
    finally:
        if verb == "move":
            remember_moves(done)
    word = "copied" if verb == "copy" else "moved"
    if len(plan) == 1:
        return f"{word} {_short(plan[0][0])} to {_short(plan[0][1])}"
    names = ", ".join(q.name for q, _ in plan[:12]) + (f" and {len(plan) - 12} more" if len(plan) > 12 else "")
    return f"{word} {len(plan)} items to {_short(where)}: {names}"


def _fail(msg: str):
    raise FileToolError(msg)
