"""Echo: the player and the volume (live/media.py), on fakes: nothing here touches this PC's sound."""

from __future__ import annotations

import asyncio

import pytest

from freefall.live import media, owl_plan
from freefall.live.local import LocalLiveBackend
from freefall.live.media import Command


class Fake:
    def __init__(self, sessions=(), *, level=40, muted=False, heard=False, ok=True, error=None):
        self.sessions = [{"app": a, "status": s, "current": i == 0} for i, (a, s) in enumerate(sessions)]
        self.level, self.muted, self.heard, self.ok, self.error = level, muted, heard, ok, error
        self.did: list = []

    def transport(self, pick):
        if self.error is media.Unavailable:
            raise media.Unavailable("no")
        chosen = pick(self.sessions)
        if chosen is None:
            return None
        self.did.append((chosen[0], self.sessions[chosen[1]]["app"]))
        if self.error is media.Unsure:
            raise media.Unsure("?")
        return self.ok

    def volume(self):
        if self.error is OSError:
            raise OSError("no speakers")
        return self.level, self.muted

    def set_volume(self, percent):
        self.level = percent
        self.did.append(("volume", percent))

    def set_mute(self, on):
        self.muted = on
        self.did.append(("mute", on))

    def sounding(self):
        return self.heard

    def key(self, name):
        self.did.append(("key", name))


@pytest.fixture
def fake(monkeypatch):
    f = Fake([("Spotify.exe", "Playing")])
    monkeypatch.setattr(media, "BACKEND", f)
    monkeypatch.setenv("ECHO_MEDIA", "1")
    return f


@pytest.mark.parametrize("text, kind, value, player", [
    ("Pause the music.", "pause", 0, ""), ("pause", "pause", 0, ""), ("Hey Echo, pause the video please", "pause", 0, ""),
    ("stop the music", "pause", 0, ""), ("pause Spotify", "pause", 0, "spotify"), ("pause the video on YouTube", "pause", 0, "youtube"),
    ("pausa la música", "pause", 0, ""), ("para la canción", "pause", 0, ""), ("pausa Spotify", "pause", 0, "spotify"),
    ("play", "play", 0, ""), ("resume the music", "play", 0, ""), ("unpause", "play", 0, ""), ("play Spotify", "play", 0, "spotify"),
    ("reanuda la música", "play", 0, ""), ("dale al play", "play", 0, ""), ("play/pause", "toggle", 0, ""),
    ("next song", "next", 0, ""), ("Skip this song.", "next", 0, ""), ("play the next track on Spotify", "next", 0, "spotify"),
    ("siguiente canción", "next", 0, ""), ("previous song", "previous", 0, ""), ("pon la canción anterior", "previous", 0, ""),
    ("volume to 30", "set", 30, ""), ("Set the volume to 30%.", "set", 30, ""), ("volume 30", "set", 30, ""),
    ("can you turn the volume down to 20 percent", "set", 20, ""), ("volume to fifty", "set", 50, ""),
    ("sube el volumen al 70", "set", 70, ""), ("volumen al 40 por ciento", "set", 40, ""), ("max volume", "set", 100, ""),
    ("a bit louder", "up", 10, ""), ("louder", "up", 10, ""), ("turn it up", "up", 10, ""), ("volume up by 20", "up", 20, ""),
    ("sube el volumen", "up", 10, ""), ("un poco más alto", "up", 10, ""), ("quieter", "down", 10, ""),
    ("turn the volume down a little", "down", 10, ""), ("baja la música", "down", 10, ""), ("más bajo", "down", 10, ""),
    ("mute", "mute", 0, ""), ("mute the computer", "mute", 0, ""), ("silencia el ordenador", "mute", 0, ""),
    ("quita el sonido", "mute", 0, ""), ("unmute", "unmute", 0, ""), ("quita el silencio", "unmute", 0, ""),
    ("what's the volume?", "read", 0, ""), ("¿a cuánto está el volumen?", "read", 0, ""),
])
def test_spoken(text, kind, value, player):
    cmd = media.parse(text)
    assert cmd and (cmd.kind, cmd.value, cmd.player) == (kind, value, player), cmd


