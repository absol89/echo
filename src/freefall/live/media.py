"""Echo: the player and the PC's volume, at once, without the planner or a click.

"pause the music", "next song", "volume to 30", "a bit louder", "mute" (English and
Spanish, whole sentences only: anything that asks for more goes the normal way).

The player is reached through Windows' media sessions (media.ps1: this Python has no
WinRT bindings, Windows PowerShell has them built in). Without them: the media keys,
which only toggle, so they are used only when the audio meter says what state we are in.
Volume is Core Audio through ctypes; only the speakers, never a microphone.
ECHO_MEDIA=0 turns all of it off.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

STEP = 10
BACKEND = None  # tests put a fake here


@dataclass(frozen=True)
class Command:
    kind: str  # play pause toggle next previous | set up down mute unmute read
    value: int = 0
    player: str = ""
    bare: bool = False  # one word that may mean something else while a task runs


def enabled() -> bool:
    return os.environ.get("ECHO_MEDIA", "1") != "0" and (BACKEND is not None or sys.platform == "win32")


# ---- spoken forms (accents are taken off before matching) ----

_PLAYERS = {  # spoken name -> parts of the app id Windows reports
    "spotify": ("spotify",), "chrome": ("chrome",), "google chrome": ("chrome",), "edge": ("msedge", "microsoftedge"),
    "firefox": ("firefox", "308046b0af4a39cb"), "brave": ("brave",), "opera": ("opera",), "vivaldi": ("vivaldi",),
    "vlc": ("vlc", "videolan"), "itunes": ("itunes",), "apple music": ("applemusic", "appleinc.applemusic"),
    "media player": ("zunemusic", "zunevideo", "wmplayer"), "windows media player": ("zunemusic", "wmplayer"),
    "tidal": ("tidal",), "deezer": ("deezer",), "amazon music": ("amazonmusic", "amazon.music"),
    "foobar": ("foobar",),
}
_BROWSERS = ("chrome", "msedge", "microsoftedge", "firefox", "308046b0af4a39cb", "brave", "opera", "vivaldi")
_SITES = ("youtube", "netflix")  # played by a browser: which tab is not known
_WHO = "|".join(sorted(map(re.escape, [*_PLAYERS, *_SITES]), key=len, reverse=True))

_WHAT = r"(?:(?:the|my|this|that)\s+)?(?:music|song|video|track|media|movie|film|playback|podcast)"
_AT = rf"(?:\s+(?:on|in)\s+(?P<at>{_WHO}))?"
_WHO_WHAT = rf"(?:(?P<who>{_WHO})(?:\s+(?:music|video))?|(?:the\s+)?(?P<who2>{_WHO})\s+(?:music|video))"
_ES_WHAT = r"(?:(?:la|el|mi|esta|este)\s+)?(?:musica|cancion|video|pelicula|reproduccion|podcast)"
_ES_AT = rf"(?:\s+(?:en|de)\s+(?P<at>{_WHO}))?"

_VOL = r"(?:(?:the\s+|my\s+)?(?:(?:pc|computer|system|speaker|music|video)(?:'s)?\s+)?(?:volume|sound))"
_A_BIT = r"(?:(?:a\s+)?(?:little\s+bit|bit|little|tad|notch)\s+)"
_BIT_AFTER = r"(?:\s+(?:a\s+(?:little\s+bit|bit|little|tad|notch)|some|more))?"
_NUMBER = r"(?P<n>\d{1,3}|zero|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|one hundred|a hundred|hundred)"
_PCT = r"(?:\s*(?:%|percent|per\s+cent))?"
_ES_VOL = r"(?:(?:el\s+)?volumen(?:\s+(?:del|de la)\s+(?:pc|ordenador|computadora|musica|video))?)"
_ES_BIT = r"(?:\s+un\s+poco(?:\s+mas)?|\s+mas)?"
_ES_NUMBER = r"(?P<n>\d{1,3}|cero|diez|veinte|treinta|cuarenta|cincuenta|sesenta|setenta|ochenta|noventa|cien)"
_ES_PCT = r"(?:\s*(?:%|por\s*ciento))?"
_PC = r"(?:(?:the|my)\s+)?(?:pc|computer|system|sound|audio|volume|speakers?|music|video)(?:'s)?(?:\s+(?:sound|audio|volume|speakers?))?"
_ES_PC = r"(?:(?:el|la|los|mi)\s+)?(?:pc|ordenador|computadora|sonido|audio|volumen|altavoces|musica|video)(?:\s+del\s+(?:pc|ordenador))?"

_NUMBERS = {w: i * 10 for i, w in enumerate("zero ten twenty thirty forty fifty sixty seventy eighty ninety".split())}
_NUMBERS |= {w: i * 10 for i, w in enumerate("cero diez veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa".split())}
_NUMBERS |= {"one hundred": 100, "a hundred": 100, "hundred": 100, "cien": 100}

_FORMS: list[tuple[str, str, int]] = [  # (kind, whole-sentence pattern, fixed value)
    ("pause", rf"pause(?:\s+{_WHAT})?{_AT}|(?:pause|stop)\s+{_WHO_WHAT}|stop\s+(?:playing\s+)?{_WHAT}{_AT}|stop\s+playing|"
              rf"pausa(?:r)?(?:\s+{_ES_WHAT})?{_ES_AT}|(?:pausa(?:r)?)\s+(?P<who3>{_WHO})|pon(?:le)?\s+(?:en\s+)?pausa(?:\s+{_ES_WHAT})?|"
              rf"(?:para(?:r)?|deten(?:er)?)\s+{_ES_WHAT}{_ES_AT}", 0),
    ("play", rf"(?:un\s?pause|resume|play)\s+{_WHAT}{_AT}|play|unpause|"
             rf"(?:resume|unpause|play)\s+{_WHO_WHAT}|(?:continue|keep)\s+playing(?:\s+{_WHAT})?|resume\s+playback|"
             rf"(?:reanuda(?:r)?|continua(?:r)?|reproduce|reproducir)\s+{_ES_WHAT}{_ES_AT}|dale\s+(?:al\s+)?play|pon(?:le)?\s+play|"
             r"quita(?:r)?\s+la\s+pausa", 0),
    ("toggle", rf"play\s*(?:/|-|\s)\s*pause|play\s+or\s+pause|toggle\s+(?:{_WHAT}|play\s*/?\s*pause){_AT}", 0),
    ("next", rf"(?:(?:play|skip\s+to|go\s+to)\s+)?(?:the\s+)?next\s+(?:song|track|video){_AT}|skip\s+(?:this\s+|the\s+|that\s+)?(?:song|track){_AT}|"
             rf"(?:(?:pon|pasa\s+a|salta\s+a)\s+)?(?:la\s+|el\s+)?siguiente\s+(?:cancion|tema|pista|video){_ES_AT}|"
             r"(?:(?:pon|pasa\s+a)\s+)?(?:la\s+)?cancion\s+siguiente|(?:salta|saltate|pasa)\s+(?:esta\s+|la\s+|de\s+)?cancion", 0),
    ("previous", rf"(?:(?:play|skip\s+to|go\s+to|go\s+back\s+to)\s+)?(?:the\s+)?previous\s+(?:song|track|video){_AT}|go\s+back\s+(?:a|one)\s+(?:song|track){_AT}|"
                 rf"(?:(?:pon|vuelve\s+a)\s+)?(?:la\s+|el\s+)?(?:(?:cancion|tema|pista|video)\s+anterior|anterior\s+(?:cancion|tema|pista|video)){_ES_AT}", 0),
    ("set", rf"(?:(?:set|put|turn|change|make|lower|raise|increase|decrease|reduce)\s+)?(?:(?:up|down)\s+)?{_VOL}(?:\s+(?:up|down))?(?:\s+(?:to|at))?\s+{_NUMBER}{_PCT}|"
            rf"{_NUMBER}{_PCT}\s+volume|(?:(?:pon|sube|baja|ajusta|deja|cambia)\s+)?{_ES_VOL}(?:\s+(?:a|al|en))?\s+(?:el\s+)?{_ES_NUMBER}{_ES_PCT}", 0),
    ("set", rf"(?:(?:set|put|turn)\s+)?{_VOL}\s+(?:up\s+)?(?:to\s+)?(?:max|maximum|full)|(?:max|maximum|full)\s+volume|"
            rf"(?:(?:pon|sube)\s+)?{_ES_VOL}\s+al\s+maximo", 100),
    ("set", rf"(?:(?:set|put|turn)\s+)?{_VOL}\s+(?:to\s+|at\s+)?half|half\s+volume|(?:(?:pon|baja|sube)\s+)?{_ES_VOL}\s+a\s+la\s+mitad", 50),
    ("up", rf"{_VOL}\s+up(?:\s+by\s+(?P<n>\d{{1,3}}){_PCT})?{_BIT_AFTER}|turn\s+(?:it|{_VOL}|{_WHAT})\s+up{_BIT_AFTER}|"
           rf"turn\s+up\s+(?:it|{_VOL}|{_WHAT}){_BIT_AFTER}|{_A_BIT}?(?:louder|more\s+volume){_BIT_AFTER}|"
           rf"make\s+it\s+{_A_BIT}?louder{_BIT_AFTER}|(?:raise|increase)\s+{_VOL}(?:\s+by\s+(?P<n2>\d{{1,3}}){_PCT})?{_BIT_AFTER}|"
           rf"(?:sube(?:le)?|subir|aumenta)\s+(?:{_ES_VOL}|la\s+musica){_ES_BIT}|sube(?:le)?\s+un\s+poco\s+{_ES_VOL}|"
           r"(?:un\s+poco\s+)?mas\s+(?:alto|fuerte|volumen)(?:\s+por\s+favor)?|ponlo\s+mas\s+(?:alto|fuerte)", 0),
    ("down", rf"{_VOL}\s+down(?:\s+by\s+(?P<n>\d{{1,3}}){_PCT})?{_BIT_AFTER}|turn\s+(?:it|{_VOL}|{_WHAT})\s+down{_BIT_AFTER}|"
             rf"turn\s+down\s+(?:it|{_VOL}|{_WHAT}){_BIT_AFTER}|{_A_BIT}?(?:quieter|less\s+volume){_BIT_AFTER}|"
             rf"make\s+it\s+{_A_BIT}?quieter{_BIT_AFTER}|(?:lower|decrease|reduce)\s+{_VOL}(?:\s+by\s+(?P<n2>\d{{1,3}}){_PCT})?{_BIT_AFTER}|"
             rf"(?:baja(?:le)?|bajar|reduce)\s+(?:{_ES_VOL}|la\s+musica){_ES_BIT}|baja(?:le)?\s+un\s+poco\s+{_ES_VOL}|"
             r"(?:un\s+poco\s+)?(?:mas\s+(?:bajo|flojo)|menos\s+volumen)|ponlo\s+mas\s+bajo", 0),
    ("mute", rf"mute(?:\s+(?:{_PC}|everything|it))?|silence\s+{_PC}|turn\s+off\s+(?:the\s+)?sound|"
             rf"silencia(?:r)?(?:\s+{_ES_PC})?|quita(?:r)?\s+(?:el\s+)?sonido|mutea(?:r)?(?:\s+{_ES_PC})?", 0),
    ("unmute", rf"unmute(?:\s+(?:{_PC}|everything|it))?|turn\s+(?:the\s+)?sound\s+(?:back\s+)?on|"
               r"quita(?:r)?\s+el\s+silencio|(?:activa|pon|devuelve)\s+(?:el\s+)?sonido", 0),
    ("read", rf"(?:what(?:'s|\s+is)|tell\s+me)\s+{_VOL}(?:\s+level)?(?:\s+(?:at|set\s+to))?|(?:what\s+)?volume\s+level|how\s+loud\s+is\s+(?:it|{_VOL})|"
             r"(?:cual\s+es|a\s+cuanto\s+esta|como\s+esta|que)\s+(?:el\s+)?volumen(?:\s+(?:hay|tiene(?:\s+el\s+pc)?))?", 0),
]


def _numbered(pattern: str) -> re.Pattern:
    """One name may stand in several branches: (?P<at>..) becomes at_0, at_1..."""
    seen = itertools.count()
    return re.compile(re.sub(r"\(\?P<(\w+?)\d?>", lambda m: f"(?P<{m[1]}_{next(seen)}>", pattern))


_COMPILED = [(k, _numbered(p), v) for k, p, v in _FORMS]
_LEAD = re.compile(r"^(?:(?:hey|ok|okay|oye)\s+)?(?:echo\s+)?(?:(?:please|can\s+you|could\s+you|would\s+you|por\s+favor|puedes|podrias)\s+)*")
_TRAIL = re.compile(r"(?:\s+(?:please|for\s+me|now|echo|por\s+favor|porfa|ahora))+$")
_RAISE = ("up", "raise", "increase", "sube", "subir", "aumenta")
_BY = re.compile(r"^(?!.*\b(?:to|at|a|al|en)\b(?!\s+hundred)).*?\b(up|down|raise|increase|lower|decrease|reduce|sube|baja)\b")
_BARE = {"pause", "play", "pausa", "unpause"}


def parse(text: str) -> Command | None:
    """The command when the whole sentence is one, else None."""
    if not isinstance(text, str) or "\n" in text or len(text) > 90:
        return None
    s = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    s = re.sub(r"[,;¿¡]", " ", s.replace("’", "'")).strip(" .!?")
    s = " ".join(s.split())
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    if not s:
        return None
    for kind, rx, fixed in _COMPILED:
        if not (m := rx.fullmatch(s)):
            continue
        got = {k.rsplit("_", 1)[0]: v for k, v in m.groupdict().items() if v}
        player = got.get("at") or got.get("who") or ""
        n = got.get("n")
        value = fixed
        if n:
            value = _NUMBERS[n] if n in _NUMBERS else int(n)
            if value > 100:
                return None
        elif kind in ("up", "down"):
            value = STEP
        if kind == "set" and n and (way := _BY.search(s)):  # "volume up 10" is 10 more, "volume up to 10" is 10
            kind = "up" if way[1] in _RAISE else "down"
        return Command(kind, value, player, s in _BARE)
    return None


_LINE = re.compile(r"^\s*(?:media\s+(?P<media>pause|play|toggle|next|back|previous)|sound\s+(?P<sound>\d{1,3}|up|down|mute|unmute))\s*%?\s*$", re.I)
LINE_VERB = re.compile(r"\s*(?:media\s+(?:pause|play|toggle|next|back|previous)|sound\s+(?:\d{1,3}|up|down|mute|unmute))\b", re.I)


def parse_line(line: str) -> Command | None:
    """The planner's `media pause|play|next|back` and `sound 30|up|down|mute|unmute`."""
    if not (m := _LINE.match(line or "")):
        return None
    if media := (m["media"] or "").lower():
        return Command("previous" if media == "back" else media)
    sound = m["sound"].lower()
    if sound.isdigit():
        return Command("set", min(int(sound), 100))
    return Command(sound, STEP if sound in ("up", "down") else 0)


