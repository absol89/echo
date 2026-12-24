"""Echo's planner on this PC (experimental, off unless the user picks it): what fits, and its llama-server.

The options and all their numbers are in installer/local_planners.json. The server is a second llama-server
beside the click model (local_model.py), on 127.0.0.1:8095. It runs while Live or a task needs it and stops
after IDLE_STOP_S. When the card is too small for all of it, the experts of a few layers go to normal RAM
(-ot): slower, same answers. Only the layers the option lists may move.

An option with "ask": {"spot": ...} finds the clicks by itself (freefall live/swoop.py planner_locate), so it needs no
click model beside it. Its "with_vision" is the same planner with Echo's vision
model as well, for bigger cards: loaded when a click has to be found by sight, and unloaded after a rest.
All that differs from model to model stands in its row: files, flags, template, "brain_env" (settings of the brain)
and "ask" (sampling, end mark, how it is asked for a spot).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from local_model import CUDA_SERVER, IDLE_STOP_S, NOWIN, SERVER

log = logging.getLogger("echo.local_planner")

APP_ROOT = Path(__file__).resolve().parent.parent
PORT = 8095  # freefall providers/local_planner.py looks for it here
START_S = 180  # reading 10 GB from a slow disk


def load(install_dir: Path | None) -> dict:
    """The options that may be offered, and the numbers they share. Not enabled or not filled in: left out."""
    try:
        data = json.loads((install_dir / "local_planners.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"options": []}
    rows = [o for o in data.get("options", []) if o.get("enabled") and o.get("step_seconds")
            and o.get("gb_card_all") and (o.get("gb_per_moved_layer") or finds_clicks(o))]
    data["options"] = []
    for o in rows:
        if finds_clicks(o) and o.get("with_vision"):
            data["options"].append({**o, **o["with_vision"], "vision": True})
        data["options"].append(o)
    return data


def finds_clicks(option: dict | None) -> bool:
    """The planner finds what to click by itself."""
    return bool(((option or {}).get("ask") or {}).get("spot"))


# ---- what fits ---------------------------------------------------------------
def fit(option: dict, vram_gb: float, used_by_windows_gb: float, ram_gb: float, click_model_gb: float,
        card: str = "") -> dict | None:
    """How to run it beside the click model, or None when it does not fit. `ram_gb`: what it may use of the RAM."""
    room = vram_gb - used_by_windows_gb - click_model_gb
    per_layer = option.get("gb_per_moved_layer") or 0
    if not per_layer and option["gb_card_all"] > room + 1e-6:
        return None  # all of it on the card or not at all
    layers = max(0, math.ceil((option["gb_card_all"] - room) / per_layer - 1e-6)) if per_layer else 0
    in_ram = layers * per_layer + option.get("gb_ram", 0)
    if layers > len(option.get("movable_layers", {}).get("layers", [])) or in_ram > ram_gb:
        return None
    same = " ".join(card.split()).lower()
    return {"layers": layers, "card_gb": round(option["gb_card_all"] - layers * per_layer, 1),
            "ram_gb": round(in_ram, 1), "step_s": round(seconds(option["step_seconds"], layers), 1),
            "estimate": not (option.get("measured") and same and same in option.get("tested_on", "").lower())}


def seconds(measured: dict, layers: int) -> float:
    """Seconds a step with that many layers moved, on the line between the measured amounts."""
    pts = sorted((int(k), float(v)) for k, v in measured.items())
    if len(pts) == 1:
        return pts[0][1]
    i = next((i for i in range(1, len(pts)) if layers <= pts[i][0]), len(pts) - 1)
    (x0, y0), (x1, y1) = pts[i - 1], pts[i]
    return max(min(y for _, y in pts), y0 + (y1 - y0) * (layers - x0) / (x1 - x0))


def card() -> tuple[str, float]:
    """Name and GB of the graphics card with the most memory."""
    best = ("", 0.0)
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class"
                            r"\{4d36e968-e325-11ce-bfc1-08002be10318}") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    with winreg.OpenKey(k, winreg.EnumKey(k, i)) as s:
                        gb = int(winreg.QueryValueEx(s, "HardwareInformation.qwMemorySize")[0]) / 2**30
                        if gb > best[1]:
                            best = (str(winreg.QueryValueEx(s, "DriverDesc")[0]), gb)
                except (OSError, TypeError, ValueError):
                    continue
    except (ImportError, OSError):
        pass
    return best


def card_used_gb(but: tuple = ()) -> float:
    """Video memory in use now, without the processes in `but` (Echo's own servers). 0.0: not known."""
    try:
        import win32pdh

        q = win32pdh.OpenQuery()
        try:
            total, each = (win32pdh.AddEnglishCounter(q, rf"\GPU {n} Memory(*)\Dedicated Usage") for n in ("Adapter", "Process"))
            win32pdh.CollectQueryData(q)
            used = max(win32pdh.GetFormattedCounterArray(total, win32pdh.PDH_FMT_LARGE).values())
            for name, v in win32pdh.GetFormattedCounterArray(each, win32pdh.PDH_FMT_LARGE).items():
                if any(name.startswith(f"pid_{pid}_") for pid in but):
                    used -= v
        finally:
            win32pdh.CloseQuery(q)
        return max(0.0, used / 2**30)
    except Exception as exc:  # noqa: BLE001
        log.info("video memory in use is not known: %s", exc)
        return 0.0


def total_ram_gb() -> float:
    try:
        import win32api

        return win32api.GlobalMemoryStatusEx()["TotalPhys"] / 2**30
    except Exception:  # noqa: BLE001
        return 0.0


# ---- the server --------------------------------------------------------------
def server_args(option: dict, layers: int, install_dir: Path) -> list[str]:
    path = {f["role"]: str(APP_ROOT / f["dest_rel"]) for f in option["files"]}
    args = ["-m", path["model"], "-mm", path["mmproj"], "-dev", "Vulkan0", *option["server_flags"], *option["sampling_flags"],
            "--host", "127.0.0.1", "--port", str(PORT)]
    if option.get("chat_template"):
        args += ["--chat-template-file", str(install_dir / option["chat_template"])]
    if layers:
        move = option["movable_layers"]
        args += ["-ot", move["regex"].replace("{layers}", "|".join(map(str, move["layers"][:layers])))]
    return args


class PlannerServer:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.args: list[str] = []
        self.up = False  # it has answered since it was started
        self.wanted = False
        self.cuda = False
        self.cuda_failed = os.environ.get("ECHO_GPU_BACKEND", "").lower() == "vulkan"
        self.off_since: float | None = None
        self.started = 0.0
        self.failed = 0  # times in a row it ended by itself
        self.lock = threading.RLock()
        self.job = None  # Windows ends the server with the bridge, however the bridge ends

    @property
    def running(self) -> bool:
        return self.up and self.proc is not None and self.proc.poll() is None

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1) as r:
                return b'"ok"' in r.read()
        except Exception:
            return False

    def start(self, args: list[str]) -> bool:
        """Start it with these arguments and wait until it answers: CUDA first, then Vulkan."""
        with self.lock:
            self.off_since = None
            if self.running and self.args == args:
                return True
            self._stop()
            with socket.socket() as s:
                s.settimeout(1)
                if s.connect_ex(("127.0.0.1", PORT)) == 0:  # never send the screen to somebody else's server
                    log.error("port %d is taken by another program: the planner on this PC can't start", PORT)
                    return False
            self.args, self.wanted = args, True
            while self.wanted:
                self.cuda = CUDA_SERVER.exists() and not self.cuda_failed
                if self._spawn() and self._answers():
                    self.up = True
                    return True
                self._stop()
                if not self.cuda:
                    break
                if self.wanted:
                    log.warning("CUDA llama-server did not start the planner; using Vulkan")
                    self.cuda_failed = True
            return False

    def _spawn(self) -> bool:
        server = CUDA_SERVER if self.cuda else SERVER
        args = [("CUDA0" if a == "Vulkan0" else a) for a in self.args] if self.cuda else self.args
        env = dict(os.environ, GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM="1")  # AMD/Windows: keep weights in VRAM
        try:
            with open(APP_ROOT / "local-ai" / "local-planner-server.log", "ab") as logf:
                self.proc = subprocess.Popen([str(server), *args], stdout=logf, stderr=subprocess.STDOUT, env=env,
                                             cwd=str(server.parent), creationflags=NOWIN)
        except OSError as exc:
            log.error("the planner on this PC can't start: %s", exc)
            return False
        self.started = time.monotonic()
        log.info("Local planner starting on %s (pid %s)", "CUDA" if self.cuda else "Vulkan", self.proc.pid)
        try:
            if self.job is None:
                from freefall_service import BrainJob
                self.job = BrainJob()
            self.job.assign(self.proc.pid)
        except Exception as exc:  # noqa: BLE001
            log.warning("Local planner is not tied to the bridge: %s", exc)
        return True

    def _answers(self) -> bool:
        while self.wanted and self.proc.poll() is None and time.monotonic() - self.started < START_S:
            if self.healthy():
                return True
            time.sleep(0.5)
        return False

    def stop(self) -> None:
        self.wanted = False  # a start that is still waiting gives up
        with self.lock:
            self._stop()

    def _stop(self) -> None:
        self.up = False
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
            log.info("Local planner stopped")
        self.proc = None

    def restart_if_dead(self) -> None:
        with self.lock:
            if not self.up or self.proc.poll() is None:
                return
            code = self.proc.returncode
            self.failed = 1 if time.monotonic() - self.started > 120 else self.failed + 1
            if self.cuda:
                self.cuda_failed = True  # it crashed on CUDA after a good start: Vulkan from now on
            elif self.failed > 2:
                log.error("Local planner keeps ending (code %s): not started again until Echo needs it", code)
                self._stop()
                return
            log.warning("Local planner ended by itself (code %s): starting it again", code)
            self.start(self.args)

    async def watch(self, needed) -> None:
        """Keep it running while Live or a task needs it, stop it once neither has for long enough."""
        while True:
            await asyncio.sleep(10)
            if needed():
                self.off_since = None
                await asyncio.to_thread(self.restart_if_dead)
            elif self.running:
                if self.off_since is None:
                    self.off_since = time.monotonic()
                elif time.monotonic() - self.off_since > IDLE_STOP_S:
                    await asyncio.to_thread(self.stop)
