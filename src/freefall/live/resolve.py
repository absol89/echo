"""Resolve a spoken target ("the search field", "the second result") to a point.

Order, cheapest first:
1. the accessibility tree from the client (zero model cost, a few ms);
2. a grounding model on the newest frame (configurable: Gemini computer use,
   any vision model through a provider spec, or a local MLX/LM Studio server
   through `openai-compatible:` / `lmstudio:`).

The live model never sends raw coordinates it is unsure of: it names the
target and this module finds it.
"""

from __future__ import annotations

import httpx

import asyncio
from collections import OrderedDict
from difflib import SequenceMatcher
import hashlib
import logging
import math
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from ..capture.ring import FrameRing
from ..commands import POINTER, Command, parse_line
from ..elements import ElementStore, ElementTable
from ..providers.base import Message
from ..types import Frame
from . import bar, beside, nextup, stay, vision_ready
from .crop import covered, covering
from .mentions import mend, only_mentions, only_said, repeated
from .pending import same_patch
from .screen_stream import ClickPrewarm

log = logging.getLogger("freefall.live.resolve")

TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXSecureTextField"}
BUTTON_ROLES = {
    "AXButton",
    "AXMenuButton",
    "AXPopUpButton",
    "AXLink",
    "AXCheckBox",
    "AXRadioButton",
    "AXTab",
    "AXMenuItem",
}
ROLE_WORDS: dict[str, set[str]] = {
    "field": TEXT_ROLES,
    "box": TEXT_ROLES,
    "input": TEXT_ROLES,
    "textbox": TEXT_ROLES,
    "searchbox": TEXT_ROLES,
    "bar": TEXT_ROLES,
    "campo": TEXT_ROLES,
    "cuadro": TEXT_ROLES,
    "button": BUTTON_ROLES,
    "boton": BUTTON_ROLES,
    "link": {"AXLink"},
    "enlace": {"AXLink"},
    "checkbox": {"AXCheckBox"},
    "tab": {"AXTab", "AXRadioButton"},
    "pestana": {"AXTab", "AXRadioButton"},
    "menu": {"AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem"},
}
ORDINALS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "last": -1,
}
STOP = {
    "the",
    "a",
    "an",
    "on",
    "in",
    "of",
    "to",
    "at",
    "for",
    "please",
    "that",
    "this",
    "it",
    "one",
    "item",
    "element",
    "named",
    "called",
    "labeled",
    "with",
    "list",
    "page",
    "screen",
    "window",
    "click",
    "open",
    "press",
    "tap",
    # Spanish / European prepositions & articles so "Opciones de formato" never
    # matches "Más opciones de envío" via shared preposition "de".
    "de",
    "del",
    "la",
    "el",
    "lo",
    "las",
    "un",
    "una",
    "uno",
    "en",
    "por",
    "para",
    "con",
    "sin",
    "al",
    "su",
    "mi",
    "tu",
    "e",
    "y",
    "o",
    "le",
    "du",
    "de",
    "et",
    "der",
    "die",
    "da",
    "und",
    "mit",
    "von",
    "zu",
}
# Generic UI qualifier words (EN + ES) that must NEVER carry a partial match alone
# when the distinguishing words differ (e.g. "Opciones de formato" vs "Más opciones de envío",
# or "Formatting options" vs "More send options").
GENERIC_UI_WORDS = frozenset({
    "option",
    "opcione",
    "opcion",
    "more",
    "ma",
    "mas",
    "setting",
    "ajuste",
    "configuracion",
    "tool",
    "herramienta",
    "action",
    "accione",
    "accion",
    "show",
    "mostrar",
    "hide",
    "ocultar",
    "view",
    "vista",
    "other",
    "otro",
    "otra",
    "extra",
    "icon",
    "icono",
    "panel",
    "barra",
    "dialog",
    "dialogo",
    "control",
    "section",
    "seccion",
})
# Echo: the Windows client names element roles plainly (uia.rs role());
# the matcher speaks macOS AX roles, so Windows candidates are mapped first.
WINDOWS_ROLES = {
    "button": "AXButton",
    "field": "AXTextField",
    "password": "AXSecureTextField",
    "combobox": "AXComboBox",
    "link": "AXLink",
    "tab": "AXTab",
    "menuitem": "AXMenuItem",
    "cell": "AXCell",
    "row": "AXRow",
    "checkbox": "AXCheckBox",
    "radio": "AXRadioButton",
    "slider": "AXSlider",
    "text": "AXStaticText",
    "image": "AXImage",
    "document": "AXTextArea",
    "group": "AXGroup",
    "window": "AXWindow",
}


def mac_roles(candidates: list[dict]) -> list[dict]:
    """Candidates with Windows role names given their AX equivalents."""
    # The Windows role is kept as win_role: "document" (a web page) must stay
    # distinct from text areas for the in-page tie-break in match_ax (BRIEF-13).
    return [
        {**c, "role": WINDOWS_ROLES[c["role"]], "win_role": c["role"]}
        if isinstance(c.get("role"), str) and c["role"] in WINDOWS_ROLES else c
        for c in candidates
    ]


INTERACTIVE = (
    TEXT_ROLES | BUTTON_ROLES | {"AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle", "AXImage", "AXStaticText"}
)


def words(text: str) -> list[str]:
    # Fold Unicode diacritics (e.g. "Más opciones de envío" -> "mas opcione de envio")
    # so accented Spanish/European words are never split into fragments.
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", (text or "").lower())
        if unicodedata.category(ch) != "Mn"
    )
    out = []
    for w in re.findall(r"[a-z0-9]+", folded):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


@dataclass
class Found:
    x: int
    y: int
    label: str
    via: str  # "ax" | "grounder:<name>"
    ms: float
    score: float = 1.0
    role: str = ""
    source: Frame | None = None
    job_id: int = 0
    foreground: tuple = ()
    element: dict | None = None
    shows: str = ""  # an icon that Windows has no name for: what it shows, for the safety gate

    @property
    def frame_seq(self):
        return self.source.seq if self.source else None

    @property
    def window(self):
        return self.source.meta.get("window") if self.source else None

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "label": self.label, "via": self.via, "ms": round(self.ms, 1)}


# What the Windows client lists as the value of a switch, checkbox, tab or radio button.
STATES = frozenset({"on", "off", "partly on", "selected", "not selected"})


def candidate_text(c: dict) -> str:
    # A state is no name: "Office" matched every switch that was "off", "Notes" every tab "not selected".
    # Nor is a number in the id of a thing that has a name: "1" on a page pressed the window's own Minimize, "view_1" (2026-12-22).
    named = any(c.get(k) for k in ("title", "label", "placeholder"))
    own = str(c.get("id") or "")
    keys = ("title", "label", "placeholder", *(() if c.get("value") in STATES else ("value",)))
    return " ".join([*(str(c.get(k) or "") for k in keys), re.sub(r"\d+", " ", own) if named else own])