# A call app in front: "mute" alone may mean the microphone, which is not ours to touch.
_CALL = re.compile(r"\b(?:zoom|teams|ms-teams|webex|discord|skype|slack|whatsapp|telegram|facetime|meet|meeting|call|llamada|reunion)\b", re.I)


# Where sound belongs to the work: "mute the music" is about a clip or a track there, not about this PC.
_EDITOR = re.compile(r"premiere|after ?effects|afterfx|audition|audacity|capcut|clipchamp|resolve|vegas|filmora|shotcut|kdenlive|obs64|obs studio|"
                     r"ableton|fl ?studio|fl64|reaper|cubase|musescore|blender|powerpnt|powerpoint|handbrake|photos", re.I)
_THIS_PC = re.compile(rf"\b(?:pc|computer|system|speakers?|ordenador|computadora|altavoces|{_WHO})\b", re.I)
_A_VIDEO = re.compile(r"\b(?:video|vídeo|movie|film|pel[ií]cula|podcast|this|that|est[ae])\b", re.I)


def for_words(text: str, front: str = "") -> Command | None:
    """parse(), minus what is left to the normal way because of the window in front."""
    cmd = parse(text)
    if cmd and _EDITOR.search(front or "") and not _THIS_PC.search(text):
        return None
    if cmd and cmd.kind == "play" and not cmd.player and _A_VIDEO.search(text):
        return None  # the one on the page: Windows may only know a paused music player
    if cmd and cmd.kind in ("mute", "unmute") and _CALL.search(front or ""):
        if re.sub(r"\W+", " ", text.lower()).strip() in ("mute", "unmute", "mute it", "unmute it", "silencia", "silenciar", "mutea"):
            return None
    return cmd


