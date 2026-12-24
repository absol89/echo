"""next click @"Reply": a click on something that is not there yet, planned ahead of the click that brings it up.

The planner often knows what comes: "Reply" once the mail is open, the item the user named once its menu is open. It
still asked for a new look at the screen first, 2 to 4 s each time (2026-12-22). Here Echo watches Windows' own list for
that very name. It clicks only when exactly one new thing carries it and it stands still. Otherwise nothing is clicked and
the planner looks. An icon has no name in that list: the click model looks for it, but only in the part of the screen that
has just changed, because it points at something even when the thing is not there.

`wait for "7"`, `click @"7"` says the same, and waited for nothing: the question on the page had a 7 too, and that was
clicked (2026-12-22, every time)."""
from __future__ import annotations

import asyncio
import re
import time
from io import BytesIO

from PIL import Image, ImageChops

from ..decide.local import risky
from .mentions import mend

LINE = re.compile(r"""^\s*next\s+click\s+@["'\u201c](.+?)["'\u201d](?:\s+(\d{1,2}))?\s*$""", re.I)
WAIT_S = 4.0  # at most, when the line names no time of its own
CELL = 20  # frame pixels
REST_S, MOVED_REST_S = 0.12, 0.4  # how long a thing stays put before it is clicked; one that was listed before flies in from there
STILL_S = 1.0  # the screen has changed, and since then nothing: it is not coming
_KIND = re.compile(r"\s+(?:button|link|tab|item|menu item|field|option|icon)$", re.I)
_WHERE = re.compile(r"\s+(?:in|on) the (?:[\w'\u2019 -]{1,40} )?(?:menu|submenu|list|drop-?down|pop-?up|popover|panel|dialog)$", re.I)
_PRESSED = {"button", "link", "menuitem", "listitem", "option", "tab", "checkbox", "radio", "switch", "treeitem",
            "AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXRadioButton"}
_CLICK = re.compile(r"""^\s*click\s+@["'\u201c](.+?)["'\u201d]\s*$""", re.I)
_WAIT = re.compile(r"""^\s*wait\s+for\s+["'\u201c](.+?)["'\u201d]""", re.I)
_PICTURE = re.compile(r"\b(?:icon|logo|picture|image|photo|thumbnail|symbol|arrow|chevron|heart|star|bin|trash(?: can)?|gear|cog|pencil|"
                      r"bell|paper ?plane|magnifying glass|three dots|plus|cross|checkmark|smiley|emoji|swatch)\b", re.I)
_TEXT = {"text", "AXStaticText"}
_OPENS = re.compile(r"reply(?: all)?|forward", re.I)  # these only open the place to write in; the usual check still sees the click


def _fold(s) -> str:
    return " ".join(str(s or "").split()).lower()


def _names(c: dict) -> set[str]:
    named = {_fold(c.get(k)) for k in ("title", "label", "placeholder")} - {""}
    return named or {_fold(c.get("id"))} - {""}


def _place(c: dict) -> tuple:
    return tuple(int(c.get(k) or 0) for k in ("x", "y", "w", "h"))


def _mark(table) -> list[tuple]:
    return sorted((str(c.get("role")), min(_names(c), default=""), *_place(c)) for c in table)


def _inside(a: dict, b: dict) -> bool:
    x, y = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
    return b["x"] <= x < b["x"] + b["w"] and b["y"] <= y < b["y"] + b["h"]


def _wanted(name: str, table=()) -> set[str]:
    """What it may be called. Without its place ("in the ... menu") only when nothing in the table has the whole name."""
    whole = {_fold(name), _fold(_KIND.sub("", name.strip()))}
    return whole if any(_names(c) & whole for c in table or ()) else whole | {_fold(_KIND.sub("", _WHERE.sub("", name.strip())))}


def _nearer(c: dict, table) -> tuple[bool, bool]:
    """(it lies on top: a menu, a dialog; it is in a web page)"""
    return bool(c.get("layer") or c.get("dialog")), any(
        (d.get("win_role") or d.get("role")) in ("document", "AXWebArea") and d.get("w", 0) > 0 and d.get("h", 0) > 0 and _inside(c, d) for d in table)


def _begun(name: str, table) -> list[dict]:
    """For a name with its place ("Share in the menu"): what lies on top and begins with it, "Share..."."""
    place = _WHERE.search(name.strip())
    plain = _fold(name.strip()[:place.start()]) if place else ""
    return [c for c in table if plain and (c.get("layer") or c.get("dialog")) and any(n.startswith(plain) for n in _names(c))]


def only_control(name: str, table) -> dict | None:
    """The one of that name that can be pressed, when all the others are pictures and words: a menu with "Lea Brandt" stood
    open, and her picture on a card was clicked, or none of the five, for four minutes (2026-12-23)."""
    for want in ({_fold(name)}, _wanted(name, table)):
        hits = [c for c in table or [] if _names(c) & want and c.get("w", 0) > 0 and c.get("h", 0) > 0]
        can = [c for c in hits if (c.get("win_role") or c.get("role")) in _PRESSED]
        if hits:
            inert = all((c.get("win_role") or c.get("role")) in ("text", "image", "AXStaticText", "AXImage") for c in hits if c not in can)
            if len(can) != 1 or not inert or can[0].get("enabled") is False:
                return None
            # Not one behind an open dialog, or on the browser's own bar, for a picture that is in it.
            return None if any(_nearer(c, table) > _nearer(can[0], table) for c in (*hits, *_begun(name, table))) else can[0]
    return None


