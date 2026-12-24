"""Each planner on this PC is asked the way its maker says: Muse thinks a little, Inkling not at all."""

from freefall.live.owl_plan import Planner
from freefall.providers import get_provider
from freefall.providers.base import Message


def _body(model):
    return get_provider(f"local-planner:{model}").payload([Message("system", "S"), Message("user", "Request: a")], [], 9000)


def test_muse_is_asked_as_before():
    b = _body("muse")
    assert (b["temperature"], b["top_p"], b["top_k"], b["reasoning_effort"], b["max_tokens"]) == (0.7, 0.8, 20, "low", 2500)
    assert b["chat_template_kwargs"] == {"reasoning_effort": "low", "enable_thinking": False}
    assert "presence_penalty" not in b and "stream_options" not in b


def test_inkling_does_not_think_and_samples_plainly():
    for model in ("inkling-2-mini", "inkling-2-mini-small"):
        b = _body(model)
        assert (b["temperature"], b["top_p"], b["top_k"], b["reasoning_effort"], b["max_tokens"]) == (1.0, 1.0, 0, "none", 2500)
        assert b["chat_template_kwargs"] == {"reasoning_effort": "none"} and "presence_penalty" not in b


def test_an_unknown_model_gets_the_first_settings():
    assert _body("something")["top_k"] == 20


def test_a_command_with_a_dot_stays_in_one_piece(monkeypatch):
    """2026-12-22: "file." + "list" became two lines, so no file command worked."""
    import asyncio
    from freefall.providers import openai_compatible

    async def say(pieces):
        async def fake(self, *a, **k):
            for p in pieces:
                yield p
        monkeypatch.setattr(openai_compatible.OpenAICompatibleProvider, "stream", fake)
        return "".join([x async for x in get_provider("local-planner:inkling-2-mini").stream([])])

    assert asyncio.run(say(["file", ".", "list", ' "A"', "\n", "python", ".", "run", ' "x"'])) == 'file.list "A"\npython.run "x"'
    assert asyncio.run(say(["Opening Paint", ".", 'open "Paint"'])) == 'Opening Paint.\nopen "Paint"'


def test_the_live_stream_waits_only_until_the_answer_begins(monkeypatch):
    import asyncio
    from freefall.providers import local_planner, openai_compatible

    async def fake(self, *a, **k):
        assert local_planner.reading()
        yield "read"
        assert not local_planner.reading()
        yield "\n"
    monkeypatch.setattr(openai_compatible.OpenAICompatibleProvider, "stream", fake)

    async def go():
        async for _ in get_provider("local-planner:muse").stream([]):
            assert not local_planner.reading()
    asyncio.run(go())
    assert not local_planner.reading()

    async def broken(self, *a, **k):
        raise RuntimeError("server gone")
        yield
    monkeypatch.setattr(openai_compatible.OpenAICompatibleProvider, "stream", broken)
    try:
        asyncio.run(go())
    except RuntimeError:
        pass
    assert not local_planner.reading()


def test_only_the_planner_is_held_to_command_lines():
    ask = lambda model, system: get_provider(f"local-planner:{model}").payload([Message("system", system), Message("user", "x")], [], 100)
    planner = 'You write command lines.\nopen "App"\ndone "Done."   only when'
    assert "200010" in ask("inkling-2-mini", planner)["grammar"] and "END" not in ask("inkling-2-mini", planner)["grammar"]
    assert "200010" not in ask("muse", planner)["grammar"]
    assert "grammar" not in ask("inkling-2-mini", "Is this step done? Answer yes or no.")


def test_a_command_run_again_and_again_is_taken_away_for_that_turn():
    from freefall.providers.local_planner import LINES, lines_without
    warn = 'You already ran these again and again; do something else: [%s "a"  -> b] x4\n\nWrite'
    said = '1. ran 1 command(s) [%s "a" -> b], result: ok\n\n' + warn
    said = type("Said", (), {"__mod__": lambda self, v, s=said: s.replace("%s", v)})()
    moved_on = '1. ran 1 command(s) [file.read "a" -> b], result: ok\n2. ran 1 command(s) [click @"Next"], result: ok\n\n' + warn % "file.read"
    assert lines_without(moved_on) == LINES  # something else came between: it may look again
    assert lines_without("nothing special [file.read] ") == LINES
    one = lines_without(said % "file.read")
    assert '"list" | "find"' in one and '"zip"' in one and '("read"' not in one and '"list" | "read"' not in one and '"web.read"' in one
    assert '"web.read"' not in lines_without(said % "web.read")
    assert '("type" | "paste"' in lines_without(said % "open")
    assert '("blender" |' in lines_without(said % "python.run")
    assert "| wait | file" not in LINES and "| read |" not in lines_without(said % "read")
    assert lines_without(said % "click") == LINES


