"""Echo: the button of a form did nothing, or the page outlined fields in red: which fields does it reject, and why?

2026-12-22, a flight search: "HKB" and "Decatur, IL" stood in their fields, Search did nothing six times, and all that was
told was "changed nothing on screen". The page only counts an entry chosen from the list under the field. That list comes
up 0.3 s after the last key and closes as soon as another field gets the keyboard. Now such fields are typed into once
more, one at a time, their entry is chosen, and the planner hears which fields the page rejects."""

from __future__ import annotations

import asyncio
import re
from io import BytesIO

from PIL import Image, ImageChops

from . import controls, dates
from .dates import role
from .results import quoted
from ..safety.gate import ADDRESS_BAR_NAMES
from .uimap import fold

FIELDS = ("field", "combobox", "searchfield", "spinbutton")
PRESSES = 3  # so many buttons after a fill are looked at


def marked(c: dict | None, what: str) -> bool:
    """What the client knows about a text field: `suggests`, `invalid` (an older client says nothing)."""
    return what in str((c or {}).get("marks") or "").split()


def can_suggest(c: dict | None, name: str, text: str) -> bool:
    """Could this text be meant as an entry of a list under its field?"""
    return (role(c or {}) in ("field", "combobox", "searchfield") and len(text) <= 60 and re.search(r"[^\W\d]{2}", text) is not None
            and "@" not in text and "{{" not in text and dates.wanted(text) is None and not controls._SEARCHES.search(name))


# ------------------------------------------------------------------ a red line around a field

def red_edges(jpeg: bytes, boxes: list[tuple[int, int, int, int]], width: int) -> list[bool]:
    """For each field (x, y, w, h): is there a red line all around it, or right along its lower side?"""
    with Image.open(BytesIO(jpeg)) as im:
        im = im.convert("RGB")
    k, out, m = im.width / max(1, width), [], 4
    for x, y, w, h in boxes:
        x0, y0, x1, y1 = (round(v * k) for v in (x, y, x + w, y + h))
        if x1 - x0 < 24 or y1 - y0 < 10 or x0 < m or y0 < m or x1 + m > im.width or y1 + m > im.height:
            out.append(False)
            continue
        r, g, b = im.crop((x0 - m, y0 - m, x1 + m, y1 + m)).split()
        # Red, not orange: green and blue are both far below it and near each other.
        red = ImageChops.multiply(ImageChops.subtract(r, ImageChops.lighter(g, b)).point(lambda v: 255 if v >= 48 else 0),
                                  ImageChops.subtract(g, b).point(lambda v: 255 if v <= 45 else 0))
        W, H, t = red.width, red.height, 2 * m

        def full(box, across):
            part = red.crop(box)
            line = part.reduce((1, part.height) if across else (part.width, 1)).tobytes()
            line = line[m + 3:-(m + 3)]  # round corners
            return bool(line) and sum(v > 20 for v in line) >= 0.9 * len(line)

        top, low = full((0, 0, W, t), True), full((0, H - t, W, H), True)
        # A field that is red all over (its background) has no line.
        inside = red.crop((t, t, W - t, H - t)).histogram() if W > 2 * t and H > 2 * t else [1]
        flat = sum(inside[128:]) > 0.5 * sum(inside)
        out.append(not flat and low and (not top or full((0, 0, t, H), False) and full((W - t, 0, W, H), False)))
    return out


async def looks_rejected(a, table: list[dict], since) -> tuple[list[dict], bool]:
    """The text fields the page marks as wrong: told by Windows, or outlined in red now and not in the picture `since`. And
    whether any of them turned red."""
    fields = [c for c in table if role(c) in FIELDS and c.get("w", 0) > 0 and fold(dates.name(c)) not in ADDRESS_BAR_NAMES][:20]
    bad, turned = [marked(c, "invalid") and bool(controls.held(c)) for c in fields], False
    now = a.s.ring.newest() if getattr(a.s, "ring", None) else None
    if fields and getattr(now, "jpeg", None) and getattr(since, "jpeg", None) and now is not since:
        boxes = [(c["x"], c["y"], c["w"], c["h"]) for c in fields]
        try:
            red = await asyncio.to_thread(red_edges, now.jpeg, boxes, now.width)
            if any(red):
                was = await asyncio.to_thread(red_edges, since.jpeg, boxes, since.width)
                new = [r and not w for r, w in zip(red, was)]
                bad, turned = [b or n for b, n in zip(bad, new)], any(new)
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return [c for c, b in zip(fields, bad) if b], turned


# ------------------------------------------------------------------ after the button of a form

def _told(fields: list[str]) -> str:
    fields = [f.rstrip(" :*") for f in fields]
    return " and ".join([", ".join(fields[:-1]), fields[-1]] if len(fields) > 1 else fields)


async def _type_again(a, name: str, text: str, table) -> tuple[list[dict], list[dict]]:
    """Real keys into this field, then a wait for its list: (the entries with the text in them, what is listed now)."""
    from ..commands import quote
    from .forms import one_field

    keys, a._uncertain_input = ["press ctrl+a", f"type {quote(text)}"], None
    if one_field(table, name):
        keys = [f'click @"{name}"', *keys]
    elif (el := controls.find_field(table, name)) is None or not await controls.press(a, el):
        return [], table
    out = await a._run_plan_lines(keys)
    if not out.get("ok"):
        return [], table
    got, now = await controls._until(a, lambda t: (e := controls.find_field(t, name)) and controls.suggestions(table, t, e, text), 0.7)
    return got or [], now


