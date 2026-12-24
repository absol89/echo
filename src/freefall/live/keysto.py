"""Echo: text that is typed first in a step, while the keyboard is in no text field of the page.

2026-12-23: `type "Keli" / click @"Submit"` on a page with one text box. Nobody had clicked the box, the letters went to the page
and an empty form was sent. Four of 65 practice pages were lost that way, with two different pictures for the planner."""
from __future__ import annotations

import re

from ..commands import quote
from .bar import _BARS, _words
from .dates import name as name_of
from .secrets import PLACEHOLDER
from .skills import BROWSERS

_TYPES = re.compile(r'\s*type\s+["\u201c](.*)', re.I | re.S)
_READY = re.compile(r"\s*(?:press\s+(?:ctrl|control)\+a|wait\b.*)\s*$", re.I)
# Where the keyboard is when it is in no field. "field" is said for everything that takes text, a rich editor too.
_NOWHERE = {"document", "window", "pane", "button", "link", "image", "tab", "checkbox", "radio"}
_FIELDS = {"field", "combobox", "searchfield"}


async def first(a, lines) -> tuple[list, str]:
    """(the lines to run, why none of them is run). Only in a browser, only before anything ran in this step, and only when
    Windows says for certain that no field has the keyboard."""
    k = next((i for i, ln in enumerate(lines) if not _READY.match(ln)), len(lines))
    m = _TYPES.match(lines[k]) if k < len(lines) else None
    if not m or len(m[1].rstrip().rstrip('"\u201d')) < 2 or a._app() not in BROWSERS or a.last_act_t != getattr(a, "_step_act", None):
        return lines, ""
    focus = (getattr(a.s, "state", None) or {}).get("ax_focus")
    if not isinstance(focus, dict) or focus.get("role") not in _NOWHERE:
        return lines, ""
    if getattr(a, "_typed_anyway", "") == lines[k]:  # told once: the page itself takes the keys, as a game does
        return lines, ""
    from .forms import look, one_field

    table = await look(a)
    if table is None:
        return lines, ""
    fields = [c for c in table if (c.get("win_role") or c.get("role")) in _FIELDS and c.get("enabled") is not False and _words(name_of(c)) not in _BARS and c.get("w", 0) > 0]
    # Windows' list leaves password boxes out: the only field in it is then the wrong one (the e-mail, a search box).
    secret = any(what != "username" for what in PLACEHOLDER.findall(m[1]))
    if not secret and len(fields) == 1 and not str(fields[0].get("value") or "") and (name := name_of(fields[0])) and one_field(table, name) is fields[0]:
        return [f"click @{quote(name)}", *lines], ""
    a._typed_anyway = lines[k]
    names = ", ".join(quote(name_of(c)[:40]) for c in fields[:6] if name_of(c))
    return [], ("nothing was typed: the keyboard is in no text field of this page. " + (f"Its fields: {names}. " if names else "") +
                'Click the field first (click @"...", then type; a password box is not listed: click @"the box next to ..."), or use fill. '
                "If the page itself takes the keys, write the same line again")
