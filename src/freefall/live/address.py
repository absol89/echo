"""A web address is opened the way the user gave it.

2026-12-23: "the flyer at http://localhost:8981/editor" was opened as "https://...", which that page does not have: the browser
said "can't provide a secure connection", and opening the right one after it only showed that error again."""

from __future__ import annotations

import re

_OPEN = re.compile(r"""^(\s*open\s+["'])(https?)(://)([^/?#"'\s]+)""", re.I)
_HERE = re.compile(r"(?:[\w-]+\.)*localhost(?::\d+)?|127(?:\.\d+){3}(?::\d+)?|\[::1\](?::\d+)?", re.I)


def as_said(line: str, said: str) -> str:
    """The open line with http or https as the user said it for this site. A server on this PC has no https unless they said so."""
    m = _OPEN.match(line)
    if not m:
        return line
    site = r"(?<![\w.-])" + re.escape(m[4]) + r"(?![\w:-]|\.\w)"
    told = {s.lower() for s in re.findall(r"\b(https?)://" + site, said or "", re.I)}
    if m[2].lower() in told or len(told) > 1:
        return line
    if not told and not (_HERE.fullmatch(m[4]) and m[2].lower() == "https"):
        return line
    return f"{m[1]}{told.pop() if told else 'http'}{line[m.end(2):]}"
