"""Echo: forms. Fields that were going to be clicked and typed one by one are set at once, by name.

`click @"City"`, `type "Rome"`, `click @"Phone"`, `type "600"` is one call to the client instead of two mouse trips and
two rounds of typing, and it cannot land in the wrong field. Only where that is the same thing for the page: an empty
text field with a name of its own, and a next step that leaves the field anyway. Everything else is typed as before."""

from __future__ import annotations

import asyncio
import os
import re

from ..commands import POINTER, Command, parse_line
from ..decide.local import risky
from ..elements import _clean_text
from ..safety.gate import SafetyGate
from . import controls, rejected
from .results import page_name, quoted
from .uimap import fold

_CLICK = re.compile(r'^\s*click\s+@"([^"]+)"\s*$', re.I)
_ALL = re.compile(r"^\s*press\s+ctrl\+a\s*$", re.I)
_SEARCH = re.compile(r"search|find|filter|busca|filtr|cherch|recherch|such|procur|cerca", re.I)  # these react to each key
_FILLABLE = ("field", "combobox", "checkbox", "spinbutton", "slider", "searchfield")
_ASK = SafetyGate(platform="windows")  # only its rules about typed text


def role(c: dict) -> str:
    return str(c.get("win_role") or c.get("role") or "")


def name_of(c: dict) -> str:
    return _clean_text(c.get("title") or c.get("label") or c.get("placeholder")) or ""


class Typed(str):
    """Lines that click a field and type into it, for one or more fields, kept together until they run."""

    lines: tuple[str, ...]
    pairs: tuple[tuple[str, str, tuple[str, ...]], ...]  # name, text, its own lines
    then: str  # what is clicked after the last one


def _text(line: str) -> str | None:
    """The words of a `type` line that may be set instead; None when only real keys will do."""
    if not re.match(r'\s*type\s+"', line, re.I) or "{{" in line:
        return None
    cmd = parse_line(line.strip())
    text = cmd.args.get("text") if isinstance(cmd, Command) and cmd.verb == "type" else None
    if not isinstance(text, str) or not text.strip() or len(text) > 1000 or re.search(r"[\n\r\t]", text):
        return None
    return text if _ASK.text_rules(text) is None else None  # what Echo asks about first is typed, and asks


def group(lines, after: str = "") -> list[str]:
    """`lines` with each run of click-and-type pairs as one Typed. `after`: the line known to come next."""
    lines, out, i = list(lines), [], 0
    while i < len(lines):
        pairs, j = [], i
        while not isinstance(lines[j], Typed) and (m := _CLICK.match(lines[j])):
            k = j + 1
            if k < len(lines) and _ALL.match(lines[k]):
                k += 1
            text = _text(lines[k]) if k < len(lines) else None
            following = lines[k + 1] if k + 1 < len(lines) else after
            to = _CLICK.match(following or "")
            # A key next (enter, tab) needs the keyboard in the field, and so may the next look.
            if (text is None or not to or to[1].lower() == m[1].lower() or m[1].lower() in [p[0].lower() for p in pairs]
                    or _SEARCH.search(m[1]) or risky(m[1])):
                break
            pairs.append((m[1], text, tuple(lines[j:k + 1])))
            then, j = to[1], k + 1
            if j >= len(lines):
                break
        if pairs:
            one = Typed(" / ".join(lines[i:j]))
            one.lines, one.pairs, one.then = tuple(lines[i:j]), tuple(pairs), then
            out.append(one)
            i = j
        else:
            out.append(lines[i])
            i += 1
    return out


