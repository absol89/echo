"""A planner on this PC that finds the clicks itself: what is offered on which card, what the brain is told, and Echo's vision
model beside it only on demand. No graphics card, network, model or llama.cpp is used."""

import asyncio
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if importlib.util.find_spec("anthropic") is None:  # only the old engine in agent.py needs it
    sys.modules["anthropic"] = MagicMock()
import bridge  # noqa: E402
import first_run  # noqa: E402
import freefall_service  # noqa: E402
import local_model  # noqa: E402
import local_planner_server as lps  # noqa: E402

INSTALLER = next(d for d in (HERE.parent / "installer", HERE.parent / "release" / "installer") if (d / "local_planners.json").is_file())
API = 'provider = "anthropic:claude-haiku-5-5"\ndecider = "openai:gpt-6-luna"\ngrounder = "minicpm:http://127.0.0.1:8081/v1"\n'
OWN, BOTH, OLD = "eyes", "eyes+vision", "old"


def rows():
    files = lambda n: [{"role": "model", "url": "u/" + n, "bytes": 10, "sha256": "s", "dest_rel": f"m/{n}.gguf"},
                       {"role": "mmproj", "url": "u/mm" + n, "bytes": 5, "sha256": "s", "dest_rel": f"m/mm{n}.gguf"}]
    base = {"enabled": True, "measured": True, "note": "n", "server_flags": ["-np", "2"], "sampling_flags": [], "tested_on": ""}
    return [
        {**base, "id": OWN, "name": "Eyes", "model": "eyes-1", "files": files("eyes"), "gb_card_all": 12.7, "needs_card_gb": 16,
         "step_seconds": {"0": 4.7}, "brain_env": {"ECHO_PLAN_LINE": "1"}, "ask": {"request": {"top_k": 7}, "spot": {"ask": "{t}?"}},
         "with_vision": {"id": BOTH, "name": "Eyes + Vision", "needs_card_gb": 24}},
        {**base, "id": OLD, "name": "Old", "model": "old-1", "offered": False, "files": files("old"), "gb_card_all": 10.4,
         "gb_per_moved_layer": 0.26, "movable_layers": {"layers": list(range(12)), "regex": "blk.({layers})=CPU"}, "step_seconds": {"12": 5.1}},
    ]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setattr(first_run, "APP_ROOT", tmp_path)
    monkeypatch.setattr(lps, "APP_ROOT", tmp_path)
    monkeypatch.setattr(first_run, "PLANNER_FILE", tmp_path / "local-ai" / "planner.json")
    monkeypatch.setattr(first_run, "QUALITY_FILE", tmp_path / "local-ai" / "quality.txt")
    monkeypatch.setattr(bridge, "FREEFALL_CONFIG", tmp_path / "config.toml")
    monkeypatch.setattr(local_model, "MODEL", tmp_path / "echo-vision-1-Q8_0.gguf")
    monkeypatch.setattr(local_model, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(local_model, "_ONE_FILE", True)
    (tmp_path / "config.toml").write_text(API, encoding="utf-8")
    (tmp_path / "local-ai").mkdir()
    pc = SimpleNamespace(vram=16.0, used=1.0, ram=64.0, free=500.0, got=[], path=tmp_path, events=[])
    monkeypatch.setattr(lps, "card", lambda: ("Card", pc.vram))
    monkeypatch.setattr(lps, "card_used_gb", lambda but=(): pc.used)
    monkeypatch.setattr(lps, "total_ram_gb", lambda: pc.ram)

    def download(url, dest, *, on_progress, cancel_event, size, sha256):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * size)
        pc.got.append(dest.name)

    setup = SimpleNamespace(check_free_disk_gb=lambda d: pc.free, download_resumable=download, load_manifest=lambda p: {
        "models": [{"id": "echo_vision_1_light", "url": "u/q4", "bytes": 3, "sha256": "s", "tier": "standard_vram", "dest_rel": "x/echo-vision-1-IQ4_XS.gguf"}]})

    def first():
        (tmp_path / "local_planners.json").write_text(json.dumps({
            "windows_gb": {"at_least": 2.0, "spare": 0.5}, "ram_spare_gb": 8.0,
            "click_model_gb": {"Q8_0": 9.5, "Q4_K_M": 6.3, "IQ4_XS": 5.6}, "options": rows()}), encoding="utf-8")
        fr = object.__new__(first_run.FirstRun)
        fr.setup, fr.install_dir = setup, tmp_path
        fr.state = {"phase": "ready", "choose": False, "quality": "", "recommended": "", "vram": 0, "done": 0, "total": 0}
        fr.planner = first_run.PlannerSetup(fr)
        fr.planner.server.start = lambda args: pc.events.append(("planner", hub.sight())) or True
        return fr

    hub = object.__new__(bridge.Hub)

    def make():
        fr = first()
        hub.first_run, hub.clients, hub.live_working, hub._planner_then = fr, set(), False, []
        hub._planner_switching, hub._planner_show, hub.said = False, None, []
        hub.local_model = SimpleNamespace(proc=None, mode=hub.sight, stop_model=lambda: pc.events.append("vision off"), want=lambda: pc.events.append("vision wanted"))

        async def restart():
            pc.events.append("brain")

        async def swap():
            local_model.MODEL = local_model.MODEL_DIR / "echo-vision-1-IQ4_XS.gguf"

        async def say(msg):
            hub.said.append(msg)

        hub.ff = SimpleNamespace(task_running=False, live=False, quiet=False, restart=restart)
        hub.swap_click_model, hub.broadcast_local = swap, say
        return hub

    pc.hub, pc.setup = make, setup
    return pc


