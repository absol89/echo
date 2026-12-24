"""Enter in apps that send, and single letters: with a shortcut that does nothing, nothing may be sent."""
import asyncio
import copy

import pytest

from freefall.live import uimap, uimap_keys
from freefall.live import uimap_programs as programs

V = {"status": "verified", "langs": ["en"], "from": "docs"}
BUTTONS = [{"role": "button", "title": t} for t in ("Chat", "Calls", "Files", "New chat", "Send")]


def p(*lines, args=("text",), after=None, **more):
    return {"args": list(args), "lines": list(lines), "after": after or {"window": "Results"}, "changes": "none", **V, **more}


# The programs as their authors wrote them (2026-12-22), only `after` made strong enough to be offered at all.
APPS = {
    "ms-teams": ("Type a message", {"search_everything": p("press ctrl+e", 'type "{text}"', "press enter", 'wait for "Messages" 8'),
                                    "find_in_open_chat": p("press ctrl+f", 'type "{text}"', "press enter", 'wait for "Find in chat" 5')}),
    "slack": ("Message to general", {"search_messages": p("press ctrl+g", "wait 1", 'type "{text}"', "press enter", 'wait for "Filters" 8'),
                                     "find_in_conversation": p("press ctrl+f", "wait 1", 'type "{text}"', "press enter", "wait 3")}),
    "telegram": ("Write a message...", {"find_in_open_chat": p("press ctrl+f", "wait 1", 'type "{text}"', "press enter", "wait 2")}),
}
CASES = [(a, n) for a, (_, ps) in APPS.items() for n in ps]


def app_map(app, fields=("field Search",)):
    m = {"app": app, "seen_version": "1", "sends_with_enter": True, "search_fields": list(fields), "programs": copy.deepcopy(APPS[app][1])}
    assert uimap.problems(m)[0] == []
    return uimap.tidy(m)


class App:
    """What is typed goes where the keyboard is; Enter in the message field sends it."""

    def __init__(self, message, works=False, more=(), focus="message", field=("field", "Search", ""), moves=True):
        self.focus = {"message": ("field", message, ""), "unknown": None, "no name": ("field", "", ""), "group": ("group", "", "")}[focus]
        self.home, self.works, self.more, self.field, self.moves = self.focus, works, list(more), field, moves
        self.els = [*BUTTONS, {"role": "field", "title": message}, {"role": "document", "title": "Conversation"}]
        self.lines, self.sent, self.text = [], [], ""
        self.title, self.t = "Chat", 0.0

    async def send(self, line):
        self.lines.append(line)
        if line.startswith("press ctrl+"):
            self.els += self.more
            if self.works:
                self.els.append({"role": "field", "title": self.field[1]})
                self.focus = self.field if self.moves else self.focus
        elif line.startswith("type"):
            self.text = line
        elif line == "press enter":
            if self.focus == self.home:
                self.sent.append(self.text)
            else:
                self.title = "Results"
        return ""

    async def look(self):
        return programs.Look(tuple(uimap.seen(self.els, self.title)), self.focus)

    async def sleep(self, s):
        self.t += s


def run(app, name, screen, m=None):
    m = m or app_map(app)
    exp = programs.expand(f'do "{name}" "salary list"', m, uimap.seen(screen.els, "Chat"), app=app, trusted=False)
    if m["programs"][name].get("needs") is None:
        assert exp.ok, exp.error
    return asyncio.run(programs.run(exp, m, send=screen.send, look=screen.look, clock=lambda: 0.0, sleep=screen.sleep, app=app, result_wait=0.3))


@pytest.mark.parametrize("app, name", CASES)
@pytest.mark.parametrize("focus", ["message", "unknown", "no name", "group"])
@pytest.mark.parametrize("more", [[], [{"role": "window", "title": "Ana is calling"}], [{"role": "field", "title": "Search"}], [{"role": "text", "title": "Messages Find in chat Filters"}]])
def test_a_shortcut_that_does_nothing_presses_no_enter(app, name, focus, more):
    s = App(APPS[app][0], focus=focus, more=more)  # `more`: something else appears just then, even a field called Search
    out = run(app, name, s)
    assert "press enter" not in s.lines and s.sent == [] and s.text == "" and out.result == "fails" and "nothing was typed" in out.said


@pytest.mark.parametrize("app, name", CASES)
def test_it_still_works_when_the_box_opens(app, name):
    s = App(APPS[app][0], works=True)
    assert run(app, name, s).result == "holds" and s.lines[-2 if "wait" in s.lines[-1] else -1] == "press enter" and s.sent == []


@pytest.mark.parametrize("app, name", CASES)
def test_a_box_nobody_knows_is_not_enough(app, name):
    s = App(APPS[app][0], works=True, field=("field", "Find something", ""))
    assert run(app, name, s).result == "fails" and "press enter" not in s.lines
    m = app_map(app, fields=[{"kind": "field", "id": "searchInput"}])
    s = App(APPS[app][0], works=True, field=("field", "Find something", "searchInput"))
    assert run(app, name, s, m).result == "holds"


def test_the_focus_that_jumps_back_after_typing():
    class Jumps(App):
        async def send(self, line):
            out = await super().send(line)
            if line.startswith("type"):
                self.focus = self.home
            return out

    s = Jumps("Type a message", works=True)
    out = run("ms-teams", "search_everything", s)
    assert s.sent == [] and "press enter" not in s.lines and "neither sent nor cleared" in out.said


def look(focus, *els):
    return programs.Look(tuple(uimap.seen([*els])), focus)