# ---- doing it ----


class Unavailable(Exception):
    """Media sessions cannot be reached; nothing was sent."""


class Unsure(Exception):
    """Sent, but no answer: never send it a second time."""


def _choose(cmd: Command, sessions: list[dict]) -> tuple[str, int] | str | None:
    """(verb, session index), or what to say instead, or None for the normal way."""
    rows = list(enumerate(sessions))
    if cmd.player:
        parts = _BROWSERS if cmd.player in _SITES else _PLAYERS[cmd.player]
        rows = [(i, s) for i, s in rows if any(p in s["app"].lower() for p in parts)]
        if cmd.player in _SITES and len(rows) > 1:
            playing = [r for r in rows if r[1]["status"] == "Playing"]
            if len(playing) != 1:
                return None  # which tab is not known here
            rows = playing
        if not rows:
            # To start it, the planner may open it; to stop it there is nothing to do.
            return None if cmd.kind in ("play", "toggle") or cmd.player in _SITES else f"{cmd.player.title()} isn't playing."
    rows.sort(key=lambda r: not r[1].get("current"))
    playing = [r for r in rows if r[1]["status"] == "Playing"]
    if cmd.kind == "pause":
        return ("pause", playing[0][0]) if playing else "Nothing is playing."
    if cmd.kind == "play":
        if playing:
            return "Already playing."
        return ("play", rows[0][0]) if rows else "Nothing to play." if cmd.bare else None  # the planner opens a player
    if cmd.kind == "toggle":
        if playing:
            return "pause", playing[0][0]
        return ("play", rows[0][0]) if rows else "Nothing to play."
    target = playing or rows
    return (cmd.kind, target[0][0]) if target else "Nothing is playing."


