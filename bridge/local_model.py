"""Echo's local click model (GUI-Owl-1.5-8B, llama.cpp Vulkan) on demand.

Started when Live turns on, stopped after Live has been off for IDLE_STOP_S
(renders and games get the GPU back). Freefall reaches it as
`grounder` = owl:http://127.0.0.1:8081/v1.
Measured 2026-12-17 on the RX 7800 XT, 72 real click targets, a fresh frame
each: GUI-Owl Q6_K + native crop zoom 79% at 1.5 s, ~8 GB VRAM, all on GPU;
Holo4-35B-A3B IQ3_XXS was 78% at 2.85 s with 10 expert layers on the CPU
(its args are kept in HOLO4_ARGS to switch back).
"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("echo.local_model")

ROOT = Path(__file__).resolve().parent.parent / "local-ai"
SERVER = ROOT / "llama-vk2" / "llama-server.exe"
# Eve's branch runs the pinned Vulkan build. Only ECHO_GPU_BACKEND=cuda downloads llama.cpp's official CUDA
# build of the same release into local-ai\llama-cuda and uses it; Echo goes back to Vulkan if it does not come up.
CUDA_SERVER = ROOT / "llama-cuda" / "llama-server.exe"
# 2026-12-20: our own MiniCPM-o 4.5 + LoRA (clicks, step check, next step; vast 5090 run) replaces
# GUI-Owl: 83% on the 72 real targets at ~1 s with Echo's zoom pass (GUI-Owl 79% at 1.5 s).
# ECHO_LOCAL_MODEL=GUI-Owl-1.5-8B-GGUF switches back (no LoRA then).
# 2026-12-20: Echo Vision 1 single merged GGUF (Q8_0 default on >=12 GB VRAM: 83.3% zoom /
# 77.8% single-pass on 72 real targets, ~10.6 GB VRAM on 16 GB RX 7800 XT), falling back to
# base MiniCPM-o 4.5 Q4_K_M + F16 click LoRA if the merged release artifact is not present.
_MERGED_DIR = ROOT / "models" / "echo-vision-1"
if (_MERGED_DIR / "echo-vision-1-Q8_0.gguf").is_file() and (_MERGED_DIR / "echo-vision-1-mmproj-F16.gguf").is_file():
    MODEL_DIR = _MERGED_DIR
    MODEL = _MERGED_DIR / "echo-vision-1-Q8_0.gguf"
    MMPROJ = _MERGED_DIR / "echo-vision-1-mmproj-F16.gguf"
    LORA = None
elif (_MERGED_DIR / "echo-vision-1-Q4_K_M.gguf").is_file() and (_MERGED_DIR / "echo-vision-1-mmproj-F16.gguf").is_file():
    MODEL_DIR = _MERGED_DIR
    MODEL = _MERGED_DIR / "echo-vision-1-Q4_K_M.gguf"
    MMPROJ = _MERGED_DIR / "echo-vision-1-mmproj-F16.gguf"
    LORA = None
elif (_MERGED_DIR / "echo-vision-1-IQ4_XS.gguf").is_file() and (_MERGED_DIR / "echo-vision-1-mmproj-Q8_0.gguf").is_file():
    MODEL_DIR = _MERGED_DIR
    MODEL = _MERGED_DIR / "echo-vision-1-IQ4_XS.gguf"
    MMPROJ = _MERGED_DIR / "echo-vision-1-mmproj-Q8_0.gguf"
    LORA = None
else:
    MODEL_DIR = ROOT / "models" / "MiniCPM-o-4.5-GGUF"
    MODEL = MODEL_DIR / "MiniCPM-o-4_5-Q4_K_M.gguf"
    MMPROJ = MODEL_DIR / "MiniCPM-o-4_5-vision-F16.gguf"
    LORA = ROOT / "models" / "echo-lora" / "echo-minicpm-lora-2026-12-20-f16.gguf"
# The user picked Light (Q4) in the first-run window and both are here: use that one.
_quality = ROOT / "quality.txt"
_want = os.environ.get("ECHO_CLICK_QUALITY", "") or (_quality.read_text(encoding="utf-8").strip() if _quality.is_file() else "")
if _want == "light" and "echo-vision-1" in MODEL.name:
    _q4 = MODEL_DIR / "echo-vision-1-Q4_K_M.gguf"
    MODEL = _q4 if _q4.is_file() else MODEL
    # 2026-12-22: the newer, smaller Light: 59 of 72 clicks (the older one 58), 5.4 GB instead of 6.9.
    _small, _eyes = MODEL_DIR / "echo-vision-1-IQ4_XS.gguf", MODEL_DIR / "echo-vision-1-mmproj-Q8_0.gguf"
    if _small.is_file() and _eyes.is_file():
        MODEL, MMPROJ = _small, _eyes
# Echo: ECHO_LOCAL_MODEL = a folder name under local-ai\models (one model .gguf
# and one *mmproj*.gguf in it) picks another local model for A/B tests.
_pick = os.environ.get("ECHO_LOCAL_MODEL", "").strip()
if _pick and "/" not in _pick and "\\" not in _pick and ".." not in _pick and (ROOT / "models" / _pick).is_dir():
    MODEL_DIR = ROOT / "models" / _pick
    _ggufs = sorted(MODEL_DIR.glob("*.gguf"))
    MMPROJ = next((g for g in _ggufs if "mmproj" in g.name.lower()), MMPROJ)
    MODEL = next((g for g in _ggufs if "mmproj" not in g.name.lower()), MODEL)
    LORA = None
# 2026-12-21: the screen as a real live stream, on this same server: a third slot keeps the stream's
# frames cached, so each new frame is the only thing processed (freefall live/omnistream.py, ECHO_STREAM_URL).
# Echo Vision 1 does both jobs: it answers the stream's questions as well as the original model
# (bench/stream_quiz.json: Q8 28/32, Q4 29/32, original 29/32). VRAM in all: Q8 10.1 GB, Q4 6.9 GB.
# Without it, the original MiniCPM-o 4.5 + Echo's click LoRA, switched on per click request.
# ECHO_LIVE_STREAM=0 turns the stream off (2 slots).
_BASE_DIR = ROOT / "models" / "MiniCPM-o-4.5-GGUF"
_BASE_LORA = ROOT / "models" / "echo-lora" / "echo-minicpm-lora-2026-12-20-f16.gguf"
_ONE_FILE = "echo-vision-1" in MODEL.name
STREAM = os.environ.get("ECHO_LIVE_STREAM", "1") != "0" and not _pick and (_ONE_FILE or (
    (_BASE_DIR / "MiniCPM-o-4_5-Q8_0.gguf").is_file()
    and (_BASE_DIR / "MiniCPM-o-4_5-vision-F16.gguf").is_file() and _BASE_LORA.is_file()))
if STREAM and not _ONE_FILE:
    MODEL_DIR = _BASE_DIR
    MODEL = _BASE_DIR / "MiniCPM-o-4_5-Q8_0.gguf"
    MMPROJ = _BASE_DIR / "MiniCPM-o-4_5-vision-F16.gguf"
    LORA = _BASE_LORA
PORT = 8081
STREAM_URL = f"http://127.0.0.1:{PORT}" if STREAM else ""
IDLE_STOP_S = 600
DEMAND_STOP_S = 300  # beside a planner that finds most clicks itself: unloaded this long after the last one it was asked for
# The model and the newest pictures of every slot are on the graphics card. --cache-ram is only for older ones, in normal
# RAM: 4 GB of them grew the server to 9.4 GB in 90 minutes (2026-12-24).
ARGS = [
    "-m", str(MODEL), "-mm", str(MMPROJ),
    "-dev", "Vulkan0", "-ngl", "99", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-c", "8192", "-np", "3" if STREAM else "2",
    "-kvu", "--no-cache-idle-slots",  # one shared memory for all three: 0.6 GB less, clicks and stream together use about 4,100 of it
    "-b", "2048", "-ub", "512", "-t", "6", "-tb", "6", "--cache-ram", "512",
    "--jinja", "--host", "127.0.0.1", "--port", str(PORT),
]
if LORA is not None and LORA.exists():
    # Echo's requests turn it on per request ("lora": [{"id": 0, "scale": 1}]). This llama.cpp build ignores
    # --lora-init-without-apply (requests without "lora" still got it), so start() also sets the
    # server-wide scale to 0: anything else on this server gets the original model.
    ARGS += ["--lora", str(LORA), "--lora-init-without-apply"]
elif "GUI-Owl" in MODEL_DIR.name:
    ARGS += ["--image-min-tokens", "256", "--image-max-tokens", "1600"]
HOLO4 = ROOT / "models" / "Holo4-35B-A3B-GGUF"
HOLO4_ARGS = [
    "-m", str(HOLO4 / "Holo4-35B-A3B.i1-IQ3_XXS.gguf"), "-mm", str(HOLO4 / "mmproj.f16.gguf"),
    "--chat-template-file", str(HOLO4 / "chat_template.jinja"),
    "-dev", "Vulkan0", "-ngl", "99", "--n-cpu-moe", "10", "-c", "8192", "-fa", "on", "-np", "1", "--jinja",
    "--host", "127.0.0.1", "--port", str(PORT),
]
NOWIN = 0x08000000
# Echo: on-device speech for local Live (Parakeet v3 on the CPU, port 8793).
STT_PY = ROOT.parent / "brain" / "python" / "python.exe"
STT_SCRIPT = ROOT / "stt_server.py"


def voice_installed() -> bool:
    """Echo can read its answers aloud (stt_server.py checks the files again before it uses them)."""
    supertonic = Path(os.environ.get("ECHO_VOICE_DIR", "").strip() or ROOT / "voices" / "supertonic-3")
    return ((supertonic / "onnx" / "vector_estimator.onnx").is_file()
            or (ROOT / "voices" / "kokoro" / "kokoro-v1.0.onnx").is_file())


class LocalModel:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.cuda_failed = os.environ.get("ECHO_GPU_BACKEND", "").strip().lower() != "cuda"
        self.stt: subprocess.Popen | None = None
        self.off_since: float | None = None
        self.lock = threading.RLock()  # start, stop and the CUDA fallback run on different threads
        self.started = 0.0
        self.failed = 0  # times in a row it ended by itself
        self.job = None  # Windows ends the server with the bridge, however the bridge ends
        # "vision": it runs while Echo works. With a planner on this PC that finds the clicks itself (bridge.py sets it):
        # "planner": never, "demand": only when a click has to be found by sight (`want`).
        self.mode = lambda: "vision"
        self.speaks = lambda: True  # "Speak answers" (bridge.py sets it)
        self.asked = -1e9

    @property
    def available(self) -> bool:
        return SERVER.exists() and MODEL.exists() and MMPROJ.exists()

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1) as r:
                return b'"ok"' in r.read()
        except Exception:
            return False

    def start_speech(self) -> bool:
        """The speech service only: push to talk needs it with Live off too. False: it cannot run here."""
        with self.lock:
            self.off_since = None
            try:
                self.start_stt()
            except OSError as exc:
                log.error("Local speech did not start: %s", exc)
                return False
            return self.stt is not None

    def start_stt(self) -> None:
        if self.stt is not None and self.stt.poll() is None:
            return
        self.stt = None
        if not (STT_PY.exists() and STT_SCRIPT.exists()):
            log.error("Local speech cannot start: its files are missing")
            return
        logf = open(ROOT / "stt-server.log", "ab")
        self.stt = subprocess.Popen([str(STT_PY), "-I", str(STT_SCRIPT)], stdout=logf, stderr=subprocess.STDOUT,
                                    env=dict(os.environ, ECHO_SPEAK="1" if self.speaks() else "0"),
                                    creationflags=NOWIN, cwd=str(ROOT))
        log.info("Local speech starting (pid %s)", self.stt.pid)

    def start(self, speech: bool = True) -> None:
        with self.lock:
            self._start(speech)

    def _start(self, speech: bool) -> None:
        self.off_since = None
        if speech:
            self.start_stt()
        if self.mode() == "planner" or (self.mode() == "demand" and time.monotonic() - self.asked > DEMAND_STOP_S):
            return
        if not self.available or (self.proc is not None and self.proc.poll() is None) or self.healthy():
            return
        env = dict(os.environ, GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM="1")  # AMD/Windows: keep weights in VRAM
        logf = open(ROOT / "local-model-server.log", "ab")
        cuda = CUDA_SERVER.exists() and not self.cuda_failed
        server, args = (CUDA_SERVER, [("CUDA0" if a == "Vulkan0" else a) for a in ARGS]) if cuda else (SERVER, ARGS)
        self.proc = subprocess.Popen([str(server), *args], stdout=logf, stderr=subprocess.STDOUT, env=env,
                                     cwd=str(server.parent), creationflags=NOWIN)
        self.started = time.monotonic()
        log.info("Local model starting on %s (pid %s)", "CUDA" if cuda else "Vulkan", self.proc.pid)
        try:
            if self.job is None:
                from freefall_service import BrainJob
                self.job = BrainJob()
            self.job.assign(self.proc.pid)
        except Exception as exc:  # noqa: BLE001
            log.warning("Local model is not tied to the bridge: %s", exc)
        if cuda:
            threading.Thread(target=self._cuda_or_vulkan, args=(self.proc,), daemon=True).start()
        if LORA is not None and LORA.exists():
            threading.Thread(target=self._lora_off_by_default, args=(self.proc,), daemon=True).start()

    def _cuda_or_vulkan(self, proc: subprocess.Popen) -> None:
        """The CUDA build did not come up: use Vulkan from now on."""
        for _ in range(240):
            if self.healthy():
                return
            if proc.poll() is not None:
                break
            time.sleep(0.5)
        with self.lock:
            if self.proc is not proc:
                return  # stopped meanwhile
            log.warning("CUDA llama-server did not start; using Vulkan")
            self.cuda_failed = True
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)  # its port and video memory must be free first
            self.proc = None
            self._start(False)

    def _lora_off_by_default(self, proc: subprocess.Popen) -> None:
        while proc.poll() is None:  # loading can take minutes on a busy PC
            if self.healthy():
                try:
                    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/lora-adapters", method="POST",
                                                 data=b'[{"id": 0, "scale": 0.0}]', headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=5).read()
                    log.info("Click LoRA loaded, off unless a request asks for it")
                except Exception:
                    log.exception("Could not set the LoRA default scale")
                return
            time.sleep(0.5)

    def want(self) -> None:
        """A click has to be found by sight: load it, or keep it for some time more."""
        self.asked = time.monotonic()
        if self.failed <= 2 and (self.proc is None or self.proc.poll() is not None):
            self.start(False)

    def stop(self) -> None:
        with self.lock:
            self._stop()

    def stop_model(self) -> None:
        """The model only: speech goes on."""
        with self.lock:
            self._stop_model()

    def restart_if_dead(self) -> None:
        with self.lock:
            if self.proc is None or self.proc.poll() is None:
                return
            code = self.proc.returncode
            if CUDA_SERVER.exists() and not self.cuda_failed:
                self.failed = 0  # the next try is on Vulkan
            elif time.monotonic() - self.started > 120:
                self.failed = 0  # it had been working
            self.failed += 1
            if self.failed > 2:
                if self.failed == 3:
                    log.error("Local model keeps ending (code %s): not started again until Live is switched on. "
                              "The graphics card may not have enough free memory.", code)
                return
            log.warning("Local model ended by itself (code %s): starting it again", code)
            if CUDA_SERVER.exists() and not self.cuda_failed:
                self.cuda_failed = True  # it crashed on CUDA after a good start
            self.proc = None
            self._start(False)

    def _stop(self) -> None:
        self._stop_model()
        if self.stt is not None and self.stt.poll() is None:
            self.stt.terminate()
        self.stt = None

    def _stop_model(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            log.info("Local model stopped")
        self.proc = None

    def live_changed(self, on: bool) -> None:
        if on:
            self.failed = 0
            self.start()
        elif self.off_since is None:
            self.off_since = time.monotonic()

    async def watch(self, live_on) -> None:
        """Keep the model running while Live or a task needs it (`live_on`), and stop
        it once neither has for long enough."""
        while True:
            await asyncio.sleep(10)
            mode = self.mode()
            if self.proc is not None and (mode == "planner" or mode == "demand" and time.monotonic() - self.asked > DEMAND_STOP_S):
                await asyncio.to_thread(self.stop_model)
            if live_on():
                self.off_since = None
                await asyncio.to_thread(self.restart_if_dead)
            elif self.proc is not None or self.stt is not None:
                if self.off_since is None:
                    self.off_since = time.monotonic()
                elif time.monotonic() - self.off_since > IDLE_STOP_S:
                    with self.lock:
                        if self.off_since is not None:  # nobody started to talk while this waited for the lock
                            self._stop()
