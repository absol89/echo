"""Echo: the three dots that open the menu of an item. 2026-12-23: "More options for Order name badges" was right, but the
click model called the three small dots on the card "stars" and nothing was clicked, twice. Three equal dots in a line are
nothing one has to look at to know: they are counted in the picture."""
from __future__ import annotations

import re

import numpy as np

from .uimap import fold

NAME = "three dots"
_WORDS = {"more", "options", "option", "actions", "action", "menu", "overflow", "kebab", "meatball", "meatballs", "ellipsis", "dots", "dot", "three", "3", "vertical", "horizontal"}
_SURE = _WORDS - {"menu", "three", "3", "vertical", "horizontal", "option", "action", "dot"}  # "menu" alone may be the three lines


def asked(what: str) -> bool:
    """Is that what people call this icon?"""
    said = [w for w in re.findall(r"\w+", fold(what)) if w not in ("the", "a", "icon", "button", "symbol")]
    return bool(said) and set(said) <= _WORDS and bool(set(said) & _SURE)


def _runs(on: np.ndarray) -> list[tuple[int, int]]:
    edge = np.flatnonzero(np.diff(np.concatenate(([0], on.astype(np.int8), [0]))))
    return list(zip(edge[::2].tolist(), edge[1::2].tolist()))


def drawn(gray: np.ndarray | None, box) -> bool:
    """Three small dots of one size, evenly spaced in one line across or down, and nothing else in there."""
    if gray is None:
        return False
    x, y, w, h = (int(v) for v in box)
    part = gray[max(0, y):y + h, max(0, x):x + w].astype(np.int16)
    m = max(1, min(part.shape) // 10)  # without the edge of a button
    part = part[m:-m, m:-m]
    if min(part.shape, default=0) < 8:
        return False
    ink = np.abs(part - np.int16(np.median(part)))
    if ink.max() < 40:
        return False
    on = ink > 0.45 * ink.max()
    for a in (on, on.T):
        across, down = _runs(a.any(axis=0)), _runs(a.any(axis=1))
        if len(across) != 3 or len(down) != 1:
            continue
        wide, tall = [e - s for s, e in across], down[0][1] - down[0][0]
        gaps = [across[1][0] - across[0][1], across[2][0] - across[1][1]]
        full = [a[down[0][0]:down[0][1], s:e].mean() for s, e in across]
        if (max(wide) - min(wide) <= max(1, 0.25 * max(wide)) and abs(gaps[0] - gaps[1]) <= max(1, 0.25 * max(gaps)) and min(gaps) >= 1
                and abs(tall - max(wide)) <= max(1, 0.25 * max(wide)) and (min(full) >= 0.6 or tall <= 3) and tall <= 0.4 * min(a.shape[0], a.shape[1])):
            return True
    return False


def of(gray, boxes) -> list[int]:
    return [i for i, b in enumerate(boxes) if drawn(gray, b)]
