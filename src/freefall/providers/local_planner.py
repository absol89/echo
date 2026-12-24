"""Echo: a planner that runs on this PC (llama.cpp llama-server), no API key, nothing leaves the computer.

`local-planner:muse` at ECHO_LOCAL_PLANNER_URL (default http://127.0.0.1:8095/v1). What was measured on
35 recorded planner steps (2026-12-22, RX 7800 XT 16 GB): Muse 1.5 at 3 bits answers about as well as the
cloud planner, in 6-8 s a look instead of 2.5 s. The time goes into reading the prompt again, so what
stays the same in a task (request, tips) stands before the picture and is kept from the last look."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import re
import time
from typing import AsyncIterator, Sequence
from urllib.parse import urlsplit

from ..config import _is_loopback
from ._http import client
from .base import Frame, Message, ProviderError, ToolSpec
from .openai_compatible import OpenAICompatibleProvider

log = logging.getLogger("freefall.providers.local_planner")

URL = "http://127.0.0.1:8095/v1"
# How each model wants to be asked. Muse thinks a little; Inkling does not think, and its own sampling is plain.
MUSE = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "reasoning_effort": "low",
        "chat_template_kwargs": {"reasoning_effort": "low", "enable_thinking": False}}
# 200001 is its "a new message starts" mark: without this it answers, then opens a second message and thinks in it
# until the length limit (15 of 40 recorded steps, up to 5 s each).
INKLING = {"temperature": 1.0, "top_p": 1.0, "top_k": 0, "reasoning_effort": "none", "logit_bias": [[200001, False]],
           "chat_template_kwargs": {"reasoning_effort": "none"}}
# Qwen4 refuses a reasoning_effort beside enable_thinking=false: every request then fails with a 500 (2026-12-22).
QWEN = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "chat_template_kwargs": {"enable_thinking": False}}


def told() -> dict:
    """How the model in use wants to be asked, from its row in installer/local_planners.json (Echo's bridge puts it in
    ECHO_LOCAL_PLANNER_ASK). "request": sampling and thinking. "end": its own end mark, for the grammar. "spot": how it is
    asked where something is on a picture (live/swoop.py planner_look). {}: not said, then one of those above, by its name."""
    try:
        said = json.loads(os.environ.get("ECHO_LOCAL_PLANNER_ASK") or "{}")
    except ValueError:
        log.warning("ECHO_LOCAL_PLANNER_ASK is no JSON: not used")
        return {}
    return said if isinstance(said, dict) else {}


ONLY_LINES = "\n\nWrite only command lines, nothing before or between them. The first line starts at once with a command."
NEXT = "\n\nWrite the next lines."
# One short line about where it stands, before it acts. On 61 recorded steps Inkling got 42 right with it and 26 without
# (2026-12-22, bench/HISTORY.md), for 0.7 s a step. On for Inkling, where it was measured (see `switch`).
PLAN_FIRST = ('\n\nFirst write one line, plan "...", at most 15 words: what the screen shows, what is still missing, what you do now. '
              "Then write the next lines.")
PLAN_LINE = r'''root ::= first (line "\n"){0,39} (line | stop) "\n"? END
first ::= "plan \"" [^"\\\n]{3,140} "\"\n"'''
_COMMAND = re.compile(r"\s*(?:(?:turn|rotate|spin)(?=\s+@)|click|double|drag|scroll|type|press|open|wait|read|plan|check|remember|fill|paste|select(?=\s+[\x22@])|do(?=\s+\x22)|done|ask|fail|pc\.info|web\.read|screen\.draw|media|sound|\w+\.run|file\.)\b", re.I)

# What a planner's reply may look like (llama.cpp grammar): command lines and nothing else. Without it Inkling often
# wrote what it was about to do instead of doing it, a lost step each time (long_contacts, 2026-12-22: 10 of 24).
LINES = r"""root ::= (line "\n"){0,39} (line | stop) "\n"? END
stop ::= ("done" | "ask" | "fail") " " str
line ::= one | "fill" (" each" (" " str){3,60} | (" " str " " str){1,24}) | "press " [^"\n]{1,40} | ("click" | "double") " " at | "drag " at " " (at | way (" " way)? | "until " ("-"? num ("." num)? | str " is in front")) | scroll | "next click " at | wait | read | "check " num | file | "web.read" (" " str){1,9} | script | "pc.info" | "echo.update" | "screen.draw " str " " str " keep"? | ("note." ("show" | "update" | "hide") " {" | "premiere.timeline ") [^\n]+
one ::= ("open" | "type" | "paste" | "plan" | "remember" | "menu") " " str | "select " str (" to " str)? (" " [2-9])? | "click " at (" x" num | " until " str)
scroll ::= "scroll " ("to " at | (at " ")? ("up" | "down" | "left" | "right") (" " num | " until " str)?)
wait ::= "wait" (" for " str | " gone " str)? (" " num)?
read ::= "read" (" each" (" " str){1,7} | " " str)?
file ::= "file.undo" | "file." ("mkdir" | "write" | "move" | "copy" | "rename" | "list" | "read" | "find" | "zip" | "unzip") (" " str){1,20}
script ::= ("python" | "blender" | "photoshop" | "aftereffects") ".run" (" " str){1,4}
way ::= ("left" | "right" | "up" | "down") " " num
at ::= "@" str | num " " num
num ::= [0-9]{1,4}
str ::= "\"" ([^"\\\n] | "\\" [^\n])+ "\"" """


# `media ...` and `sound ...`, only when the prompt offers them (owl_plan.system_for).
MEDIA_LINES = r'''"media " ("pause" | "play" | "next" | "back") | "sound " ("up" | "down" | "mute" | "unmute" | num)'''


def lines_without(prompt: str) -> str:
    """LINES, without the looking commands Echo says were run again and again: a small model repeats them anyway
    (the same file.read 16 times in long_contacts, 2026-12-22). Only while it is also what the step just before did: after
    anything else it may look again (long3_form needed its file on every page). Clicking and typing always stay."""
    said = re.search(r"You already ran these again and again; do something else: (.*)", prompt)
    before = prompt[:said.start()] if said else ""
    last = before[max((m.start() for m in re.finditer(r"(?m)^\d+\. ", before)), default=0):]
    g = LINES
    for verb in set(re.findall(r"\[(file\.(?:read|list|find)|web\.read|read|open|python\.run) ?", said[1])) if said else ():
        if not re.search(r"[\[/] ?%s\b" % re.escape(verb), last):
            continue
        if verb.startswith("file."):
            g = re.sub(r'(?m)^(file ::= .*)"%s" \| ' % verb[5:], r"\1", g)
        elif verb == "web.read":
            g = g.replace(' "web.read" (" " str){1,9} |', "")
        elif verb == "read":
            g = g.replace("| wait | read |", "| wait |")
        else:
            g = g.replace('"%s" | ' % verb.split(".")[0], "", 1)
    return g


def with_ready(grammar: str, content) -> str:
    """LINES with the `do` lines Echo offers in this step, by name and with the right number of values: no other can be written."""
    from ..live.uimap_hook import READY

    text = "\n\n".join(x.get("text", "") for x in content if x.get("type") == "text") if isinstance(content, list) else str(content)
    block = text.rpartition(READY + "\n")[2].split("\n\n")[0] if READY + "\n" in text else ""
    found = re.findall(r'(?m)^do "(\w+)"((?: "\w+")*)', block)
    if not found:
        return grammar
    each = " | ".join(f'"\\"{name}\\""' + ' " " str' * (args.count('"') // 2) for name, args in found)
    return grammar.replace("line ::= one", f'line ::= "do " ({each}) | one', 1)


def switch(name: str, model: str) -> bool:
    """The plan line and the short prompt: on for Inkling (154 recorded steps: 50 of 77 right on average with both, 44 with the
    plan line alone, 28 with neither), off for a model nobody measured. The setting itself (1 or 0) wins."""
    said = os.environ.get(name, "").strip()
    return said == "1" if said else "inkling" in (model or "").lower()


def shortened(messages: list[dict]) -> str:
    """ECHO_SHORT_PROMPT: the planner's request in fewer words (local_prompt), in place. Gives back the request as it was,
    or "" when nothing was changed: another kind of question, or anything that is not as expected. A task never fails here."""
    try:
        system, user = messages[0], messages[-1]
        if len(messages) != 2 or system["role"] != "system" or '\ndone "' not in str(system["content"]):
            return ""  # not the planner
        from . import local_prompt

        content = user["content"]
        at = next(i for i, x in enumerate(content) if x["type"] == "text") if isinstance(content, list) else None
        asked = content if at is None else content[at]["text"]
        new_system, new_text = local_prompt.shorten(system["content"], asked)
    except Exception as e:  # the kind of trouble only: the request itself is private
        log.warning("short prompt not used, the long one is sent: %s%s", type(e).__name__, f" ({e})" if type(e).__name__ == "Unexpected" else "")
        return ""
    system["content"] = new_system
    if at is None:
        user["content"] = new_text
    else:
        content[at] = {**content[at], "text": new_text}
    return asked


_ids = itertools.count()
_ahead: asyncio.Task | None = None  # the one text that is being read ahead: there is one planner server
_reading: dict[int, float] = {}  # requests whose answer has not begun, and since when


def reading() -> bool:
    """A planner on this PC reads its screen: the live stream leaves the card to it (omnistream.run)."""
    return any(time.monotonic() - t < 30 for t in _reading.values())


class LocalPlannerProvider(OpenAICompatibleProvider):
    vendor = "local-planner"
    slow = True  # the first words take seconds: no short time limit

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        from ..live.owl_plan import GO_ON

        p = super().payload(messages, images, max_tokens)
        end = p["messages"][-1]["content"]
        if isinstance(end, list) and end[-1].get("type") == "text":  # that question was tried on Haiku only
            end[-1]["text"] = end[-1]["text"].removesuffix(" " + GO_ON)
        elif isinstance(end, str):
            p["messages"][-1]["content"] = end.removesuffix(" " + GO_ON)
        asked = shortened(p["messages"]) if switch("ECHO_SHORT_PROMPT", self.model) else ""
        for m in p["messages"]:
            if m["role"] == "system" and isinstance(m["content"], str) and "JSON" not in m["content"][:200]:
                m["content"] += ONLY_LINES
        parts = p["messages"][-1]["content"]
        if isinstance(parts, list) and len(parts) == 2 and parts[1]["type"] == "text":
            cut = SCREEN.search(parts[1]["text"])
            if log_first() and (two := with_log_first(parts[1]["text"])):
                p["messages"][-1]["content"] = [{"type": "text", "text": two[0]}, parts[0], {"type": "text", "text": two[1]}]
            elif cut:
                text = parts[1]["text"]
                p["messages"][-1]["content"] = [{"type": "text", "text": text[:cut.start()]}, parts[0], {"type": "text", "text": text[cut.end():]}]
        p.pop("stream_options", None)
        way, inkling = told(), "inkling" in self.model.lower()
        if any(m["role"] == "system" and '\ndone "' in str(m["content"]) for m in p["messages"]):  # the planner, not a yes/no question
            # What may not be written again is read from the request as Echo wrote it: the short log has no such lines.
            p["grammar"] = with_ready(lines_without(asked or str(p["messages"][-1]["content"])), p["messages"][-1]["content"]).replace("END", way.get("end", "<[200010]>?" if inkling else ""))  # its own end mark
            if not any(m["role"] == "system" and "\necho.update" in str(m["content"]) for m in p["messages"]):
                # The user asked for no update, so the prompt does not name it: a confused small model must not fall back on it.
                p["grammar"] = p["grammar"].replace(' | "echo.update"', "")
            if any(m["role"] == "system" and "\nmedia pause" in str(m["content"]) for m in p["messages"]):
                p["grammar"] = p["grammar"].replace('"pc.info" | ', '"pc.info" | ' + MEDIA_LINES + " | ", 1)
            last = p["messages"][-1]["content"]
            if switch("ECHO_PLAN_LINE", self.model) and isinstance(last, list) and str(last[-1].get("text", "")).endswith(NEXT):
                last[-1]["text"] = last[-1]["text"].removesuffix(NEXT) + PLAN_FIRST
                root = p["grammar"].split("\n", 1)[0]
                p["grammar"] = p["grammar"].replace(root, PLAN_LINE.replace("END", root.rsplit('"\\n"?', 1)[-1].strip()), 1)
        p.update(max_tokens=min(max_tokens, 2500), **(way.get("request") or (INKLING if inkling else QWEN if "qwen" in self.model.lower() else MUSE)))
        if spot := way.get("spot"):  # it finds the clicks too: slot 0 keeps what the planner has read, the rest goes to the other one
            p["id_slot"] = 0 if "grammar" in p else spot.get("slot", 1)
        return p

    def early(self, messages: list[Message]) -> dict | None:
        """The request that only reads what stands before the picture. With COMING in the log: up to that entry."""
        from ..live.owl_plan import COMING

        p = self.payload(messages, [Frame(jpeg=b"-", width=1, height=1, t=0.0)], 1)
        parts = p["messages"][-1]["content"]
        if not (isinstance(parts, list) and len(parts) == 3 and parts[0]["type"] == "text"):
            return None
        text = parts[0]["text"]
        if COMING in text:
            text = text[:text.index(COMING)].rpartition("\n")[0]
        p["messages"][-1]["content"] = [{"type": "text", "text": text}]
        p.pop("grammar", None)
        # No start of an answer behind it: the server then keeps its state right at the end of this text.
        p.update(max_tokens=1, stream=False, add_generation_prompt=False)
        return p

    def read_ahead(self, messages: list[Message]) -> None:
        """While the lines still run: the server reads the part of the next request that is known already. Never waited for;
        the next request stops it, and goes on from what was read."""
        global _ahead
        if not log_first() or (_ahead is not None and not _ahead.done()):
            return
        try:
            body = self.early(messages)
        except Exception:  # noqa: BLE001 - only ever saves time
            return
        if body is not None:
            _ahead = asyncio.get_running_loop().create_task(self._read(body))

    async def _read(self, body: dict) -> None:
        me = next(_ids)
        _reading[me] = time.monotonic()
        try:
            await client(self.base_url).post(f"{self.base_url}/chat/completions", headers=self.headers(), json=body)
        except Exception:  # noqa: BLE001 - only ever saves time
            pass
        finally:
            _reading.pop(me, None)

    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (), tools: Sequence[ToolSpec] = (),
                     max_tokens: int = 800) -> AsyncIterator[str]:
        pieces = self._lines(messages, images=images, tools=tools, max_tokens=max_tokens)
        text = "\n".join(str(m.content) for m in messages)
        if not switch("ECHO_PLAN_LINE", self.model) or NEXT not in text:
            async for piece in pieces:
                yield piece
            return
        # The line was for its own thinking: as a plan it would replace the task's list, ticks and all, at every step.
        # Only a list of steps where there is none yet is kept.
        first: str | None = ""
        async for piece in pieces:
            if first is None:
                yield piece
                continue
            first += piece
            if "\n" not in first:
                continue
            head, _, rest = first.partition("\n")
            first = None
            if not re.match(r"\s*plan\b", head, re.I) or (" | " in head and "\n\nYour plan (" not in text):
                yield head + "\n"
            if rest:
                yield rest
        if first:
            yield first

    async def _lines(self, messages: list[Message], *, images: Sequence[Frame] = (), tools: Sequence[ToolSpec] = (),
                     max_tokens: int = 800) -> AsyncIterator[str]:
        await stop_ahead()
        line, me = "", next(_ids)
        _reading[me] = time.monotonic()
        try:
            async for piece in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                _reading.pop(me, None)
                # Its note to the user and its command lines are two messages, and the server glues them together:
                # "Opening Paint.open "Paint"". A sentence goes on with a space, a command line does not.
                # One word with a dot is no sentence but a command being written: "file." + "list".
                if line[-1:] in (".", "!", "?", "…", ":") and " " in line.strip() and piece[:1].islower() and not _COMMAND.match(line):
                    yield "\n"
                    line = ""
                yield piece
                line = (line + piece).rsplit("\n", 1)[-1][:2000]
        finally:
            _reading.pop(me, None)


# ------------------------------------------------------------------ the log before the picture (ECHO_LOG_FIRST=1, off by default)
#
# The server keeps what is the same from the start of a prompt. Today the picture stands before the log, and it is new at
# every step, so the whole log is read again each time: about 1 ms a token, 1,100 tokens a step on average (recorded runs of
# 2026-12-22), after the screen is there. With the log first it can be read while the lines still run (read_ahead), and then
# only the picture, the names and the newest entry are left. Same words, another order: the replay has to confirm it.

LOG = "\n\nDone so far:\n"
SCREEN = re.compile(r"\n\n(?=In front: |On screen \(|Your plan \(|Your notes \(|Done so far:)")
_AFTER_LOG = re.compile(r"(?:Write the next lines\.|First write one line, plan |You already ran these again and again; |"
                        r"These changed nothing on screen, |\d+ steps without a new note|Map: |Ready-made for this screen, )")


def log_first() -> bool:
    return os.environ.get("ECHO_LOG_FIRST") == "1"


def with_log_first(text: str) -> tuple[str, str] | None:
    """(request, tips and log; the screen, the plan, the notes and what comes after the log). None: not laid out as expected."""
    head, found, rest = text.partition(LOG)
    if not found:
        return None
    parts = rest.split("\n\n")
    n = len(parts)
    # From the end: a page text in the log may hold any words, but its last ones are ">>>".
    while n > 1 and _is_after_log(parts[n - 1]):
        n -= 1
    if n == len(parts):
        return None
    cut = SCREEN.search(head)
    before, screen = (head[:cut.start()], head[cut.end():]) if cut else (head, "")
    return before + LOG + "\n\n".join(parts[:n]), "\n\n".join(([screen] if screen else []) + parts[n:])


def _is_after_log(part: str) -> bool:
    return not part.rstrip().endswith(">>>") and bool(_AFTER_LOG.match(part))


async def stop_ahead() -> None:
    global _ahead
    task, _ahead = _ahead, None
    if task is None or task.done():
        return
    task.cancel()
    try:
        await asyncio.wait({task}, timeout=0.5)
    except RuntimeError:  # it belongs to a loop that has ended
        pass


def create(model: str, config) -> LocalPlannerProvider:
    url = os.environ.get("ECHO_LOCAL_PLANNER_URL", URL)
    if not _is_loopback(urlsplit(url).hostname):
        raise ProviderError("the local planner answers on this PC only")
    return LocalPlannerProvider(model, None, url)
