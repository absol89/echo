"""The program tester with a made-up Paint: what it never tries, and what it believes."""
import asyncio
import contextlib
import copy

import pytest

from freefall.live import uimap, uimap_tester
from freefall.live import uimap_programs as programs

U = {"status": "unverified", "from": "docs"}
SIZE = {"args": ["width"], "lines": ["press ctrl+e", 'wait for "Image properties" 5', 'fill "Width" "{width}"', 'click @"OK"'], "after": {"reopen": "props", "equals": {"Width": "{width}"}},
        "changes": "document", **U}
SAVE = {"does": "saves a copy, path ends in .png", "args": ["path"], "lines": ["press f12", 'wait for "File name" 5', 'type "{path}"', "press enter"],
        "after": {"file": "{path}", "gone": "Confirm Save As"}, "changes": "file", **U}
PAINT = {"app": "mspaint", "title": "Paint", "seen_version": "1",
         "screens": {"main": {"kind": "main", "mark": ["button Brushes", "button Fill"], **U}, "props": {"kind": "dialog", "mark": ["window Image properties", "field Width"], **U}},
         "links": [{"from": "main", "to": "props", "how": ["button Properties"], "key": "ctrl+e", "key_ok": True, "names": {"en": ["Properties"]}, "status": "verified", "langs": ["en"], "source": "docs"}],
         "programs": {"set_size": SIZE, "save_copy": SAVE}}


def changed(name, **new):
    m = copy.deepcopy(PAINT)
    m["programs"] = {name: {**m["programs"][name], **new}}
    return uimap.tidy(m)


class Paint:
    """One fresh Paint. `fault` is what goes wrong in it."""

    def __init__(self, log, fault=""):
        self.log, self.fault, self.width, self.open, self.t, self.lines, self.settings = log, fault, "320", "", 1000.0, 0, []

    def guard(self):
        return "the user touched the mouse or keyboard" if self.fault == "user" and self.lines >= 2 else ""

    async def send(self, line):
        self.lines += 1
        self.log.append(line)
        if line == "press ctrl+e":
            self.open = "props"
        elif line == "press f12":
            self.open = "save"
        elif line.startswith("fill"):
            self.typed = line.split('"')[3]
        elif line == 'click @"OK"':
            self.width, self.open = (self.width if self.fault == "ignored" else self.typed), ""
            self.settings = ["Themes\\AppsUseLightTheme"] if self.fault == "setting" else []
        elif line == "press enter":
            path = self.log[-2].split('"')[1].replace("\\\\", "\\")
            self.open = "ask" if self.fault == "asks" else ""
            if self.fault != "no file":
                with open(path, "wb") as f:
                    f.write(b"<html>" if self.fault == "wrong kind" else b"\x89PNG....")
        return ""

    async def look(self):
        els = [{"role": "button", "title": t} for t in ("Brushes", "Fill", "Properties", "Home", "View")]
        width = "1" if self.fault == "short" and self.t > 1000.5 else self.width
        els += {"props": [{"role": "window", "title": "Image properties"}, {"role": "field", "title": "Width", "value": width}],
                "save": [{"role": "window", "title": "Save as"}, {"role": "field", "title": "File name:"}],
                "ask": [{"role": "window", "title": "Confirm Save As"}, {"role": "button", "title": "Yes"}, {"role": "button", "title": "No"}]}.get(self.open, [])
        return programs.Look(tuple(uimap.seen(els, "picture.png - Paint")), ("field", "File name:", "1001") if self.open == "save" else ("group", "", ""))

    def changed(self):
        return self.settings

    def now(self):
        return 0.0

    async def sleep(self, s):
        self.t += s


@pytest.fixture
def bench(tmp_path):
    made = []

    def run(app_map, *faults):
        log, starts = [], []

        @contextlib.asynccontextmanager
        async def desk(case, file):
            assert file.exists() and file.parent.parent == tmp_path  # every start has its own folder and file
            starts.append(file)
            yield Paint(log, faults[min(len(starts), len(faults)) - 1] if faults else "")

        def new_folder():
            made.append(tmp_path / f"run{len(made)}")
            made[-1].mkdir()
            return made[-1]

        cases = uimap_tester.plan(app_map, tmp_path)
        out, results = asyncio.run(uimap_tester.test(app_map, cases, desk, new_folder))
        return out["programs"], {r.name: r for r in results}, log, starts

    return run


def test_two_good_passes_from_two_fresh_starts_make_it_verified(bench):
    m = uimap.tidy(PAINT)
    assert uimap.problems(PAINT)[0] == []
    out, got, log, starts = bench(m)
    assert [r.said for r in got.values()] == ["worked", "worked"] and len(starts) == 4 and len(set(starts)) == 4
    assert {p["status"] for p in out.values()} == {"verified"} and {p["status"] for p in m["programs"].values()} == {"unverified"}  # the map given stays as it was
    assert 'fill "Width" "640"' in log
    assert "save_copy" in programs.offered({**m, "programs": out}, uimap.seen([], "x"), app="mspaint", file_time={}.get) or out["save_copy"]["status"] == "verified"


@pytest.mark.parametrize("name, fault, said", [("set_size", "ignored", "failed"), ("set_size", "short", "failed"), ("save_copy", "no file", "failed"), ("save_copy", "asks", "failed"),
                                               ("save_copy", "wrong kind", "failed")])
