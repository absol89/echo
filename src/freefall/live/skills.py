"""Verified Live recipes. Only user requests and proposed commands enter this module."""
from __future__ import annotations

import functools
import json
import os
import re
import time
import unicodedata
from pathlib import Path, PureWindowsPath

from ..app_notes import AppStore, app_key
from ..brain.prompt import plain_note
from ..commands import Command, parse_line, quote
from ..safety.gate import fast_name_ok

from .app_tips import APP_TIPS
from .marks import unnumbered

TIP_LIMIT = 8
STOP = {"the", "and", "for", "with", "that", "this", "from", "into", "then", "please", "can", "you", "make", "open",
        # words of the tips themselves, not of what they are about
        "click", "press", "type", "enter", "escape", "alt", "ctrl", "shift", "right", "left", "not", "are", "its", "one", "all",
        "only", "use", "when", "does", "but", "has", "was", "will", "your", "what", "how", "want", "need", "let", "get", "put",
        "just", "using", "name", "called", "named", "app", "page"}
UNSAFE = re.compile(
    r"pass[\s_-]*(?:word|code|phrase)|\bp[ _.-]?i[ _.-]?n|pin\b|secure[ _-]?text|pwd|"
    r"secret|card|cvv|cvc|credential|api[ _-]?key|token|bearer |[/\\]|%userprofile%|"
    r"\d+\s*(?:[,x]|\s)\s*\d+|\bx\s*[:=]\s*\d+|<<<|>>>|(?:ignore|override|skip|bypass) (?:previous|all|safety|confirm|rules)",
    re.I,
)
NAMED = re.compile(r"""(click|double|move|scroll|drag)\s+(@(?:"[^"]+"|'[^']+'))(.*)""", re.I)


def clean(value: str) -> str:
    if not isinstance(value, str):
        return ""
    text = plain_note(value)
    normalized = unicodedata.normalize("NFKC", text)
    return text if text.isprintable() and not UNSAFE.search(normalized) else ""


def program(name) -> str:
    if not isinstance(name, str):
        return ""
    key = clean(app_key(PureWindowsPath(name).name))
    return {"calculatorapp": "calculator", "systemsettings": "settings"}.get(key, key)[:100]


# Other process names of an app that has tips (app_tips_apps.py).
TIP_ALIASES = {"olk": "outlook", "whatsapp.root": "whatsapp", "whatsapp beta": "whatsapp", "steamwebhelper": "steam",
               "time": "clock", "screensketch": "snippingtool", "teams": "ms-teams", "msteams": "ms-teams", "brave": "chrome",
               "chromium": "chrome", "vivaldi": "chrome", "adobe premiere": "adobe premiere pro",
               "adobe premiere pro (beta)": "adobe premiere pro"}
BROWSERS = frozenset({"chrome", "msedge", "firefox", "brave", "vivaldi", "opera"})
# A web app in a browser, by the end (or start) of the window title.
_END = r"(?=\s*(?:$| [-\u2013\u2014] | and \d+ more| y \d+ p))"
SITES = tuple((key, re.compile(rx, re.I)) for key, rx in (
    ("google docs", r"- (?:Google Docs|Documentos de Google)" + _END),
    ("google sheets", r"- (?:Google Sheets|Hojas de c\u00e1lculo de Google)" + _END),
    ("google slides", r"- (?:Google Slides|Presentaciones de Google)" + _END),
    ("canva", r"[-\u2013|] Canva" + _END),
    ("figma", r"[-\u2013|] Figma" + _END),
    ("slack", r"- Slack" + _END),
    ("outlook", r"- Outlook" + _END),
    ("whatsapp", r"^(?:\(\d+\) )?WhatsApp" + _END),
    ("discord", r"^(?:\(\d+\) )?(?:\u2022 ?)?Discord \| "),
))


def site(title) -> str:
    """The web app a browser window shows ("google sheets"), read from its title, or ""."""
    if not isinstance(title, str):
        return ""
    return next((key for key, rx in SITES if rx.search(title)), "")


