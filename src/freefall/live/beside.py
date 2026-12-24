"""Echo: which of several equal buttons is meant. A list of results has "Book" or "Add to cart" once for each of them;
`click @"Add to cart next to USB-C cable"` is the one that belongs to that cable, and the places tell which."""

from __future__ import annotations

import re

from .uimap import fold

_JOIN = re.compile(r"\s+(?:next to|beside|near|below|under|for|of|with|at|in|on|from)\s+", re.I)
_LEAD = re.compile(r"^(?:the\s+)?(?:(?:row|line|card|item|result|entry|one)\s+(?:of|with|for|that says)\s+)?(?:the\s+)?", re.I)
_TAIL = re.compile(r"\s+(?:row|line|card|item|result|entry|product|one)$", re.I)
_KIND = re.compile(r"^the\s+|\s+(?:button|link|icon|checkbox|check box|box|switch|cell)$", re.I)
_CONTROLS = ("button", "link", "checkbox", "radio", "menuitem", "combobox", "field", "image")
_LISTED = re.compile(rf"""^(tab|row|cell|slider|{'|'.join(_CONTROLS)})\s+['"]?(.+?)['"]?$""")
_COPIED = re.compile(r"^(.+?)\s+x([2-9]|[1-9]\d)(?:\s+\([^)]*\))*$")  # as owl_plan.names_from writes it
_NTH = ("first", "second", "third", "fourth", "fifth", "sixth")


def _role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def _names(c: dict) -> list[str]:
    """Its names; of a thing known only by its place in the program's code the last part, as the list tells it."""
    from .resolve import own_part

    names, ident = [n for k in ("title", "label", "placeholder") if (n := fold(str(c.get(k) or "")))], str(c.get("id") or "")
    return names or ([fold(part)] if ident and (part := own_part(ident)) != ident else [])


def _called(c: dict) -> list[str]:
    """Its names, or the id it is listed by when it has none."""
    return _names(c) or [n for n in [fold(str(c.get("id") or ""))] if n]


def _owned(anchor: dict, controls: list[dict]) -> dict | None:
    """The control in the row of these words, or the first one under them in the same card."""
    ax0, ay0, ax1, ay1 = anchor["x"], anchor["y"], anchor["x"] + anchor["w"], anchor["y"] + anchor["h"]

    def mid(c):
        return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2

    row = [c for c in controls if min(ay1, c["y"] + c["h"]) - max(ay0, c["y"]) > 0.5 * min(anchor["h"], c["h"])]
    if row:
        return min(row, key=lambda c: abs(mid(c)[0] - (ax0 + ax1) / 2))
    column = sorted((c for c in controls if min(ax1, c["x"] + c["w"]) - max(ax0, c["x"]) > 0 or 0 <= ax0 - c["x"] <= 60 or 0 <= c["x"] - ax1 <= 300), key=lambda c: c["y"])
    under = [c for c in column if c["y"] >= ay1 - 4]
    if not under:
        return None
    lanes = [c for c in under if c["y"] - under[0]["y"] <= 4]
    best = min(lanes, key=lambda c: abs(c["x"] - ax0))
    lane = [c["y"] for c in column if abs(c["x"] - best["x"]) <= 40]
    pitch = min((b - a for a, b in zip(lane, lane[1:]) if b - a > 4), default=360)
    return best if best["y"] - ay0 < pitch else None  # farther away it is the next item's: this one has none


_CELLS = ("cell", "text", "AXCell", "AXStaticText", "columnheader", "header")


def _same_row(a: dict, b: dict) -> bool:
    return min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]) > 0.5 * min(a["h"], b["h"])


def _over(a: dict, b: dict) -> bool:
    return min(a["x"] + a["w"], b["x"] + b["w"]) > max(a["x"], b["x"])