def test_what_did_not_work_is_never_believed(bench, name, fault, said):
    out, got, _, _ = bench(changed(name), fault)
    assert got[name].said == said and out[name]["status"] == "refuted"
    out, got, _, _ = bench(changed(name), "", fault)  # one good pass and one bad one
    assert got[name].said == said and out[name]["status"] == "unverified"


def test_a_touch_ends_everything_and_blames_nobody(bench):
    out, got, log, starts = bench(uimap.tidy(PAINT), "user")
    assert got["set_size"].said == "stopped" and got["save_copy"].said == "not tried" and len(log) == 2 and len(starts) == 1
    assert {p["status"] for p in out.values()} == {"unverified"} and not any(p.get("bad") for p in out.values())


def test_a_changed_setting_ends_everything(bench):
    out, got, _, starts = bench(uimap.tidy(PAINT), "setting")
    assert got["set_size"].changed == ("Themes\\AppsUseLightTheme",) and out["set_size"]["status"] == "refuted" and got["save_copy"].said == "not tried" and len(starts) == 1


def test_what_is_so_before_the_start_proves_nothing(bench):
    out, got, log, _ = bench(changed("set_size", after={"window": "Paint"}))
    assert got["set_size"].said == "proves nothing" and log == [] and out["set_size"]["status"] == "unverified"


@pytest.mark.parametrize("new, why", [
    ({"changes": "sends"}, "changes sends"), ({"changes": "app-setting"}, "app-setting"), ({"after": {"see": "Done"}}, "only text"), ({"after": {"see": "{width}"}}, "typed itself"),
    ({"after": {"gone": "Width"}}, "only text"), ({"after": {"equals": {"Width": "1"}, "look": "x"}}, "cannot check"),
    ({"lines": ["press ctrl+e", 'open "https://example.com"']}, "opens something else"), ({"lines": ["press ctrl+e", 'python.run "print(1)"']}, "runs code"),
    ({"lines": ["press ctrl+e", 'file.delete "x"']}, "file tool"), ({"lines": ["press ctrl+e", "press ctrl+p"]}, "never tried"), ({"lines": ["press ctrl+e", "press shift + delete"]}, "never tried"),
    ({"lines": ["press win+r", 'type "x"']}, "never tried"), ({"lines": ["press ctrl+e", 'click @"Delete all"']}, "never tried"), ({"lines": ["press ctrl+e", 'click @"Sign in"']}, "never tried"),
    ({"lines": ["press ctrl+e", 'click @"Reset to defaults"']}, "never tried"), ({"changes": "file"}, "not given to it"), ({"args": ["zebra"], "lines": ["press ctrl+e", 'type "{zebra}"']}, "no test value")])
def test_what_is_never_tried(bench, new, why):
    m = changed("set_size", **new)
    out, got, log, starts = bench(m)
    assert got["set_size"].said == "not tried" and why in got["set_size"].why and log == [] and starts == [] and out == m["programs"]


@pytest.mark.parametrize("app", ["slack", "outlook", "chrome", "notepad", "photoshop", "settings", "unknown"])
def test_apps_with_the_users_own_things_are_never_opened(bench, app):
    _, got, log, starts = bench({**uimap.tidy(PAINT), "app": app})
    assert {r.said for r in got.values()} == {"not tried"} and log == [] and starts == []


def test_a_bench_app_whose_map_says_it_sends(bench):
    assert {r.said for r in bench({**uimap.tidy(PAINT), "sends_with_enter": True})[1].values()} == {"not tried"}


def test_values_stay_in_the_folder(tmp_path):
    p = {"changes": "none", "try": {"path": "C:/Users/x", "width": 'a" b', "ending": "png"}}
    file = tmp_path / "picture.png"
    assert uimap_tester.value_for("path", p, tmp_path, file) == str(tmp_path / "echo trial 2.png") and uimap_tester.value_for("width", p, tmp_path, file) is None
    assert uimap_tester.value_for("ending", p, tmp_path, file) == "png" and uimap_tester.value_for("folder", p, tmp_path, file) == str(tmp_path / "echo trial")


def test_a_program_that_names_a_file_elsewhere_stops_the_run(bench):
    m = changed("save_copy", after={"file": "{path}"})
    m["programs"]["save_copy"]["after"] = {"file": "{path}", "window": "Paint"}
    assert bench(m)[1]["save_copy"].said == "worked"
    m["programs"]["save_copy"]["needs"] = {"file": "C:/Windows/win.ini"}
    out, got, log, _ = bench(m)
    assert got["save_copy"].said == "stopped" and log == []


def test_the_dry_run_touches_nothing(tmp_path, capsys):
    import json

    f = tmp_path / "mspaint.json"
    f.write_text(json.dumps(PAINT), encoding="utf-8")
    assert uimap_tester.main([str(f)]) == 0
    said = capsys.readouterr().out
    assert "2 of 2 programs" in said and "press ctrl+e" in said and "left behind" in said and sorted(x.name for x in tmp_path.iterdir()) == ["mspaint.json"]
    with pytest.raises(SystemExit):
        uimap_tester.main([str(f), "--run"])


def test_the_throwaway_files_are_whole(tmp_path):
    for name in ("a.png", "b.wav", "c.txt"):
        assert uimap_tester.whole_file(uimap_tester.make_file(tmp_path / name))
    from PIL import Image

    assert Image.open(tmp_path / "a.png").convert("RGB").getpixel((5, 5)) == (255, 255, 255)