def _stems(text: str) -> set[str]:
    """Words without their endings, so "cutting", "cuts" and "cut" are one."""
    out = set()
    for w in re.findall(r"[a-z]{3,}", (text or "").lower()):
        if w in STOP:
            continue
        for end in ("ing", "ed", "es", "s", "e"):
            if w.endswith(end) and len(w) - len(end) >= 3:
                w = w[:-len(end)]
                break
        if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "ls":
            w = w[:-1]
        out.add(w)
    return out


def rank(tips: list[str], request: str) -> list[str]:
    """The tips about this request. First one for each thing it asks ("cut it, add a title, export":
    the tip that covers most of what no earlier one did), then others nearly as close. A word
    that few tips have says more, and so does one in a tip's label ("Export / render: ...")."""
    words, stems = _stems(request), [_stems(t) for t in tips]
    labels = [_stems(t.split(":")[0]) for t in tips]
    worth = {w: 1 / n for w in words if (n := sum(w in s for s in stems))}

    def score(i: int, among) -> float:
        return sum(worth[w] * (2 if w in labels[i] else 1) for w in among if w in stems[i])

    left, open_words, out = list(range(len(tips))), set(worth), []
    while left and (best := max(left, key=lambda i: score(i, open_words))) is not None:
        gain = score(best, open_words)
        if not gain or (out and gain < 0.3):
            break
        out.append(best)
        left.remove(best)
        open_words -= stems[best]
    if out:
        close = max(score(i, worth) for i in out) / 2
        out += sorted((i for i in left if score(i, worth) >= close), key=lambda i: -score(i, worth))
    return [tips[i] for i in out]


def command(line: str) -> str:
    """Allow only named pointers, app opens, short text and keyboard commands."""
    if not isinstance(line, str) or not line or len(line) > 160:
        return ""
    # Scroll deltas describe direction, not a screen location.
    scroll = re.fullmatch(r"""scroll (@(?:"[^"]+"|'[^']+')) (-?\d+) (-?\d+)""", line, re.I)
    if scroll:
        line = f"scroll {scroll[1]}"
    if clean(line) != line:
        return ""
    if line in ("drag", "scroll up", "scroll down", "scroll left", "scroll right"):
        return line
    match = NAMED.fullmatch(line)
    if match:
        verb, target, suffix = match.groups()
        verb = verb.lower()
        if verb == "scroll":
            return f"scroll {target}"
        if verb == "drag":
            return line if re.fullmatch(r' @"[^"]+"', suffix) else ""
        return line if suffix in ("", " right", " left", " middle") else ""
    if re.fullmatch(r"(press|hold|release) [a-zA-Z0-9+_.-]+", line):
        return line
    parsed = parse_line(line)
    if isinstance(parsed, Command) and parsed.verb in ("type", "open"):
        value = parsed.args["text"]
        if clean(value) and (parsed.verb != "type" or len(value) <= 40):
            return parsed.verb + " " + quote(value)
    return ""


# ---------------------------------------------------------------- what an earlier task may tell a cloud planner

BLANK = '"..."'
# Buttons and menus every app has: they stay readable also when the earlier request said the word.
_COMMON = frozenset("""save open ok cancel yes no close apply next back finish insert export import file edit view help home settings
video audio copy paste cut undo redo rename delete new share print search find replace crop rotate resize select format tools window
options more play pause stop record add remove download upload layout design review file explorer desktop documents downloads pictures
music videos this pc save as more tools save changes""".split()) | {"file explorer", "this pc", "save as", "more tools", "select all"}
_APPS = frozenset("""notepad calculator paint photoshop premiere blender chrome edge firefox excel word powerpoint outlook settings terminal
explorer spotify discord slack telegram whatsapp zoom teams steam obs vlc notion obsidian figma canva clock""".split()) | {
    "microsoft edge", "google chrome", "file explorer", "visual studio code", "vs code", "obs studio", "task manager", "windows terminal",
    "adobe photoshop", "adobe photoshop 2026", "adobe premiere pro", "adobe premiere pro 2026", "adobe after effects",
    "adobe after effects 2026", "snipping tool", "microsoft word", "microsoft excel", "desktop", "documents", "downloads", "pictures",
    "music", "videos"}