_BAR_WORDS = re.compile(r"\b(?:tabs?|address|toolbar|bookmarks?|extensions?|browser|chrome|edge|firefox|reload|refresh|window|profile|downloads?|back|forward|home)\b", re.I)
_NUMBERED = re.compile(r"([a-z_][\w-]*?)\d+", re.I)


def hidden_name(target: str, cands: list[dict]) -> bool:
    """A name from the page's code that is not there: "item-2" after a list with item-0 and item-1, which nobody wrote on the
    screen. The click model cannot see such a name and clicked anywhere (2026-12-22, twice)."""
    words = [w.strip("'\"") for w in target.split()[:2]]  # "item-2", "image 'item-2'"
    first = next((w for w in words if _NUMBERED.fullmatch(w)), "")
    m = _NUMBERED.fullmatch(first)
    if not m:
        return False
    ids = {str(c.get("id") or "").lower() for c in cands if not any(c.get(k) for k in ("title", "label", "placeholder"))}
    return first.lower() not in ids and any(n and n[1].lower() == m[1].lower() for n in map(_NUMBERED.fullmatch, ids))


_CODE_PATH = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){2,}")


def own_part(ident: str) -> str:
    """Programs made with Qt give a thing without a name its whole place in the code, "App.Main.dock.AudioMixer.muteButton".
    The list cut that off after the part they all share: three switches had one and the same name (OBS, 2026-12-23)."""
    return ident.rsplit(".", 1)[1] if _CODE_PATH.fullmatch(ident) else ident


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder") if c.get(k)), "") or own_part(str(c.get("id") or ""))
    return f"{c.get('role', '')} '{name}'".strip()


def _token_credit(w: str, cw: set[str]) -> float:
    if w.isdigit():  # "$50" is not "$502"
        return float(w in cw)
    if w in cw or any(x.startswith(w) or w.startswith(x) for x in cw if len(x) > 2):
        return 1.0
    if len(w) >= 4:
        for x in cw:
            if len(x) >= 4 and abs(len(x) - len(w)) <= 2 and SequenceMatcher(None, w, x).ratio() >= 0.86:
                return 0.85
    return 0.0


def score_candidate(target_words: list[str], roles: set[str] | None, c: dict) -> float:
    said = words(candidate_text(c))
    cw = set(said)
    if 0 < len(target_words) <= 3 and len(said) > 12 and c.get("role", "") in ("AXStaticText", "text", ""):
        return 0.0  # a word somewhere in a paragraph is no button: "Cheapest" clicked a note on prices (2026-12-22)
    if not target_words:
        s = 0.6 if roles else 0.0
    else:
        significant = [w for w in target_words if w not in GENERIC_UI_WORDS]
        if significant:
            sig_hit = sum(_token_credit(w, cw) for w in significant)
            # Never match solely on a shared generic word ("opciones", "options", "more")
            # when none of the distinguishing words match ("formato" vs "envio").
            if sig_hit <= 0.0:
                return 0.0
            # Require all distinguishing words on 2-word significant targets (e.g. "7-Zip"
            # must not match "Echo Zip Test"), or >=75% on 3+ significant words.
            min_sig_ratio = 0.75 if len(significant) >= 3 else 0.85
            if (sig_hit / len(significant)) < min_sig_ratio:
                return 0.0
        elif len(target_words) >= 2:
            # All words are generic qualifiers (e.g. "More tools" vs "More options"):
            # require every word to match so "More tools" never matches "More options".
            gen_hit = sum(_token_credit(w, cw) for w in target_words)
            if gen_hit < len(target_words) - 0.15:
                return 0.0
        hit = sum(_token_credit(w, cw) for w in target_words)
        s = hit / len(target_words)
    role = c.get("role", "")
    if roles:
        s = s + 0.3 if role in roles else s * 0.5
    if role == "AXStaticText":
        s *= 0.8
    elif role not in INTERACTIVE:
        s *= 0.6
    if c.get("w", 1) <= 0 or c.get("h", 1) <= 0:
        s = 0.0
    return min(s, 1.0)


_AS_LISTED = re.compile(r"""^([a-z]+)\s+(['"\u201c\u2018]?)(.+?)['"\u201d\u2019]?$""")


def as_listed(target: str, candidates: list[dict]) -> dict | None:
    """The one thing the list shows just so: "image 'send-forward'", "image send-forward". Looked for by sight instead, the
    arrow beside it was clicked (2026-12-22)."""
    m = _AS_LISTED.match(target.strip())
    if not m:
        return None
    name = " ".join(m[3].split()).lower()
    hits = [c for c in candidates if m[1] == (c.get("win_role") or c.get("role")) and c.get("w", 0) > 0
            and name == " ".join(str(next((c[k] for k in ("title", "label", "placeholder") if c.get(k)), "") or own_part(str(c.get("id") or ""))).split()).lower()]
    return hits[0] if len(hits) == 1 else None


