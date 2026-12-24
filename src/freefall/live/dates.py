"""Echo: dates as people and pages write them, and calendars as Windows lists them. Nothing here touches the PC.

A field that opens a calendar takes no typing (2026-12-22: "10/29/2016" was typed into one six times). What a calendar
shows is a list of names with places: a month, a year, numbers from 1 to 31. Which "29" is meant, and which arrow goes
on, follows from the places, not from the page's own words or the site."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from .uimap import fold

_LANGS = ("en-US", "es-ES", "fr-FR", "de-DE", "it-IT", "pt-PT", "nl-NL", "ca-ES", "gl-ES", "eu-ES", "pl-PL", "cs-CZ", "sk-SK", "hu-HU", "ro-RO", "sv-SE",
          "da-DK", "nb-NO", "fi-FI", "et-EE", "tr-TR", "el-GR", "ru-RU", "uk-UA", "bg-BG", "id-ID", "vi-VN")
_PLAIN = {  # for a system that cannot tell
    1: "january jan enero ene janvier januar gennaio janeiro", 2: "february feb febrero fevrier februar febbraio fevereiro",
    3: "march mar marzo mars marz marco", 4: "april apr abril abr avril aprile", 5: "may mayo mai maggio maio",
    6: "june jun junio juin juni giugno junho", 7: "july jul julio juillet juli luglio julho", 8: "august aug agosto ago aout",
    9: "september sep sept septiembre septembre settembre setembro", 10: "october oct octubre octobre oktober okt ottobre outubro",
    11: "november nov noviembre novembre", 12: "december dec diciembre dic decembre dezember dez dicembre dezembro",
}


@lru_cache(maxsize=1)
def month_names() -> dict[str, int]:
    """Every month name this Windows knows, long, short and as it stands in a date; one that is another month elsewhere
    ("listopad") is left out."""
    found: dict[str, set[int]] = {}
    for m, names in _PLAIN.items():
        for n in names.split():
            found.setdefault(n, set()).add(m)
    try:
        import ctypes

        get, buf = ctypes.windll.kernel32.GetLocaleInfoEx, ctypes.create_unicode_buffer(80)
        for lang in _LANGS:
            for m in range(12):
                for kind in (0x38 + m, 0x44 + m, 0x10000038 + m, 0x10000044 + m):  # LOCALE_SMONTHNAME1, _SABBREV..., genitive
                    if get(lang, kind, buf, 80) and len(name := fold(buf.value)) >= 3:
                        found.setdefault(name, set()).add(m + 1)
    except (AttributeError, OSError):
        pass
    return {n: next(iter(ms)) for n, ms in found.items() if len(ms) == 1 and not n.isdigit()}


def _word_months(text: str) -> list[int]:
    known = month_names()
    return [known[w] for w in re.findall(r"[^\W\d_]+", fold(text)) if w in known]


def _make(y: int, m: int, d: int) -> date | None:
    try:
        return date(y + (2000 if y < 70 else 1900) if y < 100 else y, m, d)
    except ValueError:
        return None


_DAYS = {n: i for i, names in enumerate((
    "monday lunes lundi montag lunedi segunda-feira", "tuesday martes mardi dienstag martedi terca-feira", "wednesday miercoles mercredi mittwoch mercoledi quarta-feira",
    "thursday jueves jeudi donnerstag giovedi quinta-feira", "friday viernes vendredi freitag venerdi sexta-feira",
    "saturday sabado samedi samstag sonnabend sabato", "sunday domingo dimanche sonntag domenica")) for n in names.split()}
_OF_DAY = re.compile(r"\b(" + "|".join(_DAYS) + r")\b,?\s+(?:(?:the|on|el|le|den|dem|der|am|dia|il)\s+)?"
                     r"(?:(\d{1,2})(?:st|nd|rd|th|\.|er)?\s+(?:(?:of|de|di)\s+)?([a-z]{3,})|([a-z]{3,})\s+(\d{1,2})(?:st|nd|rd|th)?)\b(?:,?\s+(?:(?:of|de|del)\s+)?(\d{4}))?")


def wrong_weekday(text: str, now: date | None = None) -> str:
    """"Thursday 12 March 2027" is a Friday: an invitation went out with it, unsaid (2026-12-23). Says so, or ""."""
    now, said = now or date.today(), []
    for m in _OF_DAY.finditer(fold(str(text).replace("\t", " "))):
        month = month_names().get(m[3] or m[4])
        if not month:
            continue
        days = [_make(y, month, int(m[2] or m[5])) for y in ([int(m[6])] if m[6] else [now.year - 1, now.year, now.year + 1])]
        days = [d for d in days if d]
        if not days or any(d.weekday() == _DAYS[m[1]] for d in days):
            continue
        d = next((d for d in days if d >= now), days[-1])
        said.append(f"{d.day} {calendar.month_name[d.month]} {d.year} is a {calendar.day_name[d.weekday()]}, not a {calendar.day_name[_DAYS[m[1]]]}")
    return "; ".join(dict.fromkeys(said))


_ISO = re.compile(r"\s*(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\s*")


def readings(text: str) -> set[date]:
    """Every date the text can mean: "03/04/2026" is two, "Sat, 29 October 2016" one."""
    text = str(text or "")
    if m := re.search(r"(\d{4})\s*[年년]\s*(\d{1,2})\s*[月월]\s*(\d{1,2})", text):
        return {d for d in [_make(*map(int, m.groups()))] if d}
    nums, months = re.findall(r"\d+", text), _word_months(text)
    if months:
        if len(set(months)) != 1 or not 2 <= len(nums) <= 3:
            return set()
        years = [n for n in nums if len(n) == 4] or nums[-1:]
        days = [n for n in nums if n is not years[0] and len(n) <= 2]
        return {d for d in [_make(int(years[0]), months[0], int(days[0]))] if d} if days else set()
    if not (m := re.search(r"(?<!\d)(\d{1,4})\s*([-/.])\s*(\d{1,2})\s*\2\s*(\d{1,4})(?!\d)", text)):
        return set()
    a, _, b, c = m.groups()
    if len(a) == 4:
        return {d for d in [_make(int(a), int(b), int(c))] if d}
    if len(a) > 2 or len(c) not in (2, 4):
        return set()
    return {d for d in (_make(int(c), int(b), int(a)), _make(int(c), int(a), int(b))) if d}


def wanted(text: str) -> date | None:
    """The one date a planner's text means, and nothing but that date in it."""
    if m := _ISO.fullmatch(text):
        return _make(*map(int, m.groups()))
    got = readings(text) if len(text) <= 40 and not re.search(r"\d\s*:\s*\d", text) else set()
    return next(iter(got)) if len(got) == 1 else None