def possible(a) -> bool:
    """May fields be set by name here at all? Cheap: nothing is asked of the PC."""
    from .agent import NO_KEYS_PROGRAMS, TERMINALS

    if getattr(getattr(a, "s", None), "ax_fill", None) is None:
        return False
    spec = getattr(a, "speculative", None)
    front = (getattr(a.s, "state", None) or {}).get("front_program")
    return (getattr(getattr(a, "resolver", None), "ax_query", None) is not None
            and "ax.fill" in getattr(a.s, "capabilities", ("ax.fill",))
            and (spec is None or spec.is_final) and not getattr(a, "_replay_uia_only", False)
            and os.environ.get("ECHO_RISK_MODEL", "off") == "off"  # with it, each typed line is judged on its own
            and os.environ.get("ECHO_FORMS", "1") != "0"
            and a._app() not in TERMINALS and front not in NO_KEYS_PROGRAMS and _page(a) not in a._keys_only)


def _page(a) -> str:
    return page_name((getattr(a.s, "state", None) or {}).get("front_title") or "")


def _latest(a) -> list[dict]:
    table = getattr(getattr(getattr(a, "resolver", None), "elements", None), "latest", None)
    return list(table.elements.values()) if table is not None else []


def held(a, batch) -> int | None:
    """While a reply is still being written: where a click on a field begins whose next lines decide how it is done.
    None: run them all now."""
    k = len(batch) - 1
    if k > 0 and re.match(r'\s*type\s+"', batch[k], re.I):
        if _text(batch[k]) is None:
            return None
        k -= 1
    if k > 0 and _ALL.match(batch[k]):
        k -= 1
    m = _CLICK.match(batch[k])
    if not m or _SEARCH.search(m[1]) or not possible(a):
        return None
    name = m[1].strip().lower()
    return k if any(role(c) == "field" and name_of(c).lower() == name for c in _latest(a)) else None


async def look(a) -> list[dict] | None:
    """What Windows lists in the window in front right now."""
    ask = getattr(getattr(a, "resolver", None), "ax_query", None)
    if ask is None:
        return None
    try:
        async with asyncio.timeout(1.5):
            return await ask()
    except (TimeoutError, OSError, RuntimeError):
        return None


def one_field(table, name: str) -> dict | None:
    """The only thing with that name that can be filled or pressed; its label may say the same."""
    hits = [c for c in table or [] if name_of(c).lower() == name.strip().lower() and role(c) != "text"]
    return hits[0] if len(hits) == 1 else None