def match_ax(target: str, candidates: list[dict], threshold: float = 0.5) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result")."""
    from .shapes import not_its_words

    candidates = [c for c in mend(candidates) if not only_mentions(c, target)]
    if (c := beside.pick(target, candidates)) is not None:
        return c, 1.0
    if (c := as_listed(target, candidates)) is not None:
        return c, 1.0
    if (c := nextup.only_control(target, candidates)) is not None:
        return c, 1.0
    candidates = [c for c in candidates if not not_its_words(target, c)]
    toks = words(target)
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    scored = [(score_candidate(content, roles, c), c) for c in candidates]
    scored = [(s, c) for s, c in scored if s > 0]
    if not scored:
        return None
    best = max(s for s, _ in scored)
    if best < threshold:
        return None
    if ordinal is None:
        # Equal matches: what sits in an open menu, popover, sheet or dialog
        # wins (it is on top; the one behind may be covered), then (Echo) one
        # inside a web page over the browser's own button of the same name
        # (Edge's toolbar "Sign in" opened a Windows PIN prompt instead of the
        # page's Sign in, 2026-12-17), then the higher.
        docs = [d for d in candidates
                if (d.get("role") in ("document", "AXWebArea") or d.get("win_role") == "document") and d.get("w", 0) > 0]

        def in_page(c: dict) -> bool:
            if c in docs:
                return False
            x, y = c.get("x", 0) + c.get("w", 0) / 2, c.get("y", 0) + c.get("h", 0) / 2
            return any(d["x"] <= x <= d["x"] + d["w"] and d["y"] <= y <= d["y"] + d.get("h", 0) for d in docs)

        full_want = " ".join(t for t in toks if t not in ORDINALS and t not in ROLE_WORDS)
        stripped_want = " ".join(content)

        letters = " ".join(target.split()).lower()

        def exact(c: dict) -> int:
            # "Send to" (full_want) strictly beats "Send" (stripped_want), and
            # "Password" beats "Manage your passwords".
            # The very same letters beat all: `words` drops a plural s, and a switch "Sounds"
            # beside a tab "Sound" was a tie the vision model lost (2026-12-22).
            # A thing known only by its id is listed by that id: a dot "(1,1)" lost to the same words in a sentence (2026-12-22).
            names = [c.get(k) for k in ("title", "label", "placeholder")]
            if any(" ".join(str(n or "").split()).lower() == letters for n in (names if any(names) else [c.get("id")])):
                return 3
            best_eq = 0
            for k in ("title", "label", "placeholder"):
                norm = " ".join(words(str(c.get(k) or "")))
                if not norm:
                    continue
                if full_want and norm == full_want:
                    return 2
                if stripped_want and norm == stripped_want:
                    best_eq = 1
            return best_eq

        significant = [w for w in content if w not in GENERIC_UI_WORDS]

        def all_significant(c: dict) -> bool:
            if not significant:
                return True
            cw = set(words(candidate_text(c)))
            return all(_token_credit(w, cw) >= 0.85 for w in significant)

        def rank(sc):
            s, c = sc
            in_overlay = bool(c.get("layer")) or bool(c.get("dialog")) or c.get("role") == "AXMenuItem"
            eq = exact(c)
            # A label's text and the control it names: the control.
            return max(0, eq - 1), all_significant(c), s, in_overlay, eq, in_page(c), c.get("role") in INTERACTIVE and c.get("role") != "AXStaticText"

        winner = max(scored, key=lambda sc: (*rank(sc), -sc[1].get("y", 0)))
        s, c = winner
        # saadkamal/opensky app/controls/map.js: don't guess between duplicate
        # Windows targets. Preserve menu/page priority and explicit ordinals.
        # Collapse spatially-overlapping nodes of the SAME control (e.g. a Win32/Qt
        # Save/Cancel button and its overlapping inner text/pane within 35 px) so
        # standard buttons resolve via UIA in ~15 ms instead of falling back to vision.
        if c.get("win_role"):
            priority = rank(winner)
            ties = [other for other in scored if other is not winner and rank(other) == priority]
            if ties:
                wx = c.get("x", 0) + c.get("w", 0) / 2
                wy = c.get("y", 0) + c.get("h", 0) / 2
                def _same_spot(oc: dict) -> bool:
                    ox = oc.get("x", 0) + oc.get("w", 0) / 2
                    oy = oc.get("y", 0) + oc.get("h", 0) / 2
                    return abs(wx - ox) <= 35 and abs(wy - oy) <= 35
                if not all(_same_spot(oc) for _, oc in ties):
                    return None
                # Prefer an interactive button/menuitem among overlapping nodes of the same control.
                cluster = [winner, *ties]
                winner = max(
                    cluster,
                    key=lambda sc: (sc[1].get("role", "") in BUTTON_ROLES, sc[1].get("role", "") != "AXStaticText"),
                )
                s, c = winner
        return c, s
    # Ordinals: among good matches, keep the most common role (rows of
    # results rather than the heading that also says "results"), then count
    # in reading order.
    group = [(s, c) for s, c in scored if s >= best - 0.15]
    counts: dict[str, int] = {}
    for _, c in group:
        counts[c.get("role", "")] = counts.get(c.get("role", ""), 0) + 1
    role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
    group = sorted(
        (c for _, c in group if c.get("role", "") == role), key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0))
    )
    if not group:
        return None
    i = len(group) - 1 if ordinal == -1 else ordinal - 1
    if i >= len(group):
        return None
    return group[i], best


class HoloGrounder:
    """Locate a target with Holo4's normalized click tool."""

    def __init__(self, spec: str, *, transport=None, zoom=True, confidence=0.85):
        self.zoom = zoom
        self.capture_crop = None
        self.confidence = confidence
        self.name = spec
        self.calls = 0
        self.transport = transport

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from . import holo

        prompt = f"Click the {target}."
        scores = [] if self.zoom else None
        try:
            async with holo.client(self.name, self.transport) as client:
                self.calls += 1
                _, args = await holo.request(client, [holo.screen(frame, prompt)], [holo.CLICK], scores=scores)
                first = holo.point(frame, args["x"], args["y"])
                small = holo.SMALL_TARGET.search(target) or holo.SMALL_TARGET.search(args["element"])
                if not self.zoom or not (small or (scores and scores[0] < self.confidence)):
                    return first
                detail = None
                if self.capture_crop:
                    from .owl import _crop_rect

                    detail = await self.capture_crop(frame, _crop_rect(*first, frame.width, frame.height, "default"))
                if detail:
                    from io import BytesIO

                    buf = BytesIO()
                    detail.image.save(buf, "JPEG", quality=95, subsampling=0)
                    crop = Frame(buf.getvalue(), *detail.image.size, frame.t)
                elif frame.width <= 1280 and frame.height <= 720:
                    return first
                else:
                    crop, left, top = holo.native_crop(frame, *first)
                self.calls += 1
                _, refined = await holo.request(client, [holo.screen(crop, prompt)], [holo.CLICK])
                x, y = holo.point(crop, refined["x"], refined["y"])
                if detail:
                    from .crop import pixel

                    return pixel(frame, detail.project(refined["x"] / 1000, refined["y"] / 1000))
                return left + x, top + y
        except Exception:
            return None


class OwlGrounder:
    """Locate a target with GUI-Owl-1.5 on a local llama.cpp server ("owl:http://host:port/v1")."""

    def __init__(self, spec: str, *, transport=None, zoom=True):
        self.name = spec
        self.capture_crop = None
        self.warmer = ClickPrewarm("owl", spec.removeprefix("owl:"), transport, zoom)
        self.calls = 0
        self.zoom = zoom
        self.transport = transport

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from . import owl

        self.warmer.stop()
        self.calls += 1
        try:
            async with httpx.AsyncClient(base_url=self.name.removeprefix("owl:"), timeout=8,
                                         transport=self.transport, trust_env=False) as client:
                return await owl.locate(client, frame, target, zoom=self.zoom, capture_crop=self.capture_crop,
                                        observe=self.warmer.observe)
        except Exception:
            return None


MINICPM_DEFAULT_CONFIDENCE = 0.145
VISION_WANTED = "echo: the vision model is wanted"  # bridge/freefall_service.py waits for this very line


