"""Echo: `fill` for what does not simply take a text: dates picked in a calendar, suggestions that have to be chosen,
fields without a name of their own; and a look afterwards at what each field really holds.

2026-12-22: a read-only date field was typed into six times and each step said "ok"; "HKB" stood in a field that only
counts an entry of its list. Now the field is read back, and what did not work is said in one line: which field, what it
holds, what kind it is."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from datetime import date

from . import dates, rejected
from .dates import role
from .results import quoted
from ..safety.gate import ADDRESS_BAR_NAMES
from .uimap import fold

_TAKES_TEXT = ("field", "combobox", "slider", "spinbutton", "searchfield")
_SEARCHES = re.compile(r"search|find|filter|buscar?|filtr|cherch|recherch|such|procur|cerca", re.I)
_CONFIRMS = {"ok", "done", "apply", "set", "select", "aceptar", "aplicar", "listo", "hecho", "appliquer", "valider", "termine", "fertig", "ubernehmen", "anwenden",
             "applica", "fatto", "concluir", "klaar", "gotowe"}
_OPENS_CALENDAR = re.compile(r"calend|kalend|date|fecha|datum|data\b|choose|pick", re.I)
LIMIT_S = 20.0
NO_CALENDAR = "no calendar came up"


def names(c: dict) -> list[str]:
    return [n for k in ("title", "label", "placeholder") if (n := fold(str(c.get(k) or "")).rstrip(" *"))]


def _box(c: dict) -> tuple[float, float, float, float]:
    return c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]


def centre(c: dict) -> tuple[int, int]:
    return c["x"] + c["w"] // 2, c["y"] + c["h"] // 2


_LABELS = {"text", "cell", "header", "heading"}  # a form laid out as a table has its labels in cells


def stands_there(table: list[dict] | None, name: str, text: str) -> bool:
    """Is `name` no field but words of the page with that very text beside them? "subject: Ultricies varius." in a mail that
    is passed on: there is nothing to fill, and the lines after it need not wait (2026-12-22: Send was never pressed)."""
    want, plain = fold(name).rstrip(" *:"), lambda s: re.sub(r"\W+", "", fold(s))
    for t in table or []:
        said = str(t.get("title") or t.get("label") or "")
        if role(t) not in _LABELS or not fold(said).startswith(want) or not want or not plain(text):
            continue
        if plain(said) == plain(want) + plain(text):
            return True
        if fold(said).rstrip(" *:") == want and any(
                o is not t and role(o) in _LABELS and plain(str(o.get("title") or o.get("label") or "")) == plain(text)
                and -4 <= o["x"] - t["x"] - t["w"] <= 200 and abs(o["y"] + o["h"] / 2 - t["y"] - t["h"] / 2) <= 0.6 * max(o["h"], t["h"]) for o in table):
            return True
    return False


def find_field(table: list[dict] | None, name: str, kinds=_TAKES_TEXT) -> dict | None:
    """The field `name` means: by its own name, by the id it is listed with when it has none, or by the words that stand
    right before or above it. None when two could be meant."""
    want = fold(name).rstrip(" *")
    fields = [c for c in table or [] if role(c) in kinds and c.get("w", 0) > 0]
    if not want:
        return None
    for hits in ([c for c in fields if want in names(c)], [c for c in fields if not names(c) and fold(str(c.get("id") or "")) == want]):
        if hits:
            return hits[0] if len(hits) == 1 else None
    found = []
    for t in table or []:
        if role(t) not in _LABELS or want not in names(t):
            continue
        x0, y0, x1, y1 = _box(t)
        beside, under = [], []
        # "subject:" with its words beside it is no field: they were written into the mail under it (2026-12-22).
        full = str(t.get("title") or t.get("label") or "").rstrip().endswith(":") and any(
            o is not t and role(o) == "text" and 0 <= o["x"] - x1 + 4 <= 60 and min(y1, o["y"] + o["h"]) - max(y0, o["y"]) > 0.6 * min(t["h"], o["h"]) for o in table)
        for c in fields:
            fx0, fy0, fx1, fy1 = _box(c)
            if min(y1, fy1) - max(y0, fy0) > 0.4 * min(y1 - y0, fy1 - fy0) and 0 <= fx0 - x1 + 4 <= 260:
                beside.append((fx0 - x1, c))
            elif not full and -4 <= fy0 - y1 <= 1.6 * max(t["h"], 14) and min(x1, fx1) - max(x0, fx0) > 0 and abs(fx0 - x0) <= max(60, c["w"] / 2):
                under.append((fy0 - y1, c))
        for near in (beside, under):
            if near:
                c = min(near, key=lambda n: n[0])[1]
                if not names(c) and c not in found:  # one with a name of its own is another field
                    found.append(c)
                break
    return found[0] if len(found) == 1 else None


def labelled(table: list[dict] | None, name: str) -> dict | None:
    """The nameless field that the label `name` ("to:", "Password") stands before. A click on such words is meant for the
    field: many pages do not tie the two, and what was typed next went nowhere (2026-12-22). None when a control has the name."""
    said = [c for c in table or [] if fold(name).rstrip(" *") in names(c)]
    # A password box is listed by its place only: a click finds it by the words beside it, and a form fill never does.
    return find_field(table, name, (*_TAKES_TEXT, "password")) if said and all(role(c) in _LABELS for c in said) else None


_KIND_SAID = re.compile(r"^(?:number box|slider|spinbutton|spinner|field)\s+|\s+(?:slider|spinner|box|field)$", re.I)


def _boxes(table: list[dict] | None) -> list[dict]:
    return [c for c in table or [] if role(c) in ("slider", "spinbutton") and 0 < c.get("w", 0) <= 70 and c.get("w", 0) <= 4 * c.get("h", 0) and c.get("enabled") is not False]


def called_boxes(table: list[dict] | None, told: list[str]) -> tuple[list[str], str]:
    """The planner's list with these boxes called what they are, and how they are filled. "slider 'Hours'" was dragged to 1
    and "Minutes" to 34, and a date was typed into its nameless frame in the wrong order (2026-12-23)."""
    rows: list[list[dict]] = []
    for c in sorted((c for c in _boxes(table) if names(c)), key=lambda c: (c["y"], c["x"])):
        if rows and abs(c["y"] - rows[-1][-1]["y"]) <= 3 and -2 <= c["x"] - rows[-1][-1]["x"] - rows[-1][-1]["w"] <= 12:
            rows[-1].append(c)
        else:
            rows.append([c])
    rows = [r for r in rows if len(r) >= 2 and len({names(c)[0] for c in r}) == len(r)]
    if not rows:
        return told, ""
    title = lambda c: str(c.get("title") or c.get("label") or c.get("placeholder"))  # noqa: E731
    for c in (c for r in rows for c in r):
        told = [re.sub(r"^(?:slider|spinbutton|spinner)(?= )", "number box", n) if f"'{title(c)}'" in n else n for n in told]
    return told, f"\nThe number boxes {', '.join(map(title, rows[0]))} are one field. Set them all in one line: fill " + " ".join(f'"{title(c)}" "<its part>"' for c in rows[0])


def clock_parts(table: list[dict] | None, pairs: list[tuple[str, str]]) -> list[tuple[str, dict, str]]:
    """[(name, its element, the keys)] when these are the little number boxes a browser makes of one time or date field
    ("Hours", "Minutes", "AM/PM"). Windows calls each a slider; it takes the keys once it was clicked, and nothing else
    (2026-12-22: 65 s were spent on such a field). Empty when that is not certain for all of them."""
    small = _boxes(table)
    out = []
    for name, text in pairs:
        want, text = fold(_KIND_SAID.sub("", name)).rstrip(" *"), text.strip()
        hits = [c for c in small if want and want in names(c)]
        if len(hits) != 1:
            return []
        if re.fullmatch(r"\d{1,2}|\d{4}", text):
            keys = text.zfill(2)
        elif re.fullmatch(r"[ap]\.?\s?m\.?", text, re.I):
            keys = text[0].lower()
        else:
            return []
        out.append((name, hits[0], keys))
    row = [c for _, c, _ in out]
    beside = [c for c in small if row and abs(centre(c)[1] - centre(row[0])[1]) <= 0.5 * row[0]["h"] and abs(centre(c)[0] - centre(row[0])[0]) <= 260]
    return out if len(beside) >= 2 and all(c in beside for c in row) else []


def part_holds(c: dict | None, keys: str) -> bool:
    v = str((c or {}).get("value") or "").strip()
    if keys in ("a", "p"):
        return v.lower().startswith(keys) or v == ("1" if keys == "a" else "2")
    return v.isdigit() and int(v) == int(keys)


async def set_parts(a, parts: list[tuple[str, dict, str]]) -> tuple[list[str], list[str]]:
    """([what is set], [what is not, and why]): each part gets a click and its keys."""
    for _, c, keys in parts:
        if not await press(a, c):
            break
        if not (await a._run_plan_lines([f'type "{keys}"'])).get("ok"):
            break
        await asyncio.sleep(0.05)
    table, done, wrong = await _look(a), [], []
    for name, c, keys in parts:
        now = next((o for o in table if role(o) == role(c) and names(o) == names(c) and abs(o["x"] - c["x"]) <= 40), None)
        said = {"a": "AM", "p": "PM"}.get(keys, keys)
        if part_holds(now, keys):
            done.append(f'{name} = "{said}"')
        else:
            wrong.append(f"{quoted(name, 40)} does not hold {said}" + (f" but {quoted(held(now), 20)}" if held(now) else "") + ": click it and type the digits")
    return done, wrong


def places(table: list[dict] | None, pairs: list[tuple[str, str]]) -> dict[str, tuple[int, int]]:
    """Where the fields stand that the client cannot find by name; for a date also the button that opens a calendar."""
    return {n: centre(c) for n, t in pairs if (c := find_field(table, n) or (find_field(table, n, ("button",)) if dates.wanted(t) else None))}


# ------------------------------------------------------------------ does it hold what it was given?

def _plain(v) -> str:
    return re.sub(r"\W+", "", str(v or "")).casefold()


def _number(v: str) -> float | None:
    v = re.sub(r"[\s\u00a0'€$£%]", "", v)
    if not re.fullmatch(r"[-+]?\d[\d.,]*", v):
        return None
    if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", v):
        v = v.replace(",", "")
    elif re.fullmatch(r"[-+]?\d{1,3}(?:\.\d{3})+,\d+", v) or re.fullmatch(r"[-+]?\d{1,3}(?:\.\d{3}){2,}", v):
        v = v.replace(".", "")
    try:
        return float(v.replace(",", "."))
    except ValueError:
        return None


def accepted(text: str, shown: str) -> bool:
    """Is `shown` the page's own way of writing `text`? "29/10/2016" for 2016-10-29, "1,000.00" for 1000, "(600) 12 34 56"."""
    if fold(text) == fold(shown) or _plain(text) and _plain(text) == _plain(shown):
        # Only the signs differ: fine for a phone number, not for -5 or 1.5.
        a, b = _number(text), _number(shown)
        return a is None or b is None or a == b or len(_plain(text)) >= 7
    if day := dates.wanted(text):
        return day in dates.readings(shown)
    if (t := dates.clock(text)) and re.search(r"[:hpa]", text, re.I):
        return dates.clock(shown) == t
    a, b = _number(text), _number(shown)
    if a is not None:
        digits, there = _plain(text), _plain(shown)
        return a == b or len(digits) >= 7 and digits.isdigit() and there.endswith(digits)
    if len(shown) >= 200:  # the client tells no more than that
        return fold(text).startswith(fold(shown)[:190])
    return len(text) >= 2 and re.search(rf"(?<!\w){re.escape(fold(text))}(?!\w)", fold(shown)) is not None or bool(shown) and not re.search(r"[^•●*]", shown)