async def after_button(a, button: str, dead: bool, pairs, since) -> tuple[dict | None, set[str]]:
    """After a click on `button`: (what to tell the planner, None when there is nothing; the fields that were typed again).
    `pairs`: name and text of the fields that were set before it, `since`: a picture from before it."""
    from .forms import _page

    table = await controls._look(a)
    if any(fold(button).rstrip(" *") in controls.names(c) and role(c) in FIELDS for c in table):
        return None, set()  # a click into a field
    form = {n: t for n, t in pairs if (el := controls.find_field(table, n)) and controls.held(el) == t}
    page, clean = _page(a), getattr(a, "_clean_picture", None)
    if clean and clean[0] == page:  # what was red after the last click may still be
        since = clean[1]
    bad, turned = await looks_rejected(a, table, since)
    a._clean_picture = (page, since) if turned else None
    if not dead and not turned:  # it did something, and the page complains about nothing new
        return None, set()
    wrong = [dates.name(c) or str(c.get("id") or "one field") for c in bad]
    if bad:  # these, whoever typed into them
        form = {n: controls.held(c) for n, c in zip(wrong, bad) if n and controls.held(c)}
    chosen, offers, typed = {}, {}, set()
    for n, t in [(n, t) for n, t in form.items() if can_suggest(controls.find_field(table, n), n, t)][:4]:
        if a.steer_notes or not bad and len(typed) >= 2 and not chosen and not offers:
            break  # two fields without a list, and nothing says that they are wrong
        entries, table = await _type_again(a, n, t, table)
        typed.add(n)
        if not entries:
            continue
        one = controls.the_one(entries, t)
        if one is None:
            offers[n] = " | ".join(dates.name(c)[:60] for c in entries[:8])
        elif await controls.press(a, one):
            _, table = await controls._until(a, lambda x, n=n, t=t: controls.held(controls.find_field(x, n)) not in (None, t), 0.6)
            chosen[n] = controls.held(controls.find_field(table, n)) or dates.name(one)
    if isinstance(getattr(a, "trace", None), list):
        a.trace.append({"t": "rejected fields", "button": button[:60], "rejected": wrong[:8], "chosen": list(chosen), "typed": len(typed)})
    left = [n for n in wrong if n not in chosen]
    if offers or chosen or left:
        _not_the_button(a)
    now = ", ".join(f"{n.rstrip(' :*')} = {quoted(v, 40)}" for n, v in chosen.items())
    did = f"{quoted(button, 40)} did nothing" if dead else f"{quoted(button, 40)} was clicked"
    look = f"{_told(left)} look{'s' if len(left) == 1 else ''} rejected (marked as wrong on the page)" if left else ""
    if offers:
        return _say(f"{did}: {_told(list(offers))} only count{'s' if len(offers) == 1 else ''} an entry of its list. Fill it again with the whole words of one. "
                    + "; ".join(f"{n}: [{e}]" for n, e in offers.items()) + (f". Chosen already: {now}" if now else "")), typed
    if chosen:
        said = f"{did}: these fields only count an entry of their list, chosen now: {now}."
        a._uncertain_input = None
        if left:
            return _say(f"{said} But {look}: set {'it' if len(left) == 1 else 'them'} right, then click {quoted(button, 40)}."), typed
        return await _press_again(a, button, table, said), typed
    if left:
        empty = [n for c, n in zip(bad, wrong) if not controls.held(c)]
        lists = [n for n in left if n in typed]
        return _say(f"{did}; {look}." + (f" {_told(empty)} {'is' if len(empty) == 1 else 'are'} empty." if empty else "")
                    + (f" No list came up for what stands in {_told(lists)}: click the field, type only its first letters and choose from what opens." if lists
                       else "" if empty else " Set what is wrong there first.") + f" {quoted(button, 40)} again changes nothing before that."), typed
    return None, typed


def _not_the_button(a) -> None:
    """It was the fields: the button is not used up, and "use another way" would be wrong."""
    a._dead_now = ()
    if (progress := getattr(a, "_tries", None)) is not None:
        for t in progress.tries:
            if t.step == progress.step and t.fruitless:
                t.effect = "moved"


def _say(note: str) -> dict:
    return {"replan": True, "replan_note": note}


async def _press_again(a, button: str, table, said: str) -> dict:
    """The button once more, now that the fields count; never one that sends, buys, pays or makes something."""
    from .agent import once_only

    hits = [c for c in table if fold(button) in controls.names(c) and role(c) not in (*FIELDS, "text")]
    if len(hits) != 1 or once_only(hits[0]) or once_only({"title": button}) or a.steer_notes:
        return _say(f'{said} It was not clicked again: look first, then click @"{button}" if its result is missing.')
    out = await a._run_plan_lines([f'click @"{button}"'])
    if not out.get("ok"):
        return _say(f"{said} The second click on {quoted(button, 40)} did not run: {str(out.get('error') or '')[:80]}")
    if out.get("dead"):
        return _say(f"{said} {quoted(button, 40)} was clicked again and changed nothing.")
    return _say(f"{said} {quoted(button, 40)} was clicked again: go on with what it shows.")
