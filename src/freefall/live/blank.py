"""Echo: `click @"empty white part of the box Tilda"` lands on empty ground, not on a letter of the name.

The click model points at the middle of the box, and there stands the name. In Paint the fill then coloured one letter
(2026-12-23: six of ten seats stayed white). The nearest plain patch around that point is taken instead."""

from __future__ import annotations

import re
from collections import Counter
from io import BytesIO

ASKS = re.compile(r"\b(?:empty|blank|unfilled|plain|free|white|bare)\b[^\"]{0,24}\b(?:part|parts|space|area|spot|corner|edge|bit|background|side|place|ground)\b"
                  r"|\b(?:space|area|spot|part|background)\b[^\"]{0,12}\b(?:beside|next to|under|below|above|around|behind)\b[^\"]{0,8}\b(?:name|text|words?|letters?|label)\b", re.I)
REACH = 44  # pixels of the screen around the point
PATCH = 4  # the patch is this far plain on every side
EVEN = 26  # what JPEG does to a plain colour near letters


def plain(img, x: int, y: int) -> tuple[int, int] | None:
    """The nearest point to (x, y) with plain ground around it, in the colour most of the surroundings have. Pure."""
    w, h = img.size
    px = img.load()
    near = Counter(tuple(c >> 4 for c in px[i, j]) for i in range(max(0, x - 22), min(w, x + 23), 2) for j in range(max(0, y - 22), min(h, y + 23), 2))
    if not near:
        return None
    ground = near.most_common(1)[0][0]
    base = [px[i, j] for i in range(max(0, x - 22), min(w, x + 23), 2) for j in range(max(0, y - 22), min(h, y + 23), 2)
            if tuple(c >> 4 for c in px[i, j]) == ground]
    mid = tuple(sum(c[k] for c in base) / len(base) for k in range(3))

    def flat(i, j):
        return max(abs(a - b) for a, b in zip(px[i, j], mid)) <= EVEN

    # Only ground that hangs together with the ground around the point: beyond the border is the next box, as white as this one.
    x0, x1, y0, y1 = max(0, x - REACH - PATCH), min(w, x + REACH + PATCH + 1), max(0, y - REACH - PATCH), min(h, y + REACH + PATCH + 1)
    todo = {(i, j) for i in range(x0, x1) for j in range(y0, y1) if flat(i, j)}
    here: set = set()
    for start in sorted(todo, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2):
        if start not in todo:
            continue
        todo.discard(start)
        here, edge = {start}, [start]
        while edge:
            i, j = edge.pop()
            for p in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
                if p in todo:
                    todo.discard(p)
                    here.add(p)
                    edge.append(p)
        if max(max(p[k] for p in here) - min(p[k] for p in here) for k in (0, 1)) >= 16:  # not the inside of an "o"
            break

    def even(cx, cy):
        return (PATCH <= cx < w - PATCH and PATCH <= cy < h - PATCH
                and all((i, j) in here
                        for i in range(cx - PATCH, cx + PATCH + 1) for j in range(cy - PATCH, cy + PATCH + 1)))

    return next((p for p in sorted(((cx, cy) for cx in range(x - REACH, x + REACH + 1, 2) for cy in range(y - REACH, y + REACH + 1, 2)),
                                   key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2) if even(*p)), None)


async def spot(agent, target: str, hit):
    """The hit, moved to plain ground when the planner asked for that."""
    if hit is None or not ASKS.search(target) or not str(getattr(hit, "via", "")).startswith("grounder"):
        return hit
    from .crop import close_up
    from PIL import Image

    frame = hit.source or agent.s.ring.newest()
    if frame is None:
        return hit
    try:
        k = max(1.0, 2 * REACH + 20)
        left, top = max(0, round(hit.x - k)), max(0, round(hit.y - k))
        rect = (left, top, round(min(frame.width - left, 2 * k)), round(min(frame.height - top, 2 * k)))
        with Image.open(BytesIO(frame.jpeg)) as im:
            full = im.convert("RGB")
        part = await close_up(frame, full, rect, agent.s.capture_crop if "capture.crop" in getattr(agent.s, "capabilities", ()) else None)
        img = part.image.convert("RGB")
        kx, ky = img.width / rect[2], img.height / rect[3]
        at = plain(img, round((hit.x - left) * kx), round((hit.y - top) * ky))
    except Exception:  # noqa: BLE001 - the point as it was is as good as before
        return hit
    if at is not None:
        hit.x, hit.y = round(left + at[0] / kx), round(top + at[1] / ky)
    return hit