def the_one(name: str, before, now) -> tuple[dict | None, int]:
    """(the only thing called that, how many there are). What the click before brought up goes before what stood there."""
    want = _wanted(name, now)
    hits = [c for c in now if _names(c) & want and c.get("w", 0) > 0 and c.get("h", 0) > 0 and c.get("role") not in ("document", "window", "AXWebArea")]
    old = {(str(c.get("role")), *_place(c)) for c in before if _names(c) & want}
    hits = [c for c in hits if (str(c.get("role")), *_place(c)) not in old] or hits
    controls = [c for c in hits if c.get("role") not in _TEXT]
    # The words on a button are the button; a sentence elsewhere that says the same is not.
    hits = controls + [t for t in hits if t.get("role") in _TEXT and not any(_inside(t, c) for c in controls)]
    if len(controls) == 1:
        return controls[0], 1
    if len(hits) > 1 and (c := only_control(name, hits)) is not None:
        return c, 1
    return (hits[0], 1) if len(hits) == 1 else (None, len(hits))


def without_bar(before, now) -> list[dict]:
    """Without what the browser itself has over its page and had before the click: "Forward" in a mail is not the browser's
    arrow (2026-12-22, twice). Its menus and bubbles come up anew and stay."""
    docs = [c for c in now if (c.get("win_role") or c.get("role")) in ("document", "AXWebArea") and c.get("w", 0) > 60 and c.get("h", 0) > 60]
    if not docs:
        return now
    page = max(docs, key=lambda d: d["w"] * d["h"])
    old = {_place(c) for c in before}
    return [c for c in now if c["y"] + c["h"] / 2 >= page["y"] or _place(c) not in old]


def waited(a, line: str) -> None:
    m = _WAIT.match(line)
    a._awaited = _fold(m[1]) if m else ""


def here_already(a, lines: list) -> list:
    """`next click` before anything was done in this step, for a name in the list the planner was shown: there is
    nothing to wait for. It waited for a menu that stood open to come up (2026-12-23)."""
    m = LINE.match(lines[0]) if lines and isinstance(lines[0], str) else None
    acted = getattr(a, "_clicked", ()) or getattr(a, "last_act_t", None) != getattr(a, "_step_act", None)  # also a key, a menu
    if m is None or acted or not _wanted(m[1]) & (getattr(a, "_listed", None) or set()):
        return lines
    return [f'click @"{m[1]}"', *lines[1:]]


def is_next(a, line: str) -> bool:
    if isinstance(line, str) and line.lower().split()[:2] == ["next", "click"]:
        return True
    m = _CLICK.match(line) if isinstance(line, str) and getattr(a, "_awaited", "") else None
    return bool(m and _fold(m[1]) == a._awaited)


def new_part(before, now) -> tuple[int, int, int, int] | None:
    """The biggest part of the screen that looks different, in frame pixels: the menu, the panel, the row that came up."""
    if before is None or now is None or (before.width, before.height) != (now.width, now.height):
        return None
    with Image.open(BytesIO(before.jpeg)) as p, Image.open(BytesIO(now.jpeg)) as q:
        if p.size != q.size:
            return None
        diff = ImageChops.difference(p.convert("L"), q.convert("L")).point(lambda v: 255 if v > 28 else 0)
    kx, ky = now.width / diff.width, now.height / diff.height
    cols, rows = (diff.width + CELL - 1) // CELL, (diff.height + CELL - 1) // CELL
    left = {(c, r) for r in range(rows) for c in range(cols)
            if diff.crop((c * CELL, r * CELL, min(diff.width, (c + 1) * CELL), min(diff.height, (r + 1) * CELL))).histogram()[255] >= 6}
    best: list[tuple[int, int]] = []
    while left:
        group, todo = [], [left.pop()]
        while todo:
            c, r = todo.pop()
            group.append((c, r))
            near = {(c + i, r + j) for i in (-2, -1, 0, 1, 2) for j in (-2, -1, 0, 1, 2)} & left  # a menu's words stand apart
            left -= near
            todo += near
        best = max(best, group, key=len)
    if not best:
        return None
    x0, y0 = min(c for c, _ in best) * CELL, min(r for _, r in best) * CELL
    x1, y1 = min(diff.width, (max(c for c, _ in best) + 1) * CELL), min(diff.height, (max(r for _, r in best) + 1) * CELL)
    return max(0, round(x0 * kx) - 4), max(0, round(y0 * ky) - 4), min(now.width, round(x1 * kx) + 4), min(now.height, round(y1 * ky) + 4)


