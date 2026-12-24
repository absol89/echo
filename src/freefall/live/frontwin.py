"""Eve's branch: Echo and the user share the PC (clients/core/src/front.rs).

The client knows which window is Echo's. It brings that window forward in a pause of the user's input, for a look or a
step, and gives the user theirs back while Echo only thinks. Nothing is typed or clicked in a window the user switched
to: when Echo's own window does not come forward, the step does not run.
"""

from __future__ import annotations

import asyncio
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


async def _ask(agent, op: str, wait_s: float = 0.0, fresh: bool = False) -> dict:
    key = "front_" + uuid.uuid4().hex
    reply = await agent.s.request(key, CAPABILITY, wait_s + 5.0, query_id=key, op=op, fresh=fresh, wait_s=wait_s)
    return reply if isinstance(reply, dict) else {"ok": False, "why": "busy"}


async def _bring(agent, op: str) -> dict:
    """Echo's window, in front. Waits while the user is at the mouse or keyboard."""
    fresh, agent.front_fresh = getattr(agent, "front_fresh", False), False
    began, said = time.monotonic(), False
    while True:
        seq = agent.s.ring.seq
        got = await _ask(agent, op, ASK_S, fresh)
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
    got = await _bring(agent, "look")
    if not got.get("ok"):
        steplog.say("Echo's window is closed or did not come forward")
        return True, NOT_THERE
    return bool(got.get("moved")), ""


async def act(agent, keys: bool = False) -> str:
    """Before a step: "" when it lands in Echo's window, else why it must not run. `keys`: it goes wherever the
    cursor is, so what the user did in the window counts."""
    if not on(agent):
        return ""
    got = await _bring(agent, "act")
    if not got.get("ok"):
        return NOT_THERE
    return CHANGED if keys and got.get("touched") else ""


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
