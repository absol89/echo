from freefall.live.bar import own, without
from freefall.live.owl_plan import names_from
from freefall.live.resolve import match_ax


def c(role, title, x, y, w=30, h=30, **k):
    return {"role": role, "win_role": role, "title": title, "x": x, "y": y, "w": w, "h": h, **k}


FAV = c("button", "Add this page to favorites (Ctrl+D)", 1030, 60)
COGS = c("button", "Settings and more (Alt+F)", 1160, 60)
RELOAD = c("button", "Refresh", 262, 60)
PAGE = c("document", "Photos", 242, 76, 930, 560)
EDGE = [c("tab", "Photos", 1000, 40, 90, 20, value="selected"), RELOAD, c("field", "Address and search bar", 300, 60, 600, 20), FAV, COGS, PAGE]
DOG, CLOSE = c("image", "IMG_3125", 588, 217, 240, 240), c("button", "Close", 790, 460)


def test_a_loose_name_is_not_the_browsers_own_button():
    cands = [*EDGE, DOG, CLOSE]
    for said in ("Add to favorites", "favorites star icon", "settings", "add favorite"):
        assert match_ax(said, without(said, cands)) is None, said
    for said, it in (("Add this page to favorites (Ctrl+D)", FAV), ("Add this page to favorites", FAV), ("Settings and more", COGS), ("Refresh", RELOAD),
                     ("the refresh button", RELOAD), ("Settings and more in Edge", COGS), ("Close", CLOSE)):
        assert any(c is it for c in without(said, cands)), said
    assert match_ax("Close", without("Close", cands))[0] is CLOSE


def test_word_has_no_browser_bar():
    ribbon = [c("button", "Bold", 100, 60), c("document", "Letter", 0, 150, 1200, 500)]
    assert own(ribbon) == set() and without("bold text", ribbon) == ribbon


def test_the_planner_sees_them_apart():
    names = names_from([*EDGE, c("button", "Enter Reading mode (F9)", 1000, 60), DOG, CLOSE])
    assert "button 'Close'" in names and names[-1] == "the browser's own buttons, not the page's: 'Refresh' | 'Enter Reading mode (F9)'"


def test_a_look_never_lands_on_the_tabs():
    from freefall.live.bar import on_it
    billing, flyer = c("tab", "Billing | Console", 348, 40, 60, 20), c("tab", "Flyer - Fernhill", 1015, 40, 50, 20)
    cands = [*EDGE, billing, flyer]
    assert on_it("yellow", cands, 378, 44) and on_it("Save", cands, 1035, 60)
    assert not on_it("yellow", cands, 450, 148) and not on_it("the second tab", cands, 378, 44)
    assert not on_it("yellow", [DOG, CLOSE], 378, 44)  # no browser
    for said, it in (("Flyer - Fernhill", True), ("Flyer", True), ("Fernhill", False), ("console", False)):
        assert any(x is flyer or x is billing for x in without(said, cands)) is it, said


def test_with_the_roles_the_search_works_with():
    from freefall.live.resolve import mac_roles
    cands = mac_roles([*EDGE, DOG, CLOSE])
    assert match_ax("Add to favorites", without("Add to favorites", cands)) is None


def test_the_tabs_are_known():
    from freefall.live.bar import tabs_of
    blank, inside = c("tab", "about:blank", 600, 40, 60, 20), c("tab", "Overview", 400, 300, 60, 20)
    assert tabs_of([*EDGE, blank, inside]) == {id(t) for t in [*EDGE, blank] if t["role"] == "tab"}
    assert tabs_of([DOG, CLOSE]) == set() and tabs_of(None) == set()