def offers(hub):
    return [r["id"] for r in hub.first_run.message()["local"]["options"] if r["fits"]]


async def pick(hub, option_id):
    p, loop = hub.planner, asyncio.get_running_loop()
    done = loop.create_future()

    async def use():
        await hub.use_planner()
        done.set_result(True)

    p.on_files = lambda: loop.call_soon_threadsafe(lambda: asyncio.ensure_future(use()))
    await hub.pick_planner(SimpleNamespace(send=hub.broadcast_local), option_id)
    if option_id != "api" and p.saved["picked"] == option_id:
        await asyncio.wait_for(done, 5)
    if hub._planner_show:
        hub._planner_show.cancel()


# ---- the choice by the card's memory -------------------------------------------
@pytest.mark.parametrize("vram, there, best", [(8, [], ""), (12, [], ""), (15.98, [OWN], OWN), (20, [OWN], OWN), (24, [BOTH, OWN], BOTH), (32, [BOTH, OWN], BOTH)])
def test_what_is_offered_on_which_card(pc, vram, there, best):
    pc.vram = vram
    hub = pc.hub()
    now = hub.first_run.message()["local"]
    assert offers(hub) == there and now["recommended"] == best and now["offered"] == bool(there)
    assert all(r["ram_gb"] == 0 for r in now["options"])  # nothing is ever moved to normal RAM
    assert ("why" in now) == (not there)


def test_a_small_card_is_told_so_and_a_busy_one_too(pc):
    pc.vram = 12.0
    assert "not recommended" in pc.hub().first_run.message()["local"]["why"] and "16 GB" in pc.hub().first_run.message()["local"]["why"]
    pc.vram, pc.used = 16.0, 9.0  # a game
    hub = pc.hub()
    assert "does not fit now" in hub.first_run.message()["local"]["why"] and not hub.planner.pick(OWN)


def test_a_table_that_stays_in_normal_ram_is_counted_and_said(pc, monkeypatch):
    listed = rows()
    listed[0].update(gb_ram=11.0, needs_ram_gb=32)
    monkeypatch.setitem(globals(), "rows", lambda: listed)
    pc.ram = 31.8
    now = pc.hub().first_run.message()["local"]
    assert [(r["id"], r["ram_gb"]) for r in now["options"] if r["fits"]] == [(OWN, 11.0)]
    pc.ram = 15.9
    now = pc.hub().first_run.message()["local"]
    assert not now["offered"] and "32 GB of RAM, this PC has 16 GB" in now["why"]


def test_the_download_is_said_before_and_needs_the_space(pc, monkeypatch):
    listed = rows()
    listed[0]["files"].insert(1, {"role": "table", "url": "u/table", "bytes": 24 * 10**9, "sha256": "s", "dest_rel": "m/table.gguf"})
    monkeypatch.setitem(globals(), "rows", lambda: listed)
    pc.free = 20.0
    hub = pc.hub()
    assert next(r for r in hub.first_run.message()["local"]["options"] if r["id"] == OWN)["download_gb"] == 24.0
    hub.planner.pick(OWN)
    for _ in range(100):
        if hub.planner.state["state"] == "error":
            break
        time.sleep(0.02)
    assert "not enough disk space" in hub.planner.state["error"] and not pc.got


# ---- Echo Vision is downloaded only for who needs it ---------------------------------
SHARED, VISION = "voice.onnx", "echo-vision-1-IQ4_XS.gguf"


