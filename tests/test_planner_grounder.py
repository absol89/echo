"""The planner on this PC finds what to click by itself; Echo's vision model takes over once it is loaded. No model runs here."""

import asyncio
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from freefall.live import minicpm, shapes
from freefall.live.crop import Crop
from freefall.live.resolve import VISION_WANTED, SwoopGrounder
from freefall.providers import get_provider
from freefall.providers.base import Message
from freefall.types import Frame

BOX = {"system": "S", "ask": "Find {t}, as {json}.", "grammar": "root ::= x", "scale": 1000, "width": 1440, "tokens": 90,
       "answer": r'"x1": (\d+), "y1": (\d+), "x2": (\d+), "y2": (\d+)'}
POINT = {"ask": "Where is {t}?", "answer": r"\((\d+),(\d+)\)", "scale": 100, "slot": 3, "request": {"chat_template_kwargs": {"enable_thinking": False}}}
SPEC, EYES = "planner:http://127.0.0.1:8095/v1", "http://127.0.0.1:8081/v1"


def frame(w=2560, h=1440):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "JPEG")
    return Frame(jpeg=buf.getvalue(), width=w, height=h, t=0.0)


def box(*n):
    return 'in the middle {"x1": %d, "y1": %d, "x2": %d, "y2": %d}' % n


@pytest.fixture
def pc(monkeypatch):
    """A planner's server that says `says` one after the other, and a vision model that is there when `up`."""
    monkeypatch.delenv("ECHO_VISION_URL", raising=False)
    monkeypatch.delenv("ECHO_STREAM_URL", raising=False)
    pc = SimpleNamespace(says=[], asked=[], paths=[], up=False, broken=False)

    def handle(req):
        pc.paths.append((req.url.port, req.url.path))
        if req.url.port == 8081:
            if not pc.up:
                raise httpx.ConnectError("closed")
            if req.url.path == "/health":
                return httpx.Response(200, json={"status": "ok"})
            if req.url.path.endswith("/lora-adapters"):
                return httpx.Response(200, json=[])
            return httpx.Response(500) if pc.broken else httpx.Response(200, json={"choices": [{"message": {"content": "100 200"}}]})
        pc.asked.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": pc.says.pop(0)}}]})

    def grounder(way=BOX, vision=False):
        monkeypatch.setenv("ECHO_LOCAL_PLANNER_ASK", json.dumps({"spot": way}))
        if vision:
            monkeypatch.setenv("ECHO_VISION_URL", EYES)
        return SwoopGrounder(SPEC, transport=httpx.MockTransport(handle))

    pc.grounder, pc.transport = grounder, httpx.MockTransport(handle)
    return pc


def test_a_box_is_clicked_in_its_middle_and_asked_as_its_row_says(pc):
    pc.says = [box(400, 400, 600, 500)]
    g = pc.grounder()
    assert asyncio.run(g.locate("Save document.", frame())) == (1280, 648)
    body = pc.asked[0]
    assert body["messages"][0] == {"role": "system", "content": "S"}
    assert body["messages"][1]["content"][1]["text"] == "Find Save document, as {json}."
    assert (body["id_slot"], body["grammar"], body["temperature"], body["max_tokens"]) == (1, "root ::= x", 0, 90)
    assert "lora" not in body and [p for _, p in pc.paths] == ["/v1/chat/completions"]
    assert g.warmer is None and g.looks["first"] == [0.5, 0.45] and not g.down


def test_another_model_may_answer_with_a_point_on_another_scale(pc):
    pc.says = ["it is at (50,25)"]
    assert asyncio.run(pc.grounder(POINT).locate("Save document", frame())) == (1280, 360)
    body = pc.asked[0]
    assert [m["role"] for m in body["messages"]] == ["user"] and body["id_slot"] == 3 and "grammar" not in body
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.parametrize("said", [box(0, 0, 0, 0), box(0, 0, 1000, 1000), box(600, 400, 400, 500), "I cannot see it", ""])
def test_not_seen_is_none(pc, said):
    pc.says = [said]
    g = pc.grounder()
    assert asyncio.run(g.locate("Save document", frame())) is None and not g.down