def held(c: dict | None) -> str | None:
    """What the field holds; None when Windows does not say."""
    v = (c or {}).get("value")
    return v if isinstance(v, str) else None


def problem(name: str, text: str, before: str | None, now: str | None, kind: str) -> str:
    """Why this field is not right, in one line; "" when it is, or when nothing is known. A text the page turned into
    other words may be right ("tomorrow"); a number or date that is another one is not."""
    if now is None or accepted(text, now) or kind == "combobox" and now and fold(now).startswith(fold(text)):
        return ""
    if now and now != (before or "") and _number(text) is None and dates.wanted(text) is None:
        return ""
    return f"{quoted(name, 40)} " + (f"holds {quoted(now, 40)}" if now else "is still empty")


def reworded(text: str, said: str) -> str | None:
    """The date or time as the number boxes of a date field want it, when the planner wrote it another way."""
    if not said.startswith("write the date as"):
        return None
    if day := dates.wanted(text):
        return day.isoformat()
    t = dates.clock(text)
    return f"{t[0]:02}:{t[1]:02}" if t and f"{t[0]:02}:{t[1]:02}" != text.strip() else None


def as_asked_for(table, before, name: str, text: str) -> str | None:
    """A date in the order its text field asks for ("dd/mm/yyyy" in it, beside or under it), or already had."""
    day, el = dates.wanted(text), find_field(table, name)
    if day is None or el is None or role(el) != "field":
        return None
    x0, y0, x1, y1 = _box(el)
    about = [str(el.get(k) or "") for k in ("placeholder", "label", "title")] + [held(find_field(before, name)) or ""]
    about += [dates.name(c) for c in table if role(c) == "text" and y0 - 1.8 * el["h"] <= centre(c)[1] <= y1 + 1.2 * el["h"] and x0 - 200 <= centre(c)[0] <= x1 + 200]
    said = next((w for h in about if (w := dates.written_as(day, h))), None)
    return said if said and said != text else None


