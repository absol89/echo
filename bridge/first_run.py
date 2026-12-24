"""First run, without a setup wizard: Echo downloads its models by itself.

- models: Echo Vision 1 + its vision encoder + the Kokoro voice, listed in installer/models.json,
  downloaded with resume in the background on first start. The welcome tour (tour.rs) offers Best (Q8)
  or Light (Q4), with the one that fits the GPU already chosen; the shared files come first, so there
  is time to pick. Where a planner on this PC finds the clicks by itself, Echo Vision waits for the choice of how
  Echo plans (`_wanted`): with that planner alone it is never downloaded.
- NVIDIA: llama.cpp's official CUDA build only with ECHO_GPU_BACKEND=cuda (Echo goes back to Vulkan if it does not start).
- keys: pasted into Echo's menu (from the tour, or when Echo first needs one), saved with Windows
  DPAPI (installer/echo_keys.py). Never logged.
- a planner on this PC instead of an API (experimental, installer/local_planners.json): downloaded only
  when the user picks it (PlannerSetup below; its server is local_planner_server.py).
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

import local_planner_server as lps

log = logging.getLogger("echo.first_run")

HERE = Path(__file__).resolve().parent
APP_ROOT = HERE.parent  # installed: %LOCALAPPDATA%\Echo ; dev: echo-pc
_INSTALLER_DIRS = (APP_ROOT / "installer", APP_ROOT / "release" / "installer")


def _load(name: str):
    for d in _INSTALLER_DIRS:
        p = d / f"{name}.py"
        if p.is_file():
            import sys
            if str(d) not in sys.path:
                sys.path.append(str(d))  # echo_setup_wizard imports echo_keys from its own folder
            spec = importlib.util.spec_from_file_location(f"echo_{name}", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod, d
    return None, None


QUALITY_FILE = APP_ROOT / "local-ai" / "quality.txt"  # "best" or "light": what the user picked (local_model reads it)


def picked_quality() -> str | None:
    try:
        q = QUALITY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return q if q in ("best", "light") else None


def _models_needed(setup, install_dir: Path, quality: str | None = None) -> list[dict]:
    """What is still to download. The model an existing install uses is kept unless the user picks the other one."""
    manifest = setup.load_manifest(install_dir / "models.json")
    out = []
    try:  # a model Echo already uses (any location local_model finds) counts as present
        import local_model as lm
        have_vision = lm.MODEL.is_file() and lm.MMPROJ.is_file() and (lm.STREAM or lm._ONE_FILE)
        full = {Path(m["dest_rel"]).name: int(m.get("bytes") or 0) for m in manifest.get("models", []) if m.get("dest_rel")}
        if any(f.stat().st_size < full.get(f.name, 0) for f in (lm.MODEL, lm.MMPROJ) if f.is_file()):
            have_vision = False  # cut short by an older version: get it again
        if have_vision and quality and lm._ONE_FILE:
            have_vision = ("Q8" in lm.MODEL.name) == (quality == "best")
    except Exception:
        have_vision = False
    for m in setup.select_models_for_hardware(manifest, quality=quality):
        if have_vision and str(m.get("id", "")).startswith("echo_vision_1"):
            continue
        if not m.get("url") or m.get("installer_hook") or m.get("placeholder"):
            continue
        dest = APP_ROOT / m["dest_rel"]
        if not dest.is_file() or dest.stat().st_size < int(m.get("bytes") or 0):
            out.append(m)
    return sorted(out, key=lambda m: (bool(m.get("tier")), m.get("bytes") or 0))  # the big model last: the user may still switch


KEY_NAMES = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY")

PLANNER_KEY_NAMES = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY")  # one of them is enough


def has_key() -> bool:
    try:
        from freefall_service import EVE_ENV, user_env
        if EVE_ENV:
            return True  # Eve plans: no key needed
        env = user_env()
        return any(env.get(name) for name in PLANNER_KEY_NAMES)
    except Exception:
        return any(os.environ.get(name) for name in PLANNER_KEY_NAMES)


class FirstRun:
    def __init__(self, on_models_ready: Callable[[], None], on_key_saved: Callable[[], None]):
        self.setup, self.install_dir = _load("echo_setup_wizard")
        self.keys, _ = _load("echo_keys")
        self.on_models_ready = on_models_ready
        self.on_key_saved = on_key_saved
        self.state = {"phase": "checking", "name": "", "done": 0, "total": 0, "error": "", "key": has_key(),
                      "quality": "", "recommended": "", "vram": 0, "choose": False}
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.cuda_lock = threading.Lock()  # a second download may end while the first one still gets CUDA
        self.models: list[dict] = []
        self.on_start: Callable[[], None] = lambda: None  # a download began after the first one was done
        self.planner = None
        if self.setup is not None:
            try:
                self.models = _models_needed(self.setup, self.install_dir, picked_quality())
                if any(m.get("tier") for m in self.models):
                    vram = self.setup.detect_gpu_vram_gb()
                    rec = self.setup.recommended_quality(self.setup.load_manifest(self.install_dir / "models.json"), vram)
                    self.state.update(vram=round(vram), recommended=rec, quality=picked_quality() or rec, choose=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("first run: could not read the model list: %s", exc)
        self.planner = PlannerSetup(self)
        self.models = [m for m in self.models if self._now(m)]
        self.state["phase"] = "downloading" if self.models else "ready"

    def message(self) -> dict:
        """For the welcome tour: which model to pick, and how far the download is."""
        st = self.state
        pct = int(st["done"] * 100 / st["total"]) if st["total"] else 0
        return {"type": "setup", "choose": bool(st["choose"]) and self.planner.needs_vision() is not False, "quality": st["quality"], "recommended": st["recommended"],
                "vram": st["vram"], "pct": min(pct, 99) if st["phase"] in ("downloading", "error") else None,
                "local": self.planner.message()}

    def vision_missing(self) -> bool:
        """Echo can't work yet: its vision model is not there, and the planner in use needs it."""
        return bool(self.state["choose"]) and self.planner.sight(self.planner.active) != "planner"

    def _now(self, m: dict) -> bool:
        """Echo Vision only when it is needed for sure; all else at once."""
        return not str(m.get("id", "")).startswith("echo_vision_1") or self.planner.needs_vision() is True

    def follow(self) -> None:
        """How Echo plans was chosen or changed: get Echo Vision now, or leave it out."""
        if self.setup is None or not self.state["choose"]:
            return
        self.models, before = [m for m in _models_needed(self.setup, self.install_dir, self.state["quality"] or None) if self._now(m)], self.models
        if self.state["phase"] == "downloading":
            if [m["id"] for m in before] != [m["id"] for m in self.models]:
                self.cancel.set()  # it goes on with the new list
            return
        was = self.state["phase"]
        self.state.update(phase="downloading" if self.models else "ready", error="", done=0, total=0)
        if self.models:
            self.start_downloads()
            if was == "ready":
                self.on_start()

    # ---- downloads -------------------------------------------------------
    def start_downloads(self) -> None:
        if not self.models:
            return
        threading.Thread(target=self._download_all, name="echo-first-run", daemon=True).start()

    def set_quality(self, quality: str) -> bool:
        """The user picked Best or Light while the download runs: go on with that one."""
        if quality not in ("best", "light") or not self.state["choose"]:
            return False
        if quality != self.state["quality"]:
            self.state["quality"] = quality
            self.cancel.set()
        QUALITY_FILE.parent.mkdir(parents=True, exist_ok=True)
        QUALITY_FILE.write_text(quality, encoding="utf-8")
        if self.state["phase"] == "error":  # it had given up (no space for Best, say): try again
            self.state.update(phase="downloading", error="")
            self.start_downloads()
        return True

    def _download_all(self) -> None:
        fails, got = 0, 0
        while True:  # a dropped connection goes on from where it was
            try:
                self._download_once()
                return
            except Exception as exc:  # noqa: BLE001
                if self.cancel.is_set():
                    continue  # the other model was picked
                log.warning("first run: download stopped: %s", exc)
                if self.state["done"] > got:  # it got further than last time: a bad line, not a dead one
                    fails, got = 0, self.state["done"]
                fails += 1
                full = getattr(exc, "errno", None) == 28
                if full or "disk" in str(exc) or fails == 6:
                    self.state.update(phase="error", error="the disk is full" if full else str(exc)[:200])
                    return
                self.cancel.wait(5 * fails)

    def _download_once(self) -> None:
        base = 0
        self.cancel.clear()
        quality = self.state["quality"] or None
        self.models = [m for m in _models_needed(self.setup, self.install_dir, quality) if self._now(m)]
        for m in self.models:  # the half-downloaded other model is no use any more
            if m.get("tier"):
                for old in (APP_ROOT / m["dest_rel"]).parent.glob("*.gguf.part"):
                    if old.name != Path(m["dest_rel"]).name + ".part" and "mmproj" not in old.name:
                        old.unlink(missing_ok=True)
        size_of = lambda m: int(m.get("bytes") or int(m.get("approx_mb", 0)) * 1024 * 1024)
        total = sum(map(size_of, self.models)) or 1
        have = sum(p.stat().st_size for m in self.models
                   if (p := APP_ROOT / (m["dest_rel"] + ".part")).is_file())
        free = self.setup.check_free_disk_gb(APP_ROOT)
        need = (total - have) / 1024 ** 3 + 1
        if free < need:
            raise RuntimeError(f"not enough disk space: Echo needs {need:.0f} GB, {free:.0f} GB are free")
        for m in self.models:
            self.state["name"] = m["name"].split(" (")[0]

            def prog(done, size, _base=base):
                self.state["done"] = _base + done
                self.state["total"] = max(total, _base + size)

            dest = APP_ROOT / m["dest_rel"]
            self.setup.download_resumable(m["url"], dest, on_progress=prog, cancel_event=self.cancel,
                                          size=m.get("bytes"), sha256=m.get("sha256"))
            base += dest.stat().st_size
        if self.cancel.is_set():
            raise RuntimeError("the other model was picked")
        self.models = []
        later = any(m.get("tier") for m in _models_needed(self.setup, self.install_dir, quality))  # Echo Vision, not wanted so far
        self.state.update(phase="ready", done=self.state["total"], choose=later)
        log.info("first run: models downloaded")
        self.on_models_ready()
        self._cuda()  # only when asked for; used from the next start on

    def _cuda(self) -> None:
        """Faster llama.cpp for NVIDIA cards. Best effort: without it Echo runs on Vulkan."""
        try:
            if not self.setup.cuda_wanted() or not self.setup.detect_nvidia():
                return
            self.state["name"] = "CUDA for your NVIDIA card"
            manifest = self.setup.load_manifest(self.install_dir / "models.json")
            with self.cuda_lock:
                if self.setup.install_cuda_build(manifest, APP_ROOT):
                    log.info("first run: CUDA build installed")
        except Exception as exc:  # noqa: BLE001
            log.warning("first run: no CUDA build (%s); Echo uses Vulkan", exc)

    # ---- window ----------------------------------------------------------
    def saved_names(self) -> list[str]:
        try:
            from freefall_service import user_env
            env = user_env()
            return [n for n in KEY_NAMES if env.get(n)]
        except Exception:
            return []

    def save_key(self, key: str, name: str = "ANTHROPIC_API_KEY") -> bool:
        if name not in KEY_NAMES or self.keys is None:
            return False
        if key == "":  # remove
            with self.lock:
                cur = self.keys.load_keys() or {}
                cur.pop(name, None)
                self.keys.save_keys(cur)
            self.on_key_saved()
            return True
        if not (10 <= len(key) <= 300 and key.isascii() and " " not in key):
            return False
        if name == "ANTHROPIC_API_KEY" and not key.startswith("sk-ant-"):
            return False
        with self.lock:
            cur = self.keys.load_keys() or {}
            cur[name] = key
            self.keys.save_keys(cur)
        if name in PLANNER_KEY_NAMES:
            self.state["key"] = True
            self.follow()
        log.info("first run: key saved (DPAPI)")
        self.on_key_saved()
        return True