def test_a_point_off_the_picture_is_not_seen(pc):
    for said in ("(150,25)", "(0,0)"):
        pc.says = [said]
        assert asyncio.run(pc.grounder(POINT).locate("Save document", frame())) is None


def test_no_answer_from_the_server_is_told_apart(pc):
    def dead(req):
        raise httpx.ConnectError("closed")

    g = pc.grounder()
    g.transport = httpx.MockTransport(dead)
    assert asyncio.run(g.locate("Save", frame())) is None and g.down


def test_a_small_target_gets_a_second_sharp_look(pc):
    rects = []

    async def crop(f, rect):
        rects.append(rect)
        return Crop(Image.new("RGB", rect[2:]), tuple(rect), (f.width, f.height))

    g = pc.grounder()
    g.capture_crop = crop
    pc.says = [box(400, 400, 600, 600), box(0, 0, 100, 100)]
    x, y, w, h = (asyncio.run(g.locate("tiny icon", frame())), rects[0])[1]
    assert len(pc.asked) == 2 and g.looks["second"] == [round((x + 0.05 * w) / 2560, 3), round((y + 0.05 * h) / 1440, 3)]
    pc.says = [box(400, 400, 600, 600), box(0, 0, 0, 0)]  # the close-up does not show it: the first look stays
    assert asyncio.run(g.locate("small tiny icon", frame())) == (1280, 720) and g.looks["second"] is None
    g.way = {**BOX, "second_look": False}
    pc.says = [box(400, 400, 600, 600)]
    assert asyncio.run(g.locate("other icon", frame())) == (1280, 720)


def test_a_small_window_is_looked_at_alone_and_the_second_time_the_whole_screen(pc):
    win, rects = (400, 200, 1400, 1000), []

    async def crop(f, rect):
        rects.append(tuple(rect))
        return Crop(Image.new("RGB", rect[2:]), tuple(rect), (f.width, f.height))

    g = pc.grounder()
    g.capture_crop, g.place = crop, lambda f: ((2560, 1440), win)
    pc.says = [box(400, 400, 600, 600), box(100, 100, 300, 300)]
    assert asyncio.run(g.locate("Save document", frame())) == (900, 600) and g.looks["mode"] == "window"
    assert asyncio.run(g.locate("Save document", frame())) == (512, 288)  # the same thing again: another way of looking
    pc.says = [box(0, 0, 0, 0)]
    assert asyncio.run(g.locate("OK", frame(), within=(500, 300, 900, 700))) is None and len(pc.asked) == 3


def test_the_vision_model_is_asked_for_and_takes_over_when_it_is_up(pc, capsys):
    g = pc.grounder(vision=True)
    pc.says = [box(400, 400, 600, 500)]
    assert asyncio.run(g.locate("Save document", frame())) == (1280, 648)  # still loading: the planner does it
    assert VISION_WANTED in capsys.readouterr().err and not g.eyes_up
    pc.up = True
    assert asyncio.run(g.locate("Save document", frame())) == (257, 289) and len(pc.asked) == 1
    assert VISION_WANTED in capsys.readouterr().err and g.eyes_up and g.warmer is None
    pc.broken, pc.says = True, [box(400, 400, 600, 500)]  # it fell over: the planner again
    assert asyncio.run(g.locate("Send", frame())) == (1280, 648) and not g.down


def test_without_the_vision_model_nobody_asks_for_it(pc, capsys):
    pc.says = [box(400, 400, 600, 500)]
    asyncio.run(pc.grounder().locate("Save document", frame()))
    assert VISION_WANTED not in capsys.readouterr().err and {port for port, _ in pc.paths} == {8095}


def test_only_on_this_pc_and_only_when_the_model_can(pc, monkeypatch):
    pc.grounder()
    with pytest.raises(ValueError):
        SwoopGrounder("planner:http://example.com/v1")
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_ASK", "{}")
    with pytest.raises(ValueError):
        SwoopGrounder(SPEC)