_LEAVES = re.compile(r"\s*(?:press\s+(?:escape|esc|tab|ctrl\+a|end)|read\b.*|wait\b.*)\s*$", re.I)


def not_taken(lines, before: list[dict] | None, after: list[dict] | None, acts=lambda name: False) -> str:
    """For the planner: a field that was clicked and typed into and holds what it held before (2026-12-22: a read-only
    date field, six times "ok"). A box that is empty because its text was sent must never be called that: nothing is said
    after enter, after a button that `acts` (Send, Save, Add...), or when the text stands on the page now."""
    typed = [(m[1], t[1], i) for i in range(1, len(lines)) if (t := re.match(r'\s*type\s+"(.*)"\s*$', lines[i]))
             and (m := next((m for ln in reversed(lines[max(0, i - 2):i]) if (m := re.match(r'\s*click\s+@"([^"]+)"\s*$', ln, re.I))), None))]
    for name, text, i in typed:
        was, now = find_field(before, name), find_field(after, name)
        had, has = held(was), held(now)
        if "{{" in text or had is None or has is None or had != has or role(was) not in ("field", "combobox") or accepted(text, has) or text in has:
            continue
        others = [c for c in after or [] if role(c) == "field" and c is not now and held(c) and fold(dates.name(c)) not in ADDRESS_BAR_NAMES]
        kept = any(held(find_field(before, n)) == held(c) for c in others for n in names(c)[:1])
        rest = [ln for ln in lines[i + 1:] if not _LEAVES.match(ln) and not re.match(r'\s*type\s+"', ln, re.I)]
        clicks = [m[1] if (m := re.match(r'\s*click\s+@"([^"]+)"\s*$', ln, re.I)) else None for ln in rest]
        if any(c is None or acts(c) for c in clicks) or clicks and not kept:
            continue
        said = [_plain(dates.name(c)) for c in after or [] if role(c) not in _TAKES_TEXT]
        if any(_plain(text) in s for s in said if s) and not any(_plain(text) in _plain(dates.name(c)) for c in before or [] if role(c) not in _TAKES_TEXT):
            continue
        day = dates.wanted(text)
        return (f" {quoted(name, 40)} did NOT take {quoted(text, 40)}: it " + (f"still holds {quoted(has, 40)}" if has else "is still empty") + ". It takes no typing, or the page emptied it. "
                + (f'Use fill {quoted(name, 40)} "{day}": that picks it in the field\'s calendar.' if day else "Use fill with it, or click it and choose from what it opens."))
    return ""


