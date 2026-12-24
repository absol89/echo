"""Eve's branch: wait while Echo's vision model is still loading.

llama-server answers 503 until its model is on the graphics card. That took 72 s on a GTX 1070 beside a busy processor
(2026-12-24), and a request made meanwhile failed. Loading has a limit of its own here, so it does not count against the
time for looking at the screen. Esc twice ends the wait like any other work.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Awaitable, Callable

import httpx

LOAD_LIMIT_S = 300.0  # loading, from the first look
START_LIMIT_S = 60.0  # nothing listens at all: the bridge has tried it three times by then
POLL_S = 0.5
KNOWN_UP_S = 5.0
LOADING = "Echo's screen model is still loading. Your request starts after that."
_LOCAL = re.compile(r"http://(?:127\.0\.0\.1|localhost):\d{1,5}(?=/|$)")

say: Callable[[str], Awaitable[None]] | None = None  # shows it on the bar; the agent sets it
_up: dict[str, float] = {}


class NotLoaded(Exception):
    """In words for the user."""


async def _tell(text: str) -> None:
    if say is not None:
        await say(text)


async def until_loaded(url: str, transport=None) -> bool:
    """Return once the model server at `url` can work; True if it had to load first. Raises NotLoaded."""
    local = _LOCAL.match(url)
    if local is None or time.monotonic() - _up.get(local[0], float("-inf")) < KNOWN_UP_S:
        return False
    started = heard = time.monotonic()
    told = False
    async with httpx.AsyncClient(timeout=5, transport=transport, trust_env=False) as client:
        while True:
            try:
                loading = (await client.get(local[0] + "/health")).status_code == 503
                heard = time.monotonic()
                if not loading:  # up, or a server without /health: the request itself says what is wrong
                    _up[local[0]] = heard
                    break
            except httpx.TimeoutException:
                heard = time.monotonic()  # it is there, only slow: the processor is busy
            except httpx.HTTPError:
                pass
            now = time.monotonic()
            if now - heard > START_LIMIT_S:
                raise NotLoaded("Echo's screen model did not start, so Echo stopped. The graphics card may not have enough "
                                "free memory: close other programs that use it, then ask again.")
            if now - started > LOAD_LIMIT_S:
                raise NotLoaded(f"Echo's screen model was still loading after {LOAD_LIMIT_S / 60:.0f} minutes, so Echo stopped. "
                                "Close other programs that keep the PC busy, then ask again.")
            if not told:
                told = True
                await _tell(LOADING)
            await asyncio.sleep(POLL_S)
    if told:
        await _tell("Thinking…")
    return told


def forget(url: str) -> None:
    """The server stopped answering: look again before the next request."""
    if local := _LOCAL.match(url):
        _up.pop(local[0], None)