def test_the_step_check_steps_aside_until_the_vision_model_is_up(pc):
    g = pc.grounder(vision=True)
    with pytest.raises(ValueError):
        minicpm.client(g, "owl:http://127.0.0.1:8081/v1")
    pc.up = True
    asyncio.run(g.sight())
    assert minicpm.client(g, "").base_url.port == 8081


def test_which_icon_of_a_row(pc):
    async def crop(f, rect):
        return Crop(Image.new("RGB", rect[2:]), tuple(rect), (f.width, f.height))

    def ask(g):
        agent = SimpleNamespace(resolver=SimpleNamespace(grounder=g), s=SimpleNamespace(capabilities=("capture.crop",), capture_crop=crop))
        row = shapes.Group([[(100 + 100 * i, 100, 30, 30) for i in range(3)]], kind="icon")
        return asyncio.run(shapes._which(agent, frame(), row, "heart"))

    # The picture is the row with 24 pixels around it: 76..354 across, 76..154 down.
    pc.says = [box(450, 400, 550, 600)]
    assert ask(pc.grounder()) == 1
    pc.says = [box(0, 0, 0, 0)]
    assert ask(pc.grounder()) == -1


def test_a_model_that_takes_no_reasoning_effort_never_gets_one(pc, monkeypatch):
    """2026-12-22: Qwen4's template raises on enable_thinking=false together with a reasoning_effort, so every request was a 500."""
    off = {"chat_template_kwargs": {"enable_thinking": False}}
    way = {"ask": 'Locate {t}: {"bbox_2d": [x1, y1, x2, y2]}.', "answer": r"\[(\d+), (\d+), (\d+), (\d+)\]", "request": off}
    g = pc.grounder(way)
    pc.says = ['{"bbox_2d": [400, 400, 600, 500]}']
    assert asyncio.run(g.locate("Save document", frame())) == (1280, 648)
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_ASK", json.dumps({"request": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, **off}, "spot": way}))
    p = get_provider("local-planner:qwen4-35b-a3b")
    planner = [Message("system", 'You write command lines.\nopen "App"\ndone "Done."   only when'),
               Message("user", "Request: a\n\nIn front: b\n\nDone so far:\n1. x\n\nWrite the next lines.")]
    bodies = [*pc.asked, p.payload(planner, [frame()], 3000), p.payload([Message("system", "Is it done? Answer yes or no."), Message("user", "x")], [], 9)]
    for body in bodies:
        assert body["chat_template_kwargs"] == {"enable_thinking": False} and "reasoning_effort" not in json.dumps(body)


def test_the_planner_keeps_its_own_place_in_the_server(monkeypatch):
    planner = 'You write command lines.\nopen "App"\ndone "Done."   only when'
    ask = lambda system: get_provider("local-planner:some-model").payload([Message("system", system), Message("user", "x")], [], 100)
    monkeypatch.delenv("ECHO_LOCAL_PLANNER_ASK", raising=False)
    assert "id_slot" not in ask(planner) and ask(planner)["top_k"] == 20
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_ASK", json.dumps({"request": {"top_k": 7}, "end": '"<e>"?', "spot": BOX}))
    assert (ask(planner)["id_slot"], ask(planner)["top_k"]) == (0, 7) and "top_p" not in ask(planner)
    assert '"<e>"?' in ask(planner)["grammar"] and "END" not in ask(planner)["grammar"]
    assert ask("Is this step done? Answer yes or no.")["id_slot"] == 1
    monkeypatch.setenv("ECHO_LOCAL_PLANNER_ASK", "no json")
    assert "id_slot" not in ask(planner)


def test_qwen_never_gets_a_reasoning_effort_beside_thinking_off(monkeypatch):
    """Its template raises on the pair, and every request fails."""
    import json

    from freefall.providers.base import Message
    from freefall.providers.local_planner import LocalPlannerProvider

    monkeypatch.delenv("ECHO_LOCAL_PLANNER_ASK", raising=False)
    body = LocalPlannerProvider(model="qwen4-35b-a3b", api_key="", base_url="http://127.0.0.1:8095/v1").payload([Message("user", "hi")], [], 50)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in json.dumps(body)