PLANNER_FILE = APP_ROOT / "local-ai" / "planner.json"  # what the user picked, and what to go back to


class PlannerSetup:
    """A planner on this PC: what fits, the user's pick, its download and its server. bridge.py switches the brain
    over once the server answers; until then Echo keeps the planner it had."""

    def __init__(self, first_run: FirstRun):
        self.fr = first_run
        self.data = lps.load(first_run.install_dir)
        self.options = {o["id"]: o for o in self.data["options"]}
        self.server = lps.PlannerServer()
        self.on_files: Callable[[], None] = lambda: None  # everything is downloaded (called on the download's thread)
        self.state = {"state": "off", "done": 0, "total": 0, "error": ""}
        self.cancel = threading.Event()
        self.lock = threading.Lock()  # one download at a time
        # picked: the user's choice. active: the one in Echo's config. before, quality: what "api" brings back.
        self.saved = {"picked": "api", "active": "", "before": None, "quality": None}
        try:
            self.saved.update(json.loads(PLANNER_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            pass
        self.running = ""  # the option its server was started with
        self.card, self.vram, self.used, self.ram = "", 0.0, 0.0, 0.0
        if self.options:
            self.card, self.vram = lps.card()
            self.ram = lps.total_ram_gb()
            self.look()
        if self.saved["picked"] in self.options and self.saved["picked"] == self.saved["active"] and not self._missing(self.picked):
            self.state["state"] = "ready"

    def offered(self, opt: dict) -> bool:
        """An option that new installs are not offered any more stays for whoever has it."""
        return opt.get("offered", True) or opt["id"] in (self.saved["picked"], self.saved["active"]) or not self._missing(opt)

    @property
    def picked(self) -> dict | None:
        return self.options.get(self.saved["picked"])

    @property
    def active(self) -> dict | None:
        return self.options.get(self.saved["active"])

    def save(self, **change) -> None:
        self.saved.update(change)
        PLANNER_FILE.parent.mkdir(parents=True, exist_ok=True)
        PLANNER_FILE.write_text(json.dumps(self.saved), encoding="utf-8")

    # ---- what fits -------------------------------------------------------
    def look(self, but: tuple = ()) -> None:
        """Video memory that Windows and other programs use now. `but`: Echo's click model server."""
        if self.options:
            self.used = lps.card_used_gb(but + ((self.server.proc.pid,) if self.server.proc is not None else ()))

    def _click_quant(self) -> str:
        import local_model as lm
        if self.fr.state["choose"]:  # still downloading: the one the user picked
            return "Q8_0" if self.fr.state["quality"] == "best" else "IQ4_XS"
        return next((q for q in ("Q8_0", "Q4_K_M") if q in lm.MODEL.name), "IQ4_XS")

    def _light_files(self) -> list[dict]:
        """The Light click model and its image part, where local_model.py looks for them."""
        import local_model as lm
        if not lm._ONE_FILE:
            return []
        models = self.fr.setup.load_manifest(self.fr.install_dir / "models.json").get("models", [])
        return [{**m, "dest": lm.MODEL_DIR / Path(m["dest_rel"]).name} for m in models if m.get("tier") == "standard_vram"]

    def fit(self, opt: dict) -> tuple[dict | None, bool]:
        """How it fits beside the click model, and whether that one must be the Light one for it."""
        gb, windows = self.data["click_model_gb"], self.data["windows_gb"]
        if lps.finds_clicks(opt) and not opt.get("vision"):
            gb = dict.fromkeys(gb, 0)  # it is alone on the card
        used = max(self.used, windows["at_least"]) + windows["spare"]
        now = self._click_quant()
        for quant in dict.fromkeys((now, "IQ4_XS")):
            how = lps.fit(opt, self.vram, used, self.ram - self.data["ram_spare_gb"], gb[quant], self.card)
            if how and (quant == now or self.fr.state["choose"] or self._light_files()):
                if opt.get("vision"):
                    how["card_gb"] = round(how["card_gb"] + gb[quant], 1)
                return how, quant != now
        return None, False

    def _files(self, opt: dict, light: bool) -> list[dict]:
        files = [{**f, "dest": APP_ROOT / f["dest_rel"]} for f in opt["files"]]
        return files + (self._light_files() if light and not self.fr.state["choose"] else [])

    def _missing(self, opt: dict, light: bool = False) -> list[dict]:
        return [f for f in self._files(opt, light) if not f["dest"].is_file() or f["dest"].stat().st_size < f["bytes"]]

    def message(self) -> dict:
        rows = []
        for i, o in enumerate(filter(self.offered, self.options.values())):
            how, light = self.fit(o)
            note = o.get("note", "") + (" Uses the Light vision model." if light else "")
            old = not o.get("offered", True)
            rows.append(((how is None, not (old and o is self.picked), bool(how and how["layers"]), i), {
                "id": o["id"], "name": o["name"], "note": note.strip(), "fits": how is not None,
                "card_gb": how["card_gb"] if how else o["gb_card_all"], "ram_gb": how["ram_gb"] if how else 0,
                "step_s": how["step_s"] if how else 0, "estimate": how["estimate"] if how else True,
                "download_gb": round(sum(f["bytes"] for f in self._missing(o, light)) / 1e9, 1)}))
        rows = [r for _, r in sorted(rows, key=lambda x: x[0])]  # nothing in RAM first, then the more accurate one
        st = self.state
        fits = [r["id"] for r in rows if r["fits"]]
        fits.sort(key=lambda i: not self.options[i].get("offered", True))
        return {"offered": bool(fits), "options": rows, "recommended": fits[0] if fits else "", **({} if fits else self._why()),
                "picked": self.saved["picked"] if self.picked else "api", "state": st["state"], "error": st["error"],
                "pct": min(99, st["done"] * 100 // (st["total"] or 1)) if st["state"] == "downloading" else None}

    def _why(self) -> dict:
        """Nothing fits: said plainly, instead of an option that would run from normal RAM."""
        opt = min((o for o in self.options.values() if o.get("offered", True) and o.get("needs_card_gb")), key=lambda o: o["needs_card_gb"], default=None)
        if opt is None or not self.vram:
            return {}
        if round(self.vram) < opt["needs_card_gb"]:
            return {"why": f"A model on this PC is not recommended here: it needs a {opt['needs_card_gb']} GB graphics card, yours has {self.vram:.0f} GB."}
        if opt.get("gb_ram", 0) > self.ram - self.data["ram_spare_gb"]:
            return {"why": f"A model on this PC is not recommended here: it needs {opt['needs_ram_gb']} GB of RAM, this PC has {self.ram:.0f} GB."}
        return {"why": "A model on this PC does not fit now: other programs use too much of your graphics card."}

    # ---- who finds the clicks ---------------------------------------------
    @staticmethod
    def sight(opt: dict | None) -> str:
        """local_model.LocalModel.mode while this option plans. None: an API plans."""
        return "vision" if not lps.finds_clicks(opt) else "demand" if opt.get("vision") else "planner"

    def needs_vision(self) -> bool | None:
        """Echo's vision model has to be here. None: how Echo plans is not chosen yet, and a planner that does without it can be."""
        if self.picked:
            return self.sight(self.picked) != "planner"
        if PLANNER_FILE.is_file() or has_key():
            return True  # an API plans
        alone = [o for o in self.options.values() if self.offered(o) and self.sight(o) == "planner"]
        return None if any(round(self.vram) >= o.get("needs_card_gb", 0) and self.ram - self.data["ram_spare_gb"] >= o.get("gb_ram", 0) for o in alone) else True

    def brain_env(self, opt: dict | None) -> dict:
        """What the brain must know about a planner that finds the clicks itself. {}: nothing, all is as with an API."""
        if not lps.finds_clicks(opt):
            return {}
        import local_model as lm
        return {**opt.get("brain_env", {}), "ECHO_LOCAL_PLANNER_ASK": json.dumps(opt["ask"]),
                "FREEFALL_GROUNDER": f"planner:http://127.0.0.1:{lps.PORT}/v1",
                **({"ECHO_VISION_URL": f"http://127.0.0.1:{lm.PORT}/v1"} if opt.get("vision") else {})}

    def room_for_vision(self) -> bool:
        """Echo's vision model still fits beside the planner, with all that uses the card now."""
        return self.vram - lps.card_used_gb() - self.data["windows_gb"]["spare"] >= self.data["click_model_gb"][self._click_quant()]

    # ---- the pick and its download ----------------------------------------
    def pick(self, option_id: str) -> bool:
        """Download it (what is there already is kept) and call on_files. False: no such choice on this PC."""
        opt = self.options.get(option_id)
        if opt is None or not self.offered(opt):
            return False
        how, light = self.fit(opt)
        if how is None:
            return False
        if option_id == self.saved["picked"] and self.state["state"] in ("downloading", "starting", "ready"):
            return True
        self.pause()
        self.save(picked=option_id)
        if light and self.fr.state["choose"]:  # the click model is still on its way: get the Light one at once
            self.keep_quality()
            self.fr.set_quality("light")
        self.fr.follow()
        for f in (f for o in self.options.values() for f in o["files"]):  # half of another planner is no use any more
            if f["dest_rel"] not in [x["dest_rel"] for x in opt["files"]]:
                try:
                    (APP_ROOT / (f["dest_rel"] + ".part")).unlink(missing_ok=True)
                except OSError:
                    pass  # its download is just stopping
        self.state = {"state": "downloading", "done": 0, "total": 0, "error": ""}
        threading.Thread(target=self._download, args=(opt, light, self.cancel, self.state), name="echo-planner", daemon=True).start()
        return True

    def pause(self) -> None:
        """Stop the download. What is there stays: the next pick goes on from it."""
        self.cancel.set()
        self.cancel = threading.Event()

    def resume(self) -> None:
        """At start: finish what was picked and not switched on yet."""
        if self.picked and self.state["state"] == "off" and not self.pick(self.saved["picked"]):
            self.state.update(state="error", error="the planner on this PC does not fit on the graphics card any more")

    def _download(self, opt: dict, light: bool, cancel: threading.Event, state: dict) -> None:
        with self.lock:
            fails, got = 0, 0
            while not cancel.is_set():
                if self.fr.state["phase"] == "downloading":  # Echo's own models first
                    cancel.wait(1)
                    continue
                try:
                    self._download_once(self._missing(opt, light), cancel, state)
                    if not cancel.is_set():
                        state["state"] = "starting"
                        self.on_files()
                    return
                except Exception as exc:  # noqa: BLE001
                    if cancel.is_set():
                        return
                    log.warning("planner download stopped: %s", exc)
                    if state["done"] > got:
                        fails, got = 0, state["done"]
                    fails += 1
                    full = getattr(exc, "errno", None) == 28
                    if full or "disk" in str(exc) or fails == 6:
                        state.update(state="error", error="the disk is full" if full else str(exc)[:200])
                        return
                    cancel.wait(5 * fails)

    def _download_once(self, files: list[dict], cancel: threading.Event, state: dict) -> None:
        part = lambda f: f["dest"].with_name(f["dest"].name + ".part")
        state["total"] = sum(f["bytes"] for f in files)
        have = sum(part(f).stat().st_size for f in files if part(f).is_file())
        free, need = self.fr.setup.check_free_disk_gb(APP_ROOT), (state["total"] - have) / 1024 ** 3 + 1
        if files and free < need:
            raise RuntimeError(f"not enough disk space: this planner needs {need:.0f} GB, {free:.0f} GB are free")
        base = 0
        for f in files:
            def prog(done, _size, _base=base):
                state["done"] = _base + done

            self.fr.setup.download_resumable(f["url"], f["dest"], on_progress=prog, cancel_event=cancel,
                                             size=f["bytes"], sha256=f["sha256"])
            base += f["bytes"]

    # ---- its server ------------------------------------------------------
    def keep_quality(self) -> None:
        if not self.saved["quality"]:
            self.save(quality=picked_quality() or self.fr.state["quality"] or "best")

    def make_room(self) -> bool:
        """Use the Light click model when the planner fits only beside that one. True: load the click model again."""
        light = self.fit(self.picked)[1]
        if light:
            self.keep_quality()
            QUALITY_FILE.write_text("light", encoding="utf-8")
        return light

    def start(self, opt: dict, but: tuple = ()) -> str:
        """Start its server and wait until it answers. "" or why not. `but`: Echo's click model server, which
        counts at its full size anyway."""
        if opt is self.picked:
            self.state.update(state="starting", error="")
        error = "" if self.server.running and self.running == opt["id"] else self._start(opt, but)
        if opt is self.picked:
            self.state.update(state="error" if error else "ready", error=error)
        return error

    def _start(self, opt: dict, but: tuple) -> str:
        self.look(but)
        how, light = self.fit(opt)
        if how is None or light:
            return "there is not enough free video memory for the planner on this PC. Close what uses the graphics card and try again"
        self.server.failed = 0
        if not self.server.start(lps.server_args(opt, how["layers"], self.fr.install_dir)):
            return "the planner on this PC did not start"
        self.running = opt["id"]
        log.info("Local planner %s is ready (%d layers' experts in RAM)", opt["id"], how["layers"])
        return ""

    def back_to_api(self) -> bool:
        """Forget the pick and stop the server. True: the click model goes back to Best, load it again."""
        self.pause()
        quality, was = self.saved["quality"], picked_quality()
        self.save(picked="api", active="", before=None, quality=None)
        self.state = {"state": "off", "done": 0, "total": 0, "error": ""}
        self.server.stop()
        self.fr.follow()
        if not quality or quality == was:
            return False
        if self.fr.state["choose"]:
            self.fr.set_quality(quality)
            return False
        QUALITY_FILE.write_text(quality, encoding="utf-8")
        return True