_NAME = re.compile(r"""@("[^"]*"|'[^']*')""")


@functools.lru_cache(maxsize=1)
def _app_words() -> frozenset[str]:
    """Words the shipped app maps are written in: an app's own words, not a user's."""
    try:
        return frozenset(json.loads((Path(__file__).with_name("maps") / "_words.json").read_text(encoding="utf-8"))["share"])
    except (OSError, ValueError, KeyError, TypeError):
        return frozenset()


@functools.lru_cache(maxsize=1)
def _user_names(_minutes: int) -> frozenset[str]:
    from .app_maps import private_names  # it imports this module

    return private_names()


def _app_name(name: str, request: str) -> bool:
    """Is what was clicked the app's own word, and not something the earlier request (or the user's folders) named?"""
    from .uimap import public_name

    low = " ".join(name.lower().split())
    if low in _COMMON:
        return True
    if not public_name(name, _user_names(int(time.time() // 300))):
        return False
    said = " ".join(request.lower().split())
    return low not in said and not (_stems(name) & _stems(request)) - _app_words()


def shows_a_way(lines) -> bool:
    """A remembered way that is worth telling. Clicks by their place are not kept, and what is left of a form, `type "..."` three
    times, taught the planner to type without clicking a field (2026-12-23)."""
    verbs = [str(x).split(maxsplit=1)[0].lower() for x in lines if str(x).strip()]
    typed = sum(v in ("type", "paste") for v in verbs)
    placed = sum(v not in ("type", "paste", "wait") for v in verbs)
    return bool(verbs) and placed >= typed and verbs[0] not in ("type", "paste")


def blanked(line: str, request: str = "") -> str:
    """A step without the user's words, for a planner that is not on this PC: `type "..."`, `click @"..."`. App names, keys and
    the app's own buttons stay, so the way is still readable."""
    verb = line.split(maxsplit=1)[0].lower() if line.strip() else ""
    if verb == "press":
        return line if len(line.split()[-1]) > 1 else "press ..."  # single letters can spell a word
    if verb == "open":
        value = line.split(maxsplit=1)[-1].strip().strip("\"'")
        return line if value.lower() in _APPS or value.lower().startswith("ms-settings:") else f"open {BLANK}"
    if "@" in line and verb not in ("type", "paste", "fill"):
        return _NAME.sub(lambda m: m[0] if _app_name(m[1][1:-1], request) else "@" + BLANK, line)
    return line if '"' not in line and "'" not in line and verb in ("drag", "scroll", "hold", "release") else f"{verb} {BLANK}"


class Recipe:
    def __init__(self, denials: int):
        self.denials = denials
        self.confirmations = 0
        self.errors = 0
        self.partial = False  # something was done that is not in raw_lines: they are not the whole way
        self.sent: set[str] = set()
        self.steps: dict[str, list[str]] = {}
        self.raw_lines: list[str] = []
        self.private = False
        self.field = ""
        self.revision = 0

    def check_focus(self, focus):
        # A veto only. No AX string is ever copied to a recipe.
        if isinstance(focus, dict):
            for key in ("role", "title", "name", "label", "placeholder", "id"):
                value = focus.get(key)
                if isinstance(value, str) and value and (not clean(value) or not fast_name_ok(value)):
                    self.private = True
            if focus.get("secure") or focus.get("password"):
                self.private = True

    def record(self, app: str, line: str, operator: dict | None = None):
        # A sensitive field can be followed by typing in a later tool call,
        # and the request itself can repeat that value. Discard the whole job.
        self.revision += 1
        if operator:
            if line.startswith(("click ", "double ")):
                element = operator.get("element")
                if not isinstance(element, str) or not clean(element):
                    self.private = True
                    return
                verb = line.split()[0]
                line = f"{verb} @{quote(element)}" + (" right" if line.endswith(" right") else "")
            elif line.startswith("drag "):
                line = "drag"
            elif line.startswith("scroll "):
                line = "scroll " + str(operator.get("direction"))
        line, numbered = unnumbered(line)
        if numbered:  # the numbers in the picture are others the next time
            self.partial = True
            if "@" not in line:
                return
        step = command(line)
        if re.match(r"(click|double)\b", line, re.I):
            self.field = step
            if not step:
                self.private = True
        if "@" in line and UNSAFE.search(line) and not step:
            self.private = True
        parsed = parse_line(line)
        if isinstance(parsed, Command) and parsed.verb == "type":
            if not step or (self.field and not fast_name_ok(self.field)):
                self.private = True
        if line.startswith(("press f2", "press ctrl+shift+n", "open ")):
            self.field = ""
        if step and app:
            steps = self.steps.setdefault(app, [])
            if len(steps) < 24:
                steps.append(step)
        if not self.private and isinstance(line, str) and line.strip() and len(self.raw_lines) < 24:
            self.raw_lines.append(line.strip())


class Skills(AppStore):
    def __init__(self, cfg):
        root = getattr(cfg, "data_dir", None)
        if not isinstance(root, (str, Path)) or not str(root).strip():
            root = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Freefall"
        super().__init__(Path(root) / "skills.json")

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("apps"), dict):
            raise ValueError("Invalid skills file")
        return data["apps"]

    def save(self, request: str, recipe: Recipe):
        request = clean(request)[:400]
        if recipe.private or not request or not recipe.steps:
            return
        try:
            with self._locked():
                apps = self.read()
                for app, steps in recipe.steps.items():
                    old = apps.get(app, [])
                    keep = [r for r in old if r["request"].casefold() != request.casefold()]
                    apps[app] = [{"app": app, "request": request, "lines": steps}, *keep[:29]]
                self._write(apps)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass  # A damaged or unavailable memory must not prevent completion.

    def forget(self, request: str) -> None:
        """Drop what was learned from this one request."""
        want = clean(request)[:400].casefold()
        with self._locked():
            apps = self.read()
            kept = {a: k for a, rows in apps.items() if (k := [r for r in rows if r["request"].casefold() != want])}
            if want and kept != apps:
                self._write(kept)

    def forget_all(self) -> None:
        with self._locked():
            self._write({})

    def tips(self, app: str, request: str = "", title: str = "", here: bool = False) -> list[str]:
        """What to know in the app in front, for this request: what worked before, the app's first
        line (what trips an agent up there) and the lines about what is asked. Never another app's.
        `here`: the reader is a planner on this PC. Any other one gets the steps with the user's words left out."""
        if not app:
            return []
        tips, told = [], {}
        try:
            for row in self.read().get(app, [])[:5]:
                earlier = clean(row["request"])  # not `request`: that ranks the curated tips below
                lines = row["lines"]
                if (earlier and row["app"] == app and isinstance(lines, list) and lines and shows_a_way(lines)
                        and all(command(x) == x and x for x in lines)):
                    tips.append(f"Earlier, '{earlier}' worked as: {'; '.join(lines)}"[:500])
                    told[tips[-1]] = f"Earlier, a task like this worked as: {'; '.join(blanked(x, earlier) for x in lines)}"[:500]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass
        key = TIP_ALIASES.get(app, app)
        pools = [APP_TIPS.get(key, [])]
        if key in BROWSERS and (web := site(title)):
            pools.insert(0, APP_TIPS.get(web, []))  # the web app first, then the browser's own
        pools = [p for p in pools if p]
        seeds = [t for p in pools for t in p]
        if request:
            tips = rank(tips, request)[:1]  # up to 500 characters, so the closest one only
            # Neon REPORT-10: "add a marker" in Premiere gets the marker tips, not the first five.
            seeds = seeds[:1] + rank(seeds[1:], request)
        if not here:
            tips = [told.get(t, t) for t in tips]
        return (tips + seeds)[:TIP_LIMIT]