def test_echo_updates_itself_only_when_the_request_is_about_that():
    def grammar(request):
        system, *rest = Planner(request).messages("notepad", [])
        text = system["content"] if isinstance(system["content"], str) else system["content"][0]["text"]
        return get_provider("local-planner:inkling-2-mini").payload([Message("system", text), Message("user", "x")], [], 100)["grammar"]

    assert "echo.update" in grammar("update yourself")
    assert "echo.update" not in grammar("add these two contacts")


def _plan_reply(monkeypatch, pieces, text):
    import asyncio

    from freefall.providers.local_planner import LocalPlannerProvider

    async def fake(self, messages, **kw):
        for piece in pieces:
            yield piece

    monkeypatch.setattr(LocalPlannerProvider, "_lines", fake)

    async def go():
        p = get_provider("local-planner:inkling-2-mini")
        return "".join([x async for x in p.stream([Message(role="user", content=text)])])

    return asyncio.run(go())


def test_the_line_before_acting_never_replaces_the_tasks_plan(monkeypatch):
    ask = "Request: x\n\nYour plan (already written):\n[x] 1. a\n\nWrite the next lines."
    monkeypatch.setenv("ECHO_PLAN_LINE", "0")
    reply = ['plan "saved | clo', 'se it"\nclick', ' @"Close"\ndone "ok"']
    assert _plan_reply(monkeypatch, reply, ask).startswith("plan")  # off: nothing changes
    monkeypatch.setenv("ECHO_PLAN_LINE", "1")
    assert _plan_reply(monkeypatch, reply, ask) == 'click @"Close"\ndone "ok"'
    fresh = "Request: x\n\nWrite the next lines."
    assert _plan_reply(monkeypatch, reply, fresh).startswith('plan "saved | close it"\n')  # the first real plan is kept
    assert _plan_reply(monkeypatch, ['plan "Paint is open"\nwait'], fresh) == "wait"
    assert _plan_reply(monkeypatch, ['click @"A"\nwait'], ask) == 'click @"A"\nwait'


def test_the_line_before_acting_is_asked_for_only_when_on(monkeypatch):
    from freefall.providers import openai_compatible
    from freefall.providers.local_planner import NEXT

    def asked(model):
        monkeypatch.setattr(openai_compatible.OpenAICompatibleProvider, "payload", lambda s, m, i, n: {"messages": [
            {"role": "system", "content": 'x\ndone "y"'},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "u"}}, {"type": "text", "text": "Request: a" + NEXT}]}]})
        b = get_provider(f"local-planner:{model}").payload([], [], 800)
        return b["messages"][-1]["content"][-1]["text"], b["grammar"].split("\n", 2)

    monkeypatch.setenv("ECHO_PLAN_LINE", "0")
    text, off = asked("inkling-2-mini")
    assert text.endswith(NEXT) and "first" not in off[0]
    monkeypatch.setenv("ECHO_PLAN_LINE", "1")
    for model in ("inkling-2-mini", "gemma-4-26b"):
        text, on = asked(model)
        assert 'First write one line, plan "..."' in text and on[0].startswith("root ::= first ") and on[1].startswith("first ::= ")
        assert "END" not in on[0] and ("<[200010]>?" in on[0]) == ("inkling" in model)


def test_the_plan_line_and_the_short_prompt_are_on_where_they_were_measured(monkeypatch):
    from freefall.providers.local_planner import switch

    for name in ("ECHO_PLAN_LINE", "ECHO_SHORT_PROMPT"):
        monkeypatch.delenv(name, raising=False)
        assert switch(name, "inkling-2-mini") and not switch(name, "muse") and not switch(name, "gemma-4-26b")
        monkeypatch.setenv(name, "0")
        assert not switch(name, "inkling-2-mini")
        monkeypatch.setenv(name, "1")
        assert switch(name, "muse")
