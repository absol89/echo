"""The user said where to work ("only on this page", "stay in this window"): Echo opens nothing else.

2026-12-22: asked to win a game "only on the page in front", the local planner wrote an address it had made up and left the page."""
from __future__ import annotations

import re

_WHERE = r"(?:page|tab|site|website|window|app|program|document)"
_ONLY = re.compile(rf"\b(?:only|just)\s+(?:(?:work|be|act|click|use)\s+)?(?:on|in|inside|within)\s+(?:the|this)\s+(?:(?:current|open|same|front|active)\s+)?{_WHERE}\b"
                   rf"|\b(?:only|just)\s+use\s+(?:the|this)\s+(?:(?:current|open|same|front|active)\s+)?{_WHERE}\b"
                   rf"|\b(?:stay|remain)\s+(?:on|in)\s+(?:the|this)\s+(?:(?:current|open|same)\s+)?{_WHERE}\b"
                   rf"|\b(?:without|do(?:n't|n\u2019t| not)|never)\s+(?:leaving|leave)\s+(?:the|this)\s+(?:(?:current|open|same)\s+)?{_WHERE}\b", re.I)
_LEAVES = re.compile(r"""^\s*(?:open\s+["'\u201c]|press\s+(?:ctrl\+(?:t|l|n|shift\+n|shift\+t)|alt\+(?:tab|f4)|win\b))""", re.I)
_TOLD = re.compile(r"\b(?:open|launch|start|go to|visit|switch to|new tab|new window)\b", re.I)


async def address(agent) -> str:
    """What the browser's address bar holds now, "" when it cannot be read: did a click go to another page?"""
    from ..safety.gate import ADDRESS_BAR_IDS, ADDRESS_BAR_NAMES
    from .forms import look

    try:
        table = await look(agent) or []
    except Exception:  # noqa: BLE001 - then the title alone decides
        return ""
    said = {str(c.get("value") or "").strip() for c in table if str(c.get("id") or "").lower() in ADDRESS_BAR_IDS
            or any(str(c.get(k) or "").strip().lower() in ADDRESS_BAR_NAMES for k in ("title", "label", "placeholder"))} - {""}
    return said.pop() if len(said) == 1 else ""


NOTE = "the user asked to stay on what is in front: nothing else is opened. Do it there, with what is on the screen; read shows all of it"


def way_back(goal: str, began_on: str, now_on: str, names: list[str]) -> str:
    """Another tab came to the front and the user's page is still open behind it: how to get back. Told only "stay on what is
    in front", the planner stayed on an empty new tab until the time was up (2026-12-23)."""
    from .results import page_name

    was, now = page_name(began_on or "").strip(), page_name(now_on or "").strip()
    if not was or not now or was == now or not asked(goal):
        return ""
    tabs = next((n[len("other tabs: "):] for n in names or [] if n.startswith("other tabs: ")), "").split(" | ")
    tab = next((t.strip() for t in tabs if len(t.strip()) >= 3 and was.startswith(t.strip())), "")
    return (f'You are not on the user\'s page any more: "{now[:40]}" is another tab. Go back first: click @"{tab}" (its tab), then go on there.' if tab else "")


_AWAY = re.compile(r"""open "http|ctrl\+(?:shift\+)?[tnl]\b|new tab""", re.I)


def tips(goal: str, said: list[str]) -> list[str]:
    """Without those on how to go somewhere else."""
    return [t for t in said if not _AWAY.search(t)] if asked(goal) else said


def asked(goal: str) -> bool:
    """Not when they also ask for something to be opened: then the words may be about that."""
    return bool(_ONLY.search(goal or "")) and not _TOLD.search(_ONLY.sub(" ", goal))


def keep(goal: str, lines: list) -> int:
    """How many of the lines may run: up to the first that would leave."""
    if not any(isinstance(ln, str) and _LEAVES.match(ln) for ln in lines) or not asked(goal):
        return len(lines)
    return next(i for i, ln in enumerate(lines) if isinstance(ln, str) and _LEAVES.match(ln))