def clock(text: str) -> tuple[int, int] | None:
    """The time in "2:30 PM", "14.30", "14:30:00"."""
    m = re.fullmatch(r"\s*(\d{1,2})[:.h](\d{2})(?:[:.]\d{2})?\s*(?:([ap])\.?\s?m\.?)?\s*", text or "", re.I)
    if not m:
        return None
    h, mi, half = int(m[1]), int(m[2]), (m[3] or "").lower()
    if half and 1 <= h <= 12:
        h = h % 12 + (12 if half == "p" else 0)
    return (h, mi) if h < 24 and mi < 60 else None


_FORMAT = re.compile(r"(?<![^\W\d_])([djtg]{1,2}|m{1,3}|[yajr]{2,4})\s?([-/. ])\s?(m{1,3}|[djtg]{1,2})\s?\2\s?([yajr]{2,4}|[djtg]{1,2})(?![^\W\d_])", re.I)


def written_as(d: date, hint: str) -> str | None:
    """The date in the order a field asks for: "dd/mm/yyyy", "MM-DD-YYYY", "TT.MM.JJJJ", "jj/mm/aaaa", or as in a full
    date it already shows. None when it does not say."""
    if m := _FORMAT.search(hint):
        parts, sep = [m[1], m[3], m[4]], m[2]
        i = next((k for k, p in enumerate(parts) if p[0] in "mM"), 0)
        rest = [k for k in range(3) if k != i]
        y = max(rest, key=lambda k: (len(parts[k]), k))
        if len(parts[y]) not in (2, 4) or len(parts[i]) > 2:
            return None
        said = {i: f"{d.month:0{len(parts[i])}}", y: f"{d.year % 100:02}" if len(parts[y]) == 2 else str(d.year)}
        return sep.join(said.get(k, f"{d.day:0{len(parts[k])}}") for k in range(3))
    if (m := re.fullmatch(r"\s*(\d{1,2})([-/.])(\d{1,2})\2(\d{4})\s*", hint)) and max(int(m[1]), int(m[3])) > 12 >= min(int(m[1]), int(m[3])):
        first, second = (d.day, d.month) if int(m[1]) > 12 else (d.month, d.day)
        return f"{first:02}{m[2]}{second:02}{m[2]}{d.year}"
    return None


