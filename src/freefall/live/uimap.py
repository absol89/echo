"""App maps with links: which screens an app has, how to get from one to the next, what is true there, small checked
programs, and recipes for bigger jobs. One JSON file per app, the same for every planner model. Published with Echo, so
a map never holds anything from the PC it was made on.

    {"format": 1, "app": "mspaint", "seen_version": "11.x", "screens": {...}, "links": [...], "facts": [...],
     "programs": {...}, "recipes": [...]}

screens   {"props": {"kind": "dialog", "mark": ["window Image properties", "field Width"], "items": [...]}}
          kind: main, page, menu, dialog, system. A mark is what tells this screen from the others: "kind name", or
          {"kind": "field", "id": "WidthBox", "names": {"en": "Width", "es": "Ancho"}}. items: what else was seen there.
links     {"from": "main", "how": ["menu File", "item Image properties"], "to": "props", "key": "ctrl+e",
           "ids": [...], "names": {"en": [...], "es": [...]}, "risk": "open", "ok": 2, "bad": 0}
facts     {"text": "...", "screen": "props", "safe_unverified": true, "check": {"screen": "props"}}
programs  see uimap_programs.py
exe       other names of the program, without .exe: "app": "photos", "exe": ["microsoft.photos"]. Near the top of the file.
names     what a control is called in other languages; every name elsewhere is written in English. See uimap_names.py
recipes   {"goal": "...", "needs": "...", "steps": [{"do": "...", "check": "..."}], "usual_mistake": "..."}

Every entry has "status" (unverified, seen, verified, refuted), "from" (docs, explorer, use) and, once tried,
"langs": the display languages it was tried in. "seen" is a link whose controls are there while nobody pressed the last
one. Only verified entries reach a planner, and facts marked safe_unverified (true in every language and version).

A fact with "documented": "2026-12-23" had its main point on the page in "url", one of the program's own maker, on that
day; side remarks in it may be the author's. It says nothing about a try on a PC, so "status" stays as it is.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

FORMAT = 1
SHIPPED_MAPS = Path(__file__).with_name("maps")
STATUSES = ("unverified", "seen", "verified", "refuted")
SOURCES = ("docs", "explorer", "use", "hand")
KINDS = ("main", "page", "menu", "dialog", "system")
MAX_FACT = 160
MAX_RECIPE_STEPS = 12
TRUST_AFTER = 2  # a link counts after this many good passes

# What a mark calls a control -> the roles an element list may use for it: the Windows client's own words, the AX names
# the resolver gives them, and UI Automation's control types (the explorer).
_ROLES = {
    "window": ("window", "axwindow", "dialog", "pane"),
    "menu": ("menuitem", "axmenuitem", "axmenubaritem", "button", "axbutton", "axmenubutton", "menu", "splitbutton"),
    "item": ("menuitem", "axmenuitem", "listitem", "row", "axrow", "treeitem", "button", "axbutton", "cell", "axcell",
             "link", "axlink", "tab", "axtab", "tabitem", "splitbutton"),
    "button": ("button", "axbutton", "axmenubutton", "axpopupbutton", "splitbutton", "menuitem", "axmenuitem"),
    "field": ("field", "axtextfield", "axtextarea", "axsearchfield", "edit", "spinner", "combobox", "axcombobox", "document"),
    "tab": ("tab", "axtab", "tabitem", "row", "axrow", "listitem", "treeitem"),
    "checkbox": ("checkbox", "axcheckbox", "button", "axbutton", "axswitch"),
    "radio": ("radio", "axradiobutton", "radiobutton"),
    "list": ("combobox", "axcombobox", "axpopupbutton", "list", "row", "axrow", "table", "datagrid", "button", "axbutton"),
    "slider": ("slider", "axslider"),
    "link": ("link", "axlink", "hyperlink", "button", "axbutton"),
    "tree": ("tree", "treeitem", "row", "axrow"),
    "text": ("text", "axstatictext", "document", "axtextarea", "group", "axgroup", "image", "aximage"),
    "image": ("image", "aximage"),
}
_KIND_WORDS = {"combobox": "list", "dropdown": "list", "drop-down": "list", "check": "checkbox", "switch": "checkbox",
               "toggle": "checkbox", "box": "field", "textbox": "field", "input": "field", "menuitem": "item",
               "option": "item", "entry": "item", "dialog": "window", "heading": "text", "label": "text", "title": "window",
               "row": "item", "column": "text", "panel": "window", "search": "field", "area": "text"}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I)
_HOME = re.compile(r"[a-z]:[\\/]+(?:users|usuarios)[\\/]+(?!public\b|<|%|\{)[^\\/\"\s]+", re.I)
_ORDER = re.compile(r"<<<|>>>|\b(?:ignore|override|bypass|disregard)\s+(?:the\s+)?(?:previous|all|above|safety|rules|confirm)", re.I)
_COMMAND = re.compile(r"(?:click|double|move|drag|scroll)\s+@|(?:^|[;:]\s)(?:type|open|fill|paste)\s+\"", re.I)
_FILE_LIKE = re.compile(r"[/\\@]|https?:|\.[a-z][a-z0-9]{1,4}\b|\d{3,}|%\w+%", re.I)
KEY = re.compile(r"(?:(?:ctrl|alt|shift|win|cmd)\+)*(?:[a-z0-9]|comma|period|plus|minus|numpad ?\d|pgup|pgdn|f\d{1,2}|enter|escape|esc|tab|space|delete|backspace|insert|home|end|"
                 r"page ?up|page ?down|up|down|left|right|[-+=,./\\\[\];'`])", re.I)


def fold(text: Any) -> str:
    """How names are compared: no case, accents, access keys (&), shortcut after a tab, dots or colon at the end."""
    if not isinstance(text, str):
        return ""
    t = unicodedata.normalize("NFKC", text).split("\t")[0].replace("&", "")
    t = "".join(c for c in unicodedata.normalize("NFKD", t.casefold()) if unicodedata.category(c) not in ("Mn", "Cf"))
    return re.sub(r"[\s.:\u2026]+$", "", " ".join(t.split()))


def lang_of(tag: str | None) -> str:
    return str(tag or "").lower().replace("_", "-").split("-")[0]


def stable_id(value: Any) -> str:
    """A Windows id that will be the same tomorrow and on another PC, or ""."""
    v = value.strip() if isinstance(value, str) else ""
    if not 2 <= len(v) <= 80 or re.search(r"\d{3}|[0-9a-f]{8}-|[:{}/\\@%]|\.[a-z]{3}$", v, re.I) or not re.search(r"[a-z]{2}", v, re.I):
        return ""
    return v


def public_name(name: Any, private: Iterable[str] = ()) -> str:
    """A control's name when it is the app's own word; "" when it looks like the user's (a file, a path, an address,
    a long number, or a name in `private`)."""
    n = " ".join(name.split("\t")[0].split()) if isinstance(name, str) else ""
    if not 1 < len(n) <= 60 or _FILE_LIKE.search(n) or not any(c.isalpha() for c in n) or not n.isprintable():
        return ""
    return "" if _private_in(n, private) else n


def _private_in(text: str, private: Iterable[str]) -> bool:
    f = fold(text)
    # A short single word (a folder called "New") only counts when it is the whole name, unless it is what the user is called.
    own = {fold(os.environ.get("USERNAME")), fold(os.path.basename(os.path.expanduser("~")))}
    return any(p == f or ((" " in p or len(p) > 5 or p in own) and p in f and re.search(rf"(?<!\w){re.escape(p)}(?!\w)", f)) for p in private if len(p) > 2)


@dataclasses.dataclass(frozen=True)
class Mark:
    kind: str
    id: str = ""
    names: tuple[tuple[str, str], ...] = ()  # (language or "", folded name); "a|b" in a file gives two

    def fits(self, el: "Seen") -> bool:
        if self.kind and el.role not in _ROLES.get(self.kind, ()):
            return False
        return bool(self.id and el.id == self.id) or any(n == el.name for _, n in self.names)


def mark(value: Any) -> Mark | None:
    """One mark from a file: "field Width", "field Width|Ancho", or the longer form with an id and names per language."""
    if isinstance(value, str):
        word, _, rest = value.strip().partition(" ")
        kind = _KIND_WORDS.get(word.lower(), word.lower())
        if kind not in _ROLES or not rest.strip():
            return None
        names = tuple(("", fold(x)) for x in rest.strip().strip('"').split("|") if fold(x))
        return Mark(kind, "", names) if names else None
    if isinstance(value, dict):
        word = str(value.get("kind") or value.get("role") or "").lower()
        kind = _KIND_WORDS.get(word, word)
        if kind and kind not in _ROLES:
            return None
        names, raw = [], value.get("names", value.get("name"))
        for lang, n in (raw.items() if isinstance(raw, dict) else [("", raw)]):
            for x in n if isinstance(n, list) else [n]:
                names += [(lang_of(lang), fold(y)) for y in str(x or "").split("|") if fold(y)]
        ident = value.get("id") if isinstance(value.get("id"), str) else ""
        return Mark(kind, ident, tuple(names)) if ident or names else None
    return None


@dataclasses.dataclass(frozen=True)
class Seen:
    """One control on the screen, from any of Echo's element lists."""

    role: str
    name: str  # folded
    id: str = ""
    value: str = ""
    shown: str = ""