_SAID = {"pause": "Paused.", "play": "Playing.", "next": "Next.", "previous": "Previous."}


def _transport(cmd: Command, b) -> str | None:
    note: dict = {}

    def pick(sessions):
        note["got"] = got = _choose(cmd, sessions)
        return got if isinstance(got, tuple) else None

    try:
        ok = b.transport(pick)
    except Unavailable:
        return _by_keys(cmd, b)
    except Unsure:
        return "I couldn't confirm that."
    got = note.get("got")
    if isinstance(got, tuple):
        return _SAID[got[0]] if ok else None
    if got == "Nothing is playing." and cmd.kind == "pause" and not cmd.player and b.sounding():
        return None  # something is heard that Windows lists no player for: the planner finds it
    return got


def _by_keys(cmd: Command, b) -> str | None:
    """The media keys only toggle and go to whatever Windows picks."""
    if cmd.player:
        return None
    heard = b.sounding()
    if cmd.kind == "pause":
        if not heard:
            return None  # the key would START music
        b.key("play_pause")
        return "Paused."
    if cmd.kind == "play":
        if heard:
            return None  # the music, a game or a call: not known, and the key might stop it
        b.key("play_pause")
        return "Playing."
    if cmd.kind == "toggle":
        b.key("play_pause")
        return "Done."
    if not heard:
        return None
    b.key("next" if cmd.kind == "next" else "previous")
    return _SAID[cmd.kind]