async def set_at_once(a, group: Typed) -> tuple[list[str], list[str]]:
    """(a result for each line that is done, the lines still to be clicked and typed)."""
    todo = list(group.lines)
    if not possible(a) or a.click_guard(group.lines[0]):
        return [], todo
    await a.wait_voice()
    job, table = a.job_id, await look(a)
    if not table or job != a.job_id or a.steer_notes:
        return [], todo  # the usual way stops by itself when the request changed
    names = [name_of(c).lower() for c in table]
    good = []
    for i, (name, text, lines) in enumerate(group.pairs):
        el = one_field(table, name)
        then = group.pairs[i + 1][0] if i + 1 < len(group.pairs) else group.then
        if (el is None or role(el) != "field" or el.get("enabled") is False or not isinstance(el.get("value", ""), str)
                or (el.get("value") and len(lines) < 3)  # typing adds to what is there: only ctrl+a replaces it
                or not any(then.strip().lower() in n for n in names)):  # a suggestion that typing brings up
            break
        good.append((name, text, lines))
    if not good:
        return [], todo
    fields, since = [(n, t) for n, t, _ in good], asyncio.get_running_loop().time()
    first = await a.s.ax_fill(fields)
    if first is None:  # no answer in time: they may hold the text already, and typing would add it once more
        return [], [ln for _, _, own in good for ln in (own[0], "press ctrl+a", own[-1])] + [ln for _, _, own in group.pairs[len(good):] for ln in own]
    if job != a.job_id or a.steer_notes:
        return [], todo
    await asyncio.sleep(0.15)
    again = await a.s.ax_fill([f for f, r in zip(fields, first) if r[1] in ("value", "same")]) or []
    left = iter(again)
    kept = [r[1] in ("value", "same") and next(left, ("", "", ""))[1] == "same" for r in first]
    n = kept.index(False) if False in kept else len(good)
    lost = frozenset(f[0] for f, r, k in zip(fields, first, kept) if not k and r[1] in ("value", "same"))
    chosen, lists = {}, {}
    took = [f for f, r in zip(fields, first) if r[1] in ("value", "same") and (f[0] in lost or rejected.marked(one_field(table, f[0]), "suggests"))]
    if took:
        chosen, _, lists = await controls.after_fill(a, took, table, since, lost)
        if job != a.job_id or a.steer_notes:
            return [], todo
        if lost and lost <= {*chosen, *lists}:  # its list was what it wanted
            n = next((i for i, r in enumerate(first) if r[1] not in ("value", "same")), len(good))
    if n < len(good) and first[n][1] in ("value", "same"):
        a._keys_only |= {_page(a)}  # the page put its own value back
    more = {**{k: f" chosen from its list: {quoted(v, 60)}" for k, v in chosen.items()},
            **{k: f" but it wants an entry of its list, fill it with one of [{v}]" for k, v in lists.items()}}
    done = [f"{ln.strip()} (ok)" + (more.get(name, "") if ln is lines[-1] else "") for name, _, lines in good[:n] for ln in lines]
    rest = []
    for (name, _, lines), r in zip(good[n:], first[n:]):
        if name in chosen:  # an entry of its list stands there: typing would put the bare text back
            done.append(f"{lines[-1].strip()} (ok){more[name]}")
            continue
        rest += [lines[0], "press ctrl+a", lines[-1]] if r[1] in ("value", "same") else lines
    rest += [ln for _, _, lines in group.pairs[len(good):] for ln in lines]
    if n:
        a._uncertain_input = a._aimed = None  # the form is another one now
        a._set_here = (*a._set_here, *(g for g in good[:n] if g[0] not in more))
    if isinstance(getattr(a, "trace", None), list):
        a.trace.append({"t": "set at once", "fields": n, "of": len(group.pairs)})
    return done, rest


async def after_press(a, lines, out: dict, picture=None) -> dict:
    """A button that did nothing right after fields were set: the page may only believe real keys. They are typed then,
    once, and the planner decides about the button: pressing it again here could save twice. Fields the page rejects, or that
    only count an entry of their list, are seen to first (rejected.py). `picture`: from before these lines."""
    if getattr(a, "_mending", False):  # these are its own clicks
        return out
    pressed = [m[1] for ln in lines if not isinstance(ln, Typed) and (m := _CLICK.match(ln))]
    known = {name_of(c).lower(): role(c) for c in _latest(a)}
    pressed = [p for p in pressed if known.get(p.strip().lower()) not in _FILLABLE]
    if not pressed:
        return out
    dead = [d for d in out.get("dead") or [] if (m := _CLICK.match(d)) and m[1] == pressed[-1]]
    pairs, a._set_here = a._set_here, ()
    if not out.get("ok") or out.get("replan"):
        return out
    filled, times, first = getattr(a, "_filled", ()) or ((), rejected.PRESSES, picture)
    a._filled = ()
    if known.get(pressed[-1].strip().lower()) in ("cell", "row", "text", "document", "tab"):
        return out
    a._mending = True
    try:
        said, again = await rejected.after_button(a, pressed[-1], bool(dead), [*filled, *((n, t) for n, t, _ in pairs)], first)
    finally:
        a._mending = False
    if said:
        return {**out, **said}
    if not dead:
        if filled and times + 1 < rejected.PRESSES:
            a._filled = (filled, times + 1, first)
        return out
    if not pairs:
        return out
    pairs = [p for p in pairs if p[0] not in again]
    table = await look(a)
    if not all((el := one_field(table, n)) and el.get("value") == t for n, t, _ in pairs):
        return out  # the form moved on: it did work
    a._keys_only |= {_page(a)}
    typed = await a._run_plan_lines([ln for _, _, own in pairs for ln in (own[0], "press ctrl+a", own[-1])])
    if not typed.get("ok"):
        return {**typed, "done": [*(out.get("done") or []), *(typed.get("done") or [])]}
    return {**out, "replan": True, "replan_note": f"{dead[-1]} changed nothing, so the fields before it were typed again with real "
            "keys. Look for its result first, and press it again only if that is missing."}


