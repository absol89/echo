"""Echo: what a planner's step really did, in words that are true.

Everything here compares lists Windows already gave (the look before and the look after), so it costs no extra
read. What is not known is not said."""

from __future__ import annotations

import re

from ..elements import MAX_ELEMENTS, _clean_text
from ..safety.gate import ADDRESS_BAR_NAMES

_BROWSER = re.compile(r"\s+and \d+ more pages?\b.*$|\s+[-\u2013\u2014] (?:[^-\u2013\u2014]{1,40} [-\u2013\u2014] )?(?:Microsoft\W*Edge|Google Chrome|Mozilla Firefox|Brave|Opera|Vivaldi)$")
_FIELDS = ("field", "combobox")
_AM_PM = re.compile(r"(?<=\d)\s*[ap]\.?\s?m\b\.?", re.I)
_TYPE = re.compile(r'^\s*type\s+"(.*)"\s*$', re.I | re.S)
_CLICK = re.compile(r'^\s*click\s+@"([^"]+)"\s*$', re.I)


def quoted(text: str, limit: int = 60) -> str:
    """Words from the screen inside a result line: one short line that cannot end its own quotes."""
    text = " ".join(str(text).split()).replace('"', "'").replace("<<<", "").replace(">>>", "")
    return '"' + (text if len(text) <= limit else text[:limit - 1] + "…") + '"'


def page_name(title: str) -> str:
    """A window's title without the browser's own part."""
    return _BROWSER.sub("", " ".join((title or "").split())).strip()


def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def new_texts(before, after, not_this: str = "") -> list[str]:
    """Text that is in the list after a step and was not in the one before. A list that was cut off proves
    nothing, and a clock or counter that ticks by itself is no result."""
    before, after = list(before or []), list(after or [])
    if not before or not after or max(len(before), len(after)) >= MAX_ELEMENTS:
        return []

    def texts(cands):
        return dict.fromkeys(t for c in cands if _role(c) == "text" and (t := _clean_text(c.get("title") or c.get("label"))))

    had = texts(before)
    return [t for t in texts(after) if t not in had and t != not_this and re.search(r"[^\W\d]", _AM_PM.sub("", t))]


def _norm(text) -> str:
    return re.sub(r"\W+", "", str(text or "")).lower()


def _values(cands) -> dict[str, str]:
    """Field name -> what it holds; a name two fields share is left out."""
    out, twice = {}, set()
    for c in cands or []:
        name = _clean_text(c.get("title"))
        if _role(c) in _FIELDS and name:
            if name in out:
                twice.add(name)
            out[name] = c["value"] if isinstance(c.get("value"), str) else ""
    return {k: v for k, v in out.items() if k not in twice}


def where_text_went(lines, before, after) -> tuple[str, bool]:
    """(what to tell the planner, was it the wrong field): the fields that hold the typed text now and did not
    before. 2026-12-22: `click @"Surname"`, `type "Kowalski"` made Given name "NadiaKowalski", four times, and the
    planner was told "ok" each time."""
    lines = [ln for ln in lines if not re.match(r"\s*press\s+ctrl\+a\s*$", ln, re.I)]
    typed = {i: m[1] for i, ln in enumerate(lines) if (m := _TYPE.match(ln)) and "{{" not in m[1] and len(_norm(m[1])) >= 2}
    if not typed or before is None:
        return "", False
    was, now = _values(before), _values(after)
    changed = {n: v for n, v in now.items() if n in was and v != was[n] and any(_norm(t) in _norm(v) for t in typed.values())}
    by_name = {n.lower(): n for n in now}
    aimed = {i: by_name[m[1].strip().lower()] for i in typed
             if i and (m := _CLICK.match(lines[i - 1])) and m[1].strip().lower() in by_name}
    for i, name in aimed.items():
        text = _norm(typed[i])
        # The browser may have filled the right field by itself: its text on top of another field's own is wrong all the same.
        own = {aimed[k]: _norm(typed[k]) for k in aimed if aimed[k] != name}
        for other, value in changed.items():
            if other == name or text not in _norm(value) or (text in _norm(now[name]) and (other not in own or text in own[other])):
                continue
            if other.lower() in ADDRESS_BAR_NAMES and _norm(value) != text:
                continue  # a search that worked: its words are part of the new page's address
            holds = f"holds {quoted(now[name], 40)}" if now[name] else "is empty"
            return (f" WRONG FIELD: {quoted(typed[i], 40)} went into {quoted(other)}, which now holds {quoted(value, 40)}, and "
                    f"{quoted(name)} {holds}. Put both right (fill sets fields by name)."), True
    if not changed:
        return "", False
    return " In the fields now: " + ", ".join(f"{quoted(n, 40)} = {quoted(v, 40)}" for n, v in list(changed.items())[:8]) + ".", False