# ------------------------------------------------------------------ steps on the screen

async def _look(a) -> list[dict]:
    from .forms import look

    return await look(a) or []


async def look_before(a) -> list[dict] | None:
    """What is listed before anything is filled: the planner's own look while the screen is still the same."""
    from .forms import look

    held_over = getattr(getattr(a, "resolver", None), "_take_prefetched", None)
    got = held_over() if held_over else None
    return got[0] if got else await look(a)


async def press(a, c: dict, words: str = "") -> bool:
    """One real click on this very element, through the same checks as every click."""
    from .pending import foreground
    from .resolve import Found, describe

    frame = a.s.ring.newest()
    x, y = centre(c)
    hit = Found(x, y, words or describe(c), str(c.get("via") or "ax"), 0, role=str(c.get("role") or ""), source=frame, job_id=a.job_id, foreground=foreground(a.s),
                element=c if "via" not in c else None, shows=str(c.get("shows") or ""))
    a._uncertain_input = None  # what the last one did was read from the list
    dead = getattr(a, "_dead_now", ())
    out = await a._run_plan_lines([f"click @{a._ref(hit)}"])
    a._dead_now = dead
    if not out.get("ok") and isinstance(getattr(a, "trace", None), list):
        a.trace.append({"t": "not clicked", "what": words or describe(c), "why": str(out.get("error") or out.get("done") or "")[:200]})
    return bool(out.get("ok"))


async def _until(a, good, seconds: float):
    """Looks until good(list) gives something; (that, the last list)."""
    end = time.monotonic() + seconds
    while True:
        table = await _look(a)
        got = good(table)
        if got or time.monotonic() >= end or a.steer_notes:
            return got, table
        await asyncio.sleep(0.06)


async def _by_sight(a, words: str, shown) -> dict | None:
    """The click model's answer, taken only when it points at the top of the calendar itself."""
    frame, finder = a.s.ring.newest(), getattr(a.resolver, "grounder", None)
    if frame is None or finder is None:
        return None
    pt = await a.resolver._ground(words, frame)
    spot = {"x": pt[0] - 1, "y": pt[1] - 1, "w": 2, "h": 2, "role": "", "via": f"grounder:{finder.name}"} if pt else None
    return spot if spot and dates.near_calendar(spot, shown) and pt[1] < min(c["y"] for m in shown for c in m.days.values()) else None


def _choices(table, box, read) -> dict[int, dict]:
    """The years, or the months, a calendar offers in place of its days."""
    x0, y0, x1, y1 = box
    out: dict[int, dict] = {}
    for c in table:
        x, y = centre(c)
        if x0 - 60 <= x <= x1 + 60 and y0 - 40 <= y <= y1 + 80 and role(c) not in ("combobox", "field") and (n := read(dates.name(c))) is not None:
            if n not in out or role(out[n]) == "text":
                out[n] = c
    return out


def _month_only(text: str) -> int | None:
    got = dates._word_months(text)
    return got[0] if len(got) == 1 and len(text.split()) == 1 else None


async def _far(a, table, shown, day: date) -> str:
    """Years away: the heading of most calendars leads to a list of months or years. "" when it went there."""
    cal = shown[0]
    x, y, w, h = cal.top
    box = (min(c["x"] for c in cal.days.values()), y, max(c["x"] + c["w"] for c in cal.days.values()), max(c["y"] + c["h"] for c in cal.days.values()))
    heads = [c for c in table if role(c) in ("button", "link", "cell", "text") and x - 2 <= centre(c)[0] <= x + w + 2 and y - 2 <= centre(c)[1] <= y + h + 2]
    head = min(heads, key=lambda c: (role(c) == "text", c["w"]), default=None)
    if head is None or not await press(a, head):
        return "no list of years"

    def charts(t):
        years, months = _choices(t, box, dates._year), _choices(t, box, _month_only)
        return (years, months) if len(years) >= 6 or len(months) >= 10 else None

    for _ in range(12):
        got, table = await _until(a, charts, 0.8)
        if not got:
            return "" if dates.calendars(table) and dates.calendars(table)[0].at != cal.at else "no list of years"
        years, months = got
        before = {(role(c), dates.name(c)) for c in table}
        if len(years) >= 6:
            if day.year in years:
                go = years[day.year]
            else:
                back, on = dates.arrows([c for c in table if c not in years.values()],
                                        [dates.Month(0, 1, (x, y, w, h), dict(enumerate(years.values())))])
                go = next(iter(back if day.year < min(years) else on), None)
        elif day.year in years:
            go = months.get(day.month)
        else:  # the months of another year: its heading leads on to the years
            go = next(iter(years.values()), None)
        if go is None or not await press(a, go):
            return "no list of years that goes that far"
        _, table = await _until(a, lambda t: {(role(c), dates.name(c)) for c in t} != before, 0.8)
        if dates.calendars(table):
            return ""
    return "its list of years is too long"


async def _set_list(a, el: dict, want: int, month: bool) -> bool:
    """The month or the year in a calendar's own drop-down list."""
    at = centre(el)
    text = str(want)
    if month:
        got = await a.s.ax_fill([("month", "?", False, at)]) or []
        entries = got[0][2].split(" | ") if got and got[0][1] == "options" else []
        text = next((e for e in entries if _month_only(e) == want), entries[want - 1] if len(entries) == 12 else "")
    got = await a.s.ax_fill([("month" if month else "year", text, False, at)]) if text else None
    return bool(got) and got[0][1] in ("value", "same")


