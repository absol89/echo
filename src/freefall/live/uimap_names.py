"""A map is written once, with English names. What a control is called on this PC is looked up when the map is used.

    "names": {"Image properties": {"res": "ImageProperties", "es": "Propiedades de imagen"},
              "Save": {"id": "SaveButton"}, "Paint": {"any": true}, "ctrl+s": {"es": "ctrl+g"}},
    "resources": {"package": "Microsoft.Paint"}      or  {"gettext": "%ProgramFiles%/VideoLAN/VLC/locale/{lang}/LC_MESSAGES/vlc.mo"}

For each name, in this order: the app's own text in the language Windows shows (`res`, or the app's gettext file), the
map's entry for that language, the table every map shares (maps/_names.json), "any" (the same everywhere: a brand), and
`id`, the control's Windows id, when that control is on screen. Shortcuts with a letter are names too: Spanish programs
save with ctrl+g. A name nobody knows in this language is never guessed: what needs it is left out.

`localize` makes the map for one display language. Nothing here writes or starts anything.
"""
from __future__ import annotations

import ctypes
import gettext
import json
import os
import re
import sys
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from .uimap import SHIPPED_MAPS, Seen, fold, key_list, lang_of, link_names, mark, tidy

Read = Callable[[str], str]  # a `res` reference -> the text on this PC, or ""
_QUOTED = r'"((?:[^"\\]|\\.)*)"'
# Where names stand in a program's lines: after @, and in wait and fill. What is typed or opened is not a name.
_AT = re.compile(rf"@{_QUOTED}")
_WAIT = re.compile(rf"(\s*wait\s+(?:for|gone)\s+){_QUOTED}", re.I)
_PAIR = re.compile(rf"{_QUOTED}(\s+){_QUOTED}")
_LETTER_KEY = re.compile(r"(?:(?:ctrl|alt|shift)\+)+[a-z]")
_SAME_EVERYWHERE = re.compile(r"ctrl\+[cvxz]|shift\+[a-z]|(?:ctrl\+)?shift\+[^a-z].*")
_KEYS_IN_TEXT = re.compile(r"\b(?:(?:ctrl|alt|shift)\+)+[a-z]\b", re.I)
SLOT = re.compile(r"\{[a-z_]\w*\}", re.I)