# ------------------------------------------------------------------ a calendar in what Windows lists

@dataclass
class Month:
    year: int
    month: int
    top: tuple[int, int, int, int]  # where its heading stands
    days: dict[int, dict] = field(default_factory=dict)
    lists: dict[str, dict] = field(default_factory=dict)  # "month" / "year": a drop-down list that sets it

    @property
    def at(self) -> int:
        return self.year * 12 + self.month


def role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def name(c: dict) -> str:
    return " ".join(str(next((c[k] for k in ("title", "label", "placeholder") if c.get(k)), "")).split())


def _mid(c: dict) -> tuple[float, float]:
    return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2


def _shown(c: dict) -> str:
    return str(c.get("value") or "") if role(c) in ("combobox", "slider", "spinbutton", "field") else name(c)


def _year(text: str) -> int | None:
    m = re.fullmatch(r"\D{0,2}((?:19|20|21)\d\d)\D{0,2}", text.strip())
    return int(m[1]) if m else None


def _union(a: dict, b: dict) -> tuple[int, int, int, int]:
    x, y = min(a["x"], b["x"]), min(a["y"], b["y"])
    return x, y, max(a["x"] + a["w"], b["x"] + b["w"]) - x, max(a["y"] + a["h"], b["y"] + b["h"]) - y


def _headings(cands: list[dict]) -> list[Month]:
    out, months, years = [], [], []
    for c in cands:
        text = _shown(c)
        if not text or len(text) > 40 or c.get("w", 0) <= 0:
            continue
        year = re.findall(r"(?<!\d)(?:19|20|21)\d\d(?!\d)", text)
        said = set(_word_months(text)) if len(re.findall(r"[^\W\d_]+", text)) <= 4 else set()
        if m := re.fullmatch(r"\s*(\d{4})\s*[年년]\s*(\d{1,2})\s*[月월]\s*|\s*(\d{1,2})\s*[/.-]\s*(\d{4})\s*", text):
            y, mo = (m[1], m[2]) if m[1] else (m[4], m[3])
            if 1 <= int(mo) <= 12:
                out.append(Month(int(y), int(mo), (c["x"], c["y"], c["w"], c["h"])))
        elif len(said) == 1 and len(year) == 1 and not re.search(r"(?<!\d)\d{1,2}(?!\d)", text):
            out.append(Month(int(year[0]), said.pop(), (c["x"], c["y"], c["w"], c["h"])))
        elif len(said) == 1 and not re.search(r"\d", text):
            months.append((said.pop(), c))
        elif y := _year(text):
            years.append((y, c))
    for m, c in months:  # "October" and "2016" are two things, or two lists
        near = [(abs(_mid(c)[0] - _mid(o)[0]), y, o) for y, o in years
                if abs(_mid(c)[1] - _mid(o)[1]) <= max(c["h"], o["h"]) and abs(_mid(c)[0] - _mid(o)[0]) <= (c["w"] + o["w"]) / 2 + 60]
        if near:
            _, y, o = min(near, key=lambda n: n[0])
            out.append(Month(y, m, _union(c, o), lists={k: e for k, e in (("month", c), ("year", o)) if role(e) == "combobox"}))
    seen = {}
    for h in sorted(out, key=lambda h: not h.lists):  # a heading, and the text in it
        seen.setdefault((h.at, round((h.top[1] + h.top[3] / 2) / 24), round((h.top[0] + h.top[2] / 2) / 60)), h)
    return list(seen.values())


