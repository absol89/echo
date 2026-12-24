import asyncio

import pytest

from freefall.providers import get_provider
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def test_the_local_planner(monkeypatch):
    p = get_provider("local-planner:muse")
    from freefall.providers.base import Frame

    f = Frame(jpeg=b"x", width=1, height=1, t=0.0)
    body = p.payload([Message("system", "S"), Message("user", 'Request: a\n\nTips: b\n\nIn front: edge\n\nDone so far:\nx')], [f], 9000)
    kinds = [c["type"] for c in body["messages"][-1]["content"]]
    assert kinds == ["text", "image_url", "text"] and body["messages"][-1]["content"][0]["text"] == "Request: a\n\nTips: b"
    assert body["max_tokens"] == 2500

    async def pieces(self, *a, **k):
        for t in ["Opening Paint", ".", "open", ' "Paint"', "\n", 'type "a.', 'b"', "\nread"]:
            yield t

    monkeypatch.setattr(OpenAICompatibleProvider, "stream", pieces)

    async def all_():
        return "".join([t async for t in p.stream([])])

    assert asyncio.run(all_()) == 'Opening Paint.\nopen "Paint"\ntype "a.b"\nread'


def test_it_never_leaves_this_pc(monkeypatch):
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_URL", "http://example.com/v1")
    with pytest.raises(ProviderError):
        get_provider("local-planner:muse")


def test_decisions_without_an_api():
    from freefall.decide import get_decider
    from freefall.decide.base import risk, step_done

    d = get_decider("local-planner:muse")

    async def reply(messages, *, images=(), max_tokens=0, tools=()):
        yield '{"answers":[{"name":"step_done","type":"predicate","probability":0.9}]}'

    d.model.provider.stream = reply
    assert asyncio.run(d.decide([step_done()], images=[object()]))[0].probability == 0.9
    assert asyncio.run(d.decide([risk()], text="press the Send button", images=[object()]))[0].score >= 2
