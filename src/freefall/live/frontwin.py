"""Eve's branch: Echo and the user share the PC (clients/core/src/front.rs).

The client knows which window is Echo's. It brings that window forward in a pause of the user's input, for a look or a
step, and gives the user theirs back while Echo only thinks. Nothing is typed or clicked in a window the user switched
to: when Echo's own window does not come forward, the step does not run.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid

from . import steplog

CAPABILITY = "window.front"
ASK_S = 5.0  # one question waits this long for a pause; then it is asked again
PATIENCE_S = 600.0  # in all
SHOWN_S = 1.5  # for a picture of the window that came forward
WAITING = "Echo waits until you stop typing and clicking for 2 seconds"
NEEDED = "Echo needs its window for a moment: leave the mouse and keyboard alone for a few seconds"
NOT_THERE = "the window you worked in is closed or did not come to the front, so nothing ran. The window in front may be the user's own: start with an open line"
CHANGED = "the user worked in this window meanwhile, so nothing ran: look at the CURRENT screen"


def on(agent) -> bool:
    return CAPABILITY in (getattr(getattr(agent, "s", None), "capabilities", None) or ())


def _id(window) -> str:
    return str(window or "").split(":")[0]


async def _ask(agent, op: str, wait_s: float = 0.0, fresh: bool = False, **more) -> dict:
    key = "front_" + uuid.uuid4().hex
    reply = await agent.s.request(key, CAPABILITY, wait_s + 5.0, query_id=key, op=op, fresh=fresh, wait_s=wait_s, **more)
    return reply if isinstance(reply, dict) else {"ok": False, "why": "busy"}


async def _bring(agent, op: str, **more) -> dict:
    """Echo's window, in front. Waits while the user is at the mouse or keyboard."""
    fresh, agent.front_fresh = getattr(agent, "front_fresh", False), False
    began, said = time.monotonic(), False
    while True:
        seq = agent.s.ring.seq
        got = await _ask(agent, op, ASK_S, fresh, **more)
        fresh = False
        waited = time.monotonic() - began
        if got.get("ok") or got.get("why") != "busy" or waited > PATIENCE_S:
            break
        if not said:
            said = True
            steplog.say(f"waiting for the user: another window is in use ({op})")
            await agent.s.label("Thinking", WAITING)
    if said:
        steplog.say(f"waited {waited:.0f} s for the user, {'going on' if got.get('ok') else 'window not reached'}")
        await agent.s.label("Thinking", "Thinking…")
    if got.get("ok") and got.get("moved"):
        # Pictures from before show the user's window: never plan or aim on one of them.
        await agent.s.ring.wait_for(
            lambda f: f.seq > seq and (not got.get("window") or _id(f.meta.get("window")) == _id(got["window"])), SHOWN_S)
    return got


async def look(agent) -> tuple[bool, str]:
    """Before Echo looks at the screen: (did its window come forward just now, what the planner has to know)."""
    if not on(agent):
        return False, ""
    first = getattr(agent, "front_fresh", False)
    got = await _bring(agent, "look")
    agent.open_windows = [dict(w) for w in got.get("open") or () if isinstance(w, dict) and w.get("window") and w.get("app")]
    if not got.get("ok"):
        steplog.say("Echo's window is closed or did not come forward")
        return True, NOT_THERE
    moved = bool(got.get("moved"))
    if first and (window := asked_for(agent.open_windows, _request(agent))) is not None:
        # The request names a window that is open, on either screen: Echo looks there, whatever is in front.
        steplog.say("the request names an open window: looking there")
        shown = await _bring(agent, "show", window=window["window"])
        if shown.get("ok"):
            moved = True
            for w in agent.open_windows:
                w["front"] = w is window
                if w is window:
                    w["covered"] = w["minimized"] = False
    return moved, ""


async def act(agent, keys: bool = False) -> str:
    """Before a step: "" when it lands in Echo's window, else why it must not run. `keys`: it goes wherever the
    cursor is, so what the user did in the window counts."""
    if not on(agent):
        return ""
    got = await _bring(agent, "act")
    if not got.get("ok"):
        return NOT_THERE
    return CHANGED if keys and got.get("touched") else ""


# ------------------------------------------------------------------ the windows that are open

SHOW = re.compile(r'^\s*open\s+"window\s+(\d+)"', re.I)
LISTED = 12
SHOWN = "that window is in front now: look at it before you do anything in it"
NO_SUCH = "there is no such window any more: look at the list again"
# How users call a program whose file has another name.
_CALLED = {"msedge": ("edge",), "winword": ("word",), "powerpnt": ("powerpoint",), "calculatorapp": ("calculator", "rekenmachine"),
           "explorer": ("explorer", "folder", "verkenner"), "code": ("vscode", "vs code", "visual studio"), "olk": ("outlook",),
           "windowsterminal": ("terminal",), "mspaint": ("paint",), "systemsettings": ("settings", "instellingen")}

