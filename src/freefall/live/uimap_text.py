"""What a planner reads from an app map, for any model. Pure functions: map + controls on screen + request -> text.

`log_entry`: once, when an app first comes to the front in a task, as one line added to the end of the growing log
(so the saved prompt before it stays valid). `now_lines`: each step, where you are and at most 2 ways on, for the part
of the prompt that changes anyway. Both are "" or [] when nothing fits the request: a map line about something else
does harm. Everything is said in words, never as a command: a small model copies command text that stands in its prompt.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path

from .skills import _stems
from .uimap import Seen, current_screen, fold, link_key, link_names, mark, usable
from .uimap_programs import arg_names

LOG_TOKENS = 250
RECIPE_TOKENS = 450  # only when a recipe fits the request well
NOW_TOKENS = 100
MAX_FACTS = 5
UNTRIED = "From documentation, not tried here:"  # said before every recipe and fact nobody has tried, when they are sent at all
MAX_WAYS = 3
_FEW_WORDS = {"image", "tab", "size", "box", "app", "file", "document", "window", "button", "menu", "text", "page", "screen", "setting", "item", "work", "thing", "turn",
              "para", "por", "con", "que", "del", "los", "las", "una", "abre", "pon", "haz"}
# Words of any request, whatever it is about. Few maps use some of them, so the table below takes them for a topic:
# "do this only on the page in front" brought the shortcut of the find bar, "the last one" the last tab.
_EVERYDAY = """above again already also always another anything around away back because before behind below best between both bring button
click current different done down each either else end every everything exact exactly few field fill first five following four front give goes going
good here icon instead itself keep kind know last later less like list long look made many may maybe message more most move much must near never new
next nothing now number off often once order other over own part place previous same say second see several she short should show since small some
something soon start stay stop submit such sure take tell than their them there these thing think third those three through time today together too
two under until upon wait way well were where whether which while who whole why within without word work would write wrong yes yet""".split()
# In which share of all maps a word stands, for the words in a tenth of them or more. "Turn" is in half of them and
# "subtitle" in three: only the second says what a request is about, however often one map uses it.
# Made by: python -m freefall.live.uimap_text FOLDER_WITH_MAPS
WORDS_FILE = Path(__file__).with_name("maps") / "_words.json"
try:
    _SHARE: dict[str, float] = json.loads(WORDS_FILE.read_text(encoding="utf-8"))["share"]
except (OSError, ValueError, KeyError):
    _SHARE = {}
_COMMON = {s for w in (*_FEW_WORDS, *_EVERYDAY) for s in _stems(w)} | {w for w, share in _SHARE.items() if share >= 0.6}


def _weight(word: str) -> float:
    """1 for a word that belongs to few apps, down to 0.1 for one that is in every map."""
    share = _SHARE.get(word, 0.0)
    return min(0.3 if word in _COMMON else 1.0, max(0.1, -math.log10(share)) if share > 0.1 else 1.0)


def tokens(text: str) -> int:
    """An upper guess, the same for every model: real counts are about a fifth lower for English."""
    return math.ceil(max(len(text.encode("utf-8")) / 3.5, len(re.findall(r"\w+|[^\w\s]", text))))


def _words(text: str) -> set[str]:
    said = fold(text)
    return _stems(said) | ({"pag"} if re.search(r"\bpages?\b", said) else set())  # nothing in a browser tip, but "page numbers" in Word


_ADDRESS = re.compile(r"\bhttps?://\S+|\b(?:localhost|127\.0\.0\.1)\S*", re.I)
_PATH = re.compile(r"\b[a-z]:\\[^\s\"',;]*|(?:[\w.-]+\\)+[\w.-]*", re.I)
_WHERE = re.compile(r"(?:\bdo (?:this|it|that) )?\bonly (?:on|in) the (?:page|window|tab|app)\b[^.\n]*\bin front\b\.?", re.I)
# What a browser's own map is about. Any other request in a browser is about the web page in it, and there these facts only distract.
_OF_THE_BROWSER = re.compile(
    r"\b(?:tabs?|bookmark\w*|favou?rites?|reading list|history|brows(?:er|ing) \w+|downloads?|downloaded|incognito|inprivate|private (?:window|tab|brows\w+)|new window"
    r"|zoom\w*|(?:page|text|letters|everything) (?:bigger|larger|smaller)|print (?:this|it|out|the (?:page|article|site|tab))|print(?:er|ing| preview)|pdf|translat\w*|extensions?|add-?ons?|cookies?|cache|reload|refresh|address bar|search engine|home ?page"
    r"|start-?up|read(?:ing)? (?:\w+ ){0,3}aloud|reader|screenshots?|full ?screen|notifications?|default browser|(?:saved?|stored|show my|forgot\w*) (?:\w+ )?passwords?"
    r"|password manager|autofill|(?:un)?mute|sound|profiles?|sidebar|collections|developer tools|devtools|source code|task manager|flags"
    r"|(?:camera|microphone|location|pop-?ups?) (?:permission|access|block\w*)|(?:allow|block)\w* (?:\w+ ){0,3}(?:camera|microphone|location|pop-?ups?)"
    r"|save (?:this|the|that) (?:page|image|picture|photo|site|website)|find .* on (?:this|the) page|(?:chrome|edge|firefox|browser)(?:'s)? settings|dark mode|update (?:chrome|edge|firefox))\b", re.I)


_AGAIN = re.compile(r"\(The screen check did not confirm.*", re.S)  # Echo's own words, added when a task is tried again


@lru_cache(maxsize=64)
def _plain(request: str) -> str:
    """The request without what says nothing about its topic: web addresses, folders (the kind of file stays) and the
    sentence that says which window it is about."""
    said = _WHERE.sub(" ", _ADDRESS.sub(" ", _AGAIN.sub(" ", request)))
    return _PATH.sub(lambda m: " " + (re.search(r"\.[a-z0-9]{2,4}$", m[0], re.I) or [""])[0] + " ", said)


def _of_the_browser(request: str) -> bool:
    return not _WHERE.search(request) and bool(_OF_THE_BROWSER.search(_plain(request)))


def _worth(request: str, texts: list[set[str]]) -> dict[str, float]:
    """The request's words that occur in the map. Everyday words say little; one that few entries have says a bit more."""
    out = {}
    for w in _words(_plain(request)):
        n = sum(w in t for t in texts)
        if n:
            out[w] = _weight(w) / n**0.25
    return out


