"""Patterns of web pages (web_patterns.json): a page nobody mapped still looks like a sign-in, a search, a cart or a
long form. Which pattern fits is decided by the page's own controls, never by its address, and "none" is a fine answer.

    {"format": 1, "patterns": {"sign_in": {"mark": ["field Email|User name", "field Password", "button Sign in|Log in"],
       "need": 2, "not": ["field Confirm password"], "facts": [...], "recipes": [...], "status": "..."}}}

`patterns` may also be a list whose entries have an "id" or "name". `need`: how many marks must be there (default: two
thirds, at least 2). The text of a page is data; only the pattern's own words reach the planner.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import uimap
from .uimap import Seen, mark
from .uimap_text import LOG_TOKENS, _COMMON, Line, _recipe, _words, _worth, recipe_words

SHIPPED = uimap.SHIPPED_MAPS / "web_patterns.json"
_MARK_KEYS = ("mark", "marks", "controls", "signs", "match")


def _listed(data: dict) -> list[tuple[str, Any]]:
    p = data.get("patterns")
    if isinstance(p, dict):
        return list(p.items())
    return [(str(x.get("id") or x.get("name") or i) if isinstance(x, dict) else str(i), x) for i, x in enumerate(p)] if isinstance(p, list) else []


def _marks(p: dict) -> list:
    v = next((p[k] for k in _MARK_KEYS if k in p), [])
    return v if isinstance(v, list) else []


def problems(data: Any) -> tuple[list[str], list[str]]:
    err, warn = [], []
    if not isinstance(data, dict) or not isinstance(data.get("patterns"), (dict, list)):
        return ["patterns: must be an object or a list"], warn
    for name, p in _listed(data):
        where = f"pattern {name}"
        if not isinstance(p, dict):
            err.append(f"{where}: must be an object")
            continue
        marks = _marks(p)
        err += [f"{where}: mark {m!r} is not \"kind name\"" for m in [*marks, *(p.get("not") or [])] if mark(m) is None]
        if len(marks) < 2:
            err.append(f"{where}: needs at least 2 marks, or it would fit any page")
        # Its facts and recipes follow the same rules as an app's.
        e, w = uimap.problems({"app": "web", "seen_version": "-", "facts": p.get("facts", []), "recipes": p.get("recipes", [])})
        err += [f"{where}: {x}" for x in e]
        warn += [f"{where}: {x}" for x in w]
    return err, warn


def load(path: Path | str = SHIPPED) -> dict[str, dict]:
    try:
        data = uimap.parse(Path(path).read_text(encoding="utf-8"))
        if problems(data)[0]:
            return {}
        out = {}
        for name, p in _listed(data):
            own = uimap.tidy({"app": "web", "facts": p.get("facts", []), "recipes": p.get("recipes", [])})
            marks = [m for m in map(mark, _marks(p)) if m]
            need = p.get("need")
            out[name] = {**own, "title": f"this kind of page ({str(p.get('title') or name).replace('_', ' ')})", "marks": marks,
                         "not": [m for m in map(mark, p.get("not") or []) if m], "status": p.get("status", "unverified"),
                         "need": need if isinstance(need, int) and need >= 2 else max(2, -(-2 * len(marks) // 3))}
        return out
    except Exception:  # noqa: BLE001 - only ever a help
        return {}


def match(patterns: dict[str, dict], view: list[Seen]) -> str:
    """The pattern the page's controls fit, or "" when none or two fit equally well."""
    found = []
    for name, p in patterns.items():
        hits = sum(_there(m, view) for m in p["marks"])
        if hits >= p["need"] and not any(_there(m, view) for m in p["not"]):
            found.append((hits / len(p["marks"]) + hits / 100, name))
    found.sort(reverse=True)
    return "" if not found or (len(found) > 1 and found[0][0] == found[1][0]) else found[0][1]


def _there(m: uimap.Mark, view: list[Seen]) -> bool:
    """On the web a label is rarely the exact word: "Email address *" is the field Email."""
    if uimap.has(m, view):
        return True
    roles = uimap._ROLES.get(m.kind, ())
    return any(s.role in roles and any(len(n) > 3 and f" {n} " in f" {' '.join(s.name.replace('*', ' ').split())} " for _, n in m.names)
               and len(s.name) <= 40 for s in view)


def log_entry(patterns: dict[str, dict], view: list[Seen], request: str, *, lang: str = "en", allow_unverified: bool = False) -> str:
    """One line about this kind of page, or "". A page's facts are few and fit the page, so they need not share a word
    with the request; those that do come first."""
    name = match(patterns, view)
    if not name:
        return ""
    p = patterns[name]
    facts = [f for f in p["facts"] if uimap.usable(f, lang) or f.get("status") != "refuted" and (allow_unverified or f.get("safe_unverified"))]
    said = [_words(f["text"]) for f in facts]
    worth = _worth(request, said)
    order = sorted(range(len(facts)), key=lambda i: -sum(v for w, v in worth.items() if w in said[i] and w not in _COMMON))
    line, n = Line(p["title"], LOG_TOKENS), 0
    if recipe := _recipe(p, request, lang, allow_unverified is True):
        n += line.add(recipe_words(recipe), uimap.usable(recipe, lang))
    for i in order:
        if n < 5:
            n += line.add(facts[i]["text"].strip().rstrip(".") + ".", uimap.usable(facts[i], lang))
    return line.text()