_ANOTHER = re.compile(r"\b(?:new|another|separate|extra|nieuwe?|andere?)\b", re.I)
# Words that are in requests and titles alike and name no window.
_COMMON = frozenset("about after again there their these those which would could should please write window screen document untitled "
                    "naamloos microsoft google personal other every first today where while until".split())


def _spoken_of(goal: str, app: str, title: str) -> bool:
    low = goal.lower()
    words = {app, *_CALLED.get(app, ()), *(set(re.findall(r"[^\W\d_]{5,}", title.lower())) - _COMMON)}
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low) for w in words if w)


def _request(agent) -> str:
    return str(getattr(agent, "request_text", "") or getattr(agent, "_goal_text", "") or "")


_SCREEN = (("left screen", r"left|links?|linker"), ("right screen", r"right|rechts|rechter"), ("upper screen", r"upper|top|bovenste"),
           ("lower screen", r"lower|bottom|onderste"))


def asked_for(there: list[dict], request: str) -> dict | None:
    """The one open window that the request names, by program, title or screen. None: no one, more than one, or it is
    in front already. With two programs named, the planner picks from the list."""
    if _ANOTHER.search(request):
        return None
    named = [w for w in there if _spoken_of(request, str(w["app"]), str(w.get("title") or ""))]
    if len({w["app"] for w in named}) > 1:
        return None
    sides = [name for name, words in _SCREEN if re.search(rf"\b(?:{words})\b[\w\s-]{{0,20}}\b(?:screen|monitor|display|scherm)\b", request, re.I)]
    if len(sides) == 1:
        named = [w for w in named if w.get("screen") == sides[0]]
    return named[0] if len(named) == 1 and not named[0].get("front") else None


def others(agent, goal: str) -> str:
    """For the planner, after "In front: ...": the windows there are, by program and screen. The title of a window goes
    along only when the request speaks of that program or of a word in the title: titles can be private."""
    there = getattr(agent, "open_windows", None) or []
    front = next((w for w in there if w.get("front")), None)
    names = []
    for n, w in enumerate(there[:LISTED], 1):
        if w is front:
            continue
        app, title = str(w["app"])[:40], " ".join(str(w.get("title") or "").split())
        where = "minimized" if w.get("minimized") else ", ".join(x for x in (str(w.get("screen") or ""), w.get("covered") and "mostly covered") if x)
        named = '"' + title[:60].replace("<<<", "").replace(">>>", "").replace('"', "'") + '"' if title and _spoken_of(goal, app, title) else ""
        about = ", ".join(x for x in (where, named) if x)
        names.append(f'window {n}: {app}' + (f" ({about})" if about else ""))
    here = f". It is on the {front['screen']}, and the picture shows only that screen" if front and front.get("screen") else ""
    if not names:
        return here
    return (f"{here}. Also open: {'; '.join(names)}. When the request means one of these, use it and do not start the "
            'program again: open "window N" with its number, then END the reply. Leave the others alone: they are the user\'s')


async def show(agent, line: str) -> str | None:
    """`open "window 2"`: what the planner has to know after it. None: another kind of line."""
    if not on(agent) or (m := SHOW.match(line)) is None:
        return None
    there = getattr(agent, "open_windows", None) or []
    n = int(m[1])
    if not 1 <= n <= min(len(there), LISTED):
        return NO_SUCH
    got = await _bring(agent, "show", window=there[n - 1]["window"])
    steplog.say(f"an open window was {'brought forward' if got.get('ok') else 'not reached'}")
    return SHOWN if got.get("ok") else NO_SUCH


async def give(agent) -> None:
    """Echo only thinks now: the user's window comes back."""
    if on(agent):
        await _ask(agent, "give")


async def over(agent) -> None:
    """The request is over: Echo has no window any more."""
    if on(agent):
        await _ask(agent, "give", fresh=True)


def dropped(agent, status: str) -> None:
    """Counts steps in a row that the user's own work kept from running."""
    if "stale_target" in status:
        agent.steps_dropped = getattr(agent, "steps_dropped", 0) + 1
    else:
        agent.steps_dropped = 0


def thinking(agent) -> str:
    return NEEDED if on(agent) and getattr(agent, "steps_dropped", 0) >= 2 else "Thinking…"


async def rests(agent) -> None:
    """Two steps in a row did not run: say so long enough to be read before the next one."""
    if on(agent) and getattr(agent, "steps_dropped", 0) >= 2:
        steplog.say(f"{agent.steps_dropped} steps in a row did not run: the bar says what Echo needs")
        await asyncio.sleep(2.0)
