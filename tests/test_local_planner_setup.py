"""A planner on this PC (experimental): what fits, the pick, its download, its server and the way back.
No graphics card, network or llama.cpp is used."""

import asyncio
import json
import re
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Echo's bridge runs on Windows")
if sys.platform == "win32":
    pytest.importorskip("mss")
    sys.path.insert(0, str(ROOT / "bridge"))
    import bridge
    import first_run
    import local_model
    import local_planner_server as lps

    sys.path.remove(str(ROOT / "bridge"))

CARD = "AMD Radeon RX 7800 XT"
API = 'provider = "anthropic:claude-haiku-5-5"\ndecider = "openai:gpt-6-luna"\nmax_tokens = 4000\n\n[keys]\nx = "y"\n'


def option(id="big", **more):
    return {"id": id, "enabled": True, "measured": True, "name": id, "note": "n", "model": id,
            "files": [{"role": "model", "url": "u/" + id, "bytes": 10, "sha256": "s", "dest_rel": f"m/{id}.gguf"},
                      {"role": "mmproj", "url": "u/mm", "bytes": 5, "sha256": "s", "dest_rel": "m/mm.gguf"}],
            "chat_template": "t.jinja", "server_flags": ["-ngl", "99"], "sampling_flags": ["--temp", "1.0"],
            "gb_card_all": 10.0, "gb_per_moved_layer": 0.5, "movable_layers": {"layers": [0, 1, 2, 18], "regex": "blk.({layers})=CPU"},
            "step_seconds": {"0": 2.0, "4": 4.0}, "tested_on": f"{CARD} 16 GB", **more}


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A PC with a 24 GB card, the Best click model, and an "internet" that always works."""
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
    pc = SimpleNamespace(vram=24.0, used=1.0, ram=32.0, free=500.0, got=[], path=tmp_path)
    monkeypatch.setattr(lps, "card", lambda: (CARD, pc.vram))
    monkeypatch.setattr(lps, "card_used_gb", lambda but=(): pc.used)
    monkeypatch.setattr(lps, "total_ram_gb", lambda: pc.ram)

    def download(url, dest, *, on_progress, cancel_event, size, sha256):
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"x" * size)
            pc.got.append(url)
        on_progress(size, size)

    pc.setup = SimpleNamespace(check_free_disk_gb=lambda d: pc.free, download_resumable=download, load_manifest=lambda p: {
        "models": [{"id": "echo_vision_1_light", "url": "u/q4", "bytes": 3, "sha256": "s", "tier": "standard_vram", "dest_rel": "x/echo-vision-1-IQ4_XS.gguf"}]})

    def planner(*options):
        (tmp_path / "local_planners.json").write_text(json.dumps({
            "windows_gb": {"at_least": 1.0, "spare": 0.5}, "ram_spare_gb": 8.0,
            "click_model_gb": {"Q8_0": 10.0, "IQ4_XS": 7.0}, "options": list(options)}), encoding="utf-8")
        fr = object.__new__(first_run.FirstRun)
        fr.setup, fr.install_dir = pc.setup, tmp_path
        fr.state = {"phase": "ready", "choose": False, "quality": "", "recommended": "", "vram": 0, "done": 0, "total": 0}
        fr.planner = first_run.PlannerSetup(fr)
        fr.planner.server.start = lambda args: pc.__setattr__("args", args) or True
        return fr

    pc.planner = planner
    return pc


def make_hub(fr):
    hub = object.__new__(bridge.Hub)
    hub.first_run, hub.clients, hub.live_working, hub._planner_then = fr, set(), False, []
    hub._planner_switching, hub._planner_show, hub.said, hub.restarts, hub.swaps = False, None, [], 0, 0
    hub.local_model = SimpleNamespace(proc=None)

    async def restart():
        hub.restarts += 1

    async def swap():
        hub.swaps += 1
        light = first_run.QUALITY_FILE.read_text(encoding="utf-8") == "light"
        local_model.MODEL = local_model.MODEL_DIR / f"echo-vision-1-{'IQ4_XS' if light else 'Q8_0'}.gguf"

    async def say(msg):
        hub.said.append(msg)

    hub.ff = SimpleNamespace(task_running=False, live=False, quiet=False, restart=restart)
    hub.swap_click_model, hub.broadcast_local = swap, say
    hub.window = SimpleNamespace(send=say)
    return hub


async def pick(hub, option_id):
    """What the window sends, and what follows, to its end."""
    p, loop = hub.planner, asyncio.get_running_loop()
    done = loop.create_future()

    async def use():
        await hub.use_planner()
        done.set_result(True)

    p.on_files = lambda: loop.call_soon_threadsafe(lambda: asyncio.ensure_future(use()))
    await hub.local_request(hub.window, "setup.planner", {"type": "setup.planner", "id": option_id})
    for _ in range(100):
        if done.done() or p.state["state"] in ("off", "error"):
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.05)
    if hub._planner_show:
        hub._planner_show.cancel()


# ---- what fits ---------------------------------------------------------------
def test_what_fits():
    o = option()
    assert lps.fit(o, 24, 2, 24, 7, CARD) == {"layers": 0, "card_gb": 10.0, "ram_gb": 0.0, "step_s": 2.0, "estimate": False}
    how = lps.fit(o, 17.6, 2, 24, 7, CARD.replace("RX", " RX"))  # 1.4 GB too much: 3 layers; Windows' name has two spaces
    assert (how["layers"], how["card_gb"], how["ram_gb"], how["step_s"], how["estimate"]) == (3, 8.5, 1.5, 3.5, False)
    assert lps.fit(o, 17, 2, 24, 7)["layers"] == 4
    assert lps.fit(o, 16.9, 2, 24, 7) is None  # more than the layers that may move
    assert lps.fit(o, 17, 2, 1.9, 7) is None  # not enough RAM
    assert lps.fit(o, 24, 2, 24, 7, "NVIDIA GeForce RTX 4090")["estimate"]
    assert lps.fit({**o, "measured": False}, 24, 2, 24, 7, CARD)["estimate"]


def test_the_shipped_list():
    data = json.loads((ROOT / "installer" / "local_planners.json").read_text(encoding="utf-8"))
    assert {o["id"] for o in lps.load(ROOT / "installer")["options"]} == {
        o["id"] for o in data["options"] if o["enabled"] and o["step_seconds"] and o["gb_card_all"] and (o.get("gb_per_moved_layer") or lps.finds_clicks(o))} | {
        o["with_vision"]["id"] for o in data["options"] if o["enabled"] and o.get("with_vision")}
    for o in data["options"]:
        assert not o.get("chat_template") or (ROOT / "installer" / o["chat_template"]).is_file()
        assert all(f["url"].startswith("https://huggingface.co/") and len(f["sha256"]) == 64 and f["bytes"] > 0 for f in o["files"])
        assert "-ot" not in lps.server_args(o, 0, ROOT / "installer")
        if not o.get("movable_layers"):
            continue
        args = lps.server_args(o, 7, ROOT / "installer")
        rule = re.compile(args[args.index("-ot") + 1].split("=")[0])
        moved = [n for n in range(24) if rule.search(f"blk.{n}.ffn_down_exps.weight")]
        assert moved == o["movable_layers"]["layers"][:7] and not rule.search("blk.1.attn_k.weight")


def test_nothing_happens_when_no_option_is_enabled(pc):
    fr = pc.planner(option(enabled=False), option("unfilled", step_seconds={}))
    off = {"offered": False, "options": [], "recommended": "", "picked": "api", "state": "off", "pct": None, "error": ""}
    assert fr.message()["local"] == off
    hub = make_hub(fr)
    asyncio.run(pick(hub, "big"))
    assert fr.message()["local"] == off and not pc.got and hub.restarts == 0 and not first_run.PLANNER_FILE.exists()
    assert not hub.when_planner_up(None) and bridge.current_model() == "haiku"


# ---- the pick ------------------------------------------------------------------
def test_picking_and_switching_back(pc):
    fr = pc.planner(option())
    hub = make_hub(fr)
    row = fr.message()["local"]["options"][0]
    assert row == {"id": "big", "name": "big", "note": "n", "fits": True, "card_gb": 10.0, "ram_gb": 0.0, "step_s": 2.0,
                   "estimate": False, "download_gb": 0.0} and fr.message()["local"]["recommended"] == "big"

    async def go():
        await pick(hub, "big")
        assert pc.got == ["u/big", "u/mm"] and hub.restarts == 1
        assert bridge.current_model() == "local" and bridge.PLANNER_KEYS.get("local") is None
        text = bridge.FREEFALL_CONFIG.read_text(encoding="utf-8")
        assert 'provider = "local-planner:big"' in text and 'decider = "local-planner:big"' in text
        assert (fr.message()["local"]["picked"], fr.message()["local"]["state"]) == ("big", "ready")
        again = first_run.PlannerSetup(fr)  # the next start of Echo
        assert again.state["state"] == "ready" and again.active["id"] == "big"
        hub.ff.task_running = True
        await pick(hub, "api")
        assert bridge.current_model() == "local" and hub.said[-2]["type"] == "error"  # not in the middle of a task
        hub.ff.task_running = False
        await pick(hub, "api")

    asyncio.run(go())
    assert bridge.FREEFALL_CONFIG.read_text(encoding="utf-8") == API and hub.restarts == 2 and hub.swaps == 0
    assert (fr.message()["local"]["picked"], fr.message()["local"]["state"]) == ("api", "off")


def test_the_old_planner_stays_while_it_downloads(pc):
    fr = pc.planner(option())
    fr.state["phase"] = "downloading"  # Echo's own models come first
    hub = make_hub(fr)

    async def go():
        await hub.pick_planner(hub.window, "big")
        await asyncio.sleep(0.1)
        now = fr.message()["local"]
        assert (now["picked"], now["state"], now["pct"], bridge.current_model()) == ("big", "downloading", 0, "haiku")
        await hub.pick_planner(hub.window, "api")

    asyncio.run(go())
    assert not pc.got and hub.restarts == 0 and fr.message()["local"]["state"] == "off"


def test_a_model_from_the_menu_ends_it_too(pc):
    hub = make_hub(pc.planner(option()))

    async def go():
        await pick(hub, "big")
        await hub.local_request(hub.window, "settings.set", {"model": "luna"})

    asyncio.run(go())
    assert bridge.planner_lines() == {"provider": "openai:gpt-6-luna", "decider": "openai:gpt-6-luna"}
    assert hub.planner.saved["picked"] == "api"


def test_a_smaller_card_gets_the_light_click_model_and_best_comes_back(pc):
    pc.vram = 18.0  # 10 + 10 is too much, 10 + 7 with a layer or two in RAM is not
    fr = pc.planner(option())
    assert "Light" in fr.message()["local"]["options"][0]["note"]
    hub = make_hub(fr)

    async def go():
        await pick(hub, "big")
        assert "u/q4" in pc.got and hub.swaps == 1 and "Q4" in local_model.MODEL.name and "-ot" in pc.args
        assert bridge.current_model() == "local"
        await pick(hub, "api")

    asyncio.run(go())
    assert hub.swaps == 2 and first_run.QUALITY_FILE.read_text(encoding="utf-8") == "best" and bridge.current_model() == "haiku"


def test_an_unknown_id_and_one_that_does_not_fit(pc):
    pc.vram = 12.0
    fr = pc.planner(option())
    assert not fr.message()["local"]["offered"] and fr.message()["local"]["options"][0]["fits"] is False
    hub = make_hub(fr)
    for bad in ("nope", "", "big"):
        hub.said.clear()
        asyncio.run(pick(hub, bad))
        assert hub.said[0]["type"] == "error" and hub.planner.saved["picked"] == "api"
    assert not pc.got and hub.restarts == 0


def test_a_full_disk(pc):
    pc.free = 0.5
    fr = pc.planner(option())
    hub = make_hub(fr)

    async def go():
        await pick(hub, "big")
        now = fr.message()["local"]
        assert now["state"] == "error" and "disk space" in now["error"] and bridge.current_model() == "haiku"
        pc.free = 500.0
        await pick(hub, "big")  # tried again after making room

    asyncio.run(go())
    assert bridge.current_model() == "local"


def test_the_card_filled_up_after_the_pick(pc):
    fr = pc.planner(option())
    hub = make_hub(fr)
    pc.used = 20.0  # a game
    asyncio.run(pick(hub, "big"))
    now = fr.message()["local"]
    assert now["state"] == "error" and "video memory" in now["error"]
    assert bridge.current_model() == "haiku" and hub.restarts == 0


def test_a_request_waits_for_the_planner_to_load(pc):
    hub = make_hub(pc.planner(option()))
    got = []

    async def then(ok):
        got.append(ok)

    async def go():
        await pick(hub, "big")
        assert hub.when_planner_up(then) and hub.planner.state["state"] == "starting"  # stopped while Echo rested
        await asyncio.sleep(0.3)
        assert got == [True] and hub.planner.state["state"] == "ready"
        assert hub.when_planner_up(then) and hub.stop_task("test")
        await asyncio.sleep(0.3)
        hub._planner_show.cancel()

    asyncio.run(go())
    assert got == [True, False]


def test_only_this_pc_may_pick():
    assert "setup.planner" in bridge.LOCAL_KINDS


# ---- the server (a small Python one stands in for llama-server) -------------------
FAKE = ("import http.server as h,sys\nclass H(h.BaseHTTPRequestHandler):\n def do_GET(s):\n  s.send_response(200);s.end_headers();"
        "s.wfile.write(b'{\"status\":\"ok\"}')\n def log_message(s,*a):pass\nh.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()")


@pytest.fixture
def server(tmp_path, monkeypatch):
    (tmp_path / "local-ai").mkdir()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(lps, "PORT", port)
    monkeypatch.setattr(lps, "APP_ROOT", tmp_path)
    python = Path(getattr(sys, "_base_executable", sys.executable))  # a venv's python.exe only starts another one
    monkeypatch.setattr(lps, "SERVER", python)
    monkeypatch.setattr(lps, "CUDA_SERVER", tmp_path / "none.exe")
    s = lps.PlannerServer()
    s.fake = ["-I", "-c", FAKE, str(port)]
    yield s
    s.stop()


def test_the_server_starts_restarts_and_stops(server):
    assert server.start(server.fake) and server.running
    pid = server.proc.pid
    assert server.start(server.fake) and server.proc.pid == pid  # already there
    server.proc.kill()
    server.proc.wait(10)
    server.restart_if_dead()
    assert server.running and server.proc.pid != pid
    server.stop()
    assert server.proc is None and not server.healthy()


def test_cuda_first_then_vulkan(server, monkeypatch):
    monkeypatch.setattr(lps, "CUDA_SERVER", lps.SERVER)
    tried, spawn = [], server._spawn

    def spy():
        tried.append(server.cuda)
        return False if server.cuda else spawn()

    monkeypatch.setattr(server, "_spawn", spy)
    assert server.start(server.fake) and tried == [True, False] and server.cuda_failed


def test_a_taken_port_is_left_alone(server):
    with socket.socket() as other:
        other.bind(("127.0.0.1", lps.PORT))
        other.listen()
        assert not server.start(server.fake) and server.proc is None


def test_a_server_that_ends_at_once_is_an_error(server):
    t = time.monotonic()
    assert not server.start(["-c", "raise SystemExit(1)"]) and time.monotonic() - t < 20


def test_it_stops_when_echo_rests(server, monkeypatch):
    monkeypatch.setattr(lps, "IDLE_STOP_S", -1)
    real = asyncio.sleep
    monkeypatch.setattr(lps.asyncio, "sleep", lambda s: real(0.01))
    server.start(server.fake)

    async def go():
        watch = asyncio.create_task(server.watch(lambda: False))
        for _ in range(500):
            await real(0.02)
            if server.proc is None:
                break
        watch.cancel()

    asyncio.run(go())
    assert server.proc is None
