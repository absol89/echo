"""Echo: `scroll down until "May 2026"`, `scroll @"an item in the list" up until "Ana | Bea"`.

A long list, or one that loads more rows only when its end is reached: the planner turned the wheel a little and read, 35
times, with a look at the screen for each piece (2026-12-23). Here Echo goes on by itself until the words are on the screen,
the list goes no further, or the time is up. Every turn of the wheel is an ordinary scroll line, with all that is checked
there: the user's voice and mouse, the window in front, what lies under the pointer. What is seen comes from Windows' list
and, where that says little, from the words in the picture."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter

from . import bar, forms, inpicture, pageact, sight
from .pending import foreground
from .resolve import Found
from .rows import _level, _name, _role, clean

_Q, _E = "[\"'\u201c]", "[\"'\u201d]"
_WAY = r"(?:\s+(up|down)(?:\s+\d{1,4})?)?"
LINE = re.compile(rf"\s*scroll{_WAY}(?:\s+@(?:{_Q}(.+?){_E}|(t\d+)))?{_WAY}\s+until\s+(?:it\s+(?:shows|says)\s+|you\s+see\s+)?@?{_Q}(.+?){_E}"
                  r"(?:\s+(?:shows|appears|is\s+(?:there|visible|on\s+(?:the\s+)?screen)))?(?:\s+(\d{1,3}))?\s*$", re.I)
LIMIT_S, MOST_S = 40.0, 60.0
NOTCHES = 10  # at most in one go: a page of a browser goes by what its list shows at once
REST_S = 3.0  # nothing moves and nothing says that it loads: this is the end
LOADING_S = 12.0  # it says that it loads
ROWS_S = 5.0  # for rows that stand there and are not filled in yet
PAUSE_S = 0.3
# "Loading", "Loading more rows..."; not "Loading dock".
_LOADS = re.compile(r"\W*(?:(?:still )?(?:loading|fetching|updating)|please wait|cargando|espera|chargement|(?:wird )?geladen|l\u00e4dt|caricamento|carregando)"
                    r"(?:\s+(?:more|next|older|newer|further|m\u00e1s|weitere|plus|altri|mais|the|results?|rows?|items?|entries|posts?|messages?|data|\d+\s?%)\b.{0,30})?\s*(?:\.\.\.|\u2026)?\W*", re.I)
_AROUND = frozenset({"document", "window", "group", "pane", "AXWindow", "AXGroup"})


def is_seek(line) -> bool:
    return isinstance(line, str) and bool(LINE.match(line))


def patterns(words: str) -> list[re.Pattern]:
    """One for each of "a | b". "1 May" is not in "11 May"."""
    out = []
    for w in (w.strip() for w in re.sub(rf"{_E}\s*(?:\||,|\bor\b)\s*@?{_Q}", "|", words, flags=re.I).split("|")):  # also "a" or "b"
        if w:
            out.append(re.compile((r"(?<!\d)" if w[0].isdigit() else "") + pageact._pattern(w) + (r"(?!\d)" if w[-1].isdigit() else ""), re.I))
    return out


# ------------------------------------------------------------------ what is on the screen (pure)

def things(cands: list[dict] | None, drawn=(), frame=None) -> list[dict]:
    """What has words, without the browser's own bar: its address says the words of a search too."""
    cands = clean(list(cands or []))
    skip = bar.own(cands, tuple({str(c.get("role")) for c in cands}))
    out = []
    for c in cands:
        role, name = _role(c), _name(c)
        if id(c) in skip or role in _AROUND or not name or c.get("w", 0) <= 0 or c.get("h", 0) <= 0:
            continue
        # What a list box shows can be looked for. What somebody typed is no text of the page.
        said = [name, str(c.get("value") or "")] if role == "combobox" else [name]
        out.append({"name": name, "said": said, "role": role, **{k: c[k] for k in ("x", "y", "w", "h")}})
    out += [{"name": p["title"], "said": [p["title"]], "role": inpicture.ROLE, **{k: p[k] for k in ("x", "y", "w", "h")}} for p in drawn]
    if frame is not None:
        out = [c for c in out if 0 <= c["x"] + c["w"] / 2 < frame.width and 0 <= c["y"] + c["h"] / 2 < frame.height]
    return out


def hits(table: list[dict], pats) -> list[dict]:
    return sorted((c for c in table if any(p.search(s) for p in pats for s in c["said"])), key=lambda c: (c["y"], c["x"]))