_SHOVE, _SHOVES = 120, 7  # one wheel notch at a time: a small window shows less than half a calendar


async def _shove(a, x: int, y: int, by: int) -> None:
    """Turn the wheel over this place."""
    from .pending import foreground
    from .resolve import Found

    frame, dead = a.s.ring.newest(), getattr(a, "_dead_now", ())
    hit = Found(x, y, "page", "scroll", 0, source=frame, job_id=a.job_id, foreground=foreground(a.s))
    await a._run_plan_lines([f"scroll @{a._ref(hit)} 0 {by}"])
    a._dead_now = dead


def _in_window(a, c: dict | None) -> dict | None:
    """The thing, unless its middle lies under the edge of its window."""
    from . import sight

    frame = a.s.ring.newest()
    return None if c is None or frame is not None and sight.past_its_window(frame, getattr(a.s, "displays", None) or {}, *centre(c)) else c


def _places(t) -> set[tuple]:
    return {(role(c), dates.name(c), c["x"], c["y"]) for c in t}


async def _shoved(a, x: int, y: int, table: list[dict], good) -> tuple[object, list[dict], bool]:
    """One notch down over this place, then looks until good(list) or until all stands still again: (that, the list, did it move?)."""
    was = last = _places(table)
    await _shove(a, x, y, _SHOVE)

    def settled(t):
        nonlocal last
        got, now, before = good(t), _places(t), last
        last = now
        return (got,) if got or now == before != was else None

    got, table = await _until(a, settled, 0.4)
    if moved := _places(table) != was:
        a._down = getattr(a, "_down", 0) + 1
    return got[0] if got else None, table, moved


async def _back_to(a, name: str, x: int, y: int, kinds) -> None:
    """The field was scrolled out of the window on the way to its calendar: back, so that it can be read and the form is seen."""
    from . import pageact

    if find_field(await _look(a), name, kinds) is None:
        if pageact.on() and (await pageact.scroll_to(a, name))[0]:
            return
        if getattr(a, "_down", 0):
            await _shove(a, x, y, -_SHOVE * a._down)
    a._down = 0