def _early_patch_stable(source, latest, x: int, y: int, *, max_delta: int = 24, max_drift: float = 0.008) -> bool:
    """Drift-tolerant local patch check for speculative early-grounder reuse
    (adapted from web-casa/divemakeup `PatchMatches`: <=0.8% pixels drifting by
    >24 channel units). Keeps `pending.same_patch` strict for dispatch safety."""
    if same_patch(source, latest, x, y):
        return True
    if source is None or latest is None or source.seq > latest.seq:
        return False
    if (source.width, source.height) != (latest.width, latest.height):
        return False
    if any(
        source.meta.get(k) != latest.meta.get(k)
        for k in ("display", "region", "scale", "window", "hold_generation")
    ):
        return False
    try:
        from io import BytesIO
        from PIL import Image

        x0 = max(0, x - 16)
        y0 = max(0, y - 16)
        x1 = min(source.width, x + 17)
        y1 = min(source.height, y + 17)
        if x1 <= x0 or y1 <= y0:
            return False
        box = (x0, y0, x1, y1)
        with Image.open(BytesIO(source.jpeg)) as a, Image.open(BytesIO(latest.jpeg)) as b:
            ba = a.crop(box).convert("RGB").tobytes()
            bb = b.crop(box).convert("RGB").tobytes()
        n_px = len(ba) // 3
        if n_px <= 0 or len(ba) != len(bb):
            return False
        drifted = 0
        for i in range(0, len(ba), 3):
            if (
                abs(ba[i] - bb[i]) > max_delta
                or abs(ba[i + 1] - bb[i + 1]) > max_delta
                or abs(ba[i + 2] - bb[i + 2]) > max_delta
            ):
                drifted += 1
        return (drifted / n_px) <= max_drift
    except Exception:
        return False


class SwoopGrounder:
    """Echo: our own trained click models on a local llama.cpp server:
    "swoop:http://host:port" (Swooplet-Omni-2B) or "minicpm:http://host:port/v1"
    (MiniCPM-o with the click LoRA on for these requests only). "planner:http://127.0.0.1:port/v1":
    the planner on this PC finds the spot itself. With ECHO_VISION_URL it does so only until Echo's
    vision model is loaded, which the first such click asks for (see `sight`)."""

    def __init__(self, spec: str, *, transport=None, zoom=True, confidence: float | None = None):
        self.kind, _, self.url = spec.partition(":")
        if confidence is None:
            if self.kind == "minicpm":
                self.confidence = float(os.environ.get("ECHO_MINICPM_CONFIDENCE", str(MINICPM_DEFAULT_CONFIDENCE)))
            else:
                self.confidence = 0.85
        else:
            self.confidence = confidence
        self.name = spec
        self.capture_crop = None
        self.warmer = ClickPrewarm(self.kind, self.url, transport, zoom) if self.kind == "minicpm" else None
        self.calls = 0
        self.zoom = zoom
        self.transport = transport
        self.down = False  # the last lookup got no answer from the server (not "it is not there")
        self.place = None  # frame -> sight.place: real pixels, for a sharp second look
        self.looks: dict = {}  # what the last lookup's looks said, for the trace
        if self.warmer:
            self.warmer.eyes = self
        self._asked: list[str] = []  # the last lookups: the same thing again did not work the first time
        self.way: dict = {}  # planner: how it is asked for a spot
        self.eyes: SwoopGrounder | None = None  # planner: Echo's vision model, loaded only when it is needed
        self._eyes_seen = -math.inf  # when it last answered
        if self.kind == "planner":
            from ..config import _is_loopback
            from ..providers.local_planner import told

            self.way = told().get("spot") or {}
            if not self.way or not _is_loopback(urlsplit(self.url).hostname):
                raise ValueError("no planner on this PC that can find things on the screen")
            if vision := os.environ.get("ECHO_VISION_URL"):
                self.eyes = SwoopGrounder(f"minicpm:{vision}", transport=transport, zoom=zoom, confidence=confidence)

    @property
    def eyes_up(self) -> bool:
        return time.monotonic() - self._eyes_seen < 60

    async def sight(self) -> SwoopGrounder:
        """Who finds the spot now: Echo's vision model when it is loaded, else the planner. Echo's bridge reads the line that
        asks for it, loads it, and unloads it when nobody has asked for some time."""
        if self.eyes is None:
            return self
        print(VISION_WANTED, file=sys.stderr, flush=True)
        try:
            # 503 while it loads. A closed port takes Windows two seconds to say so, hence the short limit.
            async with httpx.AsyncClient(timeout=0.3, transport=self.transport, trust_env=False) as client:
                up = (await client.get(self.eyes.url.removesuffix("/v1") + "/health")).status_code == 200
        except httpx.HTTPError:
            up = False
        self._eyes_seen = time.monotonic() if up else -math.inf
        self.eyes.capture_crop, self.eyes.place = self.capture_crop, self.place
        return self.eyes if up else self

    async def locate(self, target: str, frame: Frame, within=None, hide=None) -> tuple[int, int] | None:
        """`hide`: a part of the frame that is painted over in every picture; in `frame` it is already."""
        from . import swoop

        self.down = False
        if self.kind == "planner" and (eyes := await self.sight()) is not self:
            pt = await eyes.locate(target, frame, within, hide)
            if not eyes.down:
                self.calls, self.looks = self.calls + 1, eyes.looks
                return pt

        part = None
        capture_crop = covering(self.capture_crop, hide) if hide else self.capture_crop
        if self.warmer and within is None and hide is None:
            # Reuse the exact KV-cached frame (or briefly await a >65%-done matching
            # prewarm) so llama-server hits 100% prompt cache (~17 ms vs 1,100 ms cold).
            warm = await self.warmer.await_matching_warm_frame(frame)
            if warm is not None:
                part = self.warmer.read_part(warm)
                frame = warm
            self.warmer.stop()
        self.calls += 1
        self.looks = {}
        want = " ".join(target.lower().split())
        whole = within is None and hide is None and want in self._asked  # another way of looking, not the same answer once more
        if hide is None:
            self._asked = [] if whole else [*self._asked[-3:], want]
        try:
            async with httpx.AsyncClient(base_url=self.url, timeout=httpx.Timeout(30, connect=5),
                                         transport=self.transport, trust_env=False) as client:
                if self.kind == "planner":
                    return await swoop.planner_locate(client, frame, target, self.way, zoom=self.zoom, capture_crop=capture_crop,
                                                      place=self.place, looks=self.looks, within=within, whole=whole)
                if self.kind == "minicpm":
                    return await swoop.minicpm_locate(
                        client, frame, target, zoom=self.zoom, confidence=self.confidence,
                        capture_crop=capture_crop, observe=self.warmer.observe, place=self.place, looks=self.looks, read=part, within=within, whole=whole,
                    )
                return await swoop.swoop_locate(client, frame, target, zoom=self.zoom, capture_crop=capture_crop)
        except httpx.HTTPError as exc:
            self.down = True
            log.warning("click finder: no answer for %r: %s", target[:60], type(exc).__name__)
            return None
        except Exception:
            log.exception("click finder failed on %r", target[:60])
            return None


