"""Echo: `read each` where the list stays on the page beside the item that is open: an inbox, a drawer at the side.

2026-12-23: six conversations were to be read and the first one opened beside the list. There is no way back from it, so the
reading ended there, "1 of 6". That one spoke of rain boots too, and it was changed and asked about; the right one was the
fifth. And where all were read, each text began with the whole list again, so that a few steps later only the first item was
left of it in the prompt: the days of a reservation were gone, and one item was taken for another."""
from __future__ import annotations

import asyncio

import numpy as np

from .uimap import fold

LIST_CUT = "[the list, as before]"
SAME_PX, OTHER, FEW = 2, 40, 0.02  # moved by; a pixel that is another one; the share of those that a new JPEG makes


def own(listing: str, text: str) -> str:
    """What the page says from the first line on that the list alone did not have. Nothing after it is left out: "Assigned to =
    Nobody" may stand there as it did for the item before, and is said of this one."""
    was, now = listing.split("\n"), text.split("\n")
    top = next((i for i, (a, b) in enumerate(zip(was, now)) if a != b), min(len(was), len(now)))
    return text if top < 5 or top >= len(now) else "\n".join((LIST_CUT, *now[top:]))


_FIELDS = "Fields and choices on the page:"


def unsaid(tabs: str, said: str) -> str:
    """The text of an item's tabs without the page's fields that its own text just told: they stood there three times for each."""
    known = {ln for ln in said.split("\n") if ln.startswith("field: ")}
    lines = [ln for ln in tabs.split("\n") if ln not in known]
    return "\n".join(ln for i, ln in enumerate(lines) if ln != _FIELDS or i + 1 < len(lines) and lines[i + 1] and not lines[i + 1].startswith("["))


async def seen(agent, names: list[str]) -> dict[str, list[tuple]]:
    """Where these names stand on the screen now, and what is drawn there. {}: nobody can tell."""
    from .rows import _gray, _name, _role
    from .settle import wait_still

    try:
        await wait_still(agent.s.ring, timeout=0.8)
        async with asyncio.timeout(1.5):
            cands = await agent.resolver.ax_query() or []
        gray = await asyncio.to_thread(_gray, agent.s.ring.newest())
    except Exception:  # noqa: BLE001 - then it is as if the list were gone
        return {}
    if gray is None:
        return {}
    want, out = {fold(n): n for n in names}, {}
    for c in cands:
        n = want.get(fold(_name(c)))
        x, y, w, h = (int(c.get(k) or 0) for k in "xywh")
        if n and _role(c) != "document" and min(x, y) >= 0 and min(w, h) > 3 and x + w <= gray.shape[1] and y + h <= gray.shape[0]:
            out.setdefault(n, []).append(((x, y, w, h), gray[y:y + h, x:x + w].astype(np.int16)))
    return out


def stands(before: dict, now: dict, name: str) -> bool:
    """Is this item of the list still where it was, with nothing over it and no shade on it? Only then the next click is on it."""
    for (box, a) in before.get(name, ()):
        if int(a.max()) - int(a.min()) <= OTHER:
            continue  # nothing can be read there: an empty card over it would look the same
        for (there, b) in now.get(name, ()):
            if a.shape == b.shape and max(abs(p - q) for p, q in zip(box, there)) <= SAME_PX:
                off = np.abs(a - b)
                if (off > OTHER).mean() <= FEW and abs(float(np.median(a)) - float(np.median(b))) <= 4:
                    return True
    return False
