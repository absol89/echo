"""Echo: Live with no cloud model. The user's request goes straight to the
local operator (GUI-Owl on this PC: sees the screen, decides, clicks and
types), then Live's own done() screen check runs. A failed check retries
once with what went wrong. Replies are text (transcripts); speech in comes
from local speech-to-text when the `stt` callable is set.

Spec: `local` or `local:<anything>` (the operator itself is cfg.operator,
e.g. "owl:http://127.0.0.1:8081/v1").
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
import time
from typing import AsyncIterator, Sequence

from .. import instant as _instant
from ..audio.utterance import heard_speech
from ..early_start import (
    ClauseTracker,
    adaptive_end_ms,
    extract_instant_reversible,
    final_confirms_partial,
    open_named,
)
from ..types import Frame, ToolSpec
from . import media, steplog
from .base import LiveEvent, resample_pcm16
from .pending import InstantPlan, InstantScroll
from .recent import asks_for_secret

RETRIES = 1
POPUP_RETRIES = 3  # a warning still on screen says what went wrong: worth more tries


QUESTION_S = 120.0  # how long a question Echo asked waits for its answer
STOPPED_S = 30 * 60  # how long "go on" can pick up a request that was stopped
NOISE = {"thank you", "thanks", "you", "bye", "okay", "ok", "hmm", "uh", "um"}


_SELF_CTRL_PATTERNS: list[tuple[str, str]] = [
    ("hide_bar", r"^(?:please\s+)?(?:hide|hide\s+yourself|hide\s+(?:the\s+)?(?:orb|bar|echo|cursor)|go\s+away|minimize\s+echo|esc[oó]ndete|oc[uú]ltate)(?:\s+please)?[.!]*$"),
    ("show_bar", r"^(?:please\s+)?(?:show\s+yourself|show\s+(?:the\s+)?(?:orb|bar|echo)|come\s+back|mu[eé]strate|vuelve)(?:\s+please)?[.!]*$"),
    ("stop_live", r"^(?:please\s+)?(?:stop\s+listening|pause\s+listening|turn\s+off\s+live|go\s+to\s+sleep|deja\s+de\s+escuchar)(?:\s+please)?[.!]*$"),
    ("mute_voice", r"^(?:please\s+)?(?:be\s+quiet|quiet|mute\s+yourself|shut\s+up|stop\s+talking|don'?t\s+talk|c[aá]llate|silencio)(?:\s+please)?[.!]*$"),
    ("unmute_voice", r"^(?:please\s+)?(?:unmute\s+yourself|unmute\s+echo|speak\s+again|talk\s+to\s+me)(?:\s+please)?[.!]*$"),
    ("update_echo", r"^(?:hey\s+echo[,.]?\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+|go\s+ahead\s+and\s+)?(?:update\s+(?:yourself|echo)(?:\s+for\s+me)?|(?:check|look|search)\s+(?:for\s+)?(?:an?\s+|any\s+)?(?:new\s+)?updates?\s+for\s+(?:echo|yourself)|(?:are\s+there|is\s+there|do\s+you\s+have)\s+(?:an?\s+|any\s+)?(?:new\s+)?(?:updates?|versions?)\s+(?:for|of)\s+(?:you|echo)|(?:is\s+there\s+)?a\s+new(?:er)?\s+version\s+of\s+(?:you|echo)|actual[ií]zate|actualiza\s+echo)(?:\s+please)?[.!?]*$"),
    ("forget", r"^(?:please\s+)?(?:forget\s+(?:that|everything|what\s+i\s+(?:said|asked))|(?:forget|clear)\s+(?:the\s+|my\s+|all\s+)*(?:recent|last|earlier|previous)\s+requests?)(?:\s+please)?[.!]*$"),
    ("clear_ui", r"^(?:please\s+)?(?:clear\s+(?:that|it|the\s+bubble|the\s+screen|the\s+notes?|notes?)|dismiss(?:\s+that)?|quita\s+eso|borra\s+eso)(?:\s+please)?[.!]*$"),
]


# What Echo learned from earlier tasks: the whole sentence or nothing ("forget that meeting" is a task).
_LEARNED = [(what, lang, re.compile(r"^(?:(?:hey\s+)?echo[,.]?\s+)?(?:please\s+|por\s+favor[,]?\s+)?(?:" + rx + r")(?:[,]?\s+(?:please|por\s+favor|echo))?[\s.!?]*$", re.I))
            for what, lang, rx in (
    ("show", "en", r"what\s+(?:have\s+you|did\s+you|you(?:'ve|\s+have)|'?ve\s+you)\s+learn(?:ed|t)?(?:\s+(?:so\s+far|from\s+me))?|show\s+(?:me\s+)?what\s+you(?:'ve|\s+have)?\s+learn(?:ed|t)"),
    ("show", "es", r"¿?\s*qu[eé]\s+(?:has|h[aá]s)\s+aprendido(?:\s+(?:hasta\s+ahora|de\s+m[ií]))?|¿?\s*qu[eé]\s+aprendiste|(?:mu[eé]strame|ens[eé][nñ]ame|dime)\s+(?:lo\s+)?que\s+has\s+aprendido"),
    ("all", "en", r"forget\s+(?:everything|all)\s+(?:that\s+)?(?:you(?:'ve|\s+have)?\s+learn(?:ed|t))"),
    ("all", "es", r"(?:olvida|borra)\s+todo\s+lo\s+que\s+(?:has\s+aprendido|aprendiste)"),
    ("last", "en", r"forget\s+that(?:\s+one)?"),
    ("last", "es", r"olvida\s+(?:eso|esto|[eé]s[ae])"))]
_YES = re.compile(r"^\W*(?:yes|yeah|yep|yes\s+please|yes,?\s+(?:do\s+it|forget\s+(?:it|everything))|do\s+it|s[ií]|s[ií],?\s+(?:por\s+favor|hazlo|b[oó]rralo|olv[ií]dalo)|claro|hazlo)\W*$", re.I)
_ACK = re.compile(r"^\W*(?:(?:oh|ah|uh|um|hm+|mhm|yeah|yep|yup|right|okay|ok|alright|all right|cool|nice|great|i see|sure|vale|ya|bueno|s[ií]|ajá)\W*){1,3}$", re.I)
_ASKS = re.compile(r"\?|^\W*(?:what|why|how|when|where|who|which|is|are|do|does|did|can|could|will|would|have|has|qu[eé]|c[oó]mo|cu[aá]nto|por qu[eé])\b", re.I)
_NO = re.compile(r"^\W*(?:no|nope|no\s+(?:thanks|thank\s+you|gracias)|don'?t|cancel|stop|never\s*mind|cancela|d[eé]jalo|para)\W*$", re.I)


def about_learning(text: str) -> tuple[str, str] | None:
    """("show" | "all" | "last", "en" | "es") for a request about what Echo learned."""
    s = " ".join((text or "").replace("\u2019", "'").split())
    return next(((what, lang) for what, lang, rx in _LEARNED if rx.match(s)), None) if len(s) <= 80 else None


def learned_reply(ways: list[str], apps: list[str], lang: str) -> str:
    es = lang == "es"
    if not ways and not apps:
        return "Todavía nada." if es else "Nothing yet."
    said = []
    if ways:
        names = "; ".join(w[:70].rstrip(" .") for w in ways[:3]) + (("; y más" if es else "; and more") if len(ways) > 3 else "")
        n = len(ways)
        said.append((f"Sé repetir {n} {'tarea' if n == 1 else 'tareas'}: " if es else f"I can repeat {n} {'task' if n == 1 else 'tasks'}: ") + names + ".")
    if apps:
        names = ", ".join(apps[:6]) + ((" y más" if es else " and more") if len(apps) > 6 else "")
        said.append(("Tengo pistas de tareas anteriores para: " if es else "I have hints from earlier tasks for: ") + names + ".")
    said.append("Para borrarlo, di: olvida todo lo que has aprendido." if es else "To clear it, say: forget everything you learned.")
    return " ".join(said)


# Teaching requests: open the place AND point at the thing, so never an instant open.
_SHOW_ME = re.compile(
    r"\b(?:show\s+me|where\s+(?:is|are|do|can|to)|point\s+(?:at|to)|how\s+(?:do|can|would)\s+i|teach\s+me|"
    r"guide\s+me|walk\s+me|mu[eé]strame|d[oó]nde\s+(?:est[aá]|se)|c[oó]mo\s+(?:se|puedo))\b",
    re.I,
)


def classify_self_control(text: str) -> str | None:
    """Route voice/text requests about Echo itself BEFORE the planner so Echo
    controls its own UI/voice/Live state without touching any user application."""
    import re as _re

    s = " ".join((text or "").strip().split())
    if not s or len(s) > 80:
        return None
    for action, pat in _SELF_CTRL_PATTERNS:
        if _re.fullmatch(pat, s, _re.I):
            return action
    return None


def _short_done_reply(summary: str, goal: str = "") -> str:
    """Short spoken/shown completion: 'Done.' for actions (no URLs/long recaps),
    short direct answer when the user asked a question."""
    import re as _re

    s = _re.sub(r"https?://\S+", "", (summary or "")).strip()
    s = _re.sub(r"\s{2,}", " ", s).strip(" .,:;-")
    if not s or s.lower() in ("done", "completed", "finished", "ok"):
        return "Done."
    if _re.search(r"\?|\b(?:what|who|where|when|why|how|which|tell\s+me|read\s+me|explain|summarize|convert)\b", goal or "", _re.I):
        return s[:220]
    # What was left out or not found is news: "Moved three files, but Budget.xlsx is open in Excel" is no "Done." (2026-12-23).
    if _re.search(r"\b(?:not|no|only|except|but|without|missing|already|cannot|instead|however|skipped|left out)\b|n['\u2019]t\b", s, _re.I):
        return s[:300]
    if len(s) > 48 or _re.match(r"^(?:opened|navigated|clicked|typed|scrolled|created|saved|switched|set|went)\b", s, _re.I):
        return "Done."
    return s[:120]


class Vad:
    """Energy voice-activity detection: an utterance is speech above an
    adaptive noise floor, ended by END_MS of quiet, with PRE_MS of pre-roll."""

    # Echo (user, 2026-12-21: a quiet first request or a short "continue" got
    # no reply): MIN_MS 350 -> 250 and a lower start bar (700 -> 450), and once
    # speech started a quieter bar keeps a soft last syllable in it.
    END_MS, PRE_MS, MIN_MS, MAX_MS = 600, 300, 250, 30_000
    START_RMS, KEEP_RMS = 450.0, 300.0
    # Echo (BRIEF-13/20 #8): after this much quiet, what was said so far is
    # transcribed at once (adapted from RealtimeSTT early silence preview);
    # the early transcript also tunes `end_ms` (360 ms complete vs 850 ms hold).
    EARLY_MS = 180
    # Echo (BRIEF-15): rolling partial snapshots during longer continuous speech.
    PARTIAL_START_MS = 700
    PARTIAL_STEP_MS = 400

    def __init__(self):
        self.floor = 300.0
        self.speech = bytearray()
        self.pre = bytearray()
        self.voiced_ms = 0.0
        self.quiet_ms = 0.0
        self.end_ms = float(self.END_MS)
        self.last_partial_voiced_ms = 0.0
        self.active = False

    @staticmethod
    def rms(pcm: bytes) -> float:
        import array
        import math

        a = array.array("h")
        a.frombytes(pcm[: len(pcm) // 2 * 2])
        return math.sqrt(sum(v * v for v in a) / len(a)) if a else 0.0

    def feed(self, pcm: bytes, rate: int) -> bytes | None:
        ms = len(pcm) / 2 / rate * 1000
        level = self.rms(pcm)
        bar = max(self.START_RMS, self.floor * 2.5) if not self.active else max(self.KEEP_RMS, self.floor * 1.8)
        loud = level > bar
        if level <= max(self.START_RMS, self.floor * 2.5):
            self.floor = 0.95 * self.floor + 0.05 * level
        if not self.active:
            self.pre += pcm
            keep = int(rate * 2 * self.PRE_MS / 1000)
            del self.pre[: max(0, len(self.pre) - keep)]
            if loud:
                self.active, self.speech, self.voiced_ms, self.quiet_ms = True, bytearray(self.pre), ms, 0.0
                self.end_ms = float(self.END_MS)
                self.last_partial_voiced_ms = 0.0
            return None
        self.speech += pcm
        if loud:
            self.voiced_ms += ms
            self.quiet_ms = 0.0
            self.end_ms = float(self.END_MS)
        else:
            self.quiet_ms += ms
        total = len(self.speech) / 2 / rate * 1000
        if self.quiet_ms >= self.end_ms or total >= self.MAX_MS:
            self.active = False
            self.end_ms = float(self.END_MS)
            self.pre = bytearray()
            out, self.speech = bytes(self.speech), bytearray()
            return out if self.voiced_ms >= self.MIN_MS else None
        return None


STT_START_S = 45.0  # the speech service may be starting: it is only there while somebody talks to Echo
STT_MAX_S = 60  # the longest recording that stt_server.py takes


async def http_stt(pcm: bytes, rate: int, url: str = "") -> str:
    """Transcribe on this PC (local-ai/stt_server.py, Parakeet v3 on the CPU). The recording waits while the service
    starts: first until its port is there, then until its model is loaded."""
    import os

    import httpx

    url = url or os.environ.get("ECHO_STT_URL", "http://127.0.0.1:8793")
    until = time.monotonic() + STT_START_S
    async with httpx.AsyncClient(timeout=httpx.Timeout(STT_START_S, connect=5), trust_env=False) as c:
        while True:
            try:
                r = await c.post(f"{url}/transcribe", params={"rate": rate}, content=pcm)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if time.monotonic() >= until:
                    raise
                await asyncio.sleep(0.25)
        r.raise_for_status()
        return r.json().get("text", "")


async def http_tts(text: str, url: str = ""):
    """Speak on this PC (local-ai/stt_server.py /speak): PCM16 24 kHz as it is made, nothing where there is no voice."""
    import os

    import httpx

    url = url or os.environ.get("ECHO_STT_URL", "http://127.0.0.1:8793")
    async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
        async with c.stream("POST", f"{url}/speak", content=text.encode("utf-8")[:4000]) as r:
            r.raise_for_status()
            async for pcm in r.aiter_bytes(9600):  # 200 ms
                yield pcm


async def _whole(pcm: bytes):
    yield pcm


class LocalLiveBackend:
    max_fps = 2.0
    audio_rate = 16_000
    prefers_crops = False
    streams_frames = False

    # Echo: a question in a reply while working does not stop the task.
    keeps_working_on_questions = True

    def __init__(self, model: str = "owl", stt=None, tts=None, interpreter=None, *, early_start: bool = True):
        self.model = model or "owl"
        # The Live agent (set by it): hold(), steer(), stop_task(),
        # open_confirm(), voice_confirm(), recent_steps().
        self.host = None
        # async (heard, state, confirm_open, question_open) -> voice move;
        # None: every utterance is a new request (the old behaviour).
        self.interpreter = interpreter
        self.pause_stt = True
        self._muted = False
        self.early_start = early_start
        self._busy = False
        self._question = ""
        self._question_t = 0.0
        self.name = f"local:{self.model}"
        self.stt = stt  # async (pcm16 bytes, rate) -> str | None, or None
        self.tts = tts  # async (text) -> PCM16 24 kHz, whole or in parts, or None
        self._voices: list[asyncio.Task] = []  # what is being said, then what waits for it
        self._q: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self._ids = itertools.count(1)
        self._goal = ""
        self._shown_goal = ""  # what recent.py keeps instead of the next request
        self._tries = 0
        self._phase: dict[str, str] = {}  # call id -> "operate" | "done"
        self.vad = Vad()
        self._early: asyncio.Task | None = None  # speech-to-text started in the pause
        self._partial_task: asyncio.Task | None = None  # rolling partial STT during long speech
        self._clauses = ClauseTracker()
        self._spec_gen: int = -1
        self._spec_clause: str = ""
        self._spec_mode: str = ""
        self._spec_call_id: str = ""
        self._spec_done: bool = False
        self._spec_ok: bool = False
        self._spec_summary: str = ""
        self._spec_extending: bool = False
        self._spec_done_ev: asyncio.Event | None = None
        self._finalizing_gen: int = -1
        self._last_voiced_t: float | None = None
        self._final_task: asyncio.Task | None = None
        # Eve's branch: words heard during a task whose meaning a slow model has not told yet.
        self._unclear: list[tuple[str, bool]] = []
        self._asking: asyncio.Task | None = None
        self._goes_on = False
        self._held: bytearray | None = None  # push to talk: what was said since the key went down (16 kHz)
        self._held_task: asyncio.Task | None = None
        self._deaf_t = -1e9  # when Echo last said that it could not transcribe
        self._closed = False
        self._forget_asked: tuple[float, str] | None = None  # (when, language): "Forget everything?" waits for yes or no

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        if not any(getattr(t, "name", "") == "operate" for t in tools):
            raise RuntimeError("Local Live needs a local operator: set operator = \"owl:http://127.0.0.1:8081/v1\"")

    def reconnects(self) -> int:
        return 0

    def idle_s(self) -> float:
        return 0.0

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        return True  # the operator reads the newest frame itself

    def _clear_spec(self) -> None:
        if self._partial_task is not None and not self._partial_task.done():
            self._partial_task.cancel()
        self._partial_task = None
        self._spec_gen = -1
        self._spec_clause = ""
        self._spec_mode = ""
        self._spec_call_id = ""
        self._spec_done = False
        self._spec_ok = False
        self._spec_summary = ""
        self._spec_extending = False
        self._spec_done_ev = None

    def discard_partial(self) -> None:
        """A hard stop invalidates this recording, including late STT results."""
        self._phase.pop(self._spec_call_id, None)
        self._clear_spec()
        self._clauses.reset()
        self._busy = False
        if self._early:
            self._early.cancel()
            self._early = None
        self._held = None
        self.hush()
        if self._held_task is not None and self._held_task is not asyncio.current_task():
            self._held_task.cancel()
        self.vad = Vad()

    def talk_key(self, on: bool, drop: bool = False) -> None:
        """Push to talk. The words are one request from the key going down to it going up, however long the pauses in
        between, so they do not go through the pause detection of Live. `drop`: it was no request after all."""
        if on:
            self.for_echo = True
            self.hush()
            self._held = bytearray()
            if self._busy and self.host is not None:
                self.host.hold(True)
            return
        pcm, self._held = self._held, None
        if pcm is None:
            return
        if drop:
            if self.host is not None:
                self.host.hold(False)
            return
        self._held_task = asyncio.create_task(self._heard_key(bytes(pcm), self._held_task))

    def hear_held(self, pcm: bytes, rate: int) -> bool:
        """Audio while the key is down. False: it is not."""
        if self._held is None:
            return False
        had = len(self._held) // (self.audio_rate * 2 * 5)
        self._held += resample_pcm16(pcm, rate, self.audio_rate)
        del self._held[self.audio_rate * 2 * STT_MAX_S:]
        if self._busy and self.host is not None and len(self._held) // (self.audio_rate * 2 * 5) > had:
            self.host.hold(True)  # a hold ends by itself after 10 s
        return True

    async def _heard_key(self, pcm: bytes, before: asyncio.Task | None) -> None:
        if before is not None and not before.done():
            await asyncio.wait({before})  # what was said first is done first
        if heard_speech(pcm, self.audio_rate):
            await self._heard(pcm, self.audio_rate)
            return
        steplog.say("push to talk: the recording was silent")
        if self.host is not None:
            self.host.hold(False)
        await self._say("I heard nothing. Is the right microphone on?", done=not self._busy, failed=True)

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        """Mic PCM16 at audio_rate: cut into utterances by energy, each one
        transcribed on this PC (local-ai/stt_server.py) and run as a request."""
        if self.stt is None or not pcm:
            return
        was = self.vad.active
        floor = self.vad.floor
        utterance = self.vad.feed(pcm, rate)
        if self.vad.active and self.vad.quiet_ms == 0.0:
            clock = getattr(getattr(self.host, "s", None), "clock", None)
            if clock is not None:
                self._last_voiced_t = clock.now()
        if self.vad.active and not was:
            self.hush()
            self._clauses.reset()
            if self._final_task and not self._final_task.done():
                self._final_task.cancel()
            if self._spec_gen >= 0 or self._spec_extending:
                await self._cancel_speculative()
            self._finalizing_gen = -1
            self._clear_spec()
            if self._busy and self.host is not None:
                self.host.hold(True)  # speech started: no new action until we know what it means
            elif self.host is not None and hasattr(self.host, "local_speech_started"):
                self.host.local_speech_started()
        elif was and not self.vad.active and not utterance and self.host is not None:
            self.host.hold(False)  # too short to be speech
        if self.pause_stt:
            self._early_step(pcm, rate, floor, was, utterance)
        if utterance:
            gen = self._clauses.generation
            self._finalizing_gen = gen
            early, self._early = self._early, None
            if self._partial_task is not None and not self._partial_task.done():
                self._partial_task.cancel()
            self._partial_task = None
            speech_end_t = self._last_voiced_t
            self._final_task = asyncio.create_task(
                self._heard(utterance, rate, early, gen=gen, speech_end_t=speech_end_t)
            )

    def _early_step(self, pcm: bytes, rate: int, floor: float, was: bool, utterance) -> None:
        """Echo: start transcribing in the pause before the utterance ends;
        any sound after it (even a quiet last word) throws that run away.
        Echo (BRIEF-15): also dispatch complete stable clauses speculatively
        while the user is still speaking (reversible steps only)."""
        v = self.vad
        gen = self._clauses.generation
        if self._early is not None and Vad.rms(pcm) > max(450.0, floor * 2.0):
            if self.early_start and self._spec_gen != gen and not self._busy and not self.listening():
                # Keep the mid-sentence pause STT running as a partial so a
                # completed clause can trigger speculative early-start even
                # when speech resumes before STT returns, while clearing
                # self._early so _heard() never reuses the truncated text.
                if self._partial_task is not None and not self._partial_task.done():
                    self._partial_task.cancel()
                self._partial_task = self._early
            else:
                self._early.cancel()
            self._early = None
        if (v.active and self._early is None and v.quiet_ms >= Vad.EARLY_MS
                and v.voiced_ms >= Vad.MIN_MS and self.stt is not None):
            self._early = asyncio.get_running_loop().create_task(
                self._transcribe_early(bytes(v.speech), rate, gen, paused=True)
            )
        if (
            self.early_start
            and v.active
            and not self._busy
            and not self.listening()
            and self._spec_gen != gen
            and self._early is None
            and (self._partial_task is None or self._partial_task.done())
            and v.voiced_ms >= Vad.PARTIAL_START_MS
            and v.voiced_ms - v.last_partial_voiced_ms >= Vad.PARTIAL_STEP_MS
            and self.stt is not None
        ):
            v.last_partial_voiced_ms = v.voiced_ms
            self._partial_task = asyncio.get_running_loop().create_task(
                self._transcribe_early(bytes(v.speech), rate, gen, paused=False)
            )
        if was and not v.active and not utterance:
            if self._early is not None:
                self._early.cancel()
                self._early = None
            if self._partial_task is not None and not self._partial_task.done():
                self._partial_task.cancel()
                self._partial_task = None

    async def _transcribe_early(self, pcm: bytes, rate: int, gen: int, *, paused: bool) -> str | None:
        try:
            text = await self.stt(pcm, rate)
        except Exception:
            return None  # retry on the complete utterance
        if (
            paused
            and text
            and self.vad.active
            and self.vad.quiet_ms > 0.0
            and gen == self._clauses.generation
            and gen != self._finalizing_gen
            and os.environ.get("ECHO_ADAPTIVE_EOT", "1") != "0"
        ):
            m_inst = _instant.match(text)
            is_fast = (
                _instant.instant_plan_lines(text) is not None
                or (
                    m_inst is not None
                    and (
                        m_inst.kind != "open"
                        or str(m_inst.text or "").lower().startswith(("ms-settings:", "http://", "https://"))
                    )
                )
            )
            self.vad.end_ms = float(
                adaptive_end_ms(text, voiced_ms=self.vad.voiced_ms, is_instant_or_workflow=is_fast)
            )
        if text and self.early_start and gen == self._clauses.generation and gen != self._finalizing_gen:
            await self._on_partial_text(text, paused=paused, gen=gen)
        return text

    async def _on_partial_text(self, text: str, *, paused: bool, gen: int) -> None:
        if (
            not self.early_start
            or self._closed
            or self._busy
            or self.listening()
            or gen != self._clauses.generation
            or gen == self._finalizing_gen
            or self._spec_gen == gen
        ):
            return
        from . import secrets

        # A partial must not change the process's stored credentials.
        cleaned = (text or "").strip()
        if secrets.contains_assignment(cleaned):
            return
        if self.free_only and not self._instant_reversible_lines(cleaned):
            self._read_screen_early(cleaned)
        clause = self._clauses.feed(cleaned, paused=paused)
        if not clause and self.free_only and (named := open_named(cleaned)):
            # The name may still grow ("Visual" ... "Studio Code"): only once a second look says the same, or more came after it.
            clause = named[0] if paused or self._named_before == named or len(cleaned) > len(named[0]) + 2 else ""
            self._named_before = named
        if not clause or (media.enabled() and media.parse(clause)):
            return  # the player and the volume wait for the whole sentence
        await self._start_speculative(clause, gen)

    async def _start_speculative(self, clause: str, gen: int) -> None:
        """Start planning or running a reversible instant clause while the user
        is still speaking; irreversible steps hold in LiveAgent until final."""
        if about_learning(clause) or self._forget_asked:
            return  # about Echo itself: the whole sentence decides
        prefix = self._instant_reversible_lines(clause)
        if self.free_only and not prefix:
            return
        if prefix:
            # Only the instant prefix ran. The rest still needs a planner,
            # even if the paused transcript already contained several clauses.
            lines, clause = prefix
        self._spec_gen = gen
        self._spec_clause = clause
        self._spec_done = False
        self._spec_ok = False
        self._spec_summary = ""
        self._spec_extending = False
        self._spec_done_ev = asyncio.Event()
        self._goal, self._tries, self._busy = clause, 0, True
        if self.host is not None and hasattr(self.host, "begin_speculative"):
            self.host.begin_speculative(clause, gen, managed=True)
        await self._q.put(LiveEvent("activity", active=True))
        await self._q.put(LiveEvent("transcript_in", text=clause, final=False))
        if prefix:
            self._spec_mode = "instant"
            self._spec_call_id = await self._call("act", {"lines": lines})
            return
        self._spec_mode = "operate"
        self._spec_call_id = await self._call("operate", {"goal": clause})

    _named_before: tuple[str, str] | None = None
    free_only = False  # Eve: while the user talks, only open, scroll and read the screen; nothing is planned
    read_early = None  # Eve: reads the screen in words on this PC (providers/eve.py)

    def _read_screen_early(self, clause: str) -> None:
        """A request has begun and the screen stays as it is: its description is started now instead of after the request."""
        from ..decide.local import imperative

        ring = getattr(getattr(self.host, "s", None), "ring", None)
        frame = ring.newest() if ring is not None else None
        if self.read_early is not None and frame is not None and (self.for_echo or imperative(clause)):
            self.read_early(frame)

    def _instant_reversible_lines(self, clause: str) -> tuple[list[str], str] | None:
        """Instant reversible prefix (open app/folder, scroll, safe nav key)."""
        if _SHOW_ME.search(clause):
            return None
        try:
            from .. import instant

            ring = getattr(getattr(self.host, "s", None), "ring", None)
            frame = ring.newest() if ring is not None else None
            if frame is None or "\n" in clause:
                return None
            st = getattr(self.host.s, "state", None) or {}
            app = st.get("front_program") or st.get("frontmost_app")
            hit = extract_instant_reversible(clause, app=app if isinstance(app, str) else None)
            if hit is None:
                named = open_named(clause) if self.free_only else None
                return ([f'open "{named[1]}"'], named[0]) if named and '"' not in named[1] else None
            intent, lead = hit
            if intent.kind not in ("press", "open", "scroll"):
                return None
            lines = list(instant.plan(intent, frame.width, frame.height, None))
            if intent.kind == "scroll" and len(lines) == 1:
                lines = InstantScroll(lines[0], self.host.s, frame)
            return (lines, lead) if lines else None
        except Exception:
            return None

    async def _heard(
        self,
        pcm: bytes,
        rate: int,
        early: asyncio.Task | None = None,
        *,
        gen: int | None = None,
        speech_end_t: float | None = None,
    ) -> None:
        try:
            text = None
            if early is not None:
                try:
                    text = await early
                except Exception:
                    text = None  # fall back to the whole utterance
            if text is None:
                text = await self.stt(pcm, rate)
            text = (text or "").strip()
        except Exception as exc:
            if self._closed or (gen is not None and gen != self._clauses.generation):
                return
            steplog.say(f"speech was not transcribed: {type(exc).__name__}")
            await self._cancel_speculative()
            if self.host is not None:
                self.host.hold(False)
            now = time.monotonic()
            if gen is None or now - self._deaf_t > 60:  # with Live on, talk nearby would bring it up again and again
                self._deaf_t = now
                await self._say("I could not turn your speech into text. Try again, or type it.", done=not self._busy, failed=True)
            await self._q.put(LiveEvent("error", text=f"local speech: {type(exc).__name__}"))
            return
        if self._closed or (gen is not None and gen != self._clauses.generation):
            return
        if self.host is not None and hasattr(self.host, "note_speech_end"):
            self.host.note_speech_end(speech_end_t)
        from . import secrets

        captured = secrets.capture(text)  # before the transcript goes anywhere
        if gen is not None and gen == self._spec_gen and self._spec_clause:
            if not (media.enabled() and media.parse(captured)):
                await self._reconcile_speculative(captured)
                return
            await self._cancel_speculative()  # it was only the first words of a volume or player request
        await self.understand(captured)

    async def _cancel_speculative(self, text: str = "", verdict: str = "cancelled") -> None:
        if self._spec_gen < 0 and not self._spec_extending:
            return
        self._phase.pop(self._spec_call_id, None)
        if self.host is not None and hasattr(self.host, "abandon_speculative"):
            await self.host.abandon_speculative(text, verdict)
        self._clear_spec()
        self._busy = False

    async def _reconcile_speculative(self, text: str) -> None:
        """Compare the final transcript against the speculative run: confirm
        (releasing held irreversible steps), extend, or abandon + roll back."""
        clause = self._spec_clause
        mode = self._spec_mode
        done_ev = self._spec_done_ev
        verdict = final_confirms_partial(clause, text)
        if verdict in ("exact", "extends"):
            self._begin(text)
        if verdict == "exact":
            self._spec_gen = -1
            self._goal = text
            await self._q.put(LiveEvent("transcript_in", text=text, final=True))
            await self._q.put(LiveEvent("activity", active=False))
            if self.host is not None and hasattr(self.host, "confirm_speculative"):
                self.host.confirm_speculative(text, "exact")
            if self._spec_done:
                ok, summary = self._spec_ok, self._spec_summary
                self._clear_spec()
                if mode == "instant" and ok:
                    await self._say("Done.")
                elif mode == "instant" and not self.free_only:
                    await self._say("I couldn't confirm the first action.", failed=True)
                elif mode == "operate" and ok:
                    self._summary = summary if summary and summary != "Done" else ""
                    await self._call("done", {"summary": self._summary or text})
                else:
                    await self._call("operate", {"goal": text})
            return

        if verdict == "extends":
            self._spec_gen = -1
            self._goal = text
            self._spec_extending = True
            await self._q.put(LiveEvent("transcript_in", text=text, final=True))
            await self._q.put(LiveEvent("activity", active=False))
            spec = self.host.confirm_speculative(text, "extends") if (self.host is not None and hasattr(self.host, "confirm_speculative")) else None
            if mode == "instant":
                if done_ev is not None and not self._spec_done:
                    try:
                        async with asyncio.timeout(3.0):
                            await done_ev.wait()
                    except TimeoutError:
                        await self._cancel_speculative()
                        if self.free_only:
                            await self._new_request(text)  # what was started early is no reason to give up
                            return
                        await self._say("I couldn't confirm the first action.", failed=True)
                        return
                if not self._spec_ok:
                    self._clear_spec()
                    if self.free_only:
                        await self._call("operate", {"goal": text})
                        return
                    await self._say("I couldn't confirm the first action.", failed=True)
                    return
                ran = "; ".join(spec.ran_lines) if (spec and spec.ran_lines) else clause
                self._clear_spec()
                await self._call("operate", {"goal": f"{text}\n(Already done while listening: {ran}. Continue with the rest.)"})
                return
            if self._spec_done:
                ran = "; ".join(spec.ran_lines) if spec else ""
                self._clear_spec()
                hint = f"\n(Already done while listening: {ran}. Continue with the rest.)" if ran else ""
                await self._call("operate", {"goal": text + hint})
            else:
                self._spec_extending = False
                if self.host is not None and hasattr(self.host, "extend_goal"):
                    self.host.extend_goal(text)
                elif self.host is not None and hasattr(self.host, "steer"):
                    self.host.steer(f"Full request: {text}")
            return

        # Invalidate the queued tool before announcing a fresh request.
        await self._cancel_speculative(text, verdict)
        if verdict == "cancelled":
            await self._q.put(LiveEvent("user_said", text=text))
            await self._q.put(LiveEvent("activity", active=False))
            await self._say("Okay, cancelled.")
            return
        await self._new_request(text)

    def listening(self) -> bool:
        """Busy, or waiting for an answer: words go through voice.py."""
        confirm = self.host.open_confirm() if self.host is not None else None
        return self.interpreter is not None and self.host is not None and bool(self._busy or confirm or self._question)

    async def typed(self, text: str) -> None:
        await self.understand(text, meant=True)

    async def understand(self, text: str, *, meant: bool | None = None) -> None:
        """What the user said or typed: a new request when Echo is idle,
        otherwise what they meant (voice.py). `meant`: typed, or said while holding the key, so it is for Echo."""
        meant = self.for_echo if meant is None else meant
        from ..audio.utterance import is_stop
        from .agent import is_cancel_phrase, is_resume_phrase

        if self._forget_asked and (_YES.match(text) or _NO.match(text)):  # before "no" is taken for noise or for a stop
            await self._q.put(LiveEvent("user_said", text=text))
            if self.host is not None:
                self.host.hold(False)
            if await self._answer_forget(text):
                return
        if self._question and self._question_t and time.monotonic() - self._question_t > QUESTION_S:
            self._question = ""  # nobody answered: later talk is not the answer
        if not re.search(r"\w", text):  # silence or a cough: never an answer, never a request
            if self.host is not None:
                self.host.hold(False)
            return
        # The player and the volume, before "stop"/"pause" are read as being about a task. A running or
        # paused task goes on. With a question open the words are the answer (voice.py decides).
        if not self._question and not (self.host is not None and self.host.open_confirm()):
            paused = getattr(self.host, "active_paused_task", None)
            if await self._media(text, task=self._busy or bool(paused and paused() is not None), heard=True):
                return
        if self.host is not None and hasattr(self.host, "active_paused_task") and self.host.active_paused_task() is not None:
            if is_resume_phrase(text):
                await self._q.put(LiveEvent("user_said", text=text))
                await self.host.resume_paused("voice")
                return
            if is_cancel_phrase(text) or is_stop(text):
                await self._q.put(LiveEvent("user_said", text=text))
                self.host.clear_paused(notify=True)
                await self._say("Okay, stopped.")
                return
            if _ACK.match(text):  # "yeah", said while a task waits, is no new request: the task stays paused
                self.host.hold(False)
                return
            # A brand-new spoken request supersedes the paused task.
            if len(text.strip(" .!?,")) >= 3 and text.lower().strip(" .!") not in NOISE:
                self.host.clear_paused()
        confirm = self.host.open_confirm() if self.host is not None else None
        listening = bool(confirm or self._question)
        if not listening and not self._busy and is_stop(text):
            # "Stop" with nothing running (or said to somebody else): there is nothing to do.
            # 2026-12-21: "para, para, para..." reached the planner, which clicked a Stop button.
            if self.host is not None:
                self.host.hold(False)
            return
        if not listening and (len(text.strip(" .!?,")) < 3 or text.lower().strip(" .!") in NOISE):
            if self.host is not None:
                self.host.hold(False)
            return
        if self.interpreter is None or self.host is None or not (self._busy or listening):
            if self._stopped and is_resume_phrase(text) and time.monotonic() - self._stopped[1] < STOPPED_S:
                self._goes_on = True
                text = f"{self._stopped[0]}\n(The user stopped this and now says to go on. Go on from what is done already; do not do it again.)"
            await self._new_request(text)
            return
        await self._q.put(LiveEvent("user_said", text=text))
        slow_s = getattr(self.interpreter, "hold_max_s", None)
        if slow_s:
            # Eve's chat provider can take a minute: a plain "stop" never waits for it, and nothing
            # new happens on screen until the rest is understood.
            if is_cancel_phrase(text) or is_stop(text):
                await self._act_on({"do": "stop", "goal": "", "add": "", "say": ""}, text)
                return
            # Eve's branch: talk nearby must not stand in the way of a task, so it goes on meanwhile.
            self.host.hold(False)
            if self._question and not confirm and meant:
                await self._answer(text)
                return
            if self._busy and not confirm and _ACK.match(text):
                return
            self._unclear.append((text, meant))
            if self._asking is None or self._asking.done():
                self._asking = asyncio.create_task(self._make_out())
            return
        try:
            from . import voice

            recent = self.host.recent_steps()
            store = self._recent()
            earlier = store.hint() if store is not None else ""
            state = voice.state_text(self._goal, self._busy, self._question, confirm[1] if confirm else "", recent, earlier)
            move = await self.interpreter(text, state, bool(confirm), bool(self._question))
        except Exception as exc:
            await self._q.put(LiveEvent("error", text=f"voice: {type(exc).__name__}"))
            move = {"do": "new", "goal": text, "add": "", "say": ""}
        if move.get("do") == "continue" and not self._busy:
            # 2026-12-21: Echo asked "Want me to try opening it again?", the user said
            # "No, just look at the screen" and the model read it as "no" to a
            # confirmation that was not open: silently dropped. With nothing running,
            # real words are never thrown away: they answer the question or start a request.
            move = {"do": "answer" if self._question else "new", "goal": "" if self._question else text,
                    "add": "", "say": ""}
        await self._act_on(move, text)

    _stopped: tuple[str, float] | None = None  # (the request that "stop" ended, when): "go on" picks it up again
    for_echo = False  # the key for push to talk is held, or was for the words that come in now

    async def _make_out(self) -> None:
        """Eve's branch: asks the slow model what was meant, while the task goes on. What is said meanwhile goes into
        the next question together. Talk that is not for Echo, or that nobody could make out, changes nothing."""
        from . import voice

        while self._unclear and not self._closed:
            heard, meant = " / ".join(t for t, _ in self._unclear), any(m for _, m in self._unclear)
            self._unclear.clear()
            goal, question = self._goal, self._question
            confirm = self.host.open_confirm()
            store = self._recent()
            state = voice.state_text(goal, self._busy, question, confirm[1] if confirm else "", self.host.recent_steps(),
                                     store.hint() if store is not None else "", meant=meant,
                                     steps=getattr(self.host, "planned_steps", str)())
            try:
                move = await self.interpreter(heard, state, bool(confirm), bool(question))
            except Exception as exc:  # noqa: BLE001 - a limit, a timeout: the task goes on
                steplog.say(f"words during a task were not understood: {type(exc).__name__}")
                move = {"do": "continue", "goal": "", "add": "", "say": ""}
            if self._closed or goal != self._goal:
                continue  # another request runs by now
            now = self.host.open_confirm()
            if move.get("do") in ("approve", "deny") and (now or [None])[0] != (confirm or [None])[0]:
                continue  # a yes is only for the question that was open when it was said
            move = self._for_the_task(move, heard, meant, bool(confirm))
            steplog.say(f"words during a task: {move['do']}")
            if question and self._question == question and not self._busy and move["do"] in ("answer", "add", "new"):
                await self._answer(heard)
            elif move["do"] == "add" and not self._busy:
                # It was done before the words were understood: only what they add is left.
                self._goes_on = True
                await self._new_request(f"{goal}\n(That is done already. The user then added: {move['add']}. Do that now.)")
            else:
                await self._act_on(move, heard)

    def _for_the_task(self, move: dict, heard: str, meant: bool, confirming: bool) -> dict:
        """What the user adds is followed, not argued away. 2026-12-24: "a Notepad document is fine" was answered with "no
        document is needed", and the task ended without it."""
        from .agent import is_resume_phrase

        do = move.get("do", "continue")
        if do == "add":
            add = move.get("add") or ""
            return {**move, "add": heard if not add or add.lower() in heard.lower() else f"{heard} (that is: {add})"}
        statement = not is_resume_phrase(heard) and not _ACK.match(heard) and not _ASKS.search(heard)
        if statement and not confirming and (do == "reply" or do == "continue" and meant):
            return {"do": "add", "goal": "", "add": heard, "say": ""}
        return {"goal": "", "add": "", "say": "", **move, "do": do}

    async def _answer(self, heard: str) -> None:
        """The answer to Echo's question. The request stays word for word: a model that writes it anew loses parts of it."""
        question, self._question = self._question, ""
        if asks_for_secret(question):  # a password: what Echo remembers of this request leaves it out
            self._shown_goal = self._goal
        self._goes_on = True
        await self._new_request(f"{self._goal}\n(Echo asked: {question[:300]} The user answered: {heard}. "
                                "Do every part of the request; the answer only adds to it. "
                                "If the answer is a different request of its own, do only that one.)")

    async def _new_request(self, text: str) -> None:
        # The user wins: a new request stops the one still running. Cancel it
        # here, before the hold lets go, so its held lines never run.
        self._question, self._stopped = "", None
        if self.host is not None:  # an answer or an addition: what was found and done so far stays known
            self.host.keep_work = self._goes_on
        if self._busy and self.host is not None:
            steplog.say("request cancelled: a new request")
            self.host.stop_task()
        await self._q.put(LiveEvent("activity", active=True))
        await self._q.put(LiveEvent("transcript_in", text=text, final=True))
        await self._q.put(LiveEvent("activity", active=False))
        if self.host is not None:
            self.host.hold(False)
        await self._start(text)

    async def _act_on(self, move: dict, heard: str) -> None:
        """Echo: carry out what the user meant (voice.py)."""
        host, do = self.host, move.get("do", "continue")
        if do == "new":
            await self._new_request(move["goal"])
            return
        if do == "answer":
            private = asks_for_secret(self._question)
            self._question = ""
            self._goes_on = True
            goal = move["goal"] or f"{self._goal}\n(The user answered: {heard})"
            if private:  # a password: what Echo remembers of this request leaves it out
                self._shown_goal = self._goal
            await self._new_request(goal)
            return
        if do == "stop":
            steplog.say("request cancelled: the user said stop")
            host.stop_task()
            host.hold(False)
            self._busy, self._stopped = False, (self._goal, time.monotonic())
            self._end("", finished=False)
            await self._say(move.get("say") or "Okay, stopped.", done=False)
            return
        if do in ("approve", "deny"):
            host.voice_confirm(do == "approve")
        if move.get("add") and do in ("add", "approve"):
            if move.get("fits"):
                host.steer(move["add"], True)
            else:
                host.steer(move["add"])
        host.hold(False)
        if move.get("say") and do != "continue":
            await self._say(move["say"], done=False)

    async def send_text(self, text: str) -> None:
        # Echo's own notes and nudges ("[Echo] ...", "[Freefall note] ...")
        # are for a chatting model; the local loop finishes or fails by itself.
        if text.lstrip().startswith("["):
            return
        await self._start(text.split("\n[")[0].strip())

    def _recent(self):
        """The session's earlier requests (recent.py), None without a session."""
        return getattr(getattr(self.host, "s", None), "recent", None)

    def _begin(self, goal: str) -> None:
        shown, self._shown_goal = self._shown_goal or goal, ""
        self._summary = ""
        if (recent := self._recent()) is not None:
            recent.begin(shown)
            self.host.request_started()
            if self._goes_on:  # an answer or an addition: the same work, in the windows it already has
                self.host.front_fresh = False
        self._goes_on = False

    def _end(self, result: str, finished: bool = True) -> None:
        if (recent := self._recent()) is not None:
            recent.end(result, finished=finished, **self.host.request_end())

    def _drop(self) -> None:
        if (recent := self._recent()) is not None:
            recent.drop()

    async def _start(self, goal: str) -> None:
        if not goal:
            return
        if await self._answer_forget(goal):
            return
        if (about := about_learning(goal)) is not None and hasattr(self.host, "learned"):
            await self._about_learning(*about)
            return
        self_action = classify_self_control(goal)
        if self_action is not None:
            await self._handle_self_control(self_action)
            return
        if await self._media(goal):
            return
        if getattr(self.host, "last_replay", None) is not None:
            self.host.last_replay = None  # "forget that" is about the task just done
        self._begin(goal)
        self._goal, self._tries, self._busy = goal, 0, True
        lines = self._instant_lines(goal) or await self._named_clicks(goal)
        if lines:
            # Echo (BRIEF-13): "scroll down", "press escape", "open Spotify" run
            # at once through act (same gates), without the cloud planner.
            await self._call("act", {"lines": lines})
            return
        await self._call("operate", {"goal": goal})

    async def _media(self, text: str, *, task: bool = False, heard: bool = False) -> bool:
        """ "pause the music", "volume to 30": done at once (media.py). False: the normal way."""
        if not media.enabled():
            return False
        state = getattr(getattr(self.host, "s", None), "state", None) or {}
        cmd = media.for_words(text, f"{state.get('front_program') or ''} {state.get('front_title') or ''}")
        if cmd is None or (task and cmd.bare):  # a bare "pause" during a task may mean the task
            return False
        try:
            reply = await asyncio.to_thread(media.run, cmd)
        except Exception:
            return False
        if reply is None:
            return False
        self._forget_asked = None  # "Forget everything?" was not answered: a later yes is not for it
        if heard:
            if task:
                await self._q.put(LiveEvent("user_said", text=text))
            else:
                await self._q.put(LiveEvent("activity", active=True))
                await self._q.put(LiveEvent("transcript_in", text=text, final=True))
                await self._q.put(LiveEvent("activity", active=False))
            if self.host is not None:
                self.host.hold(False)
        else:
            task = False
        if not task:
            self._busy = False
        await self._say(reply, done=not task)
        return True

    async def _about_learning(self, what: str, lang: str) -> None:
        """What Echo learned: say it, or forget it. No planner, nothing leaves the PC."""
        es, host = lang == "es", self.host
        if what == "show":
            await self._say(learned_reply(*await asyncio.to_thread(host.learned), lang))
        elif what == "all":
            if not host.workflows.path.exists() and not host.skills.path.exists():  # a damaged file is emptied too
                await self._say(learned_reply([], [], lang))
                return
            self._forget_asked = (time.monotonic(), lang)
            await self._say("¿Olvido todo lo que he aprendido de tus tareas? ¿Sí o no?" if es else "Forget everything I learned from your tasks? Yes or no?")
        else:
            done = await host.forget_last(self._goal)
            if (recent := self._recent()) is not None and recent.hint():  # Echo's memory of the last few requests goes too
                recent.clear()
                done = True if done is None else done
            await self._say(("No había nada que olvidar." if es else "There was nothing to forget.") if done is None else
                            ("Olvidado." if es else "Forgotten.") if done else ("No he podido borrarlo." if es else "I couldn't remove it."))

    async def _answer_forget(self, text: str) -> bool:
        """The answer to "Forget everything?". Only a plain yes empties it; other words are a request of their own."""
        asked, self._forget_asked = self._forget_asked, None
        if asked is None or time.monotonic() - asked[0] > QUESTION_S:
            return False
        es = asked[1] == "es"
        if _YES.match(text):
            ok = await self.host.forget_learned()
            await self._say(("Olvidado." if es else "Forgotten.") if ok else ("No he podido borrarlo todo." if es else "I couldn't clear all of it."))
            return True
        if _NO.match(text):
            await self._say("Vale, no borro nada." if es else "Okay, I kept it.")
            return True
        return False

    async def _named_clicks(self, goal: str) -> list[str] | None:
        """ "click Export" with Export in front of the user: Windows lists it by name, so nobody has
        to think about it. Only an exact name that is there once; anything else is the planner's."""
        from .. import instant

        names = instant.click_names(goal)
        query = getattr(getattr(self.host, "resolver", None), "ax_query", None)
        if not names or query is None or _SHOW_ME.search(goal):
            return None
        try:
            async with asyncio.timeout(0.7):
                cands = await query() or []
        except Exception:
            return None
        hits = {}
        for c in cands:
            title = str(c.get("title") or c.get("label") or "")
            if c.get("enabled") is not False and c.get("role") not in ("text", "field", "window", "group") and instant.same_name(title, names[0]):
                hits[(c.get("x"), c.get("y"))] = title
        if len(hits) != 1:
            return None
        title = next(iter(hits.values()))
        return InstantPlan([f'click @"{n}"' for n in ([title] if '"' not in title else [names[0]]) + names[1:]])

    def _instant_lines(self, goal: str) -> list[str] | None:
        if _SHOW_ME.search(goal):
            return None  # "show me where X is": the planner points at it (note.show)
        try:
            from .. import instant

            ring = getattr(getattr(self.host, "s", None), "ring", None)
            frame = ring.newest() if ring is not None else None
            if frame is None or "\n" in goal:
                return None
            st = getattr(self.host.s, "state", None) or {}
            app = st.get("front_program") or st.get("frontmost_app")
            target_app = getattr(self.host.s, "target_app", None)
            allow_web = (not target_app) or instant.is_browser(target_app)
            intent = instant.match(
                goal,
                app=app if isinstance(app, str) else None,
                web_search=allow_web,
            )
            if intent is not None and intent.kind in ("press", "open", "scroll"):
                lines = list(instant.plan(intent, frame.width, frame.height, None))
                if intent.kind == "scroll" and len(lines) == 1:
                    return InstantScroll(lines[0], self.host.s, frame)
                return lines or None
            if not target_app:
                plan_lines = instant.instant_plan_lines(goal, web_search=allow_web)
                if plan_lines:
                    return InstantPlan(plan_lines)
            return None
        except Exception:
            return None

    def pending_call(self, call_id: str) -> bool:
        return call_id in self._phase

    async def _call(self, name: str, args: dict) -> str:
        cid = f"local_{next(self._ids)}"
        self._phase[cid] = name
        await self._q.put(LiveEvent("tool_call", call_id=cid, name=name, args=args))
        return cid

    async def _handle_self_control(self, action: str) -> None:
        """Handle requests about Echo itself without touching any user app or calling the planner."""
        self._busy = False
        s = getattr(self.host, "s", None)
        if action == "mute_voice":
            self._set_muted(True)
            await self._q.put(LiveEvent("turn_complete"))
            return
        if action == "unmute_voice":
            self._set_muted(False)
            await self._say("Voice is back on.")
            return
        if action == "forget":
            if (recent := self._recent()) is not None:
                recent.clear()
            await self._say("I forgot your earlier requests.")
            return
        if action in ("clear_ui", "hide_bar"):
            if s is not None:
                try:
                    await s.emit("ink.draw", shape="note_hide", params={"id": "all"})
                    await s.label("Listening")
                except Exception:
                    pass
            if getattr(self.host, "_screen_notes", None):
                self.host._screen_notes.clear()
            if action == "clear_ui":
                await self._q.put(LiveEvent("transcript_out", text="Done."))  # else the request never ends
            await self._q.put(LiveEvent("turn_complete"))
            return
        if action == "update_echo":
            # The Echo app (bridge) checks GitHub and installs; nothing on screen to do here.
            await self._q.put(LiveEvent("turn_complete"))
            return
        if action in ("show_bar", "stop_live"):
            if s is not None:
                try:
                    await s.label("Listening")
                except Exception:
                    pass
            await self._q.put(LiveEvent("turn_complete"))
            return

    async def _say(self, text: str, done: bool = True, failed: bool = False) -> None:
        """Speak; done=False for a remark while the task goes on, failed=True when the request was not carried out."""
        if done:
            self._busy = False
            self._end(getattr(self, "_summary", "") if text == "Done." else text, finished=not failed)
        await self._q.put(LiveEvent("transcript_out", text=text))
        if (said := getattr(self.host, "said_on_screen", None)) is not None:
            said(text)
        # The words are shown when the turn ends. Before the voice: it can take seconds, be missing or fail.
        await self._q.put(LiveEvent("turn_complete", active=not done and self._busy))  # active: only a remark, the work goes on
        # A bare "Done." is never spoken ("that's annoying", 2026-12-23): the check by the arrow is enough.
        bare = text.strip().rstrip(".!").lower() in ("done", "all done", "hecho", "listo")
        if self.tts is None or bare:
            return
        if why := self._silent():
            steplog.say(f"voice: silent, {why}")
        else:
            # On its own: a remark while Echo works must not hold up the work.
            self._voices = [v for v in self._voices if not v.done()]
            self._voices.append(asyncio.create_task(self._speak(text, self._voices[-1:])))

    def _silent(self) -> str:
        """Why nothing is said: the user asked for quiet ("be quiet", kept until "speak again" or until "Speak answers"
        is turned on), or nobody plays the voice."""
        s = getattr(self.host, "s", None)
        if getattr(self.host, "speak", True) is False:
            return "turned off"
        return "asked to be quiet" if self._muted or getattr(s, "voice_muted", False) is True else ""

    def _set_muted(self, on: bool) -> None:
        self._muted = on
        if (s := getattr(self.host, "s", None)) is not None:
            s.voice_muted = on  # a request by push to talk has a Live of its own, which ends soon after
        if on:
            self.hush()

    def working(self) -> bool:
        """Something was asked for or said that is not finished: a step runs, or words are still being understood."""
        return bool(self._busy and self._phase) or self._held is not None or any(
            t is not None and not t.done() for t in (self._asking, self._held_task, self._final_task))

    def set_speak(self, on: bool) -> None:
        if on:
            self._muted = False
        else:
            self.hush()

    def hush(self) -> None:
        """Say no more of what was being said."""
        if any(not voice.done() for voice in self._voices):
            steplog.say("voice: stopped")
        for voice in self._voices:
            voice.cancel()
        self._voices = []

    async def _speak(self, text: str, before: list[asyncio.Task]) -> None:
        if before:
            await asyncio.wait(before)
        said, size = self.tts(text), 0
        try:
            if not hasattr(said, "__aiter__"):
                said = _whole(await said)
            rest = b""
            async for pcm in said:
                if not size:
                    steplog.say("voice: started")
                size += len(pcm)
                rest += pcm
                whole = len(rest) - len(rest) % 2
                for i in range(0, whole, 9600):  # 200 ms chunks at 24 kHz
                    await self._q.put(LiveEvent("audio_out", audio=rest[i : min(i + 9600, whole)]))
                rest = rest[whole:]
            if not size:
                steplog.say("voice: silent, no voice for this language")
        except Exception as exc:
            steplog.say(f"voice: silent, {type(exc).__name__}")
            await self._q.put(LiveEvent("error", text=f"local voice: {type(exc).__name__}"))

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        if call_id not in self._phase:
            return  # superseded or duplicate reply
        phase = self._phase.pop(call_id)
        summary = str(result.get("summary") or result.get("error") or "").strip()
        if call_id and call_id == self._spec_call_id:
            self._spec_done = True
            self._spec_ok = bool(result.get("ok"))
            self._spec_summary = summary
            if self._spec_done_ev is not None:
                self._spec_done_ev.set()
            spec = getattr(self.host, "speculative", None)
            if (
                self._spec_extending
                or result.get("abandoned")
                or (spec is not None and not spec.is_final)
                or self._spec_gen >= 0
            ):
                return
            self._spec_call_id = ""
        if result.get("abandoned"):
            return
        if phase == "act":
            error = str(result.get("error") or "")
            if result.get("replan") and self._busy:
                # Stopped part way (e.g. a popup after an open): the planner looks
                # at the screen and finishes it. Never "Done." for lines that did not run.
                await self._call("operate", {"goal": self._goal})
                return
            if result.get("ok"):
                await self._say("Done.")
            elif error == "stopped by the user" or "denied" in error or not self._busy:
                self._busy = False  # stopped or refused: never start new work after that
            else:  # the planner takes it from here (not what it seemed)
                await self._call("operate", {"goal": self._goal})
            return
        if phase == "operate":
            from .owl_plan import NEEDS_KEY, NOT_FOR_ME, UPDATE_MARK

            if NOT_FOR_ME in summary:
                # Overheard talk: nothing to say or do (the Echo app hides the mark and rests).
                self._busy = False
                self._drop()
                await self._q.put(LiveEvent("transcript_out", text=NOT_FOR_ME))
                await self._q.put(LiveEvent("turn_complete"))
                return
            if NEEDS_KEY in summary:
                self._busy = False
                self._drop()
                await self._q.put(LiveEvent("transcript_out", text=NEEDS_KEY))
                await self._q.put(LiveEvent("turn_complete"))
                return
            if UPDATE_MARK in summary:
                # The planner decided the user meant Echo itself: the Echo app updates
                # (it watches for the mark); nothing to say or check on screen.
                self._busy = False
                self._drop()
                await self._q.put(LiveEvent("transcript_out", text=UPDATE_MARK))
                await self._q.put(LiveEvent("turn_complete"))
                return
            if result.get("ok") and result.get("answered"):
                await self._say(summary or "Done.")
                return
            if result.get("ok"):
                self._summary = summary if summary and summary != "Done" else ""
                await self._call("done", {"summary": self._summary or self._goal})
            elif summary.startswith("Needs you:"):
                self._question = summary.removeprefix("Needs you:").strip()
                self._question_t = time.monotonic()
                await self._say(self._question)
            elif result.get("error") == "stopped by the user":
                self._busy = False
                return
            elif result.get("planner_stop"):
                await self._say(summary, failed=True)
            elif self._tries < RETRIES and not summary.startswith("Impossible"):
                self._tries += 1
                await self._call("operate", {"goal": f"{self._goal}\n(Last try stopped: {summary[:160]}. Continue from the current screen.)"})
            else:
                await self._say(f"I couldn't finish that: {summary[:200].rstrip('.') or 'it did not work'}.", failed=True)
        elif phase == "done":
            if result.get("ok") and not result.get("unverified"):
                said = getattr(self, "_summary", "").strip()
                # Only talked (a greeting, a remark): the answer stays as it is. "Sorry you had such a long
                # day." was followed by "Done." (2026-12-23).
                await self._say("Done." if result.get("cards") else said if said and result.get("talk") else _short_done_reply(said, self._goal))
            elif result.get("ok"):
                await self._say(self._not_seen() or "I couldn't confirm whether it worked.", failed=True)
            elif self._tries < (POPUP_RETRIES if result.get("popup") else RETRIES):
                self._tries += 1
                prev = f" You previously reported: {self._summary[:160]}." if getattr(self, "_summary", "") else ""
                # What the check saw (a dialog still open, a missing file): the retry must know.
                why = f" {str(result['error'])[:520]}" if result.get("error") else ""
                await self._call(
                    "operate",
                    {
                        "goal": (
                            f"{self._goal}\n"
                            f"(The screen check did not confirm it is done yet.{prev}{why} "
                            "Check the current screen: if another window covers the target app/browser bring it "
                            "forward first, if a page is still loading wait, if the requested info is below the "
                            "fold scroll so it is visible, or finish what is missing before calling done.)"
                        )
                    },
                )
            else:
                await self._say(self._not_seen() or "I tried, but the screen does not show it done.", failed=True)

    def _not_seen(self) -> str:
        """What was done and found, when the check of the screen did not see it. 2026-12-23: ten seats were green and saved, and all
        the user heard was "I tried": not that one name on the list has no seat."""
        said = re.sub(r"^\s*(?:all )?done[.!:]?\s*", "", getattr(self, "_summary", "") or "", flags=re.I).strip()
        return f"{said.rstrip('.!')}. I couldn't confirm it on the screen, so please have a look." if len(said) >= 8 else ""

    async def events(self) -> AsyncIterator[LiveEvent]:
        while not self._closed:
            ev = await self._q.get()
            if ev.kind == "closed":
                return
            yield ev

    async def close(self) -> None:
        self._closed = True
        self.hush()
        if self._final_task and not self._final_task.done():
            self._final_task.cancel()
        if self._held_task is not None and self._held_task is not asyncio.current_task():
            self._held_task.cancel()
        if self._asking is not None and self._asking is not asyncio.current_task():
            self._asking.cancel()
        if self._early is not None and not self._early.done():
            self._early.cancel()
        self._early = None
        if self._partial_task is not None and not self._partial_task.done():
            self._partial_task.cancel()
        self._partial_task = None
        await self._q.put(LiveEvent("closed"))


def create(model: str, config, **kw) -> LocalLiveBackend:
    interpreter = None
    try:
        from ..providers import get_provider
        from ..providers.eve import for_kind
        from . import voice

        provider = get_provider(getattr(config, "provider", "") or "anthropic:claude-haiku-5-5", config)

        async def interpreter(heard, state, confirm_open, question_open):
            return await voice.interpret(for_kind(provider, "interpret"), heard, state, confirm_open, question_open)

        interpreter.hold_max_s = getattr(provider, "hold_max_s", None)
    except Exception:
        interpreter = None
    early_start = config is None or (
        getattr(config, "early_start", "auto") != "off" and getattr(config, "stt_early", "auto") != "off"
    )
    free_only = False
    if getattr(interpreter, "hold_max_s", None):
        free_only = True  # planning half a sentence would use up the user's chat limits
    backend = LocalLiveBackend(model, stt=http_stt, tts=http_tts, interpreter=interpreter, early_start=early_start)
    backend.free_only = free_only
    if free_only:
        backend.read_early = getattr(provider, "read_early", None)
    backend.pause_stt = getattr(config, "stt_early", "auto") != "off"
    return backend