class ProviderGrounder:
    """Ask a vision model for one `click X Y` line on the newest frame.

    Works with `gemini-computer-use:<model>` (native computer-use actions on
    a 0-999 grid, mapped back to frame pixels by the adapter), any provider
    that takes images, and local servers (MLX via `mlx_vlm.server` or LM
    Studio) through `openai-compatible:` / `lmstudio:` specs.
    """

    def __init__(self, spec: str, config):
        from ..providers import get_provider

        self.spec = spec
        self.provider = get_provider(spec, config)
        self.name = spec
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from ..commands import GRID, NORM1000, coordinate_space, grid_to_frame

        grid = coordinate_space(self.provider) == NORM1000  # e.g. Gemini models point on a 0-1000 grid
        units = (
            f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)"
            if grid
            else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})"
        )
        prompt = (
            f"Click the center of: {target}.\n"
            f'Reply with exactly one line `click X Y` {units}, or `say "not found"` if it is not visible.'
        )
        msgs = [
            Message("system", "You are a GUI grounding model. Output one command line only."),
            Message("user", prompt),
        ]
        text = ""
        self.calls += 1
        async for chunk in self.provider.stream(msgs, images=[frame], max_tokens=200):
            text += chunk
        t = getattr(self.provider, "timing", None)
        self.input_tokens += getattr(t, "input_tokens", 0) or 0
        self.output_tokens += getattr(t, "output_tokens", 0) or 0
        for line in text.splitlines():
            if grid:
                p = parse_line(line, width=GRID + 1, height=GRID + 1)
                p = grid_to_frame(p, frame.width, frame.height) if isinstance(p, Command) else p
            else:
                p = parse_line(line, width=frame.width, height=frame.height)
            if isinstance(p, Command) and p.verb in POINTER and "x" in p.args:
                return int(p.args["x"]), int(p.args["y"])
        return None


AxQuery = Callable[[], Awaitable[list[dict] | None]]
AX_POLL_S = 0.25