# ------------------------------------------------------------------ a number for a list of ranges

_N = r"[$€£]?\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d{1,2})?)\s?[$€£]?"
_UNIT = r"\s*([^\W\d_]*)"  # one word at most: "5 ou menos" is not understood, so not "5"
_RANGES = [(how, re.compile(rf"(?:{words})", re.I)) for how, words in (
    ("between", rf"(?:between |from |entre |de |von |zwischen )?{_N}\s*(?:-|–|—|to|and|a|à|y|et|e|bis|und)\s*{_N}{_UNIT}"),
    ("below", rf"(?:<|(?:less|fewer|lower) than|under|below|menos de|moins de|meno di|weniger als|unter)\s*{_N}{_UNIT}"),
    ("above", rf"(?:>|(?:more|greater|higher) than|over|above|más de|plus de|più di|mais de|mehr als|über)\s*{_N}{_UNIT}"),
    ("to", rf"(?:≤|up to|at most|hasta|jusqu'à|fino a|até|bis zu|bis)\s*{_N}{_UNIT}"),
    ("to", rf"{_N}{_UNIT}\s(?:or|and) (?:less|fewer|under|below){_UNIT}"),
    ("from", rf"(?:≥|at least|from|desde|ab)\s*{_N}{_UNIT}"),
    ("from", rf"{_N}\s*\+{_UNIT}"),
    ("from", rf"{_N}{_UNIT}\s(?:or|and) (?:more|over|above|older|up){_UNIT}|{_N}\s(?:o más|ou plus|o più|ou mais|oder mehr)"),
    ("only", rf"{_N}{_UNIT}"),
)]


def range_for(text: str, said: str) -> str | None:
    """The entry of a list ("Less than 1 | 1 to 3 | 4 to 6") whose range holds the number `text`. None unless exactly one
    does and every entry with a number in it is understood: then the planner chooses, as before."""
    if not re.fullmatch(r"\d{1,9}(?:\.\d{1,2})?", text.strip()):
        return None
    n, entries, hits, units = float(text), [e.strip() for e in said.split(" | ")], [], set()
    if len(entries) >= 60 or any(len(e) >= 60 for e in entries):  # the client tells no more than that
        return None
    for entry in entries:
        if not re.search(r"\d", entry):  # "Choose", "Prefer not to say"
            continue
        how, m = next(((h, m) for h, rx in _RANGES if (m := rx.fullmatch(entry))), ("", None))
        if m is None:
            return None
        got = [g for g in m.groups() if g is not None]
        nums = [float(g.replace(",", "")) for g in got if g[:1].isdigit()]
        units |= {re.sub(r"s$", "", g.lower()) for g in got if g and not g[0].isdigit()}
        a, b = nums[0], nums[-1]
        if a > b:
            return None
        if {"between": a <= n <= b, "below": n < a, "above": n > a, "to": n <= a, "from": n >= a, "only": n == a}[how]:
            hits.append(entry)
    return hits[0] if len(hits) == 1 and len(units) <= 1 else None  # "6 months" beside "1 to 3 years": which one is meant?


# ------------------------------------------------------------------ fill each: many records of one form

_REFUSED = re.compile(r"\b(?:error|invalid|not valid|failed|not saved|could ?n[o']t|required|already (?:exists?|used|taken)|must (?:be|have)|"
                      r"obligatori[oa]|no v[aá]lid[oa]|ya existe|invalide|obligatoire|existe d[eé]j[aà]|ung[uü]ltig|erforderlich|existiert bereits)\b", re.I)


CLOSED = "the form closed"
_ANSWERS = {"ok", "okay", "yes", "no", "cancel", "retry", "try again", "aceptar", "si", "cancelar", "reintentar"}  # buttons of a window that asks or complains


