"""Eve's branch: what Echo does, for bridge.log. Kinds of steps, times and reasons; never what is typed, what a window
shows or what the user said."""

from __future__ import annotations

import re
import sys

PREFIX = "[eve-planner]"  # what the bridge writes to its log


def say(text: str) -> None:
    print(PREFIX, text, file=sys.stderr, flush=True)


def reason(text: str) -> str:
    """Why a step did not run, without what stood on the screen or in the line."""
    text = re.split(r"; visible|\. |\n", str(text or ""), maxsplit=1)[0]
    text = re.sub(r"['\"‘’“”].*['\"‘’“”]", "(name)", text)
    return re.split(r"['\"‘’“”]", text, maxsplit=1)[0][:100].strip()


def kind(line: str) -> str:
    m = re.match(r"\s*([a-z]+(?:\.[a-z]+)?)", str(line or ""), re.I)
    return m[1].lower()[:20] if m else "?"