def _about(request: str, said: set[str], own: set[str] | frozenset = frozenset()) -> bool:
    """Do these words speak of the request? One word that few apps use is enough ("subtitles"), or most of the request
    in everyday ones ("add page numbers"). `own`: the words of the app's name, which its whole map is about."""
    asked = _words(_plain(request))
    shared = asked & said
    return bool(shared - _COMMON - own) or (len(shared) >= 2 and len(shared) >= 0.6 * len(asked))


def _sendable(fact: dict, lang: str) -> bool:
    return usable(fact, lang) or bool(fact.get("safe_unverified") and fact.get("status") in (None, "unverified", "seen") and not fact.get("other_language"))


def _title(app_map: dict) -> str:
    return str(app_map.get("title") or app_map.get("app") or "")


def _name_of(app_map: dict, sid: str, lang: str) -> str:
    """The screen's own title in the display language, or its id in words."""
    for m in (app_map["screens"].get(sid) or {}).get("mark") or []:
        if isinstance(m, dict) and str(m.get("kind")).lower() in ("window", "dialog") and isinstance(m.get("names"), dict):
            if n := m["names"].get(lang):
                return str(n[0] if isinstance(n, list) else n)
        elif isinstance(m, str) and lang == "en" and m.lower().startswith(("window ", "dialog ")):
            return m.split(" ", 1)[1].split("|")[0]
    return "main window" if sid == "main" else sid.replace("_", " ")