def each_parts(line: str) -> tuple[list[str], list[str], list[list[str]], str] | None:
    """fill each "Save > New contact" "Name | City" "Ana | Rome" "Ben | Oslo" -> (buttons, names, records, what is wrong)."""
    from .files import _ARG, _unescape

    if not re.match(r"\s*fill\s+each\b", line, re.I):
        return None
    args = [_unescape(x) for x in _ARG.findall(line)]
    if len(args) < 3:
        return [], [], [], 'it needs the button, the field names and the records: fill each "Save" "Name | City" "Ana | Rome" "Ben | Oslo"'
    buttons = [b.strip() for b in args[0].split(">") if b.strip()]
    names, *records = [[v.strip() for v in x.split("|")] for x in args[1:]]
    why = ""
    if not buttons or not all(names):
        why = "the button or a field name is missing"
    elif bad := next((r for r in records if len(r) != len(names)), None):
        why = f"{quoted(' | '.join(bad), 80)} has {len(bad)} values for {len(names)} fields"
    elif "{{" in line:
        why = "passwords are typed into their field, not filled"
    elif b := next((b for b in buttons if risky(b)), ""):
        why = f"{quoted(b)} asks the user each time: fill one record, click it, and so on"
    return buttons, names, records, why


def _plain(v) -> str:
    return re.sub(r"\W+", "", str(v or "")).lower()


def _held(table, names) -> dict[str, str]:
    """What the form's text fields hold."""
    return {n: el["value"] for n in names if (el := one_field(table, n)) and role(el) == "field" and isinstance(el.get("value"), str) and el["value"]}


def _shown(table, values) -> set[str]:
    """Which of these values stand somewhere on the page that is no field."""
    texts = [_plain(name_of(c)) for c in table or [] if role(c) not in _FILLABLE]
    return {v for v in values if len(_plain(v)) >= 3 and any(_plain(v) in t for t in texts)}


def verdict(names, record, before, after) -> tuple[bool | None, str]:
    """(was the record saved, what the page shows). None: nothing says so yet."""
    from .results import new_texts

    said = [t for t in new_texts(before, after) if _plain(t) not in {_plain(v) for v in record}]
    shows = f"; new on the page: {', '.join(quoted(t) for t in said[:2])}" if said else ""
    if any(_REFUSED.search(t) for t in said):
        return False, "the page objects" + shows
    if not after:
        return None, "Windows does not tell what the page shows"
    was, now = _held(before, names), _held(after, names)
    values = [v for v in record if v]
    listed = _shown(after, values) - _shown(before, values)
    if was and not any(now.get(n) == v for n, v in was.items()):
        there = {name_of(c).lower() for c in after}
        asks = {name_of(c) for c in after if role(c) == "button" and fold(name_of(c)) in _ANSWERS} - {name_of(c) for c in before or []}
        if asks and not any(n.lower() in there for n in names):  # it lies over the form, which may still be there unsaved
            return None, f"a window came up with {', '.join(quoted(x) for x in sorted(asks))}" + shows
        return True, ("the form is empty again" if any(n.lower() in there for n in names) else CLOSED) + shows
    if len(listed) >= 2:  # one of them alone may be the page saying what is wrong with it
        return True, "it is on the page now" + shows
    return None, ("the form still holds it" if was else "nothing shows that it was saved") + shows