@pytest.mark.parametrize("text", [
    "pause the video and open Word", "pause the music then send the email", "volume of the box", "what is the volume of a sphere",
    "mute Tom in the call", "mute Tom", "mute yourself", "unmute yourself", "be quiet", "quiet", "silencio", "mute me",
    "mute my mic", "mute the microphone", "silencia el micrófono", "stop", "para", "pause the download", "pause the task",
    "stop the recording", "resume", "continue", "next", "previous", "skip", "back", "next page", "next slide", "next tab",
    "go back", "play chess", "play Despacito", "play some music", "pon música", "play the next episode of the show",
    "louder than words", "set the brightness to 30", "volume to 300", "set volume to 30 in VLC", "make the text bigger",
    "turn down the offer", "lower the price", "sube el archivo", "baja el brillo", "pause updates", "mute this conversation",
    "open the volume mixer", "increase the font size", "pause for a second", "what song is this", "",
])
def test_not_spoken(text):
    assert media.parse(text) is None
    assert not media.for_words(text)


def test_bare_mute_in_a_call_is_left_alone():
    assert media.for_words("mute", "zoom.exe Zoom Meeting") is None
    assert media.for_words("unmute", "msedge.exe Meet - abc") is None
    assert media.for_words("mute the computer", "zoom.exe Zoom Meeting").kind == "mute"
    assert media.for_words("mute", "notepad.exe").kind == "mute"


def test_volume():
    b = Fake(level=45, muted=True)
    assert media.run(Command("read"), b) == "Volume 45, muted."
    assert media.run(Command("down", 10), b) == "Volume 35. Still muted." and b.muted
    assert media.run(Command("up", 10), b) == "Volume 45." and not b.muted
    assert media.run(Command("set", 30), b) == "Volume 30." and b.level == 30
    assert media.run(Command("up", 100), b) == "Volume 100."
    assert media.run(Command("mute"), b) == "Muted." and b.muted
    assert media.run(Command("unmute"), b) == "Unmuted." and not b.muted
    assert media.run(Command("set", 30), Fake(error=OSError)) is None


def test_transport():
    def run(cmd, *sessions, **kw):
        b = Fake(sessions, **kw)
        return media.run(cmd, b), b.did

    assert run(Command("pause"), ("Spotify.exe", "Paused"), ("MSEdge", "Playing")) == ("Paused.", [("pause", "MSEdge")])
    assert run(Command("pause"), ("Spotify.exe", "Paused")) == ("Nothing is playing.", [])
    assert run(Command("pause")) == ("Nothing is playing.", [])
    assert run(Command("pause"), heard=True) == (None, [])  # something sounds that has no session
    assert run(Command("play"), ("Spotify.exe", "Paused")) == ("Playing.", [("play", "Spotify.exe")])
    assert run(Command("play"), ("Spotify.exe", "Playing")) == ("Already playing.", [])
    assert run(Command("play", bare=True)) == ("Nothing to play.", [])
    assert run(Command("play")) == (None, [])  # the planner opens a player
    assert run(Command("next"), ("Spotify.exe", "Playing")) == ("Next.", [("next", "Spotify.exe")])
    assert run(Command("previous")) == ("Nothing is playing.", [])
    assert run(Command("toggle"), ("Spotify.exe", "Playing")) == ("Paused.", [("pause", "Spotify.exe")])
    both = (("MSEdge", "Playing"), ("Spotify.exe", "Playing"))
    assert run(Command("pause", player="spotify"), *both) == ("Paused.", [("pause", "Spotify.exe")])
    assert run(Command("pause", player="spotify"), ("MSEdge", "Playing")) == ("Spotify isn't playing.", [])
    assert run(Command("play", player="spotify")) == (None, [])  # the planner may open it
    assert run(Command("pause", player="youtube"), *both) == ("Paused.", [("pause", "MSEdge")])
    assert run(Command("pause", player="youtube"), ("Chrome", "Playing"), ("MSEdge", "Playing")) == (None, [])
    assert run(Command("next"), ("Spotify.exe", "Playing"), ok=False)[0] is None
    assert run(Command("next"), ("Spotify.exe", "Playing"), error=media.Unsure)[0] == "I couldn't confirm that."