@pytest.fixture
def new_pc(pc, monkeypatch):
    """The first start: nothing is downloaded, no key is saved."""
    monkeypatch.setattr(local_model, "MODEL", pc.path / "none.gguf")
    pc.key, pc.began = False, []
    monkeypatch.setattr(first_run, "has_key", lambda: pc.key)
    models = [{"id": "voice", "name": "Voice", "url": "u/v", "bytes": 2, "dest_rel": "x/" + SHARED},
              {"id": "echo_vision_1_light", "name": "Echo Vision", "url": "u/q4", "bytes": 3, "tier": "standard_vram", "dest_rel": "x/" + VISION}]
    setup = SimpleNamespace(**{**vars(pc.setup), "load_manifest": lambda p: {"models": models}, "detect_gpu_vram_gb": lambda: pc.vram, "detect_nvidia": lambda: False,
                               "recommended_quality": lambda m, v: "light", "select_models_for_hardware": lambda m, quality=None: models})
    keys = SimpleNamespace(load_keys=dict, save_keys=lambda k: None)
    monkeypatch.setattr(first_run, "_load", lambda name: (setup if name == "echo_setup_wizard" else keys, pc.path))
    pc.hub()  # writes the list of planners

    def start():
        fr = first_run.FirstRun(lambda: None, lambda: setattr(pc, "key", True))
        fr.on_start = lambda: pc.began.append(1)
        fr.start_downloads()
        settle(fr)
        return fr

    pc.start = start
    return pc


def settle(fr):
    for _ in range(200):
        time.sleep(0.02)
        if fr.state["phase"] == "ready" and fr.planner.state["state"] != "downloading":
            return
    raise AssertionError(fr.state)


def test_the_planner_alone_never_downloads_the_vision_model(new_pc):
    fr = new_pc.start()
    assert new_pc.got == [SHARED] and fr.message()["choose"]  # it waits for the choice
    assert fr.planner.pick(OWN)
    settle(fr)
    assert new_pc.got == [SHARED, "eyes.gguf", "mmeyes.gguf"] and not fr.message()["choose"]
    fr.planner.save(active=OWN)
    assert not fr.vision_missing() and new_pc.start().state["phase"] == "ready"  # nor at the next start
    assert VISION not in new_pc.got
    fr.planner.back_to_api()  # an API plans from now on
    assert fr.vision_missing()
    settle(fr)
    assert new_pc.got[-1] == VISION and new_pc.began == [1] and not fr.vision_missing()


def test_a_key_or_the_pick_with_vision_brings_the_vision_model(new_pc):
    fr = new_pc.start()
    new_pc.key = True
    assert fr.save_key("sk-ant-0123456789")
    settle(fr)
    assert new_pc.got == [SHARED, VISION]
    for f in (SHARED, VISION):
        (new_pc.path / "x" / f).unlink()
    new_pc.key, new_pc.vram = False, 24.0
    new_pc.got.clear()
    fr = new_pc.start()
    assert new_pc.got == [SHARED] and fr.planner.pick(BOTH)
    settle(fr)
    assert new_pc.got == [SHARED, VISION, "eyes.gguf", "mmeyes.gguf"]


@pytest.mark.parametrize("vram, key", [(12.0, False), (16.0, True)])
def test_without_that_choice_the_vision_model_comes_at_once(new_pc, vram, key):
    new_pc.vram, new_pc.key = vram, key
    new_pc.start()
    assert new_pc.got == [SHARED, VISION]


def test_the_vision_model_counts_and_the_light_one_is_taken_where_the_best_does_not_fit(pc):
    pc.vram = 24.0
    p = pc.hub().planner
    how, light = p.fit(p.options[BOTH])
    assert light and how["card_gb"] == 18.3 and p.fit(p.options[OWN]) == ({**how, "card_gb": 12.7}, False)
    pc.vram = 32.0
    p = pc.hub().planner
    assert p.fit(p.options[BOTH])[1] is False