def _in_table(name: str, item: str, seen: list[dict], headings: bool = True) -> dict | None:
    """The cell of a table: "15 next to Chives" is the 15 in the row of Chives, "Order amount of Chives" what stands in her row
    under that heading. The click model was asked for it and changed the row of Sage (2026-12-23)."""
    cells = [c for c in seen if _role(c) in _CELLS]
    rows = [c for c in cells if item in _names(c)]
    if not name or not rows or not all(_same_row(rows[0], c) for c in rows):
        return None  # these words stand in several rows
    row = [c for c in seen if _role(c) in (*_CELLS, *_CONTROLS) and not _over(rows[0], c) and _same_row(rows[0], c)]
    same = [c for c in row if name in _names(c)]
    if not same and headings:
        heads = [c for c in cells if name in _names(c) and c["y"] + c["h"] <= rows[0]["y"] + 4]
        head = min(heads, key=lambda c: c["y"], default=None)
        if head is None or not any(_same_row(head, c) for c in cells if c is not head):
            return None
        if not all(_over(head, c) for c in heads):
            return None  # two columns are called so, or two tables have one
        if _role(head) in ("text", "AXStaticText") and not any(_same_row(head, c) and _over(rows[0], c) for c in cells):
            return None  # plain words, and none beside them over the item: no row of headings
        same = [c for c in row if min(head["x"] + head["w"], c["x"] + c["w"]) - max(head["x"], c["x"]) > 0.5 * min(head["w"], c["w"])]
    # A cell and the words or the field in it lie on one another: one place, the smallest of them.
    best = min(same, key=lambda c: (_role(c) not in _CONTROLS, c["w"] * c["h"]), default=None)
    if best is None or not all(_same_row(best, c) and _over(best, c) for c in same):
        return None
    return best


def pick(target: str, candidates: list[dict]) -> dict | None:
    """The control `target` means, when it names one and the item it belongs to. None: not said that way, or not sure."""
    want = fold(target)
    if not _JOIN.search(target) or any(want in _names(c) for c in candidates):
        return None
    seen = [c for c in candidates if c.get("w", 0) > 0 and c.get("h", 0) > 0]
    for m in _JOIN.finditer(target):
        name = fold(_KIND.sub("", target[:m.start()].strip()))
        item = fold(_TAIL.sub("", _LEAD.sub("", target[m.end():].strip()))).strip("'\"")
        controls = [c for c in seen if _role(c) in _CONTROLS and name and (name.removeprefix("image ") in _called(c) if _role(c) == "image" else name in _names(c))]
        if len(item) < 2:
            continue
        if cell := _in_table(name, item, seen, headings=not controls):  # "15" is a page number under the table too
            return cell
        if not controls:
            continue
        rx = re.compile(rf"(?<!\w){re.escape(item)}(?!\w)(?![.,]\d)")
        said = [(c, n) for c in seen if c not in controls and _role(c) != "document" for n in _names(c) if len(n) <= 200 and rx.search(n)]
        exact = [c for c, n in said if n == item]
        owners = {id(o): o for c in exact or [c for c, _ in said] if (o := _owned(c, controls))}
        if len(owners) == 1:
            return next(iter(owners.values()))
    return None


# ------------------------------------------------------------------ a name that several things have

def copied(target: str, candidates: list[dict]) -> str:
    """The name in "image trash x3": the list's words for three things, copied as if they were the name of one."""
    m = _COPIED.match(target.strip())
    return m[1] if m and not any(fold(target) in _called(c) for c in candidates) else ""


def alike(target: str, candidates: list[dict]) -> tuple[str, list[dict]]:
    """(the bare name, all the things called just so, each place once)."""
    seen = [c for c in candidates if c.get("w", 0) > 0 and c.get("h", 0) > 0]
    listed = _LISTED.match(target.strip())
    for name, role in ((target.strip(), ""), *([(listed[2], listed[1])] if listed else []), (_KIND.sub("", target.strip()), "")):
        want = fold(name)
        same = [c for c in seen if role in ("", _role(c)) and _role(c) != "document" and any(n == want or len(want) >= 40 and n.startswith(want) for n in _called(c))]
        if same:
            break
    same = [c for c in same if _role(c) not in ("text", "AXStaticText")] or same  # a control and its own words
    out: list[dict] = []
    for c in sorted(same, key=lambda c: (round(c["y"] / 8), c["x"])):
        x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        if not any(o["x"] <= x < o["x"] + o["w"] and o["y"] <= y < o["y"] + o["h"] or c["x"] <= o["x"] + o["w"] / 2 < c["x"] + c["w"] and c["y"] <= o["y"] + o["h"] / 2 < c["y"] + c["h"] for o in out):
            out.append(c)
    return name, out


