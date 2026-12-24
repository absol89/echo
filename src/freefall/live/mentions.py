"""A word quoted in a sentence is not the thing it names.

`Click on the item labeled "7".` reaches Echo as three texts: the words before, 7, and the closing quote. The 7 has the very
name that was asked for, was there first, and was clicked in place of the item (2026-12-22, every time). `mend` puts such a
word back into its sentence, for the planner's list and for the search of a click's target alike. Other parts of a sentence
stay by themselves: a word in one can be a link that Windows does not call one."""
from __future__ import annotations

import re

_OPEN, _CLOSE = "\"'“‘«„", "\"'”’»“"
_TEXT = {"text", "AXStaticText", "heading"}


def _title(c: dict) -> str:
    return " ".join(str(c.get("title") or "").split())


def _level(a: dict, b: dict) -> bool:
    top, end = max(a["y"], b["y"]), min(a["y"] + a["h"], b["y"] + b["h"])
    return end - top >= 0.5 * min(a["h"], b["h"])


def _before(c: dict, word: dict) -> bool:
    """`c` ends where the word begins; words over several lines have one box around them all."""
    gap = word["x"] - (c["x"] + c["w"])
    inside = c["x"] <= word["x"] + 2 and word["x"] + word["w"] <= c["x"] + c["w"] + 2 and c["y"] - 2 <= word["y"] and word["y"] + word["h"] <= c["y"] + c["h"] + 2
    return _level(c, word) and -3 <= gap <= 8 or inside


def mend(cands: list[dict] | None) -> list[dict]:
    """The same list with quoted words back in their sentences."""
    table = list(cands or [])
    texts = [c for c in table if c.get("role") in _TEXT and _title(c) and c.get("w", 0) > 0 and c.get("h", 0) > 0]
    opens = [c for c in texts if _title(c)[-1] in _OPEN]
    closes = [c for c in texts if _title(c)[0] in _CLOSE]
    if not opens and not closes:
        return table
    home: dict[int, dict] = {}  # a text -> the sentence it is part of now
    gone: set[int] = set()
    said: dict[int, str] = {}
    for word in sorted(texts, key=lambda c: (c["y"], c["x"])):
        name = _title(word)
        if len(name) > 80 or name[-1] in _OPEN or name[0] in _CLOSE:
            continue
        left = next((c for c in opens if c is not word and _before(c, word)), None)
        right = next((c for c in closes if c is not word and _level(c, word) and -3 <= c["x"] - (word["x"] + word["w"]) <= 8), None)
        if left is None and right is None or left is not None and right is None and _title(left) in _OPEN:
            continue
        gone.add(id(word))
        root = home.get(id(left), left) if left is not None else None
        if root is None:
            said[id(right)] = f"{right_open(right)}{name}{said.get(id(right), _title(right))}"
            continue
        said[id(root)] = said.get(id(root), _title(root)) + name
        if right is not None and right is not root:
            said[id(root)] += said.get(id(right), _title(right))
            gone.add(id(right))
            home[id(right)] = root
    return [{**c, "title": said[id(c)]} if id(c) in said else c for c in table if id(c) not in gone] if gone else table


def only_mentions(c: dict, name: str) -> bool:
    """A sentence that quotes the name: it speaks of the thing and is not it."""
    if c.get("role") not in _TEXT:
        return False
    said, name = _title(c).lower(), " ".join(name.split()).lower()
    at = said.find(name) if name and len(said) > len(name) + 2 else -1
    while at >= 0:
        if at > 0 and said[at - 1] in _OPEN and said[at + len(name):at + len(name) + 1] in tuple(_CLOSE):
            return True
        at = said.find(name, at + 1)
    return False


def in_a_sentence(c: dict | None, name: str) -> bool:
    """The name is one of the later words of a longer text: "and then click Submit." The button may be further down."""
    if not c or (c.get("win_role") or c.get("role")) not in _TEXT:
        return False
    said, name = _title(c).lower(), " ".join(name.split()).strip("'\"").lower()
    m = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", said) if name else None
    return bool(m and m.start() > 0 and len(said.split()) >= len(name.split()) + 3)