def test_the_old_planner_is_only_for_those_who_have_it(pc):
    hub = pc.hub()
    assert OLD not in [r["id"] for r in hub.first_run.message()["local"]["options"]] and not hub.planner.pick(OLD)
    (pc.path / "local-ai" / "planner.json").write_text(json.dumps({"picked": OLD, "active": OLD}), encoding="utf-8")
    hub = pc.hub()
    now = hub.first_run.message()["local"]
    assert now["picked"] == OLD and now["options"][0]["id"] == OLD and now["recommended"] == OWN
    bridge.set_planner_lines({"provider": "local-planner:old-1"})
    assert hub.sight() == "vision" and hub.planner.brain_env(hub.own_planner()) == {}  # all as it was
    for f in rows()[1]["files"]:
        (pc.path / f["dest_rel"]).parent.mkdir(exist_ok=True)
        (pc.path / f["dest_rel"]).write_bytes(b"x" * f["bytes"])
    (pc.path / "local-ai" / "planner.json").unlink()
    assert OLD in [r["id"] for r in pc.hub().first_run.message()["local"]["options"]]  # downloaded, not in use


# ---- the switch ------------------------------------------------------------------
def test_the_vision_model_leaves_the_card_before_the_planner_comes(pc):
    hub = pc.hub()

    async def go():
        await pick(hub, OWN)
        assert pc.events == ["vision off", ("planner", "planner"), "brain"] and hub.sight() == "planner"
        assert bridge.planner_lines()["provider"] == "local-planner:eyes-1"
        await pick(hub, "api")

    asyncio.run(go())
    assert hub.sight() == "vision" and hub.planner.brain_env(hub.own_planner()) == {}
    assert (pc.path / "config.toml").read_text(encoding="utf-8") == API


def test_the_vision_model_can_be_turned_on_and_off(pc):
    pc.vram = 24.0
    hub = pc.hub()

    async def go():
        await pick(hub, BOTH)
        assert hub.sight() == "demand" and hub.planner.brain_env(hub.own_planner())["ECHO_VISION_URL"] == "http://127.0.0.1:8081/v1"
        await pick(hub, OWN)
        assert hub.sight() == "planner" and "ECHO_VISION_URL" not in hub.planner.brain_env(hub.own_planner())

    asyncio.run(go())


def test_what_the_brain_is_told(pc):
    env = first_run.PlannerSetup.brain_env(None, rows()[0])
    assert env["ECHO_PLAN_LINE"] == "1" and env["FREEFALL_GROUNDER"] == f"planner:http://127.0.0.1:{lps.PORT}/v1"
    assert json.loads(env["ECHO_LOCAL_PLANNER_ASK"]) == rows()[0]["ask"] and first_run.PlannerSetup.brain_env(None, None) == {}


