"""What the maps give the planner during one task, and the switch the unseen test uses.

One TaskMaps is made at the start of a task. Each step: `step(app, view)` returns the lines new to the log (each once
in a task, never changed later) and the lines for this step only.

ECHO_MAP_ARM: path of a JSON file, read at the start of every task. Without the variable nothing here differs.
  {"arm": "right", "maps": FOLDER}                      the maps of that folder, as usual
  {"arm": "wrong", "app": A, "log": TEXT, "now": [..]}  these texts, when A is in front, at the same places
  {"arm": "none"}                                       nothing about maps, from no source
  "unverified": true (only with "right")                also recipes and facts nobody has tried, labelled as such; the
                                                        same as TaskMaps(untried=True) in a normal run
While it is set, no old hints are given in any arm and nothing is learned. A file that cannot be used gives an arm
"none" with `error` set: such a run must be thrown away, not counted.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from . import uimap_keys, uimap_programs, uimap_text, uimap_tried
from .app_maps import canonical_app
from .skills import BROWSERS
from .uimap import MapLibrary, Seen, current_screen, lang_of
from .uimap_programs import Look

VARIABLE = "ECHO_MAP_ARM"
# Off: the safety review of the maps' programs (2026-12-22) is not finished. The maps only speak, no program of theirs is offered or run, whatever a map says about itself.
PROGRAMS = False
UNTRIED_BY_DEFAULT: bool | str = False  # the unseen test decides this for releases
FACTS = "facts"  # the facts of a map nobody has tried, but not its recipes: a wrong recipe is followed, a wrong fact is seen


def untried_from(said) -> bool | str:
    """What a setting (ECHO_MAPS_UNTRIED, or "unverified" in an arm file) lets through: "facts", all of it, or nothing."""
    said = str(said or "").strip().lower()
    return FACTS if said == FACTS else said in ("1", "true")



@dataclasses.dataclass(frozen=True)
class Arm:
    arm: str
    app: str = ""
    maps: str = ""
    log: str = ""
    now: tuple[str, ...] = ()
    unverified: bool | str = False
    error: str = ""


def for_task(request: str, library: Callable[[], MapLibrary | None], *, lang: str, tried_file: Path | None = None, env: Mapping[str, str] | None = None) -> "TaskMaps":
    """The maps' part of a task that starts now, as the environment says. ECHO_MAPS_UNTRIED=1 or 0: the one setting for
    recipes and facts from documentation."""
    said = (os.environ if env is None else env).get("ECHO_MAPS_UNTRIED", "").strip()
    return TaskMaps(request, library, lang=lang, arm=read_arm(env), untried=untried_from(said) if said else UNTRIED_BY_DEFAULT, tried_file=tried_file)


def read_arm(env: Mapping[str, str] | None = None) -> Arm | None:
    """The switch, or None when the variable is not set."""
    path = (os.environ if env is None else env).get(VARIABLE, "").strip()
    if not path:
        return None
    try:
        return parse_arm(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as e:
        return Arm("none", error=f"{VARIABLE} could not be read: {type(e).__name__}")


def parse_arm(data: Any) -> Arm:
    def bad(why: str) -> Arm:
        return Arm("none", error=f"{VARIABLE}: {why}")

    if not isinstance(data, dict) or data.get("arm") not in ("right", "wrong", "none"):
        return bad("arm must be right, wrong or none")
    arm, app = data["arm"], canonical_app(str(data.get("app") or ""))
    if arm == "none":
        return Arm("none", app)
    if arm == "right":
        folder = data.get("maps")
        if not isinstance(folder, str) or not Path(folder).is_dir():
            return bad("maps must be a folder that exists")
        return Arm("right", app, maps=folder, unverified=untried_from(data.get("unverified")))
    log, now = data.get("log") or "", data.get("now") or []
    if not app or not isinstance(log, str) or (log and not log.startswith("MAP of")) or not isinstance(now, list) or not all(isinstance(x, str) for x in now):
        return bad("wrong needs an app, a log text that begins with MAP of, and a list of texts for now")
    return Arm("wrong", app, log=log, now=tuple(now))


class _Tried:
    """The maps, with the recipes that worked on this PC marked so."""

    def __init__(self, maps: MapLibrary, here: dict):
        self._maps, self._here = maps, here

    def __getattr__(self, name: str) -> Any:
        return getattr(self._maps, name)

    def get(self, app: str, exe: str = "") -> dict | None:
        return uimap_tried.apply(self._maps.get(app, exe), app, self._here)


class TaskMaps:
    """The maps' part of one task. `library()` gives the maps of a normal run; it is not called when the switch is set."""

    def __init__(self, request: str, library: Callable[[], MapLibrary | None], *, lang: str = "en", arm: Arm | None = None,
                 untried: bool | str = UNTRIED_BY_DEFAULT, tried_file: Path | None = None):
        """`untried`: the one setting for recipes and facts from documentation. `tried_file`: where this PC keeps which
        recipes worked here (uimap_tried.FILE); None keeps and reads nothing."""
        self.request, self.lang, self.arm = request, lang_of(lang) or "en", arm  # "en-US" is "en"
        self.sent: set[str] = set()
        self.used: set[str] = set()
        self.log: list[str] = []  # every line given so far, for the planner's prompt and the recording
        self.now: list[str] = []
        self.ready: list[str] = []  # `do` lines the planner may write in this step
        self.untried = arm.unverified if arm else untried
        self._file = tried_file if arm is None else None
        self._here: dict | None = None
        self._inside: dict[str, str] = {}
        self._given: dict[str, dict] = {}  # app -> the recipe its log line gave
        self._spoke: set[str] = set()  # programs whose map, or the map of the page in them, has said something
        self._at: dict[str, str] = {}  # app -> the screen it was on at the last step
        self.maps = library() if arm is None else MapLibrary(arm.maps, lang=lang) if arm.arm == "right" else None

    @property
    def learns(self) -> bool:
        """May this task be learned from (skills, workflows, app maps)?"""
        return self.arm is None

    def old_hints(self, app: str) -> bool:
        """May app_maps.hints speak for this app? Not beside what its map said in this task, and never in the test. A map
        that has nothing to say here (most of its entries are not tried yet) takes no reviewed route away."""
        return self.arm is None and canonical_app(app) not in self._spoke

    def step(self, app: str, view: list[Seen], *, exe: str = "") -> tuple[list[str], list[str]]:
        """(new lines for the log, lines for this step). Reads a file when an app is first seen: call it off the event loop."""
        app, self.ready = canonical_app(app), []
        new, self.now = self._wrong(app) if self.arm and self.arm.arm == "wrong" else self._right(app, view, exe) if self.maps else ([], [])
        self.log += new
        return new, self.now

    def _wrong(self, app: str) -> tuple[list[str], list[str]]:
        if app != self.arm.app:
            return [], []
        new = [self.arm.log] if self.arm.log and app not in self.sent else []
        self.sent.add(app)
        return new, list(self.arm.now)

    def _right(self, app: str, view: list[Seen], exe: str) -> tuple[list[str], list[str]]:
        if self._file and self._here is None:
            self._here = uimap_tried.read(self._file)
        maps = _Tried(self.maps, self._here or {})
        got = uimap_text.entries_for(maps, app, self.request, view, lang=self.lang, exe=exe, sent=self.sent, allow_unverified=self.untried)
        if any(k != "file_dialog" and not k.startswith("web:") for k, _ in got):
            self._spoke.add(app)
        inside = self.maps.front(app, view)[0]  # a web app, or one of several apps in one program, has its own screens
        if app not in BROWSERS:  # its dialogs do not say which app they belong to: the one that was in front before
            self._inside[app] = inside = inside or self._inside.get(app, "")
        app = inside or app
        self.sent |= {k for k, _ in got} | ({app} if app else set())
        m = maps.get(app, exe) if app else None
        if m and (r := uimap_text.recipe_for(m, self.request, lang=self.lang, allow_unverified=self.untried is True)):
            self._given[app] = r
        if m is None:
            return [t for _, t in got], []
        offered = uimap_programs.offered(m, view, app=app, lang=self.lang, file_time=file_time) if PROGRAMS else []
        self.ready = uimap_text.ready_lines(m, offered, self.request)
        here = current_screen(m, view)
        if here:  # a way that was taken is not said again
            before = self._at.get(app)
            self.used |= {uimap_text.link_id(x) for x in m["links"] if before and before != here and x.get("from") == before and x.get("to") == here}
            self._at[app] = here
        return [t for _, t in got], uimap_text.now_lines(m, view, self.request, lang=self.lang, used=self.used)

    def guards(self, app: str) -> bool:
        """Is the planner following a map's recipe in this program? Then uimap_keys looks before Enter and letters."""
        app = canonical_app(app)
        if self.arm and self.arm.arm == "wrong":
            return app == self.arm.app and "How to" in self.arm.log
        return bool({app, self._inside.get(app, app)} & set(self._given)) or (app in BROWSERS and bool(self._given))

    def stop(self, line: str, look: Look, app: str) -> str:
        """Why this line of the planner is not run, or "". `look` is taken right before it."""
        app = canonical_app(app)
        key, address = self.maps.front(app, look.view) if self.maps else ("", "")
        key = key or self._inside.get(app, "")
        m = self.maps.get(key or app) if self.maps else None
        return uimap_keys.stop_planner(line, look, m, app, self.request, site=key if key != app else "", address=address)

    def expand(self, line: str, view: list[Seen], app: str) -> tuple[uimap_programs.Expansion, dict | None, dict[str, str]]:
        """(a `do` line as Echo lines or why not, the map it is from, what `run` has to know about where it runs). Only
        what was offered in this step."""
        app = canonical_app(app)
        key, address = self.maps.front(app, view) if self.maps else ("", "")
        key = key or self._inside.get(app, "") or app
        m = self.maps.get(key) if self.maps else None
        if not any(line.split('"')[1:2] == r.split('"')[1:2] for r in self.ready):
            return uimap_programs.Expansion(False, error="no such ready-made line is offered here: write the steps yourself"), None, {}
        return (uimap_programs.expand(line, m, view, app=key, lang=self.lang, file_time=file_time), m,
                {"app": key, "site": key if key != app and app in BROWSERS else "", "address": address})

    def finished(self) -> None:
        """Echo finished this task and is sure of it: the recipe it was given counts as tried on this PC. Only when one
        app's recipe was given: with two, nobody knows which one helped. Writes a file: call it off the event loop."""
        if self._file and self.learns and len(self._given) == 1:
            app, r = next(iter(self._given.items()))
            uimap_tried.note(app, r, self.lang, path=self._file)

    def record(self) -> dict[str, Any]:
        """For the task's recording: what the planner was told, word for word."""
        out: dict[str, Any] = {"arm": self.arm.arm if self.arm else "", "log": list(self.log), "now": list(self.now), **({"ready": list(self.ready)} if self.ready else {})}
        if self.arm and self.arm.error:
            out["error"] = self.arm.error
        return out


def file_time(path: str) -> float | None:
    """When the file at this path was last written, None when there is none."""
    try:
        return os.stat(os.path.expandvars(os.path.expanduser(path))).st_mtime
    except (OSError, ValueError):
        return None


READY = "Ready-made for this screen, checked on this app. Write one as shown, with your values in place of the names:"


def in_prompt(parts: list[str], log: list[str], now: list[str], ready: list[str] = ()) -> list[str]:
    """The planner's message parts with the maps in their places: the log lines right after the request, where they never
    move, and this step's lines last, before the final "Write the next lines."."""
    out = list(parts)
    if ready:
        out.insert(max(1, len(out) - 1), READY + "\n" + "\n".join(ready))
    if now:
        out.insert(max(1, len(out) - 1), "Map: " + " ".join(now))
    if log:
        out.insert(1, "Maps (made earlier, the screen decides):\n" + "\n".join(log))
    return out