def _lines(values: list[float], gap: float) -> dict[float, int]:
    """Places that belong to one row or column get one number."""
    out, i, last = {}, -1, None
    for v in sorted(set(values)):
        if last is None or v - last > gap:
            i += 1
        out[v], last = i, v
    return out


_PRESSED = ("button", "link", "cell", "row", "menuitem", "radio", "checkbox", "tab")


def _grid(cells: list[tuple[int, dict]], length: int, first_weekday: int, part: bool = False) -> dict[int, dict]:
    """day -> its element. A 29 of the month before, a week number, or a price does not stand where the 29th has to."""
    if len(cells) < (_PART if part else 15):
        return {}
    size = sorted(c["h"] for _, c in cells)[len(cells) // 2]
    wide = sorted(c["w"] for _, c in cells)[len(cells) // 2]
    rows = _lines([_mid(c)[1] for _, c in cells], max(4, size * 0.4))
    cols = _lines([_mid(c)[0] for _, c in cells], max(4, min(wide, size) * 0.4))
    last, best = max(cols.values()), {}
    for skip in (0, 1) if last >= 7 else (0,):  # week numbers stand before the days, or after them
        for start in (0, 6, 5):  # weeks begin on Monday, Sunday or Saturday
            lead = (first_weekday - start) % 7
            days: dict[int, dict] = {}
            by_place: dict[tuple[int, int], list[tuple[int, dict]]] = {}
            for n, c in cells:
                by_place.setdefault((rows[_mid(c)[1]], cols[_mid(c)[0]] - skip), []).append((n, c))
            for top in range(0, max(rows.values()) + 1):
                days = {}
                for d in range(1, length + 1):
                    r, k = divmod(lead + d - 1, 7)
                    here = [c for n, c in by_place.get((top + r, k), []) if n == d]
                    if here:
                        days[d] = max(here, key=lambda c: (role(c) in _PRESSED[:2], role(c) in _PRESSED, c.get("enabled") is not False))
                if len(days) > len(best):
                    best = days
    return best if len(best) >= (_PART if part else length * 0.6) else {}


_PART = 8  # days in their places under a heading: a calendar that is cut off, where one is known to be


def calendars(cands: list[dict] | None, part: bool = False) -> list[Month]:
    """The months a calendar on screen shows now, with the element of each day. Empty when none is there, or when it
    cannot be told which month a day belongs to. `part`: a few of its rows are enough (the rest is below the window)."""
    cands = [c for c in cands or [] if c.get("w", 0) > 0 and c.get("h", 0) > 0]
    numbers, named = [], {}
    for c in cands:
        text = name(c)
        if re.fullmatch(r"\d{1,2}", text) and 1 <= int(text) <= 31 and role(c) not in ("field", "combobox", "slider"):
            numbers.append((int(text), c))
        elif 8 <= len(text) <= 80 and role(c) in _PRESSED and len(got := readings(text)) == 1:  # "Choose Saturday, October 29th, 2016"
            d = got.pop()
            days = named.setdefault((d.year, d.month), {})
            days.setdefault(d.day, c)
    if not named and len(numbers) < (_PART if part else 15):
        return []
    heads, out = _headings(cands), []
    for (y, m), days in named.items():
        if len(days) >= (_PART if part else calendar.monthrange(y, m)[1] * 0.6):
            own = next((h for h in heads if (h.year, h.month) == (y, m)), None)
            x, top = min(c["x"] for c in days.values()), min(c["y"] for c in days.values())
            wide = max(c["x"] + c["w"] for c in days.values()) - x
            out.append(Month(y, m, own.top if own else (x, top - 40, wide, 24), days, own.lists if own else {}))
    if out:
        return sorted(out, key=lambda k: k.at)
    for h in heads:
        hx, hy, hw, hh = h.top
        mid = hx + hw / 2
        below = min((o.top[1] for o in heads if o.top[1] > hy + hh * 2 and abs(o.top[0] + o.top[2] / 2 - mid) < 150), default=10 ** 6)
        beside = [o.top[0] + o.top[2] / 2 for o in heads if o is not h and abs(o.top[1] - hy) <= max(hh, o.top[3])]
        mine = [(n, c) for n, c in numbers if hy + hh * 0.5 < _mid(c)[1] < below and abs(_mid(c)[0] - mid) < 420
                and all(abs(_mid(c)[0] - mid) <= abs(_mid(c)[0] - b) for b in beside)]
        first, length = calendar.monthrange(h.year, h.month)
        h.days = _grid(mine, length, first, part)
        if h.days:
            out.append(h)
    return sorted(out, key=lambda k: k.at)


_ONLY_DAY = {"the", "day", "cell", "button", "date", "in", "of", "on", "under", "calendar", "el", "de", "del", "dia", "le", "du", "den", "der", "am", "im", "st", "nd", "rd", "th"}


def said_day(target: str) -> tuple[int, int, int | None] | None:
    """(day, month, year or None) when a click target is nothing but a date: "9 August 2027", "Aug 9", "20 in August"."""
    if len(target) > 40 or not (months := set(_word_months(target))) or len(months) != 1:
        return None
    known = month_names()
    if any(w not in known and w not in _DAYS and w not in _ONLY_DAY for w in re.findall(r"[^\W\d_]+", fold(target))):
        return None
    nums = [int(n) for n in re.findall(r"\d+", target)]
    days, years = [n for n in nums if 1 <= n <= 31], [n for n in nums if 1900 < n < 2200]
    return (days[0], months.pop(), years[0] if years else None) if len(days) == 1 and len(days) + len(years) == len(nums) and len(years) < 2 else None


def day_shown(target: str, cands: list[dict] | None) -> dict | None:
    """That day in a calendar on the screen whose cells say no more than their number. Two months side by side have two
    nines, and "second 9" was the one in July (2026-12-23)."""
    if (want := said_day(target)) is None:
        return None
    if any(role(c) in _PRESSED and fold(name(c)) == fold(target) for c in cands or []):
        return None  # a news item or a tab called "9 August" beside the calendar is what was named
    day, month, year = want
    hits = [m.days[day] for m in calendars(cands) if m.month == month and year in (None, m.year) and day in m.days]
    return hits[0] if len(hits) == 1 else None


def days_hint(cands: list[dict] | None) -> str:
    """For the planner: how a day of the calendar on the screen is clicked."""
    shown = [m for m in calendars(cands) if m.days and all(re.fullmatch(r"\d{1,2}", name(c)) for c in m.days.values())]
    if not shown:
        return ""
    months = " and ".join(f"{calendar.month_name[m.month]} {m.year}" for m in shown[:3])
    return f'\nA calendar on the screen shows {months}. Click a day in it by its whole date: click @"9 {calendar.month_name[shown[-1].month]} {shown[-1].year}"'


_NEXT = re.compile(r"\b(?:next|siguiente|proxim[oa]|suivante?|weiter|nachste[rsn]?|vor|vorwarts|successiv[oa]|seguinte|avancar|volgende|nastepny|dalsi|dalej|nasta|neste|næste|"
                   r"seuraava|kovetkezo|urmato\w+|sonraki|ileri|следующ\w+|наступн\w+|вперед|forward|right|chevron_right|keyboard_arrow_right|navigate_next)\b|^[>›▶►→❯]$|下|次|다음")
_PREV = re.compile(r"\b(?:prev|previous|anterior|precedente?|precedent|zuruck|vorherige[rsn]?|vorige|poprzedni|predchozi|wstecz|foregaende|forrige|edellinen|"
                   r"elozo|onceki|geri|предыдущ\w+|попередн\w+|назад|back|left|chevron_left|keyboard_arrow_left|navigate_before)\b|^[<‹◀◄←❮]$|上|前|이전")
_BY_YEAR = re.compile(r"\b(?:year|decade|ano|anno|annee|jahr|jaar|rok|ar|vuosi|yil|год)\b|^(?:«|»|<<|>>|‹‹|››)$")


def arrows(cands: list[dict], shown: list[Month]) -> tuple[list[dict], list[dict]]:
    """(what may show the month before, what may show the month after), the likeliest first. A name decides; without one
    the place does: the arrows stand beside the heading, or both on one side of it."""
    x0 = min(min(c["x"] for c in m.days.values()) for m in shown)
    x1 = max(max(c["x"] + c["w"] for c in m.days.values()) for m in shown)
    tall = max(max(c["h"] for c in m.days.values()) for m in shown)
    y0, y1 = min(m.top[1] for m in shown), max(m.top[1] + m.top[3] for m in shown)
    first = min(c["y"] for m in shown for c in m.days.values())
    last = max(c["y"] + c["h"] for m in shown for c in m.days.values())
    days = {id(c) for m in shown for c in m.days.values()}
    before, after, far_back, far_on, blank = [], [], [], [], []
    for c in cands:
        if role(c) not in ("button", "link", "image", "menuitem", "text", "cell") or id(c) in days or c.get("enabled") is False or c.get("w", 0) <= 0:
            continue
        x, y = _mid(c)
        said = fold(name(c)).replace("-", " ")
        if not (x0 - 60 <= x <= x1 + 60 and y0 - tall <= y <= last) or len(said) > 40 or _year(said) or _word_months(said) and re.search(r"\d{4}", said):
            continue
        n, p, yearly = bool(_NEXT.search(said)), bool(_PREV.search(said)), bool(_BY_YEAR.search(said))
        if yearly and (n != p or re.search(r"[«»<>‹›]", said)):  # some calendars have only « and », for months
            (far_on if n or re.search(r"[»>›]", said) else far_back).append(c)
        elif n != p:
            (after if n else before).append(c)
        elif role(c) in ("button", "link", "image") and not re.search(r"\w{2}|\d", said) and y <= max(y1 + tall * 0.5, y0 + 4) and y < first + tall * 0.5:
            blank.append(c)
    rank = {"button": 0, "link": 0, "menuitem": 1, "image": 2, "cell": 3, "text": 4}
    for found in (before, after):
        found.sort(key=lambda c: rank.get(role(c), 5))
    mid = sum(m.top[0] + m.top[2] / 2 for m in shown) / len(shown)
    blank.sort(key=lambda c: _mid(c)[0])
    left, right = [c for c in blank if _mid(c)[0] < mid], [c for c in blank if _mid(c)[0] >= mid]
    if len(right) >= 2 and not left:  # both on the right: back, then forward
        left, right = right[:-1], right[-1:]
    elif len(left) >= 2 and not right:
        left, right = left[:-1], left[-1:]
    # The inner one of two goes by a month, the outer by a year.
    return before + left[::-1] + far_back, after + right + far_on


def near_calendar(c: dict, shown: list[Month]) -> bool:
    x, y = _mid(c)
    return any(m.top[0] - 300 <= x <= m.top[0] + m.top[2] + 300 and m.top[1] - 60 <= y <= max(d["y"] + d["h"] for d in m.days.values()) + 60 for m in shown)
