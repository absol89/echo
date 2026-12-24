import copy
import json

import pytest

from freefall.live import uimap, uimap_hook, uimap_text, uimap_tried

V = {"status": "verified", "langs": ["en"], "source": "docs"}
PAINT = {"app": "mspaint", "title": "Paint", "seen_version": "1",
         "screens": {"main": {"kind": "main", "mark": ["button Brushes", "button Fill"], **V},
                     "size": {"kind": "dialog", "mark": ["window Resize picture", "field Horizontal"], "items": ["field Vertical"], **V}},
         "links": [{"from": "main", "to": "size", "how": ["button Resize"], "names": {"en": ["Resize"]}, **V}],
         "facts": [{"text": "The Resize window has a box that keeps the proportions of the picture.", **V}]}
MAIN = uimap.seen([{"role": "button", "title": "Brushes"}, {"role": "button", "title": "Fill"}])
SIZE = uimap.seen([{"role": "window", "title": "Resize picture"}, {"role": "edit", "title": "Horizontal"}])
ASK = "resize the picture to 50 percent"


def test_the_map_used_here_is_valid():
    assert uimap.problems(PAINT)[0] == []


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "mspaint.json").write_text(json.dumps(PAINT), encoding="utf-8")
    return tmp_path


def switch(tmp_path, data):
    f = tmp_path / "arm.json"
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return uimap_hook.read_arm({uimap_hook.VARIABLE: str(f)})


def never():
    raise AssertionError("the usual maps are not read while the switch is set")


def test_without_the_variable_it_is_a_normal_run(folder):
    assert uimap_hook.read_arm({}) is None and uimap_hook.read_arm({uimap_hook.VARIABLE: " "}) is None
    t = uimap_hook.TaskMaps(ASK, lambda: uimap.MapLibrary(folder / "maps"))
    assert t.learns and t.old_hints("vlc")
    new, now = t.step("mspaint", MAIN)
    assert not t.old_hints("mspaint")
    assert len(new) == 1 and new[0].startswith("MAP of Paint: ") and any("Resize" in x for x in now)
    assert t.step("mspaint", MAIN)[0] == [] and len(t.log) == 1  # once in a task
    t.step("mspaint", SIZE)
    assert t.step("mspaint", MAIN)[1] == []  # the way it took is not said again
    assert uimap_hook.TaskMaps(ASK, lambda: None).step("mspaint", MAIN) == ([], [])


def test_right_is_the_same_as_a_normal_run_with_that_folder(folder):
    arm = switch(folder, {"arm": "right", "maps": str(folder / "maps"), "app": "vlc", "log": None, "now": []})
    a, b = uimap_hook.TaskMaps(ASK, never, arm=arm), uimap_hook.TaskMaps(ASK, lambda: uimap.MapLibrary(folder / "maps"))
    for v in (MAIN, SIZE, MAIN):
        assert a.step("mspaint", v) == b.step("mspaint", v)
    assert not a.learns and not a.old_hints("mspaint") and not a.old_hints("vlc")
    assert a.record()["log"][0].startswith("MAP of") and a.record()["arm"] == "right"


def test_right_sends_nothing_unverified_unless_the_file_says_so(folder):
    m = copy.deepcopy(PAINT)
    for x in (*m["links"], *m["facts"]):
        x["status"] = "unverified"
    (folder / "maps" / "mspaint.json").write_text(json.dumps(m), encoding="utf-8")
    for more, told in (({}, False), ({"unverified": True}, True)):
        t = uimap_hook.TaskMaps(ASK, never, arm=switch(folder, {"arm": "right", "maps": str(folder / "maps"), **more}))
        assert bool(t.step("mspaint", MAIN)[0]) is told


def test_wrong_stands_at_the_same_places(folder):
    arm = switch(folder, {"arm": "wrong", "maps": None, "app": "vlc", "log": "MAP of VLC: no.", "now": ["Go there."]})
    t = uimap_hook.TaskMaps(ASK, never, arm=arm)
    assert t.step("mspaint", MAIN) == ([], [])
    assert t.step("vlc.exe", MAIN) == (["MAP of VLC: no."], ["Go there."])
    assert t.step("vlc", MAIN) == ([], ["Go there."]) and t.step("mspaint", MAIN) == ([], [])
    assert t.record() == {"arm": "wrong", "log": ["MAP of VLC: no."], "now": []} and not t.learns and not t.old_hints("vlc")


def test_none_is_silent_from_every_source(folder):
    t = uimap_hook.TaskMaps(ASK, never, arm=switch(folder, {"arm": "none", "maps": None, "app": "vlc", "log": None, "now": []}))
    assert t.step("vlc", MAIN) == ([], []) and not t.old_hints("vlc") and not t.learns and "error" not in t.record()


@pytest.mark.parametrize("data", ["not json", "[]", {"arm": "left"}, {"arm": "right", "maps": None}, {"arm": "right", "maps": "Q:/nowhere"},
                                  {"arm": "wrong", "app": "", "log": "MAP of x"}, {"arm": "wrong", "app": "vlc", "log": "Hello"}, {"arm": "wrong", "app": "vlc", "now": "x"}])