def _short(c: dict) -> str:
    said = " ".join(re.sub(r"[\"']|<<<|>>>", "", str(next((c[k] for k in ("title", "label", "placeholder") if c.get(k)), ""))).split())
    return said if len(said) <= 30 else said[:30].rsplit(" ", 1)[0]


def _around(c: dict, same: list[dict], candidates: list[dict]) -> list[str]:
    """The words in its row; only when there are none, those above it up to the one before: else they are of the item before."""
    texts = [t for t in candidates if _role(t) in ("text", "heading", "link", "cell", "row") and t not in same and t.get("w", 0) > 0 and len(re.sub(r"[\W\d_]", "", _short(t))) >= 2]
    top = max((o["y"] + o["h"] for o in same if o["y"] + o["h"] <= c["y"] + 3 and abs(o["x"] - c["x"]) <= 40), default=-1)
    row = [t for t in texts if min(t["y"] + t["h"], c["y"] + c["h"]) - max(t["y"], c["y"]) > 0.5 * min(t["h"], c["h"])]
    above = [t for t in texts if top - 2 <= t["y"] and t["y"] + t["h"] <= c["y"] + 3 and c["x"] - 300 < t["x"] + t["w"] and t["x"] < c["x"] + c["w"] + 40]
    near = sorted(row, key=lambda t: (max(c["x"] - t["x"] - t["w"], t["x"] - c["x"] - c["w"]) > 300, t["x"])) or sorted(above, key=lambda t: (-round(t["y"] / 6), t["x"]))
    return list(dict.fromkeys(map(_short, near)))[:8]


def none_of_them(target: str, candidates: list[dict] | None, x: float, y: float) -> str:
    """Several controls have this very name, and the place a look found is on none of them: that is something else. The question
    which one is meant. 2026-12-23: "Tom Becker", the picture on eight cards, was clicked on the card of Tina Wolf, twice.
    Not for boxes to tick: their words beside them do the same."""
    from .resolve import match_ax

    name, same = alike(target, candidates or [])
    if len(same) < 2 or _role(same[0]) not in ("button", "link", "menuitem", "image") or any(c["x"] - 6 <= x <= c["x"] + c["w"] + 6 and c["y"] - 6 <= y <= c["y"] + c["h"] + 6 for c in same):
        return ""
    return question(name, same, candidates, match_ax) or f'{len(same)} things here are called {name!r} and nothing was clicked. Say which: click @"{name} next to <words that stand beside it>"'


def question(name: str, same: list[dict], candidates: list[dict], find) -> str:
    """Which of them? Each is told by words that `find` (match_ax) then takes for this very one. "": nothing tells them apart."""
    told, counted = [], []
    for i, c in enumerate(same[:6]):
        words = _around(c, same, candidates)
        own = next((w for w in words if pick(f"{name} next to {w}", candidates) is c), "")
        if own:
            also = ", ".join(w for w in words if w != own)[:36].rstrip(", ")
            told.append(f'"{own}"' + (f" ({also})" if also else ""))
        elif (hit := find(f"{_NTH[i]} {name}", candidates)) and hit[0] is c:
            counted.append(f'click @"{_NTH[i]} {name}"')
    ways = ([f'click @"{name} next to <words>", <words> is one of: {" | ".join(told)}'] if told else []) + counted
    more = f"; and {len(same) - 6} more" if len(same) > 6 and ways else ""
    return f"{len(same)} things here are called {name!r} and nothing was clicked. Say which: {', or '.join(ways)}{more}" if ways else ""