_AROUND = _TEXT | {"group", "AXGroup", "window", "AXWindow", "document", "AXWebArea"}  # what text lies in; anything else can be used


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _holds(c: dict, x: float, y: float) -> bool:
    return c.get("w", 0) > 0 and c.get("h", 0) > 0 and c["x"] <= x < c["x"] + c["w"] and c["y"] <= y < c["y"] + c["h"]


def _in_use(cands: list[dict], x: float, y: float, text: dict) -> bool:
    """Something that can be used lies here: the words of a link or of a list item are listed as a text too."""
    for c in cands:
        if _holds(c, x, y):
            role = c.get("win_role") or c.get("role")
            if role not in _AROUND or role in ("group", "AXGroup") and c["w"] * c["h"] <= 3 * text["w"] * text["h"]:
                return True
    return False


def _place_in(part: list[str], whole: list[str], taken: set[int] = frozenset()) -> int:
    return next((i for i in range(len(whole) - len(part) + 1) if whole[i:i + len(part)] == part and taken.isdisjoint(range(i, i + len(part)))), -1)


def _gap(a: dict, b: dict) -> float:
    return max(a["x"] - b["x"] - b["w"], b["x"] - a["x"] - a["w"], a["y"] - b["y"] - b["h"], b["y"] - a["y"] - a["h"], 0)


def repeated(cands: list[dict] | None, request: str) -> list[tuple[str, list[dict]]]:
    """The texts that say the request once more, as (its sentence, the texts): a page with its task at the top, a chat it was
    typed in. Such a sentence comes in pieces, and the name in it is not the same name in the list below (2026-12-22)."""
    table, out = list(cands or []), []
    wanted = [(s, w) for s in re.split(r"(?<=[.!?])\s+|\n", request or "") if len(w := _words(s)) >= 5]
    texts = [(c, w) for c in table if c.get("role") in _TEXT and c.get("w", 0) > 0 and c.get("h", 0) > 0 and 0 < len(w := _words(_title(c))) <= 400] if wanted else []
    for sentence, want in wanted:
        parts = [(c, w) for c, w in texts if (_place_in(w, want) >= 0 or _place_in(want, w) >= 0)
                 and not _in_use(table, c["x"] + c["w"] / 2, c["y"] + c["h"] / 2, c)]
        for first, w in parts:
            if len(w) >= len(want):
                out.append((sentence, [first]))
            if len(w) >= len(want) or w != want[:len(w)]:
                continue
            here, taken = [first], {*range(len(w))}
            while True:  # the nearest piece first: the same name in the list finds its place taken
                near = [(gap, -len(p), i, c) for c, p in parts if all(c is not h for h in here) and (i := _place_in(p, want, taken)) >= 0
                        and (gap := min(_gap(c, h) for h in here)) <= 0.8 * min(c["h"], first["h"])]
                if not near:
                    break
                _, n, i, c = min(near, key=lambda v: v[:3])
                here.append(c)
                taken |= {*range(i, i - n)}
            if len(taken) >= 0.7 * len(want):
                out.append((sentence, here))
    return out


def only_said(cands: list[dict] | None, x: float, y: float, target: str, request: str) -> tuple[str, list[dict]] | None:
    """A place found by sight is running text that only speaks of the target: (the text, its pieces). None: it can be used, it
    is the target itself, or nobody can tell."""
    table = list(cands or [])
    texts = [c for c in table if c.get("role") in _TEXT and _holds(c, x, y)]
    here = min(texts, key=lambda c: c["w"] * c["h"], default=None)
    if here is None or _in_use(table, x, y, here):
        return None
    for sentence, pieces in repeated(table, request):
        if any(c is p for c in texts for p in pieces) and len(_words(sentence)) >= len(_words(target)) + 3:
            return sentence, pieces
    said = _title(here)
    for name in (target, re.sub(r"^the\s+|\s+(?:button|link|icon|item|tab|menu)$", "", target.strip(), flags=re.I)):
        if len(said.split()) >= 6 and in_a_sentence(here, name) and (said[-1] in ".!?:;" or only_mentions(here, name)):
            return said, [here]
    return None


def right_open(c: dict) -> str:
    q = _title(c)[0]
    return {"”": "“", "’": "‘", "»": "«"}.get(q, q)