def test_a_broken_switch_says_so_and_is_not_a_normal_run(tmp_path, data):
    t = uimap_hook.TaskMaps(ASK, never, arm=switch(tmp_path, data))
    assert t.record()["error"] and t.step("vlc", MAIN) == ([], []) and not t.learns
    assert uimap_hook.read_arm({uimap_hook.VARIABLE: str(tmp_path / "missing.json")}).error


def test_places_in_the_prompt():
    parts = ["Request: x", "In front: vlc", "Done so far:\nnothing yet", "Write the next lines."]
    assert uimap_hook.in_prompt(parts, [], []) == parts
    got = uimap_hook.in_prompt(parts, ["MAP of VLC: a."], ["You are in: b."])
    assert got[0] == parts[0] and "MAP of VLC: a." in got[1] and got[-2] == "Map: You are in: b." and got[-1] == parts[-1] and len(got) == 6


def test_the_names_the_unseen_test_uses(folder):
    m = uimap.load(folder / "maps" / "mspaint.json")
    assert set(m["screens"]) == {"main", "size"} and len(m["facts"]) == 1 and m["recipes"] is not None
    assert uimap_text.log_entry(m, ASK).startswith("MAP of Paint: ")


@pytest.mark.parametrize("lang, told", [("en-US", True), ("en_GB", True), ("fi-FI", False)])
def test_the_language_as_windows_writes_it(folder, lang, told):
    t = uimap_hook.TaskMaps(ASK, lambda: uimap.MapLibrary(folder / "maps", lang=lang), lang=lang)
    assert bool(t.step("mspaint", MAIN)[0]) is told


def browser(address="", title="Budget - Google Docs - Google Chrome", *more):
    bar = [{"role": "field", "title": "Address and search bar", "value": address}] if address else []
    return uimap.seen([*bar, {"role": "button", "title": "Reload"}, *more], title)


def test_a_web_app_is_found_by_its_address(folder):
    for name, app, site in (("google-docs", "google docs", ["docs.google.com/document"]), ("google-sheets", "google sheets", "docs.google.com/spreadsheets"),
                            ("chrome", "chrome", [])):
        fact = {"text": f"Budget notes of {name} are kept in the version history.", **V}
        (folder / "maps" / f"{name}.json").write_text(json.dumps({"app": app, "title": name, "seen_version": "1", "site": site, "facts": [fact]}), encoding="utf-8")
    maps = uimap.MapLibrary(folder / "maps")
    page = lambda *a: maps.page(browser(*a))[0]  # noqa: E731
    assert page("https://docs.google.com/document/d/1/edit") == page("docs.google.com/document") == "google docs" and page("docs.google.com/spreadsheets/d/2") == "google sheets"
    assert page("docs.google.com/documents-evil") == "" and page("evil.com/docs.google.com/document") == "" and page("evil.com/?x=docs.google.com/document") == ""
    assert page("evil.com") == ""  # the address decides, not the title a page gives itself
    assert page("") == "google docs"  # no address to read: the title, as Echo's tips do
    two = browser("evil.com", "x", {"role": "field", "title": "Address and search bar", "value": "docs.google.com/document"})
    assert uimap.address_of(two) == "" and uimap.address_of(browser("budget 2026")) == ""
    t = uimap_hook.TaskMaps("find the budget notes in the version history", lambda: maps)
    new, _ = t.step("chrome", browser("docs.google.com/document/d/1"))
    assert [x.split(":")[0] for x in new] == ["MAP of google-docs", "MAP of chrome"]
    assert [x.split(":")[0] for x in t.step("chrome", browser("docs.google.com/spreadsheets/d/2"))[0]] == ["MAP of google-sheets"]


@pytest.mark.parametrize("site", ["https://docs.google.com", "google docs", "docs.google.com/a b", 5])
def test_a_site_is_an_address(site):
    assert any("site" in e for e in uimap.problems({"app": "x", "seen_version": "1", "site": site})[0])


RECIPE = {"goal": "resize a picture and keep its proportions", "needs": "a picture is open", "status": "unverified", "from": "docs",
          "steps": [{"do": "Open the Resize window", "check": "a window about resizing is there"}, {"do": "Type the new width", "check": "the height changed as well"}]}
WISH = "resize the picture and keep the proportions"


@pytest.fixture
def untried(folder):
    m = copy.deepcopy(PAINT)
    m["recipes"] = [RECIPE, {**RECIPE, "goal": "crop a picture to a selection"}]
    m["programs"] = {"resize_it": {"lines": ["press ctrl+w", "wait 1"], "after": {"screen": "size"}, "changes": "document", "status": "unverified"}}
    m["facts"].append({"text": "To resize only the width of a picture means that its proportions are lost.", "status": "unverified", "from": "docs"})
    m["links"][0]["status"] = "unverified"
    (folder / "maps" / "mspaint.json").write_text(json.dumps(m), encoding="utf-8")
    return folder