def _step_words(link: dict, lang: str) -> str:
    names = link_names(link, lang)
    if not names:
        return ""
    marks = [mark(h) for h in link.get("how") or []]
    first = f"{names[0]} menu" if len(names) > 1 or (marks and marks[0] and marks[0].kind == "menu") else names[0]
    key = link_key(link, lang)
    return ", then ".join([first, *names[1:]]) + (f" (shortcut {key})" if key else "")


def _ways(app_map: dict, start: str, lang: str, used: frozenset | set = frozenset()) -> dict[str, list[dict]]:
    """The shortest known chain of links to every screen that can be reached from `start`."""
    out, queue = {start: []}, deque([start])
    while queue:
        here = queue.popleft()
        if len(out[here]) >= 4:
            continue
        for link in app_map.get("links") or []:
            to = link.get("to")
            if link.get("from") == here and to and to not in out and usable(link, lang) and link_id(link) not in used \
                    and _step_words(link, lang):
                out[to] = [*out[here], link]
                queue.append(to)
    del out[start]
    return out


def ready_lines(app_map: dict | None, names: list[str], request: str, limit: int = 3) -> list[str]:
    """`do` lines of the offered programs that are about this request, the best first. These are meant to be copied."""
    said = {n: _words(f"{n.replace('_', ' ')} {app_map['programs'][n].get('does') or ''}") for n in names} if app_map else {}
    worth = _worth(request, list(said.values()))
    ranked = sorted(((sum(worth[w] for w in worth if w in s), n) for n, s in said.items() if len(set(worth) & s) >= 2 and set(worth) & s - _COMMON), key=lambda x: (-x[0], x[1]))
    out: list[str] = []
    for _, n in ranked[:limit]:
        p = app_map["programs"][n]
        line = " ".join([f'do "{n}"', *(f'"{a}"' for a in arg_names(p))]) + f"   {str(p.get('does') or n.replace('_', ' ')).strip().rstrip('.')}"
        if tokens("\n".join([*out, line])) <= NOW_TOKENS:
            out.append(line)
    return out


def link_id(link: dict) -> str:
    return f"{link.get('from')}>{link.get('to')}>{'|'.join(map(str, link.get('how') or []))}"


def _screen_words(app_map: dict, sid: str, chain: list[dict], lang: str) -> tuple[set[str], set[str]]:
    """(words of the way there and of the screen's title, words of what is on it)"""
    screen = app_map["screens"].get(sid) or {}
    title = _words(" ".join([*link_names(chain[-1], lang)[-1:], _name_of(app_map, sid, lang)]))
    items = []
    for m in map(mark, [*(screen.get("mark") or []), *(screen.get("items") or [])]):
        if m and m.kind != "window":
            items += [n for la, n in m.names if la in ("", lang)]
    return title, _words(" ".join(items)) - title


def _best_screens(app_map: dict, start: str, request: str, lang: str, used=frozenset()) -> list[tuple[float, str, list[dict], set[str]]]:
    ways = _ways(app_map, start, lang, used)
    said = {sid: _screen_words(app_map, sid, chain, lang) for sid, chain in ways.items()}
    worth = _worth(request, [a | b for a, b in said.values()])
    out = []
    for sid, (title, items) in said.items():
        hit = {w for w in worth if w in title or w in items}
        score = sum(worth[w] * (1 if w in title else 0.6) for w in hit)
        if hit - _COMMON and score >= 0.25:
            out.append((score, sid, ways[sid], hit))
    # The nearest of those that fit equally well.
    return sorted(out, key=lambda x: (-x[0], len(x[2]), x[1]))


def _asked(request: str, hit: set[str]) -> str:
    """The request's own words behind a match, to say what a way is for."""
    words = [w for w in re.findall(r"[^\W\d_]{3,}", request) if _words(w) & hit]
    return " ".join(dict.fromkeys(w.lower() for w in words))[:40]


