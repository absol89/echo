"""Which keys may be pressed with the keyboard where it is now. Pure functions, a second lock beside Echo's own gate.

In a chat, Enter sends what stands in the message box to a person. A program that opens a search box, types and presses
Enter does exactly that when the box did not open. So, in an app or site that can send:
- Enter is pressed only when the field with the keyboard is KNOWN to be a search or name field: its Windows id or its
  whole name is in the map's "search_fields" (or it is the browser's address bar, or the File name box of Windows).
- Every other key that sends (ctrl+enter, alt+s, ...) is never pressed by a program.
- Not known means: stop, press nothing, say so. What was typed is neither sent nor cleared.
Which apps can send: SENDERS and SENDING_SITES always; for others a map says "sends_with_enter": true or false. An app
whose map says nothing can send, unless it is one of the reviewed ones in uimap_apps; so can an unknown web page.
In every app, Enter and Space on a button press that button, whatever it is: a program never does that.

A single key ("n", "/", "shift+?") in a program is a letter in any text field: it is pressed only when the keyboard is
known to be somewhere else.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .uimap import Seen, fold, mark

if TYPE_CHECKING:
    from .uimap_programs import Look

SENDERS = frozenset({"ms-teams", "slack", "telegram", "whatsapp", "discord", "zoom", "outlook", "thunderbird", "signal", "skype", "messenger", "line", "wechat",
                     "weixin", "viber", "element", "mattermost", "rocket.chat", "lync", "webex", "ciscocollabhost", "phoneexperiencehost", "hxoutlook", "teamspeak", "mailbird"})
SENDING_SITES = ("app.slack.com", "teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft", "web.whatsapp.com", "web.telegram.org", "discord.com", "app.zoom.us",
                 "outlook.office.com", "outlook.office365.com", "outlook.live.com", "outlook.cloud.microsoft", "mail.google.com", "chat.google.com", "messenger.com",
                 "facebook.com", "instagram.com", "linkedin.com", "x.com", "reddit.com")
TEXT_ROLES = frozenset({"field", "edit", "combobox", "document", "spinner", "slider", "cell", "axtextfield", "axtextarea", "axsearchfield", "axcombobox", "axcell"})
# Where a letter is no text. Not here: window, group, pane (a canvas or a page can hold a hidden text field) and cell (typing fills it).
NOT_TEXT = frozenset({"button", "link", "menuitem", "checkbox", "radio", "tab", "image", "row", "listitem", "treeitem", "splitbutton", "axbutton", "axlink", "axmenuitem",
                      "axcheckbox", "axradiobutton", "axtab", "aximage", "axrow"})
_ENTER = {"enter", "return", "numenter", "num_enter", "kp_enter", "numpadenter", "numpad_enter"}
_NAMED = {"slash", "comma", "period", "dot", "semicolon", "minus", "plus", "equal", "equals", "backslash", "quote", "backquote", "grave", "question", "space", "spacebar"}
_WRITES = re.compile(r"(?:type|write|send|reply|message|compose|comment|post|chat with|escrib\w*|mensaje|envi\w*|respon\w*|nachricht|schreib\w*|antwort\w*|ecri\w*|repond\w*|"
                     r"mensagem|messaggio|scrivi|rispondi|new message)\b|.*\b(?:type|write|enter|send)\b.*\b(?:message|reply|comment)s?\b|.*\b(?:message|compose|reply|comment) "
                     r"(?:body|box|field|input|text)\b")
_SENDS = re.compile(r"(?:send|submit|post|reply|publish|tweet|enviar|publicar|responder|senden|antworten|envoyer|repondre|invia|rispondi)(?: (?:now|message|all|anyway|later|email|mail))?(?: \(.*\))?")
# Only as the instruction itself: "message Ana", "find it and send it to Ana", never "find the message" or "the text".
_ASKS_TO_SEND = re.compile(r"(?:^|[,.;:!?]\s*|\b(?:and|then|also|please|now|just|can you|could you|will you|want (?:you )?to|need (?:you )?to|like (?:you )?to|echo|y|luego|por favor)\s+)"
                           r"(?:send|reply|answer|respond|forward|post|text|tell|message|write (?:to|back)|let \w+ know|env[i\u00ed]a\w*|manda\w*|responde\w*|contesta\w*|escr[i\u00ed]b\w* a)\b", re.I)


def writes_messages(name: str) -> bool:
    """Does a field with this name look like the place for a message?"""
    return bool(_WRITES.match(fold(name)))


def can_send(app_map: dict | None, app: str, view: list[Seen] | tuple[Seen, ...] = (), *, site: str = "", address: str = "", focus: tuple | None = None, guess: bool = False) -> bool:
    """May Enter send something to a person here? `site`: the key of the map found by the page's address. `guess`: for an
    app nobody said anything about, go by the fields on screen; without it the answer is yes."""
    from . import uimap_apps
    from .app_maps import canonical_app
    from .skills import BROWSERS, TIP_ALIASES

    def key(x: str) -> str:
        return TIP_ALIASES.get(canonical_app(x), canonical_app(x))

    app, said = key(app), (app_map or {}).get("sends_with_enter")
    if said is True or app in SENDERS or key(site) in SENDERS or key(str((app_map or {}).get("app") or "")) in SENDERS:
        return True
    host = address.split("/")[0].lower()
    if any(host == s or host.endswith("." + s) for s in SENDING_SITES):
        return True
    if app in BROWSERS or site:
        return not (site and said is False)  # the browser's own map says nothing about the page in it
    if said is False:
        return False
    if not guess:
        return app not in uimap_apps.APPS
    fields = [(s.role, s.name) for s in view if s.role in TEXT_ROLES] + ([(focus[0].lower(), fold(focus[1]))] if focus and focus[0].lower() in TEXT_ROLES else [])
    return any(not n or writes_messages(n) for _, n in fields)


def known_field(look: "Look", app_map: dict | None) -> bool:
    """Is the keyboard in a field that is known to search, or to take a name or an address? By id or by its whole name."""
    from ..safety.gate import ADDRESS_BAR_IDS, ADDRESS_BAR_NAMES
    from .uimap_names import _plain, _windows_text

    if not look.focus or look.focus[0].lower() not in TEXT_ROLES:
        return False
    name, ident = fold(look.focus[1]), look.focus[2]
    if writes_messages(name):
        return False  # whatever a map says
    marks = [m for m in map(mark, (app_map or {}).get("search_fields") or []) if m]
    if ident and (ident.lower() in ADDRESS_BAR_IDS or any(m.id == ident for m in marks)):
        return True
    names = {n for m in marks for _, n in m.names} | {fold(x) for x in ADDRESS_BAR_NAMES} | {"file name", fold(_plain(_windows_text("@%SystemRoot%\\system32\\comdlg32.dll,-433")))}
    return bool(name) and name in {n.rstrip(":") for n in names if n} | names


def keys_of(line: str) -> list[str]:
    """["ctrl", "k"] of a press line, [] for any other line."""
    m = re.fullmatch(r"\s*(?:press|hold)\s+(.+?)\s*", line, re.I)
    if not m:
        return []
    said = re.sub(r"\s*\+\s*", "+", m[1].strip().strip('"').lower())
    said = said.split()[0] if said.split() else ""
    return ["+"] if said == "+" else [k or "+" for k in said.split("+")] if said else []


def single_key(line: str) -> str:
    """The key of a press line that would be a character in a text field, or ""."""
    keys = [k for k in keys_of(line) if k != "shift"]
    return keys[0] if len(keys) == 1 and keys[0] not in _ENTER and (len(keys[0]) == 1 or keys[0] in _NAMED or re.fullmatch(r"(?!numlock|num_lock)(?:num|numpad|kp)_?\w+", keys[0])) else ""


def sending_key(line: str) -> str:
    """"enter" for the plain key, "other" for a combination that sends, "" for the rest."""
    keys = set(keys_of(line))
    if keys & _ENTER:
        return "enter" if len(keys) == 1 else "other"
    return "other" if keys == {"alt", "s"} else ""


def _where(look: "Look") -> str:
    if not look.focus:
        return "Echo cannot tell where the keyboard is"
    return f"the keyboard is in {look.focus[1][:60]!r}" if look.focus[1] else f"the keyboard is in a {look.focus[0]} without a name"


def _presses(focus: tuple[str, str, str]) -> str:
    """Why Enter or Space is not pressed on this control, or "": it would press a button nobody named in the program."""
    from .uimap_programs import NO_CLICKS

    role, name = focus[0].lower(), fold(focus[1])
    if role in ("button", "splitbutton", "axbutton") or role in ("link", "menuitem", "axlink", "axmenuitem") and (_SENDS.fullmatch(name) or NO_CLICKS.search(name)):
        return f"the keyboard is on the {role} {focus[1][:60]!r}, which that key would press; it was not pressed"
    return ""


def stop_program(line: str, look: "Look", app_map: dict | None, app: str, *, typed: bool, site: str = "", address: str = "", guess: bool = False) -> str:
    """Why a program must stop before this line, or "". `look` is read right before the line."""
    m = re.fullmatch(r'\s*(?:click|double)\s+@"([^"]+)".*', line, re.I)
    if m and _SENDS.fullmatch(fold(m[1])):
        return f"{m[1][:40]!r} sends: a program never does that"
    if (k := single_key(line)) and not (look.focus and look.focus[0].lower() in NOT_TEXT):
        return f"{k!r} is a shortcut only outside text fields and {_where(look)}; it was not pressed"
    kind = sending_key(line) or ("enter" if not guess and single_key(line) in ("space", "spacebar") else "")
    if kind == "enter" and not guess and look.focus and (why := _presses(look.focus)):
        return why
    if not kind or not can_send(app_map, app, look.view, site=site, address=address, focus=look.focus, guess=guess):
        return ""
    if kind == "enter" and (known_field(look, app_map) or (not typed and look.focus and look.focus[0].lower() in NOT_TEXT and not _SENDS.fullmatch(fold(look.focus[1])))):
        return ""
    left = "; what was typed is still there, neither sent nor cleared" if typed else ""
    return f"{line.split(None, 1)[-1]} can send a message here and {_where(look)}, which is not known to be a search field; it was not pressed{left}"


def stop_planner(line: str, look: "Look", app_map: dict | None, app: str, request: str, *, site: str = "", address: str = "") -> str:
    """The same for a line the planner wrote while it follows a recipe. When the user asked to send something, the line
    goes on to Echo's own gate, which asks the user."""
    from ..safety.gate import search_or_address_field

    if not can_send(app_map, app, look.view, site=site, address=address, focus=look.focus, guess=True) or not (single_key(line) or sending_key(line)):
        return ""
    if sending_key(line) and _ASKS_TO_SEND.search(request.strip()):
        return ""
    if sending_key(line) == "enter" and look.focus and not writes_messages(look.focus[1]) and search_or_address_field(dict(zip(("role", "title", "id"), look.focus))):
        return ""  # a box that says it searches, by the rule Echo's gate has for every task
    if sending_key(line) == "enter" and look.focus and look.focus[0].lower() in ("cell", "axcell"):
        return ""  # a cell of a sheet: Enter goes to the next row
    return stop_program(line, look, app_map, app, typed=True, site=site, address=address, guess=True)