def test_media_keys_never_start_music_by_a_pause():
    def run(kind, heard, player=""):
        b = Fake(heard=heard, error=media.Unavailable)
        return media.run(Command(kind, player=player), b), b.did

    assert run("pause", False) == (None, [])
    assert run("pause", True) == ("Paused.", [("key", "play_pause")])
    assert run("play", True) == (None, [])
    assert run("play", False) == ("Playing.", [("key", "play_pause")])
    assert run("next", False) == (None, [])
    assert run("next", True) == ("Next.", [("key", "next")])
    assert run("pause", True, "spotify") == (None, [])


def test_planner_lines():
    assert media.parse_line("media pause") == Command("pause")
    assert media.parse_line("media back") == Command("previous")
    assert media.parse_line("sound 30") == Command("set", 30)
    assert media.parse_line("sound down") == Command("down", 10)
    assert media.parse_line("sound unmute") == Command("unmute")
    assert media.parse_line("sound the alarm") is None
    assert owl_plan.parse('media pause\nsound 30\ndone "ok"')[0] == ["media pause", "sound 30"]
    assert owl_plan.parse("media player is open\nsound settings")[0] == []


def test_only_requests_about_sound_get_the_line(monkeypatch):
    monkeypatch.setenv("ECHO_MEDIA", "0")
    off = {g: owl_plan.system_for(g) for g in ("open Notepad and write hi", "turn the volume to 30 and open Word")}
    assert not any("\nmedia pause" in s for s in off.values())
    monkeypatch.setattr(media, "BACKEND", Fake())
    monkeypatch.setenv("ECHO_MEDIA", "1")
    assert owl_plan.system_for("open Notepad and write hi") == off["open Notepad and write hi"]
    on = owl_plan.system_for("turn the volume to 30 and open Word")
    line = next(ln for ln in on.split("\n") if ln.startswith("media pause"))
    assert on.replace(line + "\n", "") == off["turn the volume to 30 and open Word"]


def test_local_grammar_only_with_the_line(monkeypatch):
    from freefall.providers import local_planner as lp
    from freefall.providers.base import Message

    provider = lp.LocalPlannerProvider.__new__(lp.LocalPlannerProvider)
    provider.model = "inkling"
    monkeypatch.setattr(lp.OpenAICompatibleProvider, "payload",
                        lambda self, m, i, t: {"messages": [{"role": x.role, "content": x.content} for x in m]})
    plain = provider.payload([Message("system", 'x\ndone "y"'), Message("user", "go")], [], 100)
    with_line = provider.payload([Message("system", 'x\ndone "y"\nmedia pause|play'), Message("user", "go")], [], 100)
    assert '"sound "' not in plain["grammar"] and '"media "' in with_line["grammar"]


# ---- through Echo ----


class Host:
    def __init__(self, front="notepad.exe", paused=None, confirm=None):
        self.s = type("S", (), {"state": {"front_program": front, "front_title": ""}})()
        self.paused, self.confirm, self.held, self.stopped = paused, confirm, [], 0

    def hold(self, on):
        self.held.append(on)

    def stop_task(self):
        self.stopped += 1

    def active_paused_task(self):
        return self.paused

    def clear_paused(self, notify=False):
        self.paused = None

    def open_confirm(self):
        return self.confirm

    def recent_steps(self):
        return []


def heard(text, *, busy=False, question="", typed=False, **host):
    async def go():
        async def interpreter(*a):
            return {"do": "continue", "goal": "", "add": "", "say": ""}

        live = LocalLiveBackend(interpreter=interpreter)
        live.host = Host(**host)
        live._busy, live._question = busy, question
        await (live.send_text(text) if typed else live.understand(text))
        events = []
        while not live._q.empty():
            events.append(live._q.get_nowait())
        return live, events

    return asyncio.run(go())


def said(events):
    return [e.text for e in events if e.kind == "transcript_out"]


def calls(events):
    return [e.name for e in events if e.kind == "tool_call"]


@pytest.mark.parametrize("typed", [False, True])
def test_echo_answers_at_once(fake, typed):
    live, events = heard("pause the music", typed=typed)
    assert said(events) == ["Paused."] and not calls(events) and not live._busy
    assert fake.did == [("pause", "Spotify.exe")]


