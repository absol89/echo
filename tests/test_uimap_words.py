"""What a request is about: the words few apps use decide, not those one map happens to use once (2026-12-22)."""

from freefall.live import uimap_text as T


def _map(*facts, recipes=()):
    return {"app": "x", "title": "X", "screens": {}, "links": [], "programs": {},
            "facts": [{"text": f, "status": "unverified"} for f in facts],
            "recipes": [{"goal": g, "status": "unverified", "steps": [{"do": "Do it", "check": "it is done"}]} for g in recipes]}


def _said(m, request):
    return T.log_entry(m, request, allow_unverified=True)


def test_the_rare_word_wins_even_when_the_map_uses_it_often():
    subs = [f"Subtitle thing number {n} for the film." for n in ("a", "b", "c", "d")]
    got = _said(_map("Turning a sideways video changes the view.", *subs), "turn on subtitles")
    assert "Subtitle thing" in got and "sideways" not in got


def test_an_everyday_word_alone_brings_nothing():
    assert _said(_map("Turning a sideways video changes the view."), "turn it on") == ""


def test_a_request_in_everyday_words_is_found_when_most_of_it_fits():
    m = _map("Page numbers: Insert, Page Number, then the place.", "Add a comment in the margin.")
    assert "Page Number, then" in _said(m, "add page numbers")


def test_one_rare_word_is_enough_for_a_recipe_that_is_about_it():
    m = _map(recipes=("Make a poster or thumbnail", "Swap the sky in a photo"))
    assert "How to make a poster or thumbnail" in _said(m, "make a thumbnail for my video")
    assert _said(m, "make it louder") == ""


def test_the_word_table_ships():
    assert T._SHARE["show"] > 0.8 and "subtitl" not in T._SHARE


def test_every_common_browser_gets_the_map_of_the_page_it_shows(tmp_path):
    import json

    from freefall.live import uimap

    (tmp_path / "gmail.json").write_text(json.dumps({"format": 1, "app": "gmail", "site": ["mail.google.com"], "facts": []}), encoding="utf-8")
    bar = [uimap.Seen("field", "address and search bar", value="mail.google.com/mail/u/0")]
    maps = uimap.MapLibrary(tmp_path)
    said = {b: maps.front(b, bar) for b in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe")}
    assert set(said.values()) == {("gmail", "mail.google.com/mail/u/0")}, said


class _One:
    """A library with one map, whatever is asked for."""

    def __init__(self, m):
        self.m = m

    def front(self, app, view):
        return app, ""

    def get(self, app, exe=""):
        return self.m

    def file_dialog(self):
        return None

    web = file_dialog


def _in(app, m, request):
    return " ".join(line for _, line in T.entries_for(_One(m), app, request, [], allow_unverified="facts"))


def test_a_task_in_a_web_page_gets_nothing_about_the_browser():
    m = _map("ctrl+f searches only the page in front.", "ctrl+shift+t brings back the tab closed last.", "The history lists every page.")
    page = "Switch between the tabs and click Submit. Do this only on the page in the Chrome window in front."
    assert _in("chrome", m, page) == ""
    assert _in("chrome", m, "Sort the list at http://localhost:8978/history by price and press the last button") == ""
    assert "brings back" in _in("chrome", m, "bring back the tab I closed last")
    assert "The history" in _in("chrome", m, "show my history")


def test_only_browsers_are_asked_for_a_topic_of_their_own():
    m = _map("Soft edges come from the feather slider.")
    assert "feather" in _in("photoshop", m, "feather the selection") and _in("chrome", m, "feather the selection") == ""


def test_folders_addresses_and_echos_own_words_are_no_topic():
    m = _map("Invoices are kept in the archive.", "A .csv ending needs All files as the type.")
    assert _said(m, r"read C:\Users\Public\invoices\march and tell me the total") == ""
    assert _said(m, "read http://localhost:8978/invoices") == ""
    assert "All files" in _said(m, r"save it as C:\demo\out.csv")
    assert _said(m, "do it (The screen check did not confirm it is done yet. You previously reported: invoices)") == ""


def test_the_apps_own_name_is_no_topic():
    m = {**_map("Slides of Zebra can be exported.", "Zebra has a ruler for guides."), "app": "zebra", "title": "Zebra"}
    assert _said(m, "do it in Zebra") == "" and "ruler" in _said(m, "show the ruler in Zebra")


def test_documented_needs_the_day_and_the_page():
    from freefall.live import uimap

    def errors(**more):
        m = _map("Something true.")
        m["facts"][0].update(more)
        return [e for e in uimap.problems(m)[0] if "documented" in e]

    assert errors(documented="2026-12-23", url="https://support.example.com/a") == []
    assert errors(documented="2026-12-23") and errors(documented=True, url="https://support.example.com/a")
    m = _map("Something true.")
    m["facts"][0].update(documented="2026-12-23", url="https://support.example.com/a")
    assert not uimap.usable(m["facts"][0])  # read on a page is not tried on a PC