def problems(data: dict) -> tuple[list[str], list[str]]:
    """What is wrong with a map's "sends_with_enter" and "search_fields", and which programs rely on them."""
    from .app_maps import canonical_app
    from .skills import TIP_ALIASES

    err, warn = [], []
    said, fields = data.get("sends_with_enter"), data.get("search_fields", [])
    app = canonical_app(str(data.get("app") or ""))
    app = TIP_ALIASES.get(app, app)
    if said not in (None, True, False):
        err.append("sends_with_enter: must be true or false")
    if said is False and app in SENDERS:
        err.append(f"sends_with_enter: {app} sends with Enter, it cannot be false")
    if not isinstance(fields, list):
        return [*err, "search_fields: must be a list such as [\"field Search\"]"], warn
    for f in fields:
        m = mark(f)
        if m is None or m.kind not in ("field", ""):
            err.append(f"search_fields: {f!r} is not \"field NAME\" or {{\"kind\": \"field\", \"id\": ...}}")
        elif any(writes_messages(n) for _, n in m.names):
            err.append(f"search_fields: {f!r} looks like a place to write a message")
    programs = data.get("programs")
    sends = said is True or app in SENDERS
    for name, p in programs.items() if isinstance(programs, dict) else ():
        lines = [x for x in p.get("lines") or [] if isinstance(x, str)] if isinstance(p, dict) and isinstance(p.get("lines"), list) else []
        if singles := [single_key(x) for x in lines if single_key(x)]:
            warn.append(f"program {name}: single key {', '.join(dict.fromkeys(singles))}: pressed only when the keyboard is known to be outside text fields")
        if any(re.fullmatch(r'\s*(?:click|double)\s+@"([^"]+)".*', x, re.I) and _SENDS.fullmatch(fold(re.search(r'"([^"]+)"', x)[1])) for x in lines) and p.get("changes") != "sends":
            err.append(f"program {name}: it presses a button that sends")
        if sends and any(sending_key(x) == "other" for x in lines) and p.get("changes") != "sends":
            err.append(f"program {name}: it presses a key that sends")
        if sends and not fields and any(sending_key(x) for x in lines):
            warn.append(f"program {name}: it presses enter in an app that sends, and the map has no \"search_fields\": Echo stops there")
        if sends and isinstance(p, dict) and p.get("multiline"):
            err.append(f"program {name}: multiline is not allowed in an app that sends")
    return err, warn


def where_is(state_focus: Any) -> tuple[str, str, str] | None:
    """Look.focus from the client's report ({"role", "title" or "name", "id"})."""
    if not isinstance(state_focus, dict) or not state_focus.get("role"):
        return None
    return str(state_focus["role"]), str(state_focus.get("title") or state_focus.get("name") or ""), str(state_focus.get("id") or "")