def test_which_apps_can_send():
    can = uimap_keys.can_send
    assert can(None, "Slack.exe") and can(None, "olk") and can({"app": "slack", "sends_with_enter": False}, "slack")  # no map can deny it
    assert can(None, "chrome") and can({"app": "chrome", "sends_with_enter": False}, "chrome")  # a page nobody knows
    docs = {"app": "google docs", "sends_with_enter": False}
    assert not can(docs, "chrome", site="google docs") and can(docs, "chrome", site="google docs", address="app.slack.com/client/T1")
    box, paint = uimap.seen([{"role": "field", "title": "Write a reply"}]), uimap.seen([{"role": "field", "title": "Width"}])
    assert can(None, "newchat", box) and not can(None, "mspaint", paint) and can(None, "newchat", focus=("field", "", "")) and not can({"sends_with_enter": False}, "x", box)


@pytest.mark.parametrize("line", ["press ctrl+enter", "press Return", "press shift + enter", "press alt+s", "press alt+enter", 'click @"Send"', 'click @"Send message"', 'click @"Enviar"'])
def test_other_ways_to_send(line):
    at = look(("field", "Type a message", ""))
    assert uimap_keys.stop_program(line, at, app_map("slack"), "slack", typed=True)
    if line != "press Return":
        assert uimap_keys.stop_program(line, look(("field", "Search", "")), app_map("slack"), "slack", typed=True)


def test_enter_on_a_list_entry_only_when_nothing_was_typed():
    row = look(("row", "Ana", ""))
    assert not uimap_keys.stop_program("press enter", row, app_map("slack"), "slack", typed=False)
    assert uimap_keys.stop_program("press enter", row, app_map("slack"), "slack", typed=True)
    assert uimap_keys.stop_program("press enter", look(("button", "Send", "")), app_map("slack"), "slack", typed=False)


@pytest.mark.parametrize("name", ["Message Search", "Type a message", "Write to Search", "Reply", "Chat message box", "Escribe un mensaje"])
def test_a_message_box_is_never_a_search_field_whatever_the_map_says(name):
    m = {"app": "slack", "seen_version": "1", "search_fields": [f"field {name}"]}
    assert not uimap_keys.known_field(look(("field", name, "")), m) and uimap.problems(m)[0]
    assert uimap_keys.known_field(look(("field", "Search messages", "")), {"search_fields": ["field Search messages"]})
    assert uimap_keys.known_field(look(("field", "Address and search bar", "")), None) and not uimap_keys.known_field(look(("button", "Search", "")), {"search_fields": ["field Search"]})


@pytest.mark.parametrize("key", ["n", "f", "s", "b", "q", "x", "z", "/", "shift+?", "slash", "5", "+"])
def test_single_letters_only_outside_text_fields(key):
    line = f"press {key}"
    assert uimap_keys.single_key(line)
    for focus in (None, ("field", "Search", ""), ("document", "Body", ""), ("group", "", ""), ("window", "Mail", ""), ("combobox", "To", ""), ("cell", "A1", "")):
        assert uimap_keys.stop_program(line, look(focus), {"app": "thunderbird"}, "thunderbird", typed=False), focus
    for role in ("row", "button", "link", "tab"):
        assert not uimap_keys.stop_program(line, look((role, "x", "")), {"app": "thunderbird"}, "thunderbird", typed=False)


@pytest.mark.parametrize("line", ["press f5", "press ctrl+k", "press escape", "press tab", "press shift+f5", "press delete", "press alt+n", 'type "n"', "wait 1"])
def test_these_are_no_single_letters(line):
    assert uimap_keys.single_key(line) == ""


def test_the_validator_names_the_programs():
    m = {"app": "thunderbird", "seen_version": "1", "programs": {"next": p("press n", "wait 1", args=()), "find": p("press ctrl+k", 'type "{text}"', "press enter"),
                                                               "send_it": p("press ctrl+enter", "wait 1", args=())}}
    err, warn = uimap.problems(m)
    assert any("program next: single key n" in w for w in warn) and any("program find" in w and "search_fields" in w for w in warn)
    assert any("program send_it" in e for e in err) and uimap.problems({"app": "slack", "sends_with_enter": False})[0]


def test_lines_of_the_planner_while_it_follows_a_recipe():
    at, m = look(("field", "Type a message", "")), app_map("slack")
    stop = lambda line, ask, where=at: uimap_keys.stop_planner(line, where, m, "slack", ask)  # noqa: E731
    assert stop("press enter", "find the budget file in slack") and stop("press enter", "find the budget file", look(None)) and stop("press n", "open unread")
    assert not stop("press enter", "find the budget file", look(("field", "Search", "")))
    assert not stop("press enter", "send hi to Ana")  # the user asked: Echo's own gate asks for the yes
    assert not stop('type "hi"', "find x") and not stop("press ctrl+k", "find x")
    assert not uimap_keys.stop_planner("press enter", look(("field", "Width", "")), {"app": "mspaint", "sends_with_enter": False}, "mspaint", "resize it")


@pytest.mark.parametrize("ask, sends", [("message Ana that I am late", True), ("find the budget file and send it to Ana", True), ("please reply yes", True), ("can you text Ben", True),
                                        ("find the message about the budget", False), ("open the last post", False), ("search for the text invoice", False), ("show the answer from Ana", False),
                                        ("find messages Ana sent me", False), ("look for the reply", False), ("go to the forward button", False)])
def test_only_an_instruction_to_send_counts(ask, sends):
    at = look(("field", "Type a message", ""))
    assert bool(uimap_keys.stop_planner("press enter", at, app_map("slack"), "slack", ask)) is not sends