def brain_started_with(monkeypatch, own):
    got = {}

    class Out:
        lines = [b"brain listening\r\n", b"x\r\n", b"  " + b"\r\n", freefall_service.VISION_WANTED.encode() + b"\r\n", b""]

        async def readline(self):
            return self.lines.pop(0)

    async def start(*args, env, **kw):
        got.update(env)
        return SimpleNamespace(pid=1, stdout=Out(), returncode=0)

    async def event(ev):
        heard.append(ev)

    heard = []
    monkeypatch.setattr(freefall_service, "user_env", lambda: {"PATH": "p"})
    monkeypatch.setattr(freefall_service.asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(local_model, "STREAM_URL", "http://127.0.0.1:8081")

    async def go():
        ff = freefall_service.FreefallService(event)
        ff.planner_env = lambda: own
        await ff._start_brain(SimpleNamespace(assign=lambda pid: None))
        ff.closing = True
        await asyncio.sleep(0.05)

    asyncio.run(go())
    return got, heard


def test_the_brain_gets_no_stream_then_and_its_wish_is_heard(monkeypatch):
    env, heard = brain_started_with(monkeypatch, {"FREEFALL_GROUNDER": "planner:x", "ECHO_PLAN_CLOUD_WIDTH": "1008"})
    assert "ECHO_STREAM_URL" not in env and (env["FREEFALL_GROUNDER"], env["ECHO_PLAN_CLOUD_WIDTH"]) == ("planner:x", "1008")
    assert heard == [{"ev": "vision.wanted"}]


def test_with_an_api_the_brain_starts_as_ever(monkeypatch):
    env, _ = brain_started_with(monkeypatch, {})
    assert env["ECHO_STREAM_URL"] == "http://127.0.0.1:8081" and env["ECHO_PLAN_CLOUD_WIDTH"] == "1280"
    assert not {"FREEFALL_GROUNDER", "ECHO_LOCAL_PLANNER_ASK", "ECHO_VISION_URL"} & (env.keys() - os.environ.keys())


# ---- the vision model on demand ----------------------------------------------------
def test_it_is_loaded_only_when_there_is_room(pc):
    pc.vram = 24.0
    hub = pc.hub()

    async def go():
        await hub.vision_wanted()
        assert not pc.events  # an API plans: it runs all the time anyway
        await pick(hub, BOTH)
        pc.events.clear()
        pc.used = 20.0  # with the planner, and a game that came later
        await hub.vision_wanted()
        assert not pc.events
        pc.used = 15.0
        await hub.vision_wanted()

    asyncio.run(go())
    assert pc.events == ["vision wanted"]


@pytest.fixture
def model(tmp_path, monkeypatch):
    for name in ("SERVER", "MODEL", "MMPROJ"):
        monkeypatch.setattr(local_model, name, tmp_path / name)
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(local_model, "ROOT", tmp_path)
    monkeypatch.setattr(local_model, "CUDA_SERVER", tmp_path / "none")
    monkeypatch.setattr(local_model, "STT_PY", tmp_path / "none")
    monkeypatch.setattr(local_model, "LORA", None)
    monkeypatch.delenv("ECHO_NO_CLICK_MODEL", raising=False)
    started = []

    class Proc:
        pid, code = 0, None

        def __init__(self, *a, **k):
            started.append(self)

        def poll(self):
            return self.code

        def terminate(self):
            self.code = 0

        def wait(self, *a):
            return self.code

    monkeypatch.setattr(local_model.subprocess, "Popen", Proc)
    m = local_model.LocalModel()
    m.job, m.healthy, m.started_ones = SimpleNamespace(assign=lambda pid: None), lambda: False, started
    return m


def test_when_the_vision_model_starts(model):
    model.mode = lambda: "planner"
    model.start(), model.live_changed(True), model.want()
    assert not model.started_ones
    model.mode = lambda: "demand"
    model.asked = -1e9
    model.start(), model.live_changed(True)
    assert not model.started_ones  # Live alone does not need it
    model.want(), model.want()
    assert len(model.started_ones) == 1
    model.stop()
    model.mode = lambda: "vision"
    model.asked = -1e9
    model.start(False)
    assert len(model.started_ones) == 2


def test_it_leaves_after_a_rest_and_speech_stays(model, monkeypatch):
    model.mode = lambda: "demand"
    model.want()
    model.stt = speech = local_model.subprocess.Popen()
    real = asyncio.sleep
    monkeypatch.setattr(local_model.asyncio, "sleep", lambda s: real(0.01))

    async def go():
        watch = asyncio.create_task(model.watch(lambda: True))  # Echo goes on working
        await real(0.1)
        assert model.proc is not None
        model.asked = time.monotonic() - local_model.DEMAND_STOP_S - 1
        for _ in range(100):
            await real(0.02)
            if model.proc is None:
                break
        watch.cancel()

    asyncio.run(go())
    assert model.proc is None and speech.poll() is None


# ---- the list that is shipped ----------------------------------------------------------
def test_the_shipped_list():
    options = lps.load(INSTALLER)["options"]
    assert [o["id"] for o in options] == ["qwen4-35b-a3b"]
    for o in options:
        assert not o.get("chat_template") or (INSTALLER / o["chat_template"]).is_file()
        assert all(re.fullmatch(r"https://huggingface\.co/[\w.-]+/[\w.-]+/resolve/[0-9a-f]{40}/[\w.-]+", f["url"]) and re.fullmatch("[0-9a-f]{64}", f["sha256"])
                   and f["bytes"] > 0 for f in o["files"]) and {"model", "mmproj"} <= {f["role"] for f in o["files"]}
        assert len({Path(f["dest_rel"]).parent for f in o["files"]}) == 1  # a second part is looked for beside the first
        args = lps.server_args(o, 0, INSTALLER)
        assert "-ot" not in args
        if not lps.finds_clicks(o):
            continue
        spot, flag = o["ask"]["spot"], lambda name: args[args.index(name) + 1]
        assert int(flag("-np")) > spot["slot"] > 0 and int(flag("-c")) / int(flag("-np")) >= 16384 and flag("-fit") == "off"
        assert "{t}" in spot["ask"] and re.compile(spot["answer"]).groups in (2, 4) and o["needs_card_gb"]
        for asked in (o["ask"]["request"], spot.get("request", {})):
            if asked.get("chat_template_kwargs", {}).get("enable_thinking") is False:
                assert "reasoning_effort" not in json.dumps(asked)  # Qwen4's template refuses the two together: a 500 every time
        assert "xperimental: free and private" in o["note"] and lps.fit(o, 12.0, 2.0, 24.0, 0)["layers"] and lps.fit(o, 16.0, 2.0, 24.0, 0)["layers"] == 0 and lps.fit(o, 8.0, 2.0, 24.0, 0) is None