def row(c: dict, table: list[dict]) -> tuple[str, ...]:
    """The words that stand in one line with it, from the left."""
    line = [o for o in table if o is c or _level(o, c) and o["h"] <= 3 * c["h"]]
    return tuple(dict.fromkeys(o["name"] for o in sorted(line, key=lambda o: o["x"])))


def same_row(a: tuple, b: tuple) -> bool:
    """The edge of a list may cut some of its words off."""
    return set(a) <= set(b) or set(b) <= set(a)


def told(words: tuple[str, ...], n: int = 140) -> str:
    said = " | ".join(re.sub(r"<<<|>>>|\"", "", w) for w in words)
    return '"' + (said if len(said) <= n else said[:n].rsplit(" ", 1)[0] + "\u2026") + '"'


def went(before: list[dict], after: list[dict]) -> tuple[bool, bool]:
    """(it moved, no line that stood there is left). A clock or one line that changes is no move."""
    count = [Counter(c["name"] for c in t) for t in (before, after)]
    was, now = ({c["name"]: c for c in t if n[c["name"]] == 1} for t, n in zip((before, after), count))
    by = [was[n]["y"] - now[n]["y"] for n in was.keys() & now.keys() if abs(was[n]["x"] - now[n]["x"]) <= 3]
    far = [d for d in by if abs(d) > 3]
    # Rows that are still there went the same way together. "Bus 14", once before and once now, can be another row's.
    together = max((sum(abs(d - e) <= 4 for e in far) for d in far), default=0)
    new = [n for n in count[1] if n not in count[0]]
    few = 2 if len(after) >= 8 else 1
    return len(far) >= few or len(new) >= max(2, 0.15 * len(count[1])), together < few


_BAR = ("progressbar", "AXProgressIndicator")


def loading(table: list[dict], bars=()) -> str:
    """`bars`: those that stood there before anything was scrolled, "Storage used", "Course 40%"."""
    return next((c["name"] for c in table if c["role"] in _BAR and c["name"] not in bars or _LOADS.fullmatch(c["name"])), "")


# ------------------------------------------------------------------ in a task