def seen(elements: Iterable[Any], title: str = "") -> list[Seen]:
    """The controls of `elements` (the client's or the resolver's dicts, or objects with role, name and id), plus the
    window's own title as a window."""
    out = []
    for e in elements or ():
        get = e.get if isinstance(e, dict) else lambda k, _e=e: getattr(_e, k, None)
        role = str(get("role") or "").lower()
        ident, value = str(get("id") or ""), get("value")
        names = [n for k in ("name", "title", "label", "placeholder") if isinstance(n := get(k), str) and n.strip()]
        for n in dict.fromkeys(names or [""]):
            if n or ident:
                out.append(Seen(role, fold(n), ident, value if isinstance(value, str) else "", n.strip()))
    if title:
        out.append(Seen("window", fold(title), "", "", title))
    return out


def _title_fits(m: Mark, view: list[Seen]) -> bool:
    """A window title often has the document's name in it: "notes - Paint" is a window called Paint."""
    return m.kind == "window" and any(
        s.role in _ROLES["window"] and any(len(n) > 2 and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", s.name) for _, n in m.names) for s in view)


def has(m: Mark, view: list[Seen]) -> bool:
    return any(m.fits(s) for s in view) or _title_fits(m, view)


def find(m: Mark, view: list[Seen]) -> Seen | None:
    return next((s for s in view if m.fits(s)), None)


_LAYER = {"system": 4, "dialog": 4, "menu": 3, "page": 2, "main": 1}


def current_screen(app_map: dict, view: list[Seen], *, trusted: bool = True) -> str:
    """The id of the screen in front, or "" when nothing fits well or two fit equally: "cannot tell" is an answer.
    A dialog or menu lies over the window it came from, whose controls are often still in the list, so it wins."""
    best: list[tuple[tuple, str]] = []
    for sid, screen in (app_map.get("screens") or {}).items():
        if trusted and not usable(screen):
            continue
        marks = [m for m in map(mark, screen.get("mark") or []) if m]
        hits = sum(has(m, view) for m in marks)
        if not marks or hits < min(2, len(marks)) or hits / len(marks) < 0.6:
            continue
        if len(marks) == 1 and marks[0].kind not in ("window", "field"):
            continue  # one button alone says too little
        best.append(((_LAYER.get(screen.get("kind") or ("main" if sid == "main" else "page"), 2), hits / len(marks), hits), sid))
    best.sort(reverse=True)
    if not best or (len(best) > 1 and best[0][0] == best[1][0]):
        return ""
    return best[0][1]


def usable(entry: Any, lang: str = "") -> bool:
    """May this reach a planner? Tried on the real app, in this display language, and not failing since."""
    if not isinstance(entry, dict) or entry.get("status") != "verified":
        return False
    bad, ok = int(entry.get("bad") or 0), int(entry.get("ok") or 0)
    langs = [lang_of(x) for x in entry.get("langs") or []]
    return not (bad >= 2 and bad >= ok) and (not lang or not langs or lang_of(lang) in langs)


def link_names(link: dict, lang: str = "en") -> list[str]:
    """What to look for, one name a step, in the display language; [] when the map has no names for it."""
    names = link.get("names") if isinstance(link.get("names"), dict) else {}
    got = names.get(lang_of(lang))
    if got is None and lang_of(lang) == "en":
        got = [(s.partition(" ")[2] if isinstance(s, str) else "").split("|")[0] for s in link.get("how") or []]
    if isinstance(got, str):
        got = [got]
    return [str(x) for x in got or [] if x]


def link_steps(link: dict) -> list[Mark]:
    """The controls of a link in order, each with its id and all its names."""
    how, ids = link.get("how") or [], link.get("ids") or []
    names = link.get("names") if isinstance(link.get("names"), dict) else {}
    lists = {k: v if isinstance(v, list) else [v] for k, v in names.items()}
    n = max([len(how), *map(len, lists.values())], default=0)
    out = []
    for i in range(n):
        base = mark(how[i]) if i < len(how) else None
        all_names = list(base.names) if base else []
        all_names += [(lang_of(lang), fold(v[i])) for lang, v in lists.items() if len(v) == n and fold(v[i])]
        ident = ids[i] if len(ids) == n and isinstance(ids[i], str) and ids[i] != "..." else (base.id if base else "")
        if not all_names and not ident:
            return []
        out.append(Mark(base.kind if base else "item", ident, tuple(dict.fromkeys(all_names))))
    return out


# ---------------------------------------------------------------- reading and checking files

def problems(data: Any, *, private: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """(errors, warnings) of a map. An error means the file is not used; a warning is for its author."""
    from . import uimap_programs

    err: list[str] = []
    warn: list[str] = []
    if not isinstance(data, dict):
        return ["not a JSON object"], warn
    if data.get("format", FORMAT) != FORMAT:
        return [f"format {data.get('format')!r} is not known here"], warn
    if not isinstance(data.get("app"), str) or not data["app"].strip():
        err.append("app: missing")
    screens, links = data.get("screens", {}), data.get("links", [])
    facts, programs, recipes = data.get("facts", []), data.get("programs", {}), data.get("recipes", [])
    for key, value, want in (("screens", screens, dict), ("links", links, list), ("facts", facts, list),
                             ("programs", programs, dict), ("recipes", recipes, list)):
        if not isinstance(value, want):
            err.append(f"{key}: must be {'an object' if want is dict else 'a list'}")
    if "names" in data:
        from . import uimap_names

        err += uimap_names.problems(data["names"])
    from . import uimap_keys

    sites = data.get("site", [])
    for s in [sites] if isinstance(sites, str) else sites if isinstance(sites, list) else [None]:
        if not isinstance(s, str) or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[\w./-]+)?", s):
            err.append(f"site: {s!r} is not an address such as docs.google.com/document, without https://")
    ends = data.get("window_ends")
    if ends is not None and (not data.get("exe") or not all(isinstance(x, str) and x.strip() for x in ([ends] if isinstance(ends, str) else ends if isinstance(ends, list) and ends else [None]))):
        err.append("window_ends: must be a list of texts the window's title ends in, beside \"exe\", the program that holds several apps")
    if not isinstance(data.get("exe", []), (str, list)):
        err.append("exe: must be a list of program names")
    if err:
        return err, warn
    err, warn = uimap_keys.problems(data)
    if not any(data.get(k) for k in ("seen_version", "version", "docs_version")):
        warn.append("seen_version: missing")

    def common(where: str, e: Any) -> bool:
        if not isinstance(e, dict):
            err.append(f"{where}: must be an object")
            return False
        if e.get("status", "unverified") not in STATUSES:
            err.append(f"{where}: status {e.get('status')!r} is none of {', '.join(STATUSES)}")
        source = e.get("source") if where.startswith("link") else e.get("from")
        if source is not None and source not in SOURCES:
            err.append(f"{where}: from {source!r} is none of {', '.join(SOURCES)}")
        return True

    for sid, s in screens.items():
        where = f"screen {sid}"
        if not common(where, s):
            continue
        if s.get("kind") and s["kind"] not in KINDS:
            err.append(f"{where}: kind {s['kind']!r} is none of {', '.join(KINDS)}")
        marks = s.get("mark", s.get("marks"))
        if not isinstance(marks, list):
            err.append(f"{where}: mark must be a list")
            continue
        err += [f"{where}: mark {m!r} is not \"kind name\" (kinds: {', '.join(_ROLES)})" for m in marks if mark(m) is None]
        if len(marks) < 2 and s.get("kind") != "system":
            warn.append(f"{where}: fewer than 2 marks, it may never be recognised")
    for i, link in enumerate(links):
        where = f"link {i}"
        if not common(where, link):
            continue
        for end in ("from", "to"):
            if link.get(end) not in screens:
                (err if link.get(end) else warn).append(f"{where}: {end} {link.get(end)!r} is not one of the screens")
        err += [f"{where}: how {m!r} is not \"kind name\"" for m in link.get("how") or [] if mark(m) is None]
        if not link_steps(link) and not key_list(link) and not link.get("open"):
            err.append(f"{where}: no control, key or address to follow")
        err += [f"{where}: key {k!r} is not a shortcut" for k in key_list(link) if not KEY.fullmatch(k)]
    for i, f in enumerate(facts):
        where = f"fact {i}"
        if not common(where, f):
            continue
        text = f.get("text")
        if not isinstance(text, str) or not text.strip():
            err.append(f"{where}: no text")
            continue
        if len(text) > MAX_FACT:
            err.append(f"{where}: {len(text)} characters, at most {MAX_FACT}")
        if _COMMAND.search(text):
            err.append(f"{where}: written as a command line; say it in words (a small model copies command text)")
        if "documented" in f and not (re.fullmatch(r"\d{4}-\d\d-\d\d", str(f["documented"])) and str(f.get("url", "")).startswith("https://")):
            err.append(f"{where}: documented must be a day such as 2026-12-23, beside the https address of the maker's page in url")
        if f.get("screen") and f["screen"] not in screens:
            warn.append(f"{where}: screen {f['screen']!r} is not one of the screens")
        if f.get("safe_unverified") and (said := _names_in(text, screens, links)):
            warn.append(f"{where}: marked safe_unverified but names {said!r}, which is another word in another language")
        if f.get("safe_unverified") and re.search(r"\b(?:ctrl|alt)\+[a-z]\b", text, re.I) and not f.get("any_language"):
            warn.append(f"{where}: marked safe_unverified, but letter shortcuts can differ by language (Spanish saves with "
                        "ctrl+g in some apps): add \"any_language\": true if a source shows it does not")
        if (c := f.get("check")) is not None:
            err += [f"{where}: check: {e}" for e in uimap_programs.condition_errors(c, screens, ())]
    for name, p in programs.items():
        if common(f"program {name}", p):
            e, w = uimap_programs.problems(name, p, screens)
            err += e
            warn += w
    for i, r in enumerate(recipes):
        if common(f"recipe {i}", r):
            err += [f"recipe {i}: {e}" for e in _recipe_errors(r)]
    for where, text in _texts(data):
        if _EMAIL.search(text) or _HOME.search(text):
            err.append(f"{where}: an address or a user's folder")
        elif _ORDER.search(text):
            err.append(f"{where}: text that gives the planner orders")
        elif _private_in(text, private):
            err.append(f"{where}: a name from this PC")
    return err, warn


def _recipe_errors(r: dict) -> list[str]:
    out = []
    if not isinstance(r.get("goal"), str) or not r["goal"].strip():
        out.append("no goal")
    if not isinstance(r.get("needs", ""), (str, list)) or not isinstance(r.get("usual_mistake", ""), str):
        out.append("needs and usual_mistake must be text")
    steps = r.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_RECIPE_STEPS:
        return [*out, f"steps: must be a list of 1 to {MAX_RECIPE_STEPS}"]
    for n, s in enumerate(steps, 1):
        if not isinstance(s, dict) or not isinstance(s.get("do"), str) or not s["do"].strip():
            out.append(f"step {n}: no \"do\"")
        elif not isinstance(s.get("check"), str) or not s["check"].strip():
            out.append(f"step {n}: no \"check\"")
        elif _COMMAND.search(s["do"]):
            out.append(f"step {n}: written as a command line; say it in words")
    return out


def key_list(link: dict) -> list[str]:
    k = link.get("keys", link.get("key"))
    got = k.values() if isinstance(k, dict) else k if isinstance(k, list) else [k]
    return [str(x).strip().lower() for x in got if x]


def link_key(link: dict, lang: str) -> str:
    """The shortcut, once the app itself showed it (key_ok) in this display language: letters differ by language."""
    if not link.get("key_ok") or not usable(link, lang):
        return ""
    k = link.get("keys", link.get("key"))
    if isinstance(k, dict):
        k = k.get(lang_of(lang)) or k.get("any")
    return k.lower() if isinstance(k, str) else ""


def _names_in(text: str, screens: dict, links: list, more: Iterable[str] = ()) -> str:
    names = {n for s in screens.values() if isinstance(s, dict) for m in map(mark, s.get("mark") or []) if m for _, n in m.names}
    names |= {n for x in links if isinstance(x, dict) for m in link_steps(x) for _, n in m.names}
    for n in sorted({*names, *more}, key=len, reverse=True):
        m = re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.I) if len(n) > 3 else None
        if m and text[m.start()].isupper():  # a control's name is written with a capital, an everyday word is not
            return n
    return ""


def _texts(value: Any, where: str = ""):
    if isinstance(value, str):
        yield where or "text", value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _texts(str(k), where)
            yield from _texts(v, f"{where}.{k}" if where else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _texts(v, f"{where}[{i}]")


def entries(app_map: dict) -> list[dict]:
    """Everything in a map that has a status."""
    return [*app_map["screens"].values(), *app_map["links"], *app_map["facts"], *app_map["programs"].values(), *app_map["recipes"]]


def tidy(data: dict) -> dict:
    """The same map with its small variations made one: `marks` -> `mark`, `version` -> `seen_version`, a status
    everywhere, a kind for every screen."""
    d = copy.deepcopy(data)
    d.setdefault("format", FORMAT)
    if "seen_version" not in d and d.get("version"):
        d["seen_version"] = str(d.pop("version"))
    for key, empty in (("screens", {}), ("links", []), ("facts", []), ("programs", {}), ("recipes", [])):
        d.setdefault(key, empty)
    for sid, s in d["screens"].items():
        if "mark" not in s and "marks" in s:
            s["mark"] = s.pop("marks")
        marks = [m for m in map(mark, s.get("mark") or []) if m]
        s.setdefault("kind", "main" if sid == "main" else "dialog" if any(m.kind == "window" for m in marks) else "page")
    for link in d["links"]:
        if "from_source" in link:
            link["source"] = link.pop("from_source")
    if isinstance(d.get("name"), str):
        d.setdefault("title", d["name"])
    for e in entries(d):
        e.setdefault("status", "unverified")
    return d


def without_errors(data: Any) -> dict | None:
    """The map without the entries that have an error: one bad line must not cost the other hundred. None when the
    file as a whole cannot be used."""
    if not isinstance(data, dict):
        return None
    d, rest = tidy_shape(data), {k: v for k, v in data.items() if k not in _PARTS}
    if d is None or problems({**rest, "seen_version": "-"})[0]:
        return None
    out = {**rest, "screens": {}, "links": [], "facts": [], "programs": {}, "recipes": []}
    fine = lambda **part: not problems({**rest, "seen_version": "-", "screens": out["screens"], **part})[0]  # noqa: E731
    for sid, s in d["screens"].items():
        if fine(screens={sid: s}):
            out["screens"][sid] = s
    for key in ("links", "facts", "recipes"):
        out[key] = [e for e in d[key] if fine(**{key: [e]})]
    out["programs"] = {n: p for n, p in d["programs"].items() if fine(programs={n: p})}
    return out


_PARTS = {"screens": dict, "links": list, "facts": list, "programs": dict, "recipes": list}


def tidy_shape(data: dict) -> dict | None:
    d = {k: data.get(k, want()) for k, want in _PARTS.items()}
    return d if all(isinstance(d[k], want) for k, want in _PARTS.items()) else None


def parse(text: str) -> Any:
    """JSON, except that a link may carry "from" twice: the screen it starts at, and where the entry comes from
    ("docs"). Plain JSON keeps the last one only; here the second meaning becomes "source"."""
    def pairs(items):
        out: dict = {}
        for k, v in items:
            if k == "from" and k in out and (v in SOURCES) != (out[k] in SOURCES):
                out["source"], out[k] = (v, out[k]) if v in SOURCES else (out[k], v)
            else:
                out[k] = v
        return out

    return json.loads(text, object_pairs_hook=pairs)


def load(path: Path | str) -> dict | None:
    """A map ready to use, without its broken entries; None when the file itself is broken."""
    try:
        data = parse(Path(path).read_text(encoding="utf-8"))
        if problems(data)[0]:
            data = without_errors(data)
        return tidy(data) if data else None
    except Exception:  # noqa: BLE001 - a map can only help; never stop a task over one
        return None


def _addresses(view: Iterable[Seen]) -> set[str]:
    """What the fields hold that call themselves the browser's address bar. A page can have one of its own."""
    from ..safety.gate import ADDRESS_BAR_IDS, ADDRESS_BAR_NAMES

    return {re.sub(r"^(?:https?://)?(?:www\.)?", "", s.value.strip().lower()) for s in view
            if s.role in _ROLES["field"] and s.value.strip() and (s.id.lower() in ADDRESS_BAR_IDS or s.name in ADDRESS_BAR_NAMES)}


def address_of(view: Iterable[Seen]) -> str:
    """What a browser's address bar holds, without https:// and www. "" when it cannot be read, or when two fields
    claim to be it."""
    said = _addresses(view)
    only = said.pop() if len(said) == 1 else ""
    return only.strip("/") if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?", only) else ""


class MapLibrary:
    """The maps in some folders, in the language Windows shows. Only the first lines of each file are read to learn
    which app it is for, and only the map of the app in front is opened, once: the number of maps costs a step nothing.
    A later folder wins. Call `get` off the event loop when an app first comes to the front."""

    def __init__(self, *folders: Path | str, lang: str = "en"):
        self.folders = [Path(f) for f in (folders or (SHIPPED_MAPS,))]
        self.lang = lang_of(lang) or "en"
        self._maps: dict[str, dict | None] = {}
        self._files: dict[str, Path] | None = None
        self._web: dict[str, dict] | None = None
        self._sites: dict[str, str] = {}  # "docs.google.com/document" -> the app key of its map
        self._titled: dict[str, dict[str, str]] = {}  # "soffice.bin" -> {"libreoffice writer": the app key}, one program with many apps in it

    def files(self) -> dict[str, Path]:
        """Every name a program can have -> its map's file."""
        from .app_maps import canonical_app

        if self._files is None:
            named, others = {}, {}
            for folder in self.folders:
                for f in sorted(folder.glob("*.json")) if folder.is_dir() else ():
                    try:
                        with f.open(encoding="utf-8") as h:
                            top = h.read(4000)
                    except (OSError, UnicodeDecodeError):
                        continue
                    if f.name.startswith("_") or not (m := re.search(r'"app"\s*:\s*"([^"]+)"', top)):
                        continue
                    named[canonical_app(m[1])] = f
                    if site := re.search(r'"site"\s*:\s*(\[[^\]]*\]|"[^"]*")', top):
                        self._sites.update({x.lower().strip("/"): canonical_app(m[1]) for x in re.findall(r'"([^"]+)"', site[1])})
                    exe = re.search(r'"exe"\s*:\s*(\[[^\]]*\]|"[^"]*")', top)
                    programs = [canonical_app(x) for x in re.findall(r'"([^"]+)"', exe[1])] if exe else []
                    if ends := re.search(r'"window_ends"\s*:\s*(\[[^\]]*\]|"[^"]*")', top):
                        for x in programs:
                            self._titled.setdefault(x, {}).update({fold(t): canonical_app(m[1]) for t in re.findall(r'"([^"]+)"', ends[1])})
                    else:
                        others.update({x: f for x in programs})
            self._files = {**others, **named}
        return self._files

    def get(self, app: str, exe: str = "") -> dict | None:
        """The map of a program ("Time.exe", "Paint"), or None. `exe`: its full path, to read its own words from."""
        from . import uimap_names
        from .app_maps import canonical_app
        from .skills import TIP_ALIASES

        key = canonical_app(app)
        if key not in self._maps:
            f = self.files().get(key) or self.files().get(TIP_ALIASES.get(key, ""))
            m = load(f) if f else None
            try:
                self._maps[key] = uimap_names.localize(m, self.lang, uimap_names.reader(m, exe)) if m else None
            except Exception:  # noqa: BLE001 - only ever a help
                self._maps[key] = None
        return self._maps[key]

    def page(self, view: Iterable[Seen]) -> tuple[str, str]:
        """(app key, address) of the web app a browser window shows. By the address when the address bar can be read,
        else by the window's title. ("", address) when no map is for that page, or when two fields claim to be the address
        bar: then the page wants to be taken for another, and its title is its own word too."""
        from .skills import site

        view = list(view)
        address, files = address_of(view), self.files()
        if len(_addresses(view)) > 1:
            return "", ""
        if address:
            best = max((s for s in self._sites if address == s or address.startswith((s + "/", s + "?", s + "#"))), key=len, default="")
            return self._sites.get(best, ""), address
        key = next((k for s in view if s.role == "window" and (k := site(s.shown))), "")
        return (key if key in files else ""), ""

    def front(self, app: str, view: Iterable[Seen]) -> tuple[str, str]:
        """(key of the map for what is in front, address). A program can hold many apps: a browser by the page it
        shows, others (LibreOffice) by how the window's title ends. The key is "" when it is none of the known ones."""
        from .app_maps import canonical_app
        from .skills import BROWSERS

        app, view = canonical_app(app), list(view)
        if app in BROWSERS:
            return self.page(view)
        self.files()
        if app not in self._titled:
            return app, ""
        titles = [s.name for s in view if s.role == "window"]
        return next((key for end, key in self._titled[app].items() for t in titles if t == end or re.search(rf"[-\u2013\u2014] {re.escape(end)}$", t)), ""), ""

    def file_dialog(self) -> dict | None:
        """The Open and Save windows most apps share. Used beside the map of the app in front."""
        return self.get("file_dialog")

    def web(self) -> dict[str, dict]:
        """web_patterns.json: used when a browser is in front, beside the browser's own map."""
        from . import uimap_web

        if self._web is None:
            found = (uimap_web.load(f / "web_patterns.json") for f in reversed(self.folders))
            self._web = next((p for p in found if p), {})
        return self._web


def main(argv: list[str] | None = None) -> int:
    """python -m freefall.live.uimap FILE...: check maps and web patterns before they are used."""
    import argparse

    from . import uimap_web

    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--quiet", action="store_true", help="errors only")
    a = ap.parse_args(argv)
    bad = 0
    for f in a.files:
        try:
            data = parse(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            err, warn = [f"cannot be read: {e}"], []
        else:
            err, warn = uimap_web.problems(data) if isinstance(data, dict) and "patterns" in data else problems(data)
        bad += bool(err)
        print(f"{f.name}: {'fix these entries, they are left out' if err else 'ok'}, {len(err)} errors, {len(warn)} warnings")
        for line in [f"  error: {e}" for e in err] + ([] if a.quiet else [f"  warning: {w}" for w in warn]):
            print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