def test_during_a_task_the_task_goes_on(fake):
    live, events = heard("volume to 30", busy=True)
    assert said(events) == ["Volume 30."] and live._busy and not live.host.stopped and live.host.held == [False]
    live, events = heard("pause the music", busy=True)
    assert said(events) == ["Paused."] and live._busy


def test_a_bare_word_during_a_task_is_not_the_player(fake):
    _, events = heard("pause", busy=True)
    assert not fake.did and not said(events)


def test_stop_the_music_keeps_a_paused_task(fake):
    live, events = heard("stop the music", paused=object())
    assert said(events) == ["Paused."] and live.host.paused is not None


def test_more_than_the_player_goes_the_normal_way(fake):
    for text in ("pause the video and open Word", "mute Tom in the call"):
        _, events = heard(text)
        assert calls(events) == ["operate"] and not fake.did


def test_echos_own_voice_is_still_its_own(fake):
    live, events = heard("mute yourself")
    assert live._muted and not fake.did


def test_an_error_goes_the_normal_way(monkeypatch, fake):
    monkeypatch.setattr(media, "BACKEND", Fake(error=OSError))
    _, events = heard("volume to 30")
    assert calls(events) == ["operate"]


def test_switched_off(monkeypatch, fake):
    monkeypatch.setenv("ECHO_MEDIA", "0")
    _, events = heard("volume to 30")
    assert calls(events) == ["operate"] and not fake.did


def test_the_first_words_start_nothing(fake):
    async def go():
        live = LocalLiveBackend()
        await live._on_partial_text("turn the volume up", paused=True, gen=live._clauses.generation)
        return live._q.empty()

    assert asyncio.run(go()) and not fake.did


def test_the_planners_lines_run_without_input(fake):
    from freefall.live.agent import LiveAgent, _human_step_label, line_ran

    class Agent:
        s = type("S", (), {})()
        _media_line, recipe = LiveAgent._media_line, None

        def _progress(self):
            pass

        async def _user_rests(self, _lines):
            return None

    out = asyncio.run(LiveAgent._run_lines_in_turn(Agent(), ["media pause", "sound 30"]))
    assert out == {"ok": True, "done": ["media pause -> Paused.", "sound 30 -> Volume 30."]}
    assert fake.did == [("pause", "Spotify.exe"), ("volume", 30)]
    assert line_ran(out["done"][0]) and _human_step_label("sound 30") == "Setting the volume"


@pytest.mark.parametrize("text, kind, value", [
    ("volume up 10", "up", 10), ("turn the volume down 20", "down", 20), ("increase the volume 5", "up", 5), ("baja el volumen 10", "down", 10),
    ("volume up to 10", "set", 10), ("lower the volume to 20", "set", 20), ("turn the volume down to 15", "set", 15), ("sube el volumen al 40", "set", 40),
    ("baja el volumen a 10", "set", 10), ("volume 30", "set", 30), ("set the volume to a hundred", "set", 100),
])
def test_up_by_is_not_up_to(text, kind, value):
    cmd = media.parse(text)
    assert (cmd.kind, cmd.value) == (kind, value)


@pytest.mark.parametrize("text, front, mine", [
    ("mute the music", "Adobe Premiere Pro.exe Clip", False), ("volume to 30", "CapCut.exe", False), ("play", "Audacity.exe", False),
    ("mute the pc", "Adobe Premiere Pro.exe", True), ("pause spotify", "CapCut.exe", True), ("mute the music", "chrome.exe", True),
    ("play the video", "msedge.exe YouTube", False), ("play this song", "msedge.exe", False), ("pause the video", "msedge.exe", True),
    ("make it softer", "Photoshop.exe", False), ("make it quieter", "", True),
])
def test_the_window_in_front_decides_what_is_meant(text, front, mine):
    assert (media.for_words(text, front) is not None) == mine


def test_play_music_without_a_player_is_for_the_planner():
    assert media._choose(media.parse("play the music"), []) is None
    assert media._choose(media.parse("play"), []) == "Nothing to play."