async def fill_each(a, line: str) -> dict:
    """Fill the form with each record in turn and press its button, with a check after each that it was saved. Stops at the
    first that is not right and says how far it came. Nothing is ever pressed twice for one record, and a button that
    sends, pays or deletes is not for this."""
    buttons, names, records, wrong = each_parts(line)

    def stop(why: str, saved: int = 0, ok: bool = True, **more) -> dict:
        who = ", ".join(quoted(next((v for v in r if v), ""), 30) for r in records[:saved])
        a._each_said = f"fill each: saved {saved} of {len(records)}" + (f" ({who})" if who else "")
        return {"ok": ok, "done": [a._each_said + (" -> ok" if saved == len(records) else "")], **({"replan": True, "replan_note": why} if why else {}), **more}

    if wrong:
        return stop(f"nothing was filled: {wrong}")
    job, shows = a.job_id, ""
    for i, record in enumerate(records):
        left = f" Go on from record {i + 1}, never the saved ones again." if i else ""
        which = f"record {i + 1} ({quoted(' | '.join(record), 80)})"
        if i:
            for b in buttons[1:]:  # what brings the form back, after the first and before the next one
                res = await a._run_plan_lines([f'click @"{b}"'])
                if not res.get("ok") or res.get("replan"):
                    return stop(f"{quoted(b)} did not open the form for {which}: {_why(res)}.{left}", i)
        table = await look(a) if "" in record else None
        old = _held(table, names) if table else {}
        res = await a._fill("", [(n, v) for n, v in zip(names, record) if v or old.get(n)])
        if not res.get("ok") or res.get("replan"):
            return stop(f"{which} was not saved: {'; '.join(res.get('done') or [])} {_why(res)}.{left}", i, bool(res.get("ok")))
        before = await look(a)
        if before is None:
            return stop(f"{which} was not saved: Windows does not tell what the form holds. Fill and save one at a time.{left}", i)
        now = _held(before, names)
        for n, v in zip(names, record):
            if n in now and v and not (_plain(v) in _plain(now[n]) or _plain(now[n]) in _plain(v)):
                return stop(f"{which} was not saved: {quoted(n)} holds {quoted(now[n])}, not {quoted(v)}.{left}", i)
        if not one_field(before, buttons[0]):
            return stop(f"{which} is filled in but not saved: no single button {quoted(buttons[0])} is listed. Click the right one, then go on with the rest.", i)
        trace = a.trace if isinstance(getattr(a, "trace", None), list) else []
        k, dead = len(trace), getattr(a, "_dead_now", ())
        a._filled, a._mending = (), True  # what became of the record is found out here
        try:
            res = await a._run_plan_lines([f'click @"{buttons[0]}"'])
        finally:
            a._mending = False
        a._dead_now = dead  # whether it did something is found out below, from the form itself
        if (progress := getattr(a, "_tries", None)) is not None:
            progress.it_worked()
        if not res.get("ok"):
            return {**stop(f"{which} was not saved: {_why(res)}.{left}", i, False), "error": str(res.get("error") or "the click did not work")}
        clock = asyncio.get_running_loop().time
        saved, since, until = None, clock(), clock() + 3.0
        while True:
            if job != a.job_id or a.steer_notes:
                return stop(f"the request changed; look whether {which} was saved", i)
            was = saved
            saved, shows = verdict(names, record, before, await look(a))
            if saved != was:
                since = clock()
            # Seen twice; a form that is gone may only be a page that is loading, so that has to last.
            if saved is not None and was == saved and clock() - since >= (0.6 if shows.startswith(CLOSED) else 0) or clock() >= until:
                break
            await asyncio.sleep(0.08)
        if saved is not True:
            return stop(f"{which}: {quoted(buttons[0])} was clicked, but {shows}. Look what is wrong before you click it again.", i)
        asked = any(isinstance(t, dict) and t.get("verdict") == "confirm" for t in trace[k:])
        if asked and i + 1 < len(records):  # the user is asked for each of these, with a look in between
            return stop(f"{which} was saved after asking the user. Do the others one at a time.", i + 1)
        if hasattr(a, "_progress"):
            a._progress()
    if isinstance(getattr(a, "trace", None), list):
        a.trace.append({"t": "fill each", "records": len(records)})
    out = stop("", len(records))
    a._each_said += f"; {shows}"
    return out


def _why(res: dict) -> str:
    return str(res.get("replan_note") or res.get("error") or res.get("feedback") or "it did not work")[:240]