def _recipe(app_map: dict, request: str, lang: str, unverified: bool) -> dict | None:
    """The one recipe that is clearly about this request: most words of its goal are asked for, and no other is as near."""
    options = [r for r in app_map.get("recipes") or [] if usable(r, lang) or (unverified and r.get("status") != "refuted")]
    asked, goals = _words(_plain(request)), [_words(r["goal"]) for r in options]
    worth = _worth(request, goals)
    ranked = []
    for r, goal in zip(options, goals):
        shared = goal & asked
        part = sum(map(_weight, shared)) / (sum(map(_weight, goal)) or 1)
        # One word is enough when it is half of the goal and few apps know it: "make a thumbnail".
        if (part >= 0.4 if len(shared) >= 2 else part >= 0.5 and _weight(*shared) == 1) and shared - _COMMON:
            ranked.append((part * sum(worth[w] for w in shared), r))
    ranked.sort(key=lambda x: -x[0])
    if not ranked or (len(ranked) > 1 and ranked[1][0] >= 0.95 * ranked[0][0]):
        return None
    return ranked[0][1]


def recipe_for(app_map: dict | None, request: str, *, lang: str = "en", allow_unverified: bool = False) -> dict | None:
    """The recipe `log_entry` gives for this request, or None: what to mark as tried once the task is done."""
    r = _recipe(app_map, request, lang, allow_unverified) if app_map and request.strip() else None
    return r if r and tokens(f"MAP of {_title(app_map)}: {UNTRIED} {recipe_words(r)}") <= RECIPE_TOKENS else None


class Line:
    """One log line, filled while it fits: what was tried first, then the label and what was not."""

    def __init__(self, title: str, limit: int):
        self.head, self.limit, self.tried, self.untried = f"MAP of {title}: ", limit, [], []

    def add(self, text: str, tried: bool) -> bool:
        part = self.tried if tried else self.untried
        part.append(text)
        if tokens(self.text()) > self.limit:
            part.pop()
            return False
        return True

    def text(self) -> str:
        parts = [*self.tried, *([UNTRIED, *self.untried] if self.untried else [])]
        return self.head + " ".join(parts) if parts else ""


def recipe_words(r: dict) -> str:
    end = lambda t: t.strip().rstrip(".;")  # noqa: E731
    needs = r.get("needs") or ""
    needs = "; ".join(map(str, needs)) if isinstance(needs, list) else needs
    steps = " ".join(f"({n}) {end(s['do'])}; check: {end(s['check'])}." for n, s in enumerate(r["steps"], 1))
    return (f"How to {end(r['goal'])[:1].lower() + end(r['goal'])[1:]}: " + (f"needs {end(needs)}. " if needs else "") + steps
            + (f" Usual mistake: {end(r['usual_mistake'])}." if r.get("usual_mistake") else ""))


def log_entry(app_map: dict | None, request: str, view: list[Seen] | None = None, *, lang: str = "en",
              allow_unverified: bool = False, on_screen: bool = False) -> str:
    """One line for the log, or "". At most LOG_TOKENS, or RECIPE_TOKENS when a recipe fits well. `allow_unverified` is
    the one setting for what nobody has tried yet: at most one recipe and the facts, in words and labelled as such;
    never a way from screen to screen, and never a program. `on_screen`: the map is about the window that is up, so any
    shared word will do."""
    if not app_map or not request.strip():
        return ""
    recipe = recipe_for(app_map, request, lang=lang, allow_unverified=allow_unverified is True)  # "facts" is without recipes
    line = Line(_title(app_map), RECIPE_TOKENS if recipe else LOG_TOKENS)
    if recipe:
        line.add(recipe_words(recipe), usable(recipe, lang))
    start = (current_screen(app_map, view) if view else "") or "main"
    if start in app_map["screens"]:
        for _, sid, chain, _ in _best_screens(app_map, start, request, lang)[:MAX_WAYS]:
            line.add(f"{_name_of(app_map, sid, lang)} is reached by {', then '.join(_step_words(x, lang) for x in chain)}.", True)
    facts = [f for f in app_map.get("facts") or [] if _sendable(f, lang) or (allow_unverified and f.get("status") != "refuted" and not f.get("other_language"))]
    said = [_words(f["text"]) for f in facts]
    worth, own = _worth(request, said), _words(f"{_title(app_map)} {app_map.get('app') or ''}")
    ranked = sorted(((sum(worth[w] for w in worth if w in s), i) for i, s in enumerate(said) if (set(worth) & s if on_screen else _about(request, s, own))),
                    key=lambda x: (-x[0], x[1]))
    n = 0
    for score, i in ranked:
        if n >= MAX_FACTS or score < ranked[0][0] / 2:
            break
        n += line.add(facts[i]["text"].strip().rstrip(".") + ".", usable(facts[i], lang))
    return line.text()