class _Search:
    def __init__(self, a, m: re.Match):
        self.a, self.words, self.pats = a, m[5].strip(), patterns(m[5])
        self.way = (m[1] or m[4] or "down").lower()
        self.item = f'@"{m[2]}" ' if m[2] else f"@{m[3]} " if m[3] else ""
        self.limit = max(1.0, min(MOST_S, float(m[6] or LIMIT_S)))
        self.said = f'scroll {self.item}{self.way} until "{self.words}"'[:120]
        self.t0, self.turns, self.n, self.spot = time.monotonic(), 0, NOTCHES, None
        self.job, self.front = a.job_id, self.owner()
        self.full = False  # Windows' list was cut short: the lower rows may be missing in it
        self.bars: frozenset = frozenset()
        self.slow_sign = ""  # it says so all the time: not waited for again

    def owner(self) -> tuple:
        seen = sight.stamp(self.a.s.ring.newest())
        return foreground(self.a.s)[:3], seen[:2] if seen else None

    def spent(self) -> float:
        return time.monotonic() - self.t0

    def stopped(self) -> str:
        a = self.a
        if a.job_id != self.job or a.steer_notes or getattr(a, "heard_stop", False) or getattr(a, "closed", False):
            return "the user spoke"
        app, window = self.owner()
        return "another window came to the front" if app != self.front[0] or window and self.front[1] and window != self.front[1] else ""

    async def see(self) -> list[dict]:
        from .agent import LIST_FULL

        a = self.a
        cands, frame = await forms.look(a), a.s.ring.newest()
        self.full = len(cands or ()) >= LIST_FULL
        return things(cands, await inpicture.read(a, frame, cands) if inpicture._can(a) else (), frame)

    async def settled(self, before: list[dict]) -> list[dict]:
        """What stands there once the page rests and its rows are filled in: a row that is still empty would be passed unseen."""
        from .settle import wait_still

        await wait_still(self.a.s.ring, timeout=0.6)
        table, t = await self.see(), time.monotonic()
        while not self.stopped() and self.spent() < self.limit:
            sign = loading(table, self.bars)
            thin = len(table) < 0.5 * len(before)
            if not (sign and sign != self.slow_sign or thin) or hits(table, self.pats):
                break
            if time.monotonic() - t >= (ROWS_S if sign else 1.5):
                self.slow_sign = sign or self.slow_sign
                break
            await asyncio.sleep(PAUSE_S)
            table = await self.see()
        return table

    async def turn(self, n: int) -> dict:
        """One scroll line. `n` below 0: back."""
        a, way = self.a, self.way if n > 0 else {"up": "down", "down": "up"}[self.way]
        kept, a._uncertain_input = getattr(a, "_dead_now", ()), None  # here it is seen whether it moved, and the wheel may turn twice
        if self.spot is None:
            line, known = f"scroll {self.item}{way} {abs(n)}", getattr(a, "_scrolled", ())
        else:
            frame = a.s.ring.newest()
            if n > 1:
                n = await pageact.no_further(a, frame, way, self.spot, n)
            hit = Found(*self.spot, "page", "scroll", 0, source=frame, job_id=self.job, foreground=foreground(a.s))
            line = f"scroll @{a._ref(hit)} 0 {120 * abs(n) * (1 if way == 'down' else -1)}"
        out = await a._run_lines_in_turn([line])
        a._dead_now = kept
        if str(getattr(a, "_uncertain_input", None) or "").startswith("scroll"):
            a._uncertain_input = None
        self.turns += 1
        if self.spot is None and out.get("ok") and not out.get("replan"):
            at = getattr(a, "_scrolled", ())
            if at and at is not known:
                self.spot = at[1:]  # where something did move
        return out

    def last_spot(self) -> None:
        """The list moved, and by the picture alone nobody knew: the same place again. The item named may be gone by now."""
        hit = self.a.refs.get(f"t{self.a._ref_serial}")
        if self.spot is None and hit is not None:
            self.spot = hit.x, hit.y

    async def bring(self, table: list[dict]) -> bool:
        """The page already has the words further that way: brought into view at once."""
        from . import ahead, pagetext

        if not pageact.on():
            return False
        try:
            _, text = await pagetext.read_front(limit=None)
        except (OSError, RuntimeError, ValueError):
            return False
        if text.startswith(ahead.UNREADABLE):
            return False
        lines = text.partition("\nFields and choices on the page:")[0].split("\n")
        some = [ln for ln in dict.fromkeys(lines) if len(ln) <= 200 and any(p.search(ln) for p in self.pats)][:6]
        ys = sorted(c["y"] for c in table)
        if not some or not ys:
            return False
        down, mid, best = self.way == "down", ys[len(ys) // 2], []
        for ln in some:
            there = await pageact.places(self.a, ln)
            if there is None or self.stopped():  # it does not answer: six such lines were six long waits
                return False
            away = [y for _, y, _, _, off in there if off]
            if len(away) == 1 and (away[0] > mid if down else away[0] < mid):  # several: which one is not certain, the wheel gets there
                best.append((away[0], ln))
            elif away:
                return False
        if not best:
            return False
        did, _ = await pageact.scroll_to(self.a, (min(best) if down else max(best))[1])
        return bool(did)

    def last(self, table: list[dict]) -> str:
        """The outermost line on the screen that way."""
        if not table:
            return ""
        c = (max if self.way == "down" else min)(table, key=lambda c: c["y"] + c["h"] / 2)
        return f" The {'last' if self.way == 'down' else 'first'} line on the screen now: {told(row(c, table))}."

    async def off_the_edge(self, table: list[dict], found: list[dict]) -> list[dict]:
        """A line just come in may be cut off by the edge of its list: a little further, so that it can be clicked."""
        c = found[0] if self.way == "down" else found[-1]
        others = [o for o in table if o is not c and o["x"] < c["x"] + c["w"] and c["x"] < o["x"] + o["w"] and o["h"] <= 3 * c["h"]]
        beyond = [o for o in others if (o["y"] > c["y"] + c["h"] / 2 if self.way == "down" else o["y"] + o["h"] < c["y"] + c["h"] / 2)]
        if beyond or not self.turns or self.stopped():
            return table
        n = max(1, self.n // 5)
        mine = row(c, table)
        for by in (n, -n):  # and back, should it be gone by that
            out = await self.turn(by)
            if not out.get("ok") or out.get("replan"):
                return table
            now = await self.settled(table)
            if any(same_row(mine, row(h, now)) for h in hits(now, self.pats)):
                return now
        return now


async def until(a, line: str, more: bool = False) -> dict:
    """The line's result, like any other line's. `more`: lines come after it."""
    s = _Search(a, LINE.match(line))

    def stop(why: str, note: str = "") -> dict:
        spent = f"{s.turns} turns of the wheel, {s.spent():.0f} s"
        if isinstance(getattr(a, "trace", None), list):
            a.trace.append({"t": "scroll until", "words": s.words[:60], "turns": s.turns, "s": round(s.spent(), 1), "end": why[:60]})
        return {"ok": True, "done": [f"{s.said} -> {why} ({spent})"], "replan": True, "replan_note": f'"{s.words}" {note or why}'}

    def found(table: list[dict], some: list[dict], here: bool) -> dict:
        lines = list(dict.fromkeys(row(c, table) for c in some))
        a._sought = ((s.front[1], s.words.lower()), lines)
        a.resolver.prefetched = None  # what was read before it moved
        shows = "; ".join(told(r) for r in lines[:3]) + (f" and {len(lines) - 3} more" if len(lines) > 3 else "")
        out = stop("found", f"is on the screen {'already' if here else 'now'}: {shows}." + (" The same line again looks for the next one" if here else ""))
        if more:
            out.pop("replan"), out.pop("replan_note")
        return out

    await a.wait_voice()
    if why := s.stopped():
        return stop(f"not looked for: {why}")
    if not s.pats:
        return stop("not looked for", 'says nothing: write scroll down until "words"')
    table = await s.see()
    s.bars = frozenset(c["name"] for c in table if c["role"] in _BAR)
    known = getattr(a, "_sought", None) or ((), [])
    known = known[1] if known[0] == (s.front[1], s.words.lower()) else []
    # Told before and still there: now the next one is meant.
    old = [r for c in hits(table, s.pats) if any(same_row(r := row(c, table), k) for k in known)]
    passed = f"was told before and stood on the screen when this line began: {told(old[0])}. No other one is there" if old else "is not there"

    def fresh() -> list[dict]:
        nonlocal old
        some = [(c, row(c, table)) for c in hits(table, s.pats)]
        old = [r for _, r in some if any(same_row(r, o) for o in old)]
        return [c for c, r in some if r not in old]

    if some := fresh():
        return found(table, some, True)
    still, look, halved, moved = None, True, 0, False
    while True:
        if why := s.stopped():
            return stop(f"stopped: {why}", f"was not found yet: {why}")
        if s.spent() >= s.limit:
            return stop("not found, the time is up", f"did not show in {s.spent():.0f} s, and it goes on {'after' if s.way == 'down' else 'before'} that."
                        f"{s.last(table)} The same line again goes on from there")
        if look and not old and await s.bring(table):
            table = await s.settled(table)
            if some := fresh():
                return found(table, some, False)
        look, before = False, table
        out = await s.turn(max(1, s.n // 2) if s.full else s.n)
        if not out.get("ok") or out.get("replan"):
            return {**out, "done": [f"{s.said} -> stopped after {s.turns} turns of the wheel"] if moved else []}
        table = await s.settled(before)
        seen, gone = went(before, table)
        dead = bool(out.get("dead"))
        if not seen and not dead:  # a browser may tell a moment later than it draws
            await asyncio.sleep(PAUSE_S)
            table = await s.see()
            seen, gone = went(before, table)
        if not dead and min(len(before), len(table)) < 8:
            seen = True  # too few words to tell: the picture moved
        if some := fresh():
            table = await s.off_the_edge(table, some)
            return found(table, fresh() or hits(table, s.pats) or some, False)
        if seen:
            s.last_spot()
            look, still, moved = still is not None, None, True  # after a wait there are new rows: the page may know the words by now
            if gone and halved < 2 and s.n > 1:
                # Not one line of before is left: some may have gone by unseen. Back, and in smaller steps.
                halved += 1
                back = await s.turn(-s.n)
                if not back.get("ok") or back.get("replan"):
                    return {**back, "done": [f"{s.said} -> stopped after {s.turns} turns of the wheel"]}
                s.n, table = max(1, s.n // 2), await s.settled(before)
            continue
        still = still or time.monotonic()
        rest, sign = time.monotonic() - still, loading(table, s.bars)
        if rest < (LOADING_S if sign else REST_S):
            await asyncio.sleep(PAUSE_S)
            continue
        if sign:
            return stop("not found yet, still loading", f"did not show: nothing new came in {rest:.0f} s and it still says {told((sign,), 40)}.{s.last(table)}")
        why = getattr(a, "_scroll_why", "")
        if not moved and why and "at the end" not in why:
            return stop("not found, nothing moved", f"was not looked for: {why}")
        return stop("not found, the end is reached", f"{passed}: this is the {'end' if s.way == 'down' else 'top'}, it goes no further and nothing new came in {rest:.0f} s."
                    f"{s.last(table)}")