def problems(names: Any) -> list[str]:
    if not isinstance(names, dict):
        return ["names: must be an object"]
    out = []
    for name, e in names.items():
        if not isinstance(e, dict):
            out.append(f"names {name!r}: must be an object")
            continue
        for k, v in e.items():
            good = v is True if k == "any" else isinstance(v, str) and v or k not in ("id",) and isinstance(v, list) and v and all(isinstance(x, str) and x for x in v)
            if not good or not (k in ("any", "id", "res", "from", "status") or re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", k, re.I)):
                out.append(f"names {name!r}: {k!r} must be a language with its text, or res, id, any")
    return out


@lru_cache(maxsize=1)
def shared() -> dict[str, dict]:
    """Names many apps have in common (OK, Cancel, Save), with where Windows itself keeps them."""
    try:
        data = json.loads((SHIPPED_MAPS / "_names.json").read_text(encoding="utf-8"))["names"]
        return {} if problems(data) else data
    except Exception:  # noqa: BLE001
        return {}


class Names:
    def __init__(self, app_map: dict, lang: str, read: Read | None = None, common: dict[str, dict] | None = None):
        self.lang, self.home = lang_of(lang), lang_of(app_map.get("lang") or "en")
        self.read = read or (lambda ref: "")
        self.tables = [{fold(k): v for k, v in t.items() if isinstance(v, dict)} for t in (app_map.get("names") or {}, shared() if common is None else common)]

    def say(self, name: str, view: list[Seen] | None = None) -> str:
        """What `name` is called here, or ""."""
        if self.lang == self.home or not any(c.isalpha() for c in SLOT.sub("", name)):
            return name
        entries = [t[fold(name)] for t in self.tables if fold(name) in t]
        for e in entries:
            res = e.get("res") or []
            said = {t for r in ([res] if isinstance(res, str) else res) if (t := self.read(r))}
            # Several places in the app hold this English word: usable only while they agree in this language too.
            if len({fold(t) for t in said}) == 1:
                return _plain(said.pop())
        if said := self.read("gettext:" + name):
            return _plain(said)
        for e in entries:
            if own := e.get(self.lang):
                return _plain(own if isinstance(own, str) else own[0])
            if e.get("any") is True:
                return name
        for e in entries:
            if view and e.get("id") and (el := next((s for s in view if s.id == e["id"] and s.shown), None)):
                return el.shown
        return ""

    def key(self, combo: str) -> str:
        """The shortcut here. Letters are only the same everywhere for copy, paste, cut and undo."""
        k = combo.lower().replace(" ", "")
        if self.lang == self.home or not _LETTER_KEY.fullmatch(k) or _SAME_EVERYWHERE.fullmatch(k):
            return combo
        for t in self.tables:
            e = t.get(fold(k)) or {}
            if e.get(self.lang) or e.get("any") is True:
                return e.get(self.lang) or combo
        return ""

    def line(self, line: str, missing: set[str], view: list[Seen] | None = None, keys_same: bool = False) -> str:
        """An Echo line with its names and shortcut as they are here; what nobody knows is added to `missing`."""
        def name(text: str) -> str:
            plain = re.sub(r"\\(.)", r"\1", text)
            said = self.say(plain, view)
            if not said:
                missing.add(plain)
                return text
            return said.replace("\\", "\\\\").replace('"', '\\"')

        verb = line.split(None, 1)[0].lower() if line.strip() else ""
        if verb == "press" and not keys_same:
            combo = line.split(None, 1)[1].strip() if " " in line.strip() else ""
            said = self.key(combo)
            if not said:
                missing.add(combo)
            return f"press {said or combo}"
        if verb == "wait":
            return _WAIT.sub(lambda m: f'{m[1]}"{name(m[2])}"', line)
        if verb == "fill":
            return _PAIR.sub(lambda m: f'"{name(m[1])}"{m[2]}"{m[3]}"', line)
        return _AT.sub(lambda m: f'@"{name(m[1])}"', line) if verb in ("click", "double", "drag", "scroll") else line

    def condition(self, value: Any, missing: set[str], view: list[Seen] | None = None) -> Any:
        from .uimap_programs import CONDITIONS, _condition

        if not isinstance(value, dict):
            return value

        def name(text: Any) -> Any:
            if isinstance(text, list):
                return [name(t) for t in text]
            said = self.say(str(text), view)
            if not said:
                missing.add(str(text))
            return said or text

        out = {}
        for k, v in _condition(value).items():
            if k == "equals":
                out[k] = {_with_kind(f, name): x for f, x in v.items()}
            elif k == "see_any":  # one of them is enough
                known = [s for t in ([v] if isinstance(v, str) else v) if (s := self.say(t, view))]
                out[k] = known or name(v)
            else:
                out[k] = name(v) if k in CONDITIONS and k in ("see", "gone", "window", "window_any") else v
        return out


def _with_kind(field: str, name: Callable[[str], str]) -> str:
    """"field Width|Ancho" is the kind of control and its names; the first is the English one."""
    kind, _, rest = field.partition(" ")
    if rest and kind.lower() in ("field", "list", "checkbox", "slider", "text", "radio"):
        return f"{kind} {name(rest.split('|')[0])}"
    return name(field.split("|")[0])


def _plain(text: str) -> str:
    """A resource text as it is shown: no access key ("&Save", "Speichern(&S)"), no dots or colon at the end."""
    t = re.sub(r"\(&\w\)", "", text).replace("&&", "\0").replace("&", "").replace("\0", "&").split("\t")[0]
    return re.sub(r"\s*(?:\.\.\.|\u2026|:)\s*$", "", t).strip()


def localize(app_map: dict, lang: str, read: Read | None = None, *, common: dict[str, dict] | None = None) -> dict:
    """The map as it is on a PC that shows `lang`. In the map's own language it is the same map. In another, each entry
    that is known there gets that language; the others stay as they were, so nothing sends or offers them. A program that
    lacks a name says which in "missing_names"."""
    n = Names(app_map, lang, read, common)
    if n.lang == n.home:
        return app_map
    d = tidy(app_map)

    def tried(e: dict) -> None:
        if e.get("status") == "verified" and n.lang not in (e.get("langs") or [n.home]):
            e["langs"] = [*(e.get("langs") or [n.home]), n.lang]

    for s in d["screens"].values():
        known = 0
        marks = []
        for raw in s.get("mark") or []:
            m = mark(raw)
            said = [t for la, x in (m.names if m else ()) if la in ("", n.home) and (t := n.say(_as_written(raw, x)))]
            known += bool(m and (m.id or said or any(la == n.lang for la, _ in m.names)))
            marks.append({"kind": m.kind, **({"id": m.id} if m.id else {}), "names": {**_names_of(raw, n.home), **({n.lang: said} if said else {})}} if m else raw)
        s["mark"] = marks
        s["items"] = [_item(i, n) for i in s.get("items") or []]
        if known >= 2 or known == len(marks) > 0:
            tried(s)
    for link in d["links"]:
        names = link["names"] = dict(link["names"]) if isinstance(link.get("names"), dict) else {}
        if n.lang not in names:
            said = [n.say(x) for x in link_names(link, n.home)]
            if said and all(said):
                names[n.lang] = said
        keys = key_list(link)
        same = link.get("any_language") or not keys or all(n.key(k) == k for k in keys)
        if not same:
            said = n.key(keys[0])
            link["key"], link["key_ok"] = said or keys[0], bool(said and link.get("key_ok"))
            link.pop("keys", None)
        if n.lang in names:
            tried(link)
    for f in d["facts"]:
        if n.lang in [lang_of(x) for x in f.get("langs") or []]:
            continue
        if same_everywhere(f, d, n):
            tried(f)
        else:
            f["other_language"] = True
    for r in d["recipes"]:  # its steps are full of names: only when it says that they hold everywhere
        if r.get("any_language"):
            tried(r)
    for p in d["programs"].values():
        missing: set[str] = set()
        p["lines"] = [n.line(x, missing, keys_same=bool(p.get("any_language"))) for x in p["lines"]]
        for part in ("needs", "after"):
            if part in p:
                p[part] = n.condition(p[part], missing)
        if missing:
            p["missing_names"] = sorted(missing)
        by_id = {fold(k) for k, e in (d.get("names") or {}).items() if isinstance(e, dict) and e.get("id")}
        if all(fold(x) in by_id for x in missing):  # the rest is read from the screen when it runs
            tried(p)
    return d


def same_everywhere(f: dict, app_map: dict, n: Names) -> bool:
    """Is this English sentence as true in another display language: no control's name in it, no shortcut that changes?"""
    from .uimap import _names_in

    text = f.get("text") or ""
    if f.get("any_language"):
        return True
    if any(n.key(k.lower()) != k.lower() for k in _KEYS_IN_TEXT.findall(text)):
        return False
    named = _names_in(text, app_map["screens"], app_map["links"], [k for t in n.tables[:1] for k, e in t.items() if e.get("any") is not True])
    return not named and not re.search(r"[\"\u201c\u2018>]", text)  # a quoted name or a path through menus


def _names_of(raw: Any, home: str) -> dict:
    if isinstance(raw, dict):
        names = raw.get("names", raw.get("name"))
        return dict(names) if isinstance(names, dict) else {home: names} if names else {}
    return {home: raw.split(" ", 1)[1].split("|")}


def _as_written(raw: Any, folded: str) -> str:
    texts = [raw] if isinstance(raw, str) else [t for v in _names_of(raw, "en").values() for t in (v if isinstance(v, list) else [v])]
    flat = [x for t in texts for x in ([t] if isinstance(raw, dict) else t.split(" ", 1)[1].split("|"))]
    return next((x for x in flat if fold(x) == folded), folded)


def _item(i: Any, n: Names) -> Any:
    names = _names_of(i, n.home) if isinstance(i, (dict, str)) else {}
    if not names.get(n.home) or n.lang in names:
        return i
    first = names[n.home] if isinstance(names[n.home], str) else names[n.home][0]
    said = n.say(first)
    base = i if isinstance(i, dict) else {"kind": mark(i).kind if mark(i) else "text"}
    return {**base, "names": {**names, n.lang: said}} if said else i


# ---------------------------------------------------------------- the app's own texts on this PC

def reader(app_map: dict, exe: str = "") -> Read:
    """How to read this app's texts here. `exe`: the path of the running program, which holds a Store app's full name.
    Windows answers in the language it shows, from files that are already loaded for the app; nothing is changed."""
    how = app_map.get("resources") if isinstance(app_map.get("resources"), dict) else {}
    catalog: dict[str, Any] = {}

    def translated(name: str) -> str:
        if not isinstance(how.get("gettext"), str):
            return ""
        if "t" not in catalog:
            from .workflows import detect_win_lang

            tag = detect_win_lang().replace("-", "_")
            catalog["t"] = next((_gettext(Path(os.path.expandvars(how["gettext"].replace("{lang}", x)))) for x in (tag, lang_of(tag))
                                 if Path(os.path.expandvars(how["gettext"].replace("{lang}", x))).is_file()), {})
        return catalog["t"].get(fold(name), "")

    @lru_cache(maxsize=None)
    def read(ref: str) -> str:
        if ref.startswith("gettext:"):
            return translated(ref[8:])
        if ref.startswith("@"):  # @comdlg32.dll,-369
            m = re.fullmatch(r"@(?:%SystemRoot%\\system32\\)?([\w.-]+\.(?:dll|exe)),-(\d{1,6})", ref, re.I)
            return _windows_text(f"@%SystemRoot%\\system32\\{m[1]},-{m[2]}") if m else ""
        package = how.get("package")
        folder = re.search(r"WindowsApps[\\/]([^\\/]+)", exe)
        if not isinstance(package, str) or not folder or not folder[1].lower().startswith(package.lower() + "_") or not re.fullmatch(r"[\w./-]{2,120}", ref):
            return ""
        return _windows_text(f"@{{{folder[1]}?ms-resource://{package}/{ref if '/' in ref else 'Resources/' + ref}}}")

    return read


def _windows_text(ref: str) -> str:
    if sys.platform != "win32":
        return ""
    buf = ctypes.create_unicode_buffer(512)
    return buf.value if ctypes.windll.shlwapi.SHLoadIndirectString(ctypes.c_wchar_p(ref), buf, 512, None) == 0 else ""


def _gettext(path: Path) -> dict[str, str]:
    """{folded English: text}; an English text with two different translations is left out."""
    with path.open("rb") as f:
        entries = gettext.GNUTranslations(f)._catalog
    out: dict[str, str] = {}
    for k, v in entries.items():
        if isinstance(k, str) and k and v and len(k) <= 80 and "\n" not in k:
            key = fold(k)
            out[key] = v if fold(out.get(key, v)) == fold(v) else ""
    return out


# ---------------------------------------------------------------- for authors, on an English PC

def names_in(app_map: dict) -> list[str]:
    """Every English name this map needs a word for in another language."""
    m = tidy({**app_map, "names": {}})
    n = Names(m, "xx", None, common={})
    missing: set[str] = set()
    for p in m["programs"].values():
        for ln in p["lines"]:
            n.line(ln, missing, keys_same=bool(p.get("any_language")))
        for part in ("needs", "after"):
            n.condition(p.get(part), missing)
    for link in m["links"]:
        missing.update(link_names(link, n.home))
    return sorted(missing, key=str.lower)


def package_texts(name: str) -> dict[str, list[str]]:
    """{folded English text: its references} of an installed Store app, from its own resource file. Takes 5 to 20 s."""
    import subprocess

    if not re.fullmatch(r"[\w.-]+", name):
        return {}
    said = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"Get-AppxPackage {name} | ForEach-Object {{ $_.InstallLocation }}"], capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip().splitlines()
    out: dict[str, list[str]] = {}
    for folder in said[:1]:
        raw = (Path(folder) / "resources.pri").read_bytes()
        keys = {x.decode() for x in re.findall(rb"[A-Za-z][\w.-]{3,80}", raw)} | {x.decode("utf-16le") for x in re.findall(rb"(?:[\w.-]\x00){4,80}", raw)}
        read = reader({"resources": {"package": name}}, folder)
        for k in sorted(keys):
            if t := read(k.replace(".", "/")) if "." not in k else read("Resources/" + k.replace(".", "/")):
                out.setdefault(fold(_plain(t)), []).append(k if "." not in k else "Resources/" + k.replace(".", "/"))
    return out