async def _by_sight(a, words: str) -> dict | None:
    finder, now = getattr(a.resolver, "grounder", None), a.s.ring.newest()
    part = await asyncio.to_thread(new_part, getattr(a, "_frame_was", None), now)
    if finder is None or part is None or not getattr(finder, "place", None):
        return None
    pt = await finder.locate(words, now, within=part)
    if not pt or not (part[0] <= pt[0] < part[2] and part[1] <= pt[1] < part[3]):
        return None
    return {"x": pt[0] - 1, "y": pt[1] - 1, "w": 2, "h": 2, "role": "", "via": f"grounder:{finder.name}"}


async def _by_look(a, words: str, table) -> dict | None:
    """What came up and Windows does not list: a label that is drawn there, or an icon found by its look."""
    from . import inpicture

    if inpicture._can(a) and a.s.ring.newest() is not None:
        part = await asyncio.to_thread(new_part, getattr(a, "_frame_was", None), a.s.ring.newest())
        if (spot := await inpicture.fresh(a, words, table, part)) is not None:
            return spot
    return await _by_sight(a, words) if _PICTURE.search(words) else None


def _names_it(name: str, c: dict) -> bool:
    return bool(_wanted(name) & _names(c))


def _same_look(then, now, el: dict) -> bool:
    """The picture around it is the same: a browser tells where a flying thing is later than it draws it."""
    from .resolve import _early_patch_stable

    if then is None or now is None or then is now:
        return True
    return _early_patch_stable(then, now, round(el["x"] + el["w"] / 2), round(el["y"] + el["h"] / 2))


def _stood(name: str, el: dict, before) -> bool:
    return any(_place(c) == _place(el) and _names(c) & _names(el) for c in before)


async def click(a, line: str) -> dict:
    """The line's result, like any other line's. A wrong guess costs a look, never a click."""
    from . import controls
    from .forms import look

    m, a._awaited = LINE.match(line), ""
    guess = m is not None  # else the wait before it has seen the name already
    m = m or LINE.match("next " + line.strip())
    said = line.strip()[:120]

    def stop(why: str) -> dict:
        return {"ok": True, "done": [f"{said} -> not clicked: {why}"], "replan": True, "replan_note": f"{m[1]!r}: {why}. Look at what is there"}

    if not m:
        return {"ok": True, "done": [], "replan": True, "replan_note": 'write it as next click @"its exact name"'}
    if guess and risky(m[1]) and not _OPENS.fullmatch(_KIND.sub("", m[1].strip())):
        return stop("this one is only clicked when it is on the screen you see")
    before = mend(getattr(a, "_was_there", None) or ())
    t0 = time.monotonic()
    limit = min(30.0, float(m[2])) if m[2] else WAIT_S
    first, last, since, found, many, looked = _mark(before), None, t0, None, 0, False
    rest = MOVED_REST_S if any(_names_it(m[1], c) for c in before) else REST_S
    held, then = t0, None
    while True:
        table = mend(await look(a))
        now, mark = time.monotonic(), _mark(table or [])
        if table:
            el, many = the_one(m[1], before, without_bar(before, table))
            if el is not None and el.get("enabled") is False:
                el = None  # not yet
            if el is not None and _stood(m[1], el, before):  # what the click brings up may come next to it, or in its place
                changed = last is not None and last != first
                if (el.get("win_role") or el.get("role")) in _TEXT or not (changed and now - since >= 0.3 or not guess and now - t0 >= 0.8):
                    el = None
            pic = a.s.ring.newest() if getattr(getattr(a, "s", None), "ring", None) is not None else None
            if el is None or found is None or _place(el) != _place(found) or not _same_look(then, pic, el):
                held, then = now, pic
            elif now - held >= rest:
                a._was_there = tuple(table)
                from .agent import _clean_text, _window_title, element_name

                # Its own name, as the click itself asks: with "Add to cart button" it was held there and told as clicked.
                if hasattr(a, "_in_cart_already") and (why := a._in_cart_already(_clean_text(element_name(el)))):
                    return stop(why.removeprefix("not clicked: "))
                from .results import page_name

                on = page_name(_window_title())
                if not await controls.press(a, el, m[1]):
                    return stop("it was there, but the click did not go through")
                return {"ok": True, "done": [f"{said} -> clicked{f' on "{on[:60]}"' if on else ""}, {now - t0:.1f} s after it was due"]}
            found = el
            if mark != last:
                last, since = mark, now
        if a.steer_notes or getattr(a, "heard_stop", False):
            return stop("the user spoke")
        settled = last is not None and last != first and now - since >= 0.3
        if found is None and many == 0 and settled and not looked:
            looked = True
            if (spot := await _by_look(a, m[1], table)) is not None:
                if not await controls.press(a, spot, m[1]):
                    return stop("it was there, but the click did not go through")
                return {"ok": True, "done": [f"{said} -> clicked where the screen had changed"]}
        if found is None and (now - t0 >= limit or (not m[2] and last is not None and last != first and now - since >= STILL_S)):
            return stop(f"{many} things are called that now" if many > 1 else "it did not come up")
        if now - t0 >= limit + 2:
            return stop("it does not stand still")
        await asyncio.sleep(0.06)