def told(folder, **kw):
    t = uimap_hook.TaskMaps(WISH, lambda: uimap.MapLibrary(folder / "maps"), **kw)
    return t, "".join(t.step("mspaint", MAIN)[0])


def test_what_nobody_tried_is_sent_only_with_the_setting_and_says_so(untried):
    _, said = told(untried)
    assert "How to" not in said and "are lost" not in said and "keeps the proportions" in said and uimap_text.UNTRIED not in said
    t, said = told(untried, untried=True)
    known, label, rest = said.partition(uimap_text.UNTRIED)
    assert label and "keeps the proportions" in known and "How to resize" in rest and "are lost" in rest and "crop" not in said and said.count(uimap_text.UNTRIED) == 1
    assert "resize_it" not in said and "ctrl+w" not in said and "is reached by" not in said and t.now == []  # no programs and no ways
    assert uimap_text.tokens(said) <= uimap_text.RECIPE_TOKENS


def test_facts_only_leaves_the_untried_recipe_out(untried, monkeypatch):
    t, said = told(untried, untried=uimap_hook.FACTS)
    known, label, rest = said.partition(uimap_text.UNTRIED)
    assert label and "keeps the proportions" in known and "are lost" in rest and "How to" not in said and not t._given
    said = {}
    for v in ("facts", "1", "0", "", "yes"):
        said[v] = uimap_hook.untried_from(v)
    assert said == {"facts": "facts", "1": True, "0": False, "": False, "yes": False}
    assert uimap_hook.parse_arm({"arm": "right", "maps": str(untried / "maps"), "unverified": "facts"}).unverified == "facts"


def test_a_recipe_echo_finished_here_counts_as_tried_on_this_pc_only(untried, tmp_path):
    kept = tmp_path / "own" / "maps_tried.json"
    t, _ = told(untried, untried=True, tried_file=kept)
    assert not kept.exists()  # being told is not enough
    t.finished()
    saved = kept.read_text(encoding="utf-8")
    assert "resize" not in saved and "picture" not in saved and list(json.loads(saved)) == ["mspaint"]
    _, said = told(untried, tried_file=kept)  # now also without the setting, and without the label
    assert "How to resize" in said and uimap_text.UNTRIED not in said and "How to" not in told(untried)[1]
    changed = {**RECIPE, "steps": RECIPE["steps"][:1]}
    assert uimap_tried.key(changed) != uimap_tried.key(RECIPE)
    arm = switch(untried, {"arm": "right", "maps": str(untried / "maps"), "unverified": True})
    t, said = told(untried, tried_file=tmp_path / "none.json", arm=arm)
    t.finished()
    assert uimap_text.UNTRIED in said and not (tmp_path / "none.json").exists()  # the test reads and leaves nothing


def test_one_program_with_several_apps_goes_by_the_windows_title(folder):
    for name in ("Writer", "Calc"):
        m = {"app": f"libreoffice_{name.lower()}", "title": name, "exe": ["soffice.bin", "soffice"], "window_ends": [f"LibreOffice {name}"], "seen_version": "1",
             "facts": [{"text": f"The styles of {name} are in the sidebar.", **V}]}
        assert uimap.problems(m)[0] == []
        (folder / "maps" / f"lo-{name}.json").write_text(json.dumps(m), encoding="utf-8")
    maps = uimap.MapLibrary(folder / "maps")
    front = lambda title, app="soffice.bin": maps.front(app, uimap.seen([], title))[0]  # noqa: E731
    assert front("Letter.odt - LibreOffice Writer") == "libreoffice_writer" and front("Budget \u2014 LibreOffice Calc") == "libreoffice_calc"
    assert front("About LibreOffice Writer - LibreOffice Calc") == "libreoffice_calc"  # only how it ends
    assert front("LibreOffice") == "" and front("Save As") == "" and front("x - LibreOffice Writer", "mspaint") == "mspaint"
    assert maps.get("soffice.bin") is None and maps.get("libreoffice_calc")
    t = uimap_hook.TaskMaps("change the styles", lambda: maps)
    step = lambda title: [x.split(":")[0] for x in t.step("soffice.bin", uimap.seen([], title))[0]]  # noqa: E731
    assert step("a.odt - LibreOffice Writer") == ["MAP of Writer"] and step("Save As") == [] and t._inside == {"soffice.bin": "libreoffice_writer"}
    assert step("b.ods - LibreOffice Calc") == ["MAP of Calc"]
    assert any("window_ends" in e for e in uimap.problems({"app": "x", "window_ends": ["y"]})[0])
    from freefall.live.uimap_programs import check

    m = maps.get("libreoffice_calc")
    assert check({"app": "soffice.bin"}, m, [], app="libreoffice_calc") == "holds" and check({"app": "soffice"}, m, [], app="mspaint") == "fails"
