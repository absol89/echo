"""Eve's branch: one question when Echo starts, for reading files and closing programs (Eric, 2026-12-24).

A yes counts until Echo closes and is never saved. After a no Echo asks each time. When nobody answered, the question
comes once more as soon as a request needs it, and after that Echo asks each time too.
It covers those two things only: passwords, cards, signatures, payments and file changes ask as always.

Only the pill on the user's own screen answers it. The client shows it (its id says which question it is) and takes no
yes for it from a voice, another program or a click that Echo made. The answer lives in this process. Echo's bridge keeps
it in memory too, because Esc twice and some settings start a new brain, and hands it over in ENV.
"""

from __future__ import annotations

import asyncio
import os
import uuid

ENV = "ECHO_SESSION_OK"  # set by the bridge for every brain it starts: "yes", "no" or "" (not answered)
ID = "session-ok-"  # clients/core/src/safety.rs SESSION_OK_ID
WAIT_S = 120
QUESTION = ("For this session, may Echo read files in your folders and close programs without asking each time? "
            "What it reads goes to your chosen AI provider.")

_answer: bool | None = {"yes": True, "no": False}.get(os.environ.pop(ENV, ""))
_asking: asyncio.Task | None = None
_again = False  # nobody answered at start, and a request brought the question back


def granted() -> bool:
    return _answer is True


def answer(value: bool | None) -> None:
    global _answer, _again
    _answer, _again = value, False


def is_open() -> bool:
    return _asking is not None and not _asking.done()


def ask_at_start(session) -> None:
    """Ask once, beside whatever else goes on. Only in the session of the Echo app that started this brain."""
    global _asking
    if (_answer is None and not is_open() and session.owner and session.platform == "windows"
            and "drive" in session.modes and getattr(session, "confirmations", True)):
        _asking = asyncio.create_task(_ask(session))


async def _ask(session) -> None:
    key = ID + uuid.uuid4().hex
    said = await session.request(key, "confirm.request", WAIT_S + 30, confirm_id=key, cmd_id="", summary=QUESTION, countdown_s=WAIT_S)
    if said is not None:  # None: nobody answered, or the session ended first
        answer(said is True)


async def allowed(session) -> bool:
    """Whether the user said yes for this session. While the question is still on the screen, its answer is waited for:
    a second question about the same thing would only stand beside it. If nobody answered at start, it is asked again."""
    global _again
    if _answer is None and not is_open() and not _again:
        ask_at_start(session)
        _again = is_open()
    if _answer is None and is_open():
        await session.label("Waiting for you")
        await asyncio.wait({_asking})
        await session.label("Working")
    return granted()