class Resolver:
    """Tiers: AX fuzzy match (free, ms) -> a choice question over the numbered
    AX table (Decisions API, text only) -> pixel grounder on the frame."""

    def __init__(
        self,
        ax_query: AxQuery | None,
        grounder: ProviderGrounder | HoloGrounder | None,
        frame: Callable[[], Frame | None],
        chooser=None,
        max_choices: int = 40,
        *,
        elements: ElementStore | None = None,
        ring: FrameRing | None = None,
    ):
        self.ax_query = ax_query
        self.elements = elements
        self.ring = ring  # a changed frame wakes a pending AX retry
        self.grounder = grounder
        self.frame = frame
        self.chooser = chooser  # a Decider; None disables the choice tier
        self.max_choices = max_choices
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}
        self.last_cands: list[dict] = []
        self.greyed: set[str] = set()  # the names of what was switched off then
        self.request = ""  # what the user asked, while a plain click is looked for: then words in a sentence are no target (mentions.only_said)
        self.spoken = ""  # the sentence that was ruled out
        self.sure = ""  # "copied": ask which one when "x3" was copied from the list with the name; "all": also for a plain name that several have
        self.several = ""  # that question
        self._was_asked: tuple = ()
        # Content-hashed per-frame visual grounding LRU (adapted from DeskDive's GroundingCache):
        # avoids re-invoking the 2-3 s vision grounder for the same target on an identical frame.
        self._ground_cache: OrderedDict[tuple[bytes, str], tuple[int, int]] = OrderedDict()
        # Echo (BRIEF-13): the plan step already read the AX table; the first
        # lookup reuses it while no changed frame arrived since (ring.changes),
        # instead of a second ax.query round trip (47 ms median, 281 ms p90).
        self.prefetched: tuple[int, float, list[dict], Frame | None] | None = None
        self._focus_prefetch_task: asyncio.Task | None = None
        self._last_focus_key: str = ""

    def schedule_focus_prefetch(self, focus_key: str = "", *, on_cands=None) -> bool:
        """Single-flight background UIA prefetch on foreground/focus changes
        (adapted from skyfall UiaReader single-flight gate): warms `self.prefetched`
        so the next UIA lookup hits in ~0 ms without piling up COM UIA walks."""
        if self.ax_query is None or self.ring is None:
            return False
        if focus_key and focus_key == self._last_focus_key and self.prefetched is not None:
            return False
        if focus_key and focus_key != self._last_focus_key:
            self.prefetch(None)
        if self._focus_prefetch_task is not None and not self._focus_prefetch_task.done():
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._last_focus_key = focus_key

        async def _run():
            changes_before = self.ring.changes if self.ring is not None else 0
            frame = self.frame()
            try:
                async with asyncio.timeout(0.9):
                    cands = await self.ax_query()
            except Exception:
                return
            if cands is None or self.ring is None or self.ring.changes != changes_before:
                return
            self.prefetch(cands, source=frame)
            if on_cands is not None:
                try:
                    on_cands(cands)
                except Exception:
                    pass

        self._focus_prefetch_task = loop.create_task(_run())
        return True

    def prefetch(self, cands: list[dict] | None, source: Frame | None = None) -> None:
        """The caller passes None when the screen changed during its read."""
        self.prefetched = None
        if cands is not None and self.ring is not None:
            self.prefetched = (self.ring.changes, time.monotonic(), cands, source or self.frame())

    def _take_prefetched(self) -> tuple[list[dict], Frame | None] | None:
        p = self.prefetched
        if p is None or self.ring is None:
            return None
        changes, t, cands, source = p
        if self.ring.changes != changes or time.monotonic() - t > 5.0:
            self.prefetched = None
            return None
        # Keep prefetched valid across multiple lookups on the exact same
        # unchanged screen (e.g. both endpoints of `drag @"A" @"B"`).
        return list(cands), source

    def visible_labels(self, limit: int = 20) -> list[str]:
        """Names of what the last lookup saw (menus first), for a miss reply."""
        out: list[str] = []
        cands = sorted(self.last_cands, key=lambda c: "menu" not in str(c.get("role", "")).lower())
        for c in cands:
            name = describe(c)
            if name and name not in out:
                out.append(name[:60])
            if len(out) >= limit:
                break
        return out

    def _found(self, c: dict, via: str, t0: float, score: float) -> Found:
        at = None
        if str(c.get("win_role") or c.get("role")) in ("cell", "AXCell") and self.ring is not None:
            from .shapes import ink
            at = ink(self.ring.newest(), c)
        x, y = at or (int(c["x"] + c["w"] / 2), int(c["y"] + c["h"] / 2))
        return Found(
            x,
            y,
            describe(c),
            via,
            (time.perf_counter() - t0) * 1000,
            score,
            c.get("role", ""),
            element=c,
        )

    async def _choose(self, target: str, cands: list[dict]) -> dict | None:
        from ..decide.base import Question

        usable = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]
        # Echo: an open menu is what the next click is for, and its items sit
        # low in reading order: they go first, before the slice.
        usable.sort(key=lambda c: "menu" not in str(c.get("role", "")).lower())
        usable = usable[: self.max_choices]
        if not usable:
            return None
        # Reading order, numbered, so "second" and "below X" are answerable.
        usable.sort(key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        options = [
            f"{i + 1}. {describe(c)}" + (f" = {c['value'][:40]!r}" if c.get("value") else "")
            for i, c in enumerate(usable)
        ]
        options.append("none of these")
        q = Question(
            name="target",
            kind="choice",
            instructions=(
                f"Elements of the app on screen, in reading order (top to bottom). "
                f"Pick an element ONLY if it IS that exact control (or a direct synonym/translation of it) for: {target!r}. "
                f"NEVER pick a parent menu or container (e.g. never pick 'File' for 'Place Embedded...' or 'Open', "
                f"never pick 'Layer' for 'Layer Style'). If the exact control is not listed, choose 'none of these'."
            ),
            options=options,
        )
        try:
            # When a local grounder is running in parallel, cap slow cloud chooser
            # tails so an already-finished visual hit (~0.25 s) does not wait 1.2-6 s.
            async with asyncio.timeout(0.85 if self.grounder is not None else 6):
                answers = await self.chooser.decide([q])
        except Exception:
            return None
        a = answers[0] if answers else None
        if a is None or not a.choice or a.choice == "none of these":
            return None
        p = (a.probabilities or {}).get(a.choice, a.confidence if a.confidence is not None else 1.0)
        if p is not None and p < 0.4:
            return None
        if a.choice not in options:
            return None
        chosen = usable[options.index(a.choice)]
        # Rule-based guard: in Pro Apps (Photoshop, Premiere, After Effects) the OS UIA
        # tree often exposes only the top menu bar ("File", "Edit", "Layer") while custom
        # dropdown items ("Place Embedded...", "Layer Style", "Open") are invisible to UIA.
        # Never let ax+choice map a submenu/dialog target onto an unrelated top menu-bar item.
        if chosen.get("role") == "AXMenuBarItem" or chosen.get("win_role") == "menu bar item":
            t_words = [w for w in words(target) if w not in ROLE_WORDS]
            c_words = set(words(candidate_text(chosen)))
            if t_words and c_words:
                # Reject multi-word submenu targets ("Place Embedded...", "Layer Style") or
                # mismatched single-word targets ("Open" vs "File") unless every significant
                # target word appears in the menu bar item itself.
                if len(t_words) >= 2 and not all(_token_credit(w, c_words) >= 0.85 for w in t_words):
                    return None
                if len(t_words) == 1 and _token_credit(t_words[0], c_words) < 0.85:
                    # Allow single-word cross-language top-menu synonyms only (e.g. Archivo <-> File).
                    _MENU_SYNONYMS = {
                        "file": {"archivo", "fichier", "datei"},
                        "edit": {"edicion", "editar", "edition", "bearbeiten"},
                        "view": {"ver", "vista", "affichage", "ansicht"},
                        "layer": {"capa", "calque", "ebene"},
                        "image": {"imagen", "bild"},
                        "window": {"ventana", "fenetre", "fenster"},
                        "help": {"ayuda", "aide", "hilfe"},
                        "insert": {"insertar", "inserer", "einfugen"},
                        "format": {"formato"},
                        "tools": {"herramientas", "outils", "extras"},
                    }
                    tw = t_words[0]
                    syn_ok = any(
                        (tw == k and bool(c_words & vs)) or (tw in vs and k in c_words)
                        for k, vs in _MENU_SYNONYMS.items()
                    )
                    if not syn_ok:
                        return None
        return chosen

    async def _matching_table(self, target: str, previous: ElementTable | None) -> None:
        while True:
            previous = await self.elements.next_table(previous)
            if match_ax(target, mac_roles(list(previous.elements.values()))):
                return

    async def _wait_for_retry(self, target: str, previous: ElementTable | None, delay: float, seq: int) -> None:
        """Wait up to `delay` for a reason to query AX again: a pushed table
        that matches (never act on its coordinates) or a changed screen frame
        after `seq` (public #71: the control usually appears with the frame,
        so the retry runs then instead of at the end of a fixed delay)."""
        waits = []
        if self.elements is not None:
            waits.append(self._matching_table(target, previous))
        if self.ring is not None:
            waits.append(self.ring.wait_for(lambda f: f.seq > seq and f.changed, timeout=delay))
        if not waits:
            await asyncio.sleep(delay)
            return
        tasks = [asyncio.ensure_future(w) for w in waits]
        try:
            # The table can be truncated or the client may not push one: the delay still bounds the wait.
            await asyncio.wait(tasks, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def find(self, target: str, *, wait_s: float = 1.5, uia_only: bool = False) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder.

        Echo: the grounder starts on the current frame at the first AX miss,
        in parallel with the choice question and the retries (it was last,
        adding 1.5 s after them: 3-5 s per vision click in Premiere). An AX
        answer cancels it; if the AX table changed meanwhile (the screen
        moved), its early answer is dropped and the grounder runs again."""
        t0 = time.perf_counter()
        deadline = t0 + wait_s
        cands: list[dict] | None = None
        chose_once, chosen_sig = False, None
        used_prefetch = False
        early: asyncio.Task | None = None
        early_sig = None
        early_changes = 0
        early_frame: Frame | None = None

        def found_ax(c, how, score):
            if early is not None:
                early.cancel()
            hit = self._found(c, how, t0, score)
            hit.source = ax_frame
            return hit

        try:
            while self.ax_query is not None:
                # A table can arrive while the client is answering ax.query.
                previous = self.elements.latest if self.elements is not None else None
                seq = self.ring.seq if self.ring is not None else 0  # a frame during the query wakes the retry
                changes = self.ring.changes if self.ring is not None else 0
                cached = None if used_prefetch else self._take_prefetched()
                if cached is None:
                    ax_frame = self.frame()
                    cands = await self.ax_query()
                else:
                    used_prefetch = True
                    cands, ax_frame = cached
                if cands is None:  # client cannot answer AX queries
                    break
                # Echo (BRIEF-13): the Windows table marks disabled controls enabled=false; never click one.
                cands = mac_roles(cands)
                self.greyed = {str(c.get(k) or "").strip().lower() for c in cands if c.get("enabled") is False for k in ("title", "label", "placeholder")} - {""}
                cands = [c for c in cands if c.get("enabled") is not False]
                self.last_cands = cands
                cands = bar.without(target, cands)
                if self.request:
                    cands = self._not_the_request(target, cands)
                name = beside.copied(target, cands) if self.sure else ""
                target = beside.alike(name, cands)[0] if name else target
                m = match_ax(target, cands)
                if not m and self.sure and (asked := self.which(target, cands, bool(name))):
                    self.several = asked
                    self.stats["miss"] += 1
                    return None
                if m:
                    c, s = m
                    self.stats["ax"] += 1
                    return found_ax(c, "ax", s)
                if hidden_name(target, cands):
                    self.stats["miss"] += 1
                    return None
                sig = tuple((c.get("role"), c.get("title"), c.get("label"), c.get("x"), c.get("y")) for c in cands)
                if not uia_only and early is None and self.grounder is not None and (frame := self.frame()) is not None:
                    early, early_sig, early_changes, early_frame = (
                        asyncio.create_task(self._ground(target, frame)),
                        sig,
                        changes,
                        frame,
                    )
                if sig == chosen_sig and (uia_only or self.grounder is not None):
                    break  # nothing new on screen: stop waiting
                if self.chooser is not None and sig != chosen_sig:
                    # Echo: the element is usually on screen under another name
                    # ("Documents folder in sidebar" -> "Documents"): pick it from
                    # this table now instead of first waiting 1.5 s for a better
                    # match to appear (measured: 1.7-3.4 s per Live click).
                    chose_once, chosen_sig = True, sig
                    c = await self._choose(target, cands)
                    if c is not None:
                        self.stats["ax_choice"] += 1
                        return found_ax(c, "ax+choice", 0.8)
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    break
                if early is not None and early.done() and not uia_only and self.ring is not None and self._same_there(early, early_frame):
                    # The screen moves somewhere else (a clock, a video, a counter): it never stands still, and every such
                    # click waited the whole 1.5 s for that (108 clicks, median 1.78 s, 2026-12-22).
                    break
                if self.ring is not None and early is not None:
                    if self.ring.changes != changes:
                        continue  # screen already moved during AX/choice: re-query immediately
                    if early.done():
                        break  # grounder finished on an unchanged screen: skip redundant AX poll
                    # Race the in-flight grounder against a real screen/table update so we
                    # return immediately once the grounder finishes without an extra 0.25 s
                    # sleep or redundant ax_query on a still screen.
                    waits = [self.ring.wait_for(lambda f, s=seq: f.seq > s and f.changed, timeout=remaining)]
                    if self.elements is not None:
                        waits.append(self._matching_table(target, previous))
                    wait_tasks = [asyncio.ensure_future(w) for w in waits]
                    try:
                        done_set, _ = await asyncio.wait(
                            [early, *wait_tasks],
                            timeout=remaining,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                    finally:
                        for t in wait_tasks:
                            t.cancel()
                        await asyncio.gather(*wait_tasks, return_exceptions=True)
                    if early in done_set and self.ring.changes == changes:
                        break
                    if self.ring.changes == changes and not any(t in done_set for t in wait_tasks):
                        break
                    continue
                await self._wait_for_retry(target, previous, min(AX_POLL_S, remaining), seq)
            if cands and self.chooser is not None and not chose_once:
                c = await self._choose(target, cands)
                if c is not None:
                    self.stats["ax_choice"] += 1
                    return found_ax(c, "ax+choice", 0.8)
            if uia_only:
                self.stats["miss"] += 1
                return None
            pt, fresh, hit_frame = None, True, None
            if early is not None:
                last_sig = tuple((c.get("role"), c.get("title"), c.get("label"), c.get("x"), c.get("y")) for c in cands or ())
                same_screen = (self.ring.changes == early_changes) if self.ring is not None else (last_sig == early_sig)
                if same_screen:
                    pt, fresh, hit_frame = await early, False, early_frame  # the same screen: its answer stands, even None
                elif self.ring is not None and not early.cancelled():
                    # On animated screens (OBS preview, blinking cursor, video), ring.changes
                    # increments even when the target button is stationary. Await an already
                    # in-flight grounder instead of cancelling it and starting a 2nd GPU pass,
                    # and accept its hit if the 17x17 patch around (x, y) is identical.
                    try:
                        cand_pt = early.result() if early.done() else await early
                    except Exception:
                        cand_pt = None
                    latest_frame = self.frame()
                    if (
                        cand_pt is not None
                        and early_frame is not None
                        and latest_frame is not None
                        and early_frame.seq <= latest_frame.seq
                        and _early_patch_stable(early_frame, latest_frame, cand_pt[0], cand_pt[1])
                    ):
                        pt, fresh, hit_frame = cand_pt, False, latest_frame
                else:
                    early.cancel()
            if fresh:
                frame = self.frame()
                if self.grounder is not None and frame is not None:
                    pt = await self._ground(target, frame, use_cache=(early is None))
                    hit_frame = frame
            if pt:
                self.stats["grounder"] += 1
                return Found(
                    pt[0], pt[1], target, f"grounder:{self.grounder.name}", (time.perf_counter() - t0) * 1000, 0.7, source=hit_frame
                )
            self.stats["miss"] += 1
            return None
        finally:
            if early is not None and not early.done():
                early.cancel()

    def _stay_in_page(self, target: str, frame, pt):
        """The second look may not leave a web page for the browser's own bar: asked for the "+" in a page, the first look
        was on it and the second took the browser's new tab button, twice (2026-12-22)."""
        looks = getattr(self.grounder, "looks", None) or {}
        first = looks.get("first")
        if pt is None or not first or not looks.get("second") or _BAR_WORDS.search(target):
            return pt
        pages = [c for c in getattr(self, "last_cands", None) or []
                 if (c.get("role") in ("document", "AXWebArea") or c.get("win_role") == "document") and c.get("w", 0) > 0 and c.get("h", 0) > 0]
        was = (round(first[0] * frame.width), round(first[1] * frame.height))

        def inside(p):
            return any(d["x"] <= p[0] < d["x"] + d["w"] and d["y"] <= p[1] < d["y"] + d["h"] for d in pages)

        above = any(d["x"] <= pt[0] < d["x"] + d["w"] and pt[1] < d["y"] for d in pages)
        if inside(was) and not inside(pt) and above:
            looks["kept"] = "first"
            return was
        return pt

    def _left_page(self, target: str, frame, pt):
        """One look at a small browser window took the browser's own bar for something in the page: the page, to look only there.
        So does any look when the user said to stay on the page, or when a bare sign is meant: the second "+" of a file tree was
        the browser's new tab (2026-12-23)."""
        if _BAR_WORDS.search(target) or (getattr(self.grounder, "looks", None) or {}).get("mode") != "window" and not self._page_only(target):
            return None
        for c in getattr(self, "last_cands", None) or []:
            if (c.get("role") in ("document", "AXWebArea") or c.get("win_role") == "document") and c.get("w", 0) > 200 and c.get("h", 0) > 100:
                x, y, r, b = c["x"], c["y"], min(frame.width, c["x"] + c["w"]), min(frame.height, c["y"] + c["h"])
                if x <= pt[0] < r and pt[1] < y:
                    return x, y, r, b
        return None

    def _page_only(self, target: str) -> bool:
        return bool(self.request) and (stay.asked(self.request) or not re.search(r"\w", target))

    def which(self, target: str, cands: list[dict], copied: bool = False) -> str:
        """Several things have this name and nothing settles which is meant: the question for the planner. The click model took
        any of them (2026-12-22: the wrong mail was deleted). A plain name is asked about once, then done as ever."""
        name, same = beside.alike(target, cands)
        if len(same) < 2:
            return ""
        if not copied:
            here = (name, *((c["x"], c["y"]) for c in same))
            grid = len(same) > 3 and min(len({c[k] for c in same}) for k in "xy") > 1  # shapes.py tells rows and columns
            if self.sure != "all" or grid or here == self._was_asked or (same[0].get("win_role") or same[0].get("role")) in ("text", "AXStaticText", "field", "AXTextField"):
                return ""
        asked = beside.question(name, same, cands, match_ax)
        if asked and not copied:
            self._was_asked = here
        return asked or (f"{len(same)} things here are called {name!r} and nothing was clicked. Say which: the name, then the words beside it" if copied else "")

    def _not_the_request(self, target: str, cands: list[dict]) -> list[dict]:
        """Without the texts that only say the request again."""
        gone = set()
        for sentence, pieces in repeated(cands, self.request):
            if len(words(sentence)) >= len(words(target)) + 3:
                gone |= {id(c) for c in pieces}
                if " ".join(words(target)) in " ".join(words(sentence)):
                    self.spoken = sentence
        return [c for c in cands if id(c) not in gone] if gone else cands

    async def _elsewhere(self, target: str, frame, pt, said: str, pieces: list[dict]) -> tuple[int, int] | None:
        """The click model took words in a sentence for the thing they name ("Report" in "click on Report", 6 times,
        2026-12-22): one more look with that text painted over. It points at something in any case, so the second place
        counts only when nothing there speaks against it."""
        self.spoken = said
        box = (min(c["x"] for c in pieces), min(c["y"] for c in pieces), max(c["x"] + c["w"] for c in pieces), max(c["y"] + c["h"] for c in pieces))
        bare = await asyncio.to_thread(covered, frame, box)
        again = await (self.grounder.locate(target, bare, hide=box) if isinstance(self.grounder, SwoopGrounder) else self.grounder.locate(target, bare))
        if again is None or box[0] <= again[0] < box[2] and box[1] <= again[1] < box[3] or self._left_page(target, frame, again) \
                or only_said(self.last_cands, *again, target, self.request) or not self._may_be(target, bare, again):
            return None
        self.spoken = ""
        if looks := getattr(self.grounder, "looks", None):
            looks["not"] = [round(pt[0] / frame.width, 3), round(pt[1] / frame.height, 3)]
        return again

    def _may_be(self, target: str, frame, pt) -> bool:
        """What Windows lists at this place has a word of the target in its name, or no name; where it lists nothing, something is drawn."""
        there = [c for c in self.last_cands if (c.get("win_role") or c.get("role")) not in ("document", "AXWebArea", "window", "AXWindow", "group", "AXGroup")
                 and c.get("w", 0) > 0 and c["x"] <= pt[0] < c["x"] + c["w"] and c["y"] <= pt[1] < c["y"] + c["h"]]
        if there:
            named = set(words(candidate_text(min(there, key=lambda c: c["w"] * c["h"]))))
            want = [w for w in words(target) if w not in STOP and w not in ROLE_WORDS]
            return not named or not want or any(_token_credit(w, named) for w in want)
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(frame.jpeg)) as im:
            low, high = im.convert("L").crop((pt[0] - 12, pt[1] - 12, pt[0] + 12, pt[1] + 12)).getextrema()
        return high - low > 24

    def _same_there(self, early, frame) -> bool:
        """The click model has its answer, and that spot still looks as it did."""
        try:
            pt = early.result()
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            return False
        now = self.frame()
        return bool(pt) and frame is not None and now is not None and _early_patch_stable(frame, now, *pt)

    async def _ground(self, target: str, frame, *, use_cache: bool = True) -> tuple[int, int] | None:
        jpeg = getattr(frame, "jpeg", None)
        norm = " ".join((target or "").lower().split())
        key = (
            (hashlib.blake2b(jpeg, digest_size=8).digest(), norm)
            if isinstance(jpeg, (bytes, bytearray)) and jpeg and norm
            else None
        )
        if key and self.request:
            key = (*key, "click")  # what a scroll found there was not looked at that way
        if use_cache and key is not None and key in self._ground_cache:
            self._ground_cache.move_to_end(key)
            return self._ground_cache[key]
        try:
            if isinstance(self.grounder, SwoopGrounder) and self.grounder.kind != "planner":  # the planner looks meanwhile
                await vision_ready.until_loaded(getattr(self.grounder, "url", ""), getattr(self.grounder, "transport", None))
            async with asyncio.timeout(40):
                pt = await self.grounder.locate(target, frame)
                pt = self._stay_in_page(target, frame, pt)
                if pt is not None and (page := self._left_page(target, frame, pt)):
                    again = await self.grounder.locate(target, frame, within=page) if isinstance(self.grounder, SwoopGrounder) else None
                    pt = again or (None if self._page_only(target) else pt)
                if pt is not None and self.request and (said := only_said(self.last_cands, *pt, target, self.request)):
                    pt = await self._elsewhere(target, frame, pt, *said)
        except asyncio.CancelledError:
            raise
        except Exception:
            return None
        if pt is not None and key is not None:
            self._ground_cache[key] = pt
            self._ground_cache.move_to_end(key)
            while len(self._ground_cache) > 8:
                self._ground_cache.popitem(last=False)
        return pt