def entries_for(maps, app: str, request: str, view: list[Seen], *, lang: str = "en", exe: str = "", sent: frozenset | set = frozenset(),
                allow_unverified: bool = False) -> list[tuple[str, str]]:
    """Everything the log should get now, as (key, line): the map of the app in front, the shared Open and Save windows
    when one is up, and the kind of web page in a browser. Each key once in a task: put it in `sent` afterwards, also
    when nothing came back for the app itself."""
    from . import uimap_web
    from .skills import BROWSERS

    out = []
    inside = maps.front(app, view)[0] if app else ""
    site = inside if inside != app else ""
    if site and site not in sent:  # the app inside comes before the program around it
        out.append((site, log_entry(maps.get(site), request, view, lang=lang, allow_unverified=allow_unverified)))
    if app and app not in sent and (app not in BROWSERS or _of_the_browser(request)):
        out.append((app, log_entry(maps.get(app, exe), request, view, lang=lang, allow_unverified=allow_unverified)))
    dialog = maps.file_dialog() if "file_dialog" not in sent else None
    if dialog and current_screen(dialog, view, trusted=not allow_unverified):
        out.append(("file_dialog", log_entry(dialog, request + " file name folder save open", view, lang=lang, allow_unverified=allow_unverified, on_screen=True)))
    if app in BROWSERS and not site and maps.web() and (kind := uimap_web.match(maps.web(), view)) and f"web:{kind}" not in sent:
        out.append((f"web:{kind}", uimap_web.log_entry(maps.web(), view, request, lang=lang, allow_unverified=allow_unverified)))
    return [(k, text) for k, text in out if text]


def now_lines(app_map: dict | None, view: list[Seen], request: str, *, lang: str = "en", used: frozenset | set = frozenset(),
              limit: int = 2) -> list[str]:
    """Where you are and at most `limit` ways on, for this step. [] when the screen is not recognised or nothing fits.
    `used`: link_id of the links already taken in this task, which are not said again."""
    if not app_map or not view:
        return []
    here = current_screen(app_map, view)
    if not here:
        return []
    out, first = [f"You are in: {_name_of(app_map, here, lang)}."], set()
    for _, sid, chain, hit in _best_screens(app_map, here, request, lang, used):
        nxt = link_id(chain[0])
        if nxt in first:
            continue
        line = f"For {_asked(request, hit) or _name_of(app_map, sid, lang)}: {_step_words(chain[0], lang)}."
        if tokens(" ".join([*out, line])) > NOW_TOKENS:
            continue
        first.add(nxt)
        out.append(line)
        if len(first) >= limit:
            break
    return out if first else []


def word_shares(folder: Path | str) -> dict[str, float]:
    """The share of the maps in `folder` that use each word in a fact or in the goal of a recipe."""
    maps = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(Path(folder).glob("*.json")) if not f.name.startswith("_")]
    maps = [m for m in maps if m.get("app") and m.get("facts")]
    seen = Counter(w for m in maps for w in set().union(*(_words(f["text"]) for f in m["facts"]), *(_words(r["goal"]) for r in m.get("recipes") or [])))
    return {w: round(n / len(maps), 2) for w, n in sorted(seen.items()) if n / len(maps) > 0.1}


if __name__ == "__main__":
    import sys

    share = word_shares(sys.argv[1])
    WORDS_FILE.write_text(json.dumps({"share": share}, indent=0) + "\n", encoding="utf-8")
    print(f"{len(share)} words -> {WORDS_FILE}")