def main(argv: list[str] | None = None) -> int:
    """Which names of a map have no word in another language, and where the app itself keeps them. Only reads."""
    import argparse

    from .uimap import load

    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("map", type=Path)
    ap.add_argument("--lang", default="es")
    ap.add_argument("--package", help="an installed Store app, such as Microsoft.Paint: prints a names table with its references")
    a = ap.parse_args(argv)
    m = load(a.map)
    if m is None:
        ap.error("this file cannot be used: check it with python -m freefall.live.uimap")
    if a.package:
        texts = package_texts(a.package)
        found = {n: {"res": r[0] if len(r) == 1 else r[:4]} for n in names_in(m) if (r := texts.get(fold(n)))}
        print(json.dumps({"names": found, "resources": {"package": a.package}}, indent=1, ensure_ascii=False))
        return 0
    n, here = Names(m, a.lang, lambda ref: "?" if ref.startswith("@") else ""), localize(m, a.lang, lambda ref: "?" if ref.startswith("@") else "")
    print("no word yet:", ", ".join(x for x in names_in(m) if not (n.key(x) if "+" in x else n.say(x))) or "none")
    left = [k for k, p in here["programs"].items() if p.get("missing_names")]
    print(f"programs not offered in {a.lang}: {len(left)} of {len(here['programs'])}: {', '.join(left)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