def run(cmd: Command, backend=None) -> str | None:
    """Do it and give the short answer; None: not done, go the normal way."""
    b = backend or BACKEND or Windows()
    try:
        if cmd.kind in ("play", "pause", "toggle", "next", "previous"):
            return _transport(cmd, b)
        level, muted = b.volume()
        if cmd.kind == "read":
            return f"Volume {level}, muted." if muted else f"Volume {level}."
        if cmd.kind in ("mute", "unmute"):
            b.set_mute(cmd.kind == "mute")
            return "Muted." if cmd.kind == "mute" else "Unmuted."
        new = cmd.value if cmd.kind == "set" else max(0, min(100, level + (cmd.value if cmd.kind == "up" else -cmd.value)))
        b.set_volume(new)
        if muted and new and cmd.kind != "down":
            b.set_mute(False)
        return f"Volume {new}." + (" Still muted." if muted and cmd.kind == "down" else "")
    except Exception:
        return None


# ---- Windows ----

_SCRIPT = Path(__file__).with_name("media.ps1")
_VK = {"next": 0xB0, "previous": 0xB1, "play_pause": 0xB3}


class Windows:
    def transport(self, pick, timeout: float = 6.0) -> bool | None:
        """List the sessions, let `pick` choose, do it. None: nothing was chosen."""
        exe = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        try:
            p = subprocess.Popen(
                [str(exe), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            raise Unavailable(str(e)) from e
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        try:
            try:
                sessions = json.loads(p.stdout.readline())["sessions"]
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise Unavailable("media sessions cannot be read") from e
            chosen = pick(sessions)
            if chosen is None:
                p.stdin.write("\n")
                p.stdin.close()
                return None
            try:
                p.stdin.write(f"{chosen[0]} {chosen[1]}\n")
                p.stdin.close()
                return bool(json.loads(p.stdout.readline())["ok"])
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise Unsure("no answer") from e
        finally:
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
            timer.cancel()
            for f in (p.stdin, p.stdout):
                try:
                    f.close()
                except OSError:
                    pass

    def volume(self) -> tuple[int, bool]:
        from ctypes import POINTER, byref, c_float, c_int

        with _endpoint(_IID_VOLUME) as (call, ptr):
            level, muted = c_float(), c_int()
            call(ptr, 9, [POINTER(c_float)], byref(level))  # GetMasterVolumeLevelScalar
            call(ptr, 15, [POINTER(c_int)], byref(muted))  # GetMute
            return round(level.value * 100), bool(muted.value)

    def set_volume(self, percent: int) -> None:
        from ctypes import c_float, c_void_p

        with _endpoint(_IID_VOLUME) as (call, ptr):
            call(ptr, 7, [c_float, c_void_p], max(0, min(100, percent)) / 100, None)  # SetMasterVolumeLevelScalar

    def set_mute(self, on: bool) -> None:
        from ctypes import c_int, c_void_p

        with _endpoint(_IID_VOLUME) as (call, ptr):
            call(ptr, 14, [c_int, c_void_p], int(on), None)  # SetMute

    def sounding(self) -> bool:
        """Is anything coming out of the speakers (watched for 0.4 s)."""
        from ctypes import POINTER, byref, c_float

        with _endpoint(_IID_METER) as (call, ptr):
            for _ in range(8):
                peak = c_float()
                call(ptr, 3, [POINTER(c_float)], byref(peak))  # GetPeakValue
                if peak.value > 0.001:
                    return True
                time.sleep(0.05)
        return False

    def key(self, name: str) -> None:
        import ctypes

        for flags in (1, 3):  # extended key: down, up
            ctypes.windll.user32.keybd_event(_VK[name], 0, flags, 0)


_CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
_IID_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
_IID_METER = "{C02216F6-8C67-4B5B-9D00-D008E73E0064}"


@contextmanager
def _endpoint(iid: str):
    """An interface of the default speakers (never a microphone), with a way to call its methods."""
    import ctypes
    from ctypes import HRESULT, byref, c_int, c_void_p, c_ulong

    ole = ctypes.OleDLL("ole32")

    class GUID(ctypes.Structure):
        _fields_ = [("raw", ctypes.c_byte * 16)]

    def guid(text):
        g = GUID()
        ole.CLSIDFromString(ctypes.c_wchar_p(text), byref(g))
        return g

    def call(ptr, index, types, *args):
        table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
        ctypes.WINFUNCTYPE(HRESULT, c_void_p, *types)(table[index])(ptr, *args)  # a failed HRESULT raises OSError

    def release(ptr):
        if ptr:
            table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
            ctypes.WINFUNCTYPE(c_ulong, c_void_p)(table[2])(ptr)

    try:
        ole.CoInitializeEx(None, 0)
        ours = True
    except OSError:  # this thread already has COM, in another mode
        ours = False
    enumerator, device, out = c_void_p(), c_void_p(), c_void_p()
    try:
        ole.CoCreateInstance(byref(guid(_CLSID_ENUMERATOR)), None, 23, byref(guid(_IID_ENUMERATOR)), byref(enumerator))
        call(enumerator, 4, [c_int, c_int, c_void_p], 0, 1, byref(device))  # GetDefaultAudioEndpoint(render, multimedia)
        call(device, 3, [c_void_p, c_int, c_void_p, c_void_p], byref(guid(iid)), 23, None, byref(out))  # Activate
        yield call, out
    finally:
        for p in (out, device, enumerator):
            release(p)
        if ours:
            ole.CoUninitialize()