def day_below(t: list[dict], cal: dates.Month, day: int) -> dict | None:
    """The day of a calendar that was scrolled: its number in its column, so many rows under a day known from before. Also
    when the heading is out of the window by now."""
    rows = [cal.days[d + 7]["y"] - c["y"] for d, c in cal.days.items() if d + 7 in cal.days]
    col = next((c["x"] + c["w"] / 2 for d, c in cal.days.items() if (d - day) % 7 == 0), None)
    if not rows or col is None:
        return None
    high, moved = sorted(rows)[len(rows) // 2], []
    marks = [(int(n), c) for c in t if re.fullmatch(r"\d{1,2}", n := dates.name(c)) and role(c) not in _TAKES_TEXT]
    for n, c in marks:
        if (was := cal.days.get(n)) and abs(was["x"] - c["x"]) <= 4 and role(was) == role(c):
            moved.append(c["y"] - was["y"])
    if len(moved) < 3:
        return None
    by, (d, ref) = sorted(moved)[len(moved) // 2], next((d, c) for d, c in cal.days.items() if (d - day) % 7 == 0)
    want = ref["y"] + by + high * (day - d) // 7
    here = [c for n, c in marks if n == day and abs(c["x"] + c["w"] / 2 - col) <= 6 and abs(c["y"] - want) <= high * 0.4]
    return min(here, key=lambda c: (role(c) == "text", abs(c["y"] - want)), default=None)


async def _bring_day(a, cal: dates.Month, day: date, cals) -> tuple[dict | None, list[dict]]:
    """A day of the shown month that is not listed: most often the calendar is cut off by the window. (its element, the list)."""
    from . import pageact

    def there(t):
        now = next((c for c in cals(t) if c.at == cal.at), None)
        return _in_window(a, now.days.get(day.day) if now and day.day in now.days else day_below(t, cal, day.day))

    if pageact.on():  # Windows can bring it into view itself
        await pageact.scroll_to(a, str(day.day))
        got, table = await _until(a, there, 0.4)
        if got:
            return got, table
    table = await _look(a)
    for _ in range(_SHOVES):
        if a.steer_notes:
            break
        spots = [c for c in table if re.fullmatch(r"\d{1,2}", dates.name(c)) and any(abs(c["x"] - k["x"]) <= 4 for k in cal.days.values())]
        x, y = centre(max(spots or list(cal.days.values()), key=lambda c: c["y"]))
        got, table, moved = await _shoved(a, x, y, table, there)
        if got or not moved:
            return got, table
    return None, table


async def _bring_calendar(a, el: dict, before: list[dict], table: list[dict], cals) -> tuple[list, list[dict]]:
    """It opened below the window's edge: only its first row or its heading is on the screen, or nothing of it."""
    frame = a.s.ring.newest()
    was = {(role(c), dates.name(c)) for c in before}
    new = [c for c in table if (role(c), dates.name(c)) not in was and c["y"] >= el["y"]]
    came = dates._headings(new) or sum(bool(re.fullmatch(r"\d{1,2}", dates.name(c))) for c in new) >= 3
    page = next((c for c in sorted(table, key=lambda c: -c["w"] * c["h"]) if role(c) == "document"), None)
    edge = page["y"] + page["h"] if page else getattr(frame, "height", 0)
    if not came and not 0 <= edge - (el["y"] + el["h"]) < 260:
        return [], table
    done = 0
    while done < _SHOVES and not a.steer_notes:
        now = min((c for c in table if role(c) == role(el) and dates.name(c) == dates.name(el) and abs(c["x"] - el["x"]) <= 4), key=lambda c: abs(c["y"] - el["y"]), default=None)
        spot = max((c for c in table if any(role(c) == role(n) and dates.name(c) == dates.name(n) for n in new)), key=lambda c: c["y"], default=None) if came else now
        if spot is None:
            break
        shown, table, moved = await _shoved(a, *centre(spot), table, cals)
        if shown or not moved:
            return shown or [], table
        done += 1
    a._down = 0
    if done and (spot := next((c for c in table if c["w"] > 0), None)):  # nothing there: back to where it was
        await _shove(a, *centre(spot), -_SHOVE * done)
        table = await _look(a)
    return [], table


async def pick_date(a, name: str, day: date, focused: bool = False) -> tuple[bool, str]:
    """(is the date in the field, what it holds or why not): open the field's calendar, go to the month, click the day, read it back."""
    end, job = time.monotonic() + LIMIT_S, a.job_id
    kinds = (*_TAKES_TEXT, "button")

    def cals(t):
        return dates.calendars(t) or dates.calendars(t, part=True)

    brought, a._down = False, 0
    table = first_look = await _look(a)
    if focused:  # it may be open already
        first_look = []
    el = find_field(table, name, kinds)
    if el is None:
        return False, f"{quoted(name, 40)} is not in the list of fields"
    spot, first = el, held(el)

    def holds(t):
        """The field, or the button that takes its place, says this date now."""
        now = find_field(t, name, kinds) or next((c for c in t if role(c) in kinds and abs(c["x"] - spot["x"]) <= 4 and abs(c["y"] - spot["y"]) <= 4), None)
        said = [s for s in (held(now), dates.name(now) if now else "") if s]
        return next((s for s in said if day in dates.readings(s)), None)

    def state(t) -> str:
        now = held(find_field(t, name, kinds))
        return f"{quoted(name, 40)} " + (f"holds {quoted(now, 40)}" if now else "is still empty")

    if already := holds(table):
        return True, already
    shown = cals(table) if focused else []
    if not shown:
        was = bool(cals(table))
        if not await press(a, el):
            return False, f"{state(table)}: the click on it did not work"
        shown, table = await _until(a, cals, 1.2)
        if not shown and was:  # the click had closed it
            await press(a, el)
            shown, table = await _until(a, cals, 0.8)
    if not shown:
        x0, y0, x1, y1 = _box(el)
        icons = [c for c in table if role(c) in ("button", "link", "image") and y0 <= centre(c)[1] <= y1 and x1 - 45 <= centre(c)[0] <= x1 + 60
                 and c.get("enabled") is not False and (not dates.name(c) or _OPENS_CALENDAR.search(dates.name(c)))]
        if icons and await press(a, icons[0]):
            shown, table = await _until(a, cals, 1.2)
    if not shown:
        shown, table = await _bring_calendar(a, el, first_look, table, cals)
        brought = bool(shown)
    if not shown:
        return False, f"{state(table)}: {NO_CALENDAR} that Windows can read. If the picture shows one, click the month arrows and the day there"
    target, bad, tries = day.year * 12 + day.month, set(), 0
    works: dict = {}  # an arrow that has led the right way -> how often it then did nothing
    yearly: dict[tuple, int] = {}
    while time.monotonic() < end and tries < 45:
        if job != a.job_id or a.steer_notes:
            return False, "the request changed"
        tries += 1
        cal = next((c for c in shown if c.at == target), None)
        if cal is not None:
            it = _in_window(a, cal.days.get(day.day))
            if it is None:
                (it, table), brought = await _bring_day(a, cal, day, cals), True
            if it is None:
                return False, (f"{state(table)}: its calendar shows {cal.year}-{cal.month:02}, but day {day.day} is not visible to me there, also after scrolling. "
                               f"Look at the picture: scroll the calendar until {day.day} shows, then click it")
            for _ in range(6):  # it slides open: the 16 was clicked and the 30 taken, two rows below (2026-12-23)
                await asyncio.sleep(0.08)
                table = await _look(a)
                now = next((c for c in cals(table) if c.at == target), None)
                was, it = it, (_in_window(a, now.days.get(day.day)) if now else None) or it
                if now and centre(it) == centre(was):
                    break
            if now is None:
                return False, f"{state(table)}: its calendar closed before the day was clicked"
            if it.get("enabled") is False:
                return False, f"{state(table)}: {day} is greyed out in its calendar, it cannot be chosen"
            grey = role(it) == "text" and sum(role(c) in ("link", "button") for c in cal.days.values()) > 3
            if not await press(a, it):
                return False, f"{state(table)}: the click on {day.day} in its calendar did not work"
            if brought:
                await _back_to(a, name, *centre(it), kinds)
            got, table = await _until(a, holds, 0.8)
            if not got and (left := cals(table)):
                ok = [c for c in table if role(c) == "button" and fold(dates.name(c)) in _CONFIRMS and dates.near_calendar({**c, "y": c["y"] - 60}, left)]
                if len(ok) == 1 and await press(a, ok[0]):
                    got, table = await _until(a, holds, 0.8)
            if got:
                return True, got
            now = held(find_field(table, name, kinds))
            if now is None or now and now != first and not dates.readings(now):
                return True, f"{day}, picked in its calendar (check it)"
            return False, f"{state(table)} after a click on {day.day} in its calendar ({cal.year}-{cal.month:02})" + (": it is greyed out there" if grey else "")
        near = min(shown, key=lambda c: abs(c.at - target))
        left = target - near.at
        lists = near.lists
        if lists and "lists" not in bad:
            ok = True
            if "year" in lists and near.year != day.year:
                ok = await _set_list(a, lists["year"], day.year, False)
                new, table = await _until(a, lambda t: [c for c in cals(t) if c.year == day.year], 0.8)
                lists = new[0].lists if new else {}
                near = new[0] if new else near
            if ok and "month" in lists and near.month != day.month:
                ok = await _set_list(a, lists["month"], day.month, True)
            new, table = await _until(a, lambda t: [c for c in cals(t) if c.at == target], 0.8)
            if not new:
                bad.add("lists")
            shown = new or cals(table) or shown
            continue
        if abs(left) > 24 and "far" not in bad:
            why = await _far(a, table, shown, day)
            if why:
                bad.add("far")
            shown, table = await _until(a, cals, 0.8)
            if not shown:  # it shows years or months now: the field brings its days back
                await press(a, el)
                shown, table = await _until(a, cals, 1.0)
            if not shown:
                return False, f"{state(table)}: its calendar shows {near.year}-{near.month:02} and has {why}"
            continue
        back, on = dates.arrows(table, shown)
        ways = [c for c in (on if left > 0 else back) if (role(c), dates.name(c), c["x"] // 8) not in bad]
        if abs(left) >= 12:
            ways.sort(key=lambda c: -yearly.get((role(c), dates.name(c)), 1))
        else:
            ways = [c for c in ways if yearly.get((role(c), dates.name(c)), 1) < 12] or ways
        go = ways[0] if ways else None
        if go is None and "sight" not in bad:
            go = await _by_sight(a, f"arrow to the {'next' if left > 0 else 'previous'} month in the calendar", shown)
        if go is None:
            return False, f"{state(table)}: its calendar shows {near.year}-{near.month:02} and no arrow leads {'on' if left > 0 else 'back'} from there"
        key = "sight" if "via" in go else (role(go), dates.name(go), go["x"] // 8)
        was = [c.at for c in shown]
        if not await press(a, go):
            bad.add(key)
            continue
        new, table = await _until(a, lambda t: (n := cals(t)) and [c.at for c in n] != was and n, 0.9)
        moved = new[0].at - was[0] if new else 0
        if abs(moved) >= 12:
            yearly[(role(go), dates.name(go))] = abs(moved)
        if moved and (moved > 0) == (left > 0):
            works[key] = 0
        elif not moved and key in works and works[key] < 2:  # it led there before: that click was lost, or its answer is late
            works[key] += 1
        else:
            bad.add(key)
        shown = new or cals(table) or shown
    return False, f"{state(table)}: its calendar did not get to {day.year}-{day.month:02}"


# ------------------------------------------------------------------ suggestions

def suggestions(before: list[dict] | None, after: list[dict] | None, el: dict, text: str, old: str = "", lone: bool = False) -> list[dict]:
    """`lone`: the page dropped the text, so one line of text that says just that is an entry. The entries that came up under a field (or above it) after it was filled, those with its text in them. `old`: what it held before;
    a list that was open for that already still counts."""
    want = fold(text)
    if len(want) < 2 or not re.search(r"[^\W\d]", want):
        return []
    names = lambda cs: Counter((role(c), dates.name(c)) for c in cs or [])  # noqa: E731
    had = names(c for c in before or [] if not (len(old) >= 2 and fold(old) in fold(dates.name(c))))
    # "Train station" is also a name on the map beside the field (2026-12-23): one more of a name than before, at a new place, is new.
    more, spots = names(after) - had, {(role(c), dates.name(c), _box(c)) for c in before or []}
    was = lambda c: had[(role(c), dates.name(c))] and (not more[(role(c), dates.name(c))] or (role(c), dates.name(c), _box(c)) in spots)  # noqa: E731
    rx = re.compile(rf"(?<!\w){re.escape(want)}")
    x0, y0, x1, y1 = _box(el)  # a list that finds no room under its field opens above it
    out: dict[str, dict] = {}
    for c in after or []:
        said = dates.name(c)
        cx0, cy0, cx1, _ = _box(c)
        if role(c) in ("button", "link") and not fold(said).startswith(want):
            continue  # "Invite Ana Lopez", "Create task Buy milk": not an entry but a thing to do
        if (role(c) not in ("row", "menuitem", "link", "cell", "text", "button") or not said or len(said) > 160 or was(c) or not rx.search(fold(said))
                or not (-4 <= cy0 - y1 <= 340 or 0 <= y0 - _box(c)[3] <= 340) or min(x1, cx1) - max(x0, cx0) < 0.5 * min(x1 - x0, cx1 - cx0) or abs(cx0 - x0) > 60):
            continue
        # The entry itself rather than the text in it.
        if (old := out.get(fold(said))) is None or role(old) == "text":
            out[fold(said)] = c
    # Chrome gives an entry of a plain list no name: the words in it have one.
    blank = [_box(c) for c in after or [] if role(c) in ("row", "menuitem", "cell", "link") and not dates.name(c)]
    entries = [c for c in out.values() if role(c) != "text" or any(b[0] <= centre(c)[0] <= b[2] and b[1] <= centre(c)[1] <= b[3] for b in blank)]
    if not entries and len(out) == 1 and not (lone and want in out):  # one lone line of text is as likely a message about the field
        return []
    return entries or list(out.values())


def the_one(entries: list[dict], text: str) -> dict | None:
    want = fold(text)
    exact = [c for c in entries if fold(dates.name(c)) == want]
    whole = [c for c in entries if re.search(rf"(?<!\w){re.escape(want)}(?!\w)", fold(dates.name(c)))]
    return exact[0] if exact else whole[0] if len(whole) == 1 else None


async def after_fill(a, done: list[tuple[str, str]], before: list[dict] | None, since: float, lost: frozenset[str] = frozenset()) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """({field: what it holds now that differs from what was written}, {field: why it is not right}, {field: the entries to
    choose from}) for fields that said they took their text. `lost`: those that were empty again a moment later: a page that only
    keeps an entry of its list does that when the next field gets the keyboard (2026-12-23). An entry of a list that came up is chosen here when only one fits."""
    now_holds, wrong, lists = {}, {}, {}
    texts = {n: t for n, t in done if not _SEARCHES.search(n)}
    table = await _look(a)
    if not table:
        return now_holds, wrong, lists
    was = {n: find_field(before, n) for n, _ in done}
    kept = getattr(a, "_kept_text", set())
    # Known to have a list (the client says so): each gets the keyboard for itself until its list is there.
    known = [n for n, x in texts.items() if (el := find_field(table, n)) and rejected.marked(el, "suggests") and held(el) == x and rejected.can_suggest(el, n, x) and (n, x) not in kept]
    dropped = {n for n, x in texts.items() if (el := find_field(table, n)) and role(el) in ("field", "combobox", "searchfield") and (n in lost or held(el) == "" and x and dates.wanted(x) is None)}
    known += [n for n in dropped if n not in known]

    def open_ones(t):
        return {n: got for n, x in texts.items() if n not in lists and n not in now_holds and (el := find_field(t, n)) and role(el) in ("field", "combobox", "searchfield")
                and held(el) == x and (x != held(was[n]) or n in known) and dates.wanted(x) is None and "@" not in x and (got := suggestions(before, t, el, x, held(was[n]) or "", n in dropped))}

    # Lists come up a moment after the text (300 ms is usual): only a field that can have one is waited for.
    could = any(role(el) in ("field", "combobox") and held(el) == x and x != held(was[n]) and len(x) <= 60 and re.search(r"[^\W\d]{2}", x) and "@" not in x
                and dates.wanted(x) is None for n, x in texts.items() if (el := find_field(table, n)))
    got = open_ones(table)
    if not got and could:
        got, table = await _until(a, open_ones, max(0.0, since + 0.45 - time.monotonic()))
    if got or known:
        order = [n for n, _ in done if n in texts]
        # A later field's list may have taken the place of an earlier one's: that one is asked for again.
        again = [n for n in order[:order.index(next(iter(got)))] if n not in got and n not in known][-2:] if got else []
        for n in [*got, *again, *(n for n in known if n not in got)]:
            if a.steer_notes:
                break
            x, el = texts[n], find_field(table, n)
            entries = open_ones(table).get(n)  # it may have closed when the one before was chosen
            if entries is None and el is not None:
                at = centre(el)
                await a.s.ax_fill([(n, "", False, at)])
                await a.s.ax_fill([(n, x, False, at)])
                more, table = await _until(a, lambda t, n=n: open_ones(t).get(n), 0.55)
                entries = more or []
            if not entries:
                if n in known:
                    a._no_list = {*getattr(a, "_no_list", ()), n}
                continue
            one = the_one(entries, x)
            if one is None:
                if (n, x) not in kept:  # told once; the same text again means the text itself is wanted
                    lists[n] = " | ".join(dates.name(c)[:60] for c in entries[:8])
                    a._kept_text = kept | {(n, x)}
                continue
            if await press(a, one):
                _, table = await _until(a, lambda t, n=n, x=x: held(find_field(t, n)) not in (None, x) or not suggestions(before, t, find_field(t, n) or el, x), 0.6)
                now_holds[n] = held(find_field(table, n)) or dates.name(one)
    for n, x in done:
        el = find_field(table, n)
        if el is None or n in lists or n in now_holds:
            continue
        if why := problem(n, x, held(was[n]), held(el), role(el)):
            wrong[n] = why
        elif (v := held(el)) and fold(v) != fold(x):
            now_holds[n] = v
    return now_holds, wrong, lists


_OFF = ("", "no", "off", "false", "0", "unchecked")


async def switches(a, want: list[tuple[str, str]]) -> dict[str, str]:
    """{tick box or switch: what is wrong} for those that do not stand as asked. Some take a moment, and setting them a
    second time in that moment would turn them back."""

    def off(t):
        out = {}
        for n, x in want:
            hits = [c for c in t if role(c) in ("checkbox", "button") and c.get("value") in ("on", "off", "partly on") and fold(n) in names(c)]
            if len(hits) == 1 and (hits[0]["value"] == "on") != (x.strip().lower() not in _OFF):
                out[n] = f"{quoted(n, 40)} is still {hits[0]['value']}"
        return out

    left: dict[str, str] = {}

    def right(t):
        nonlocal left
        left = off(t)
        return not left

    await _until(a, right, 0.7)
    return left
