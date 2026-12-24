"""A control known only by its id, and a second look that would leave the page."""
from types import SimpleNamespace

from freefall.live.resolve import Resolver, mac_roles, match_ax

PAGE = {"role": "document", "title": "Page", "x": 350, "y": 180, "w": 450, "h": 300}


def at(role, x, y, **k):
    return {"role": role, "x": x, "y": y, "w": 10, "h": 10, **k}


def test_the_dot_and_not_the_sentence():
    c, _ = match_ax("(1,1)", mac_roles([PAGE, at("text", 480, 200, title="(1,1)"), at("image", 420, 300, id="(-1,1)"), at("image", 500, 300, id="(1,1)")]))
    assert (c["x"], c["y"]) == (500, 300)


def test_an_id_says_nothing_beside_a_name():
    c, _ = match_ax("save", mac_roles([PAGE, at("button", 400, 300, title="Cancel", id="save"), at("button", 500, 300, title="Save")]))
    assert c["title"] == "Save"


def stay(target, first, second, pages=(PAGE,)):
    r = SimpleNamespace(grounder=SimpleNamespace(looks={"first": first, "second": second}), last_cands=mac_roles(list(pages)))
    return Resolver._stay_in_page(r, target, SimpleNamespace(width=1280, height=720), (round(second[0] * 1280), round(second[1] * 720)))


def test_the_page_keeps_its_plus():
    assert stay("+", [.344, .454], [.386, .19]) == (440, 327)


def test_other_second_looks_count():
    assert stay("+", [.344, .454], [.35, .46]) == (448, 331)            # both in the page
    assert stay("new tab button", [.344, .454], [.386, .19]) == (494, 137)  # the bar is meant
    assert stay("+", [.1, .1], [.386, .19]) == (494, 137)              # the first was not in the page either
    assert stay("+", [.344, .454], [.386, .19], pages=()) == (494, 137)  # no browser


def test_a_number_in_a_window_buttons_id_is_no_name():
    bar = at("button", 760, 130, title="Maximize", id="view_2")
    assert match_ax("2", mac_roles([PAGE, bar])) is None
    c, _ = match_ax("2", mac_roles([PAGE, bar, at("text", 440, 360, title="2")]))
    assert c["title"] == "2"
    c, _ = match_ax("7", mac_roles([PAGE, at("button", 440, 360, id="7")]))  # nothing else to call it by
    assert c["id"] == "7"
