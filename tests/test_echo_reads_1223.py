from types import SimpleNamespace

from freefall.live import ahead, controls

PLACES = "\n".join(f"Place {i}" for i in range(20))


def test_a_read_says_what_changed_since_the_last():
    a = SimpleNamespace()
    page = lambda t: f"Map\n{t}\n{PLACES}"  # noqa: E731
    assert ahead.changes(a, "Map", page("19 min")) == ""
    said = ahead.changes(a, "Map", page("27 min"))
    assert '"27 min"' in said and '"19 min"' in said and said.index("27 min") < said.index("19 min")
    assert '"19 min"' in ahead.changes(a, "Map", page("19 min"))  # seen before, but not the last thing it said
    assert ahead.changes(a, "Map", page("19 min")) == ""
    assert ahead.changes(a, "Map", "another page\nwith other words") == "" and ahead.changes(a, "Shop", "Shoes") == ""


def c(role, name, x, y, w=300, h=30, **more):
    return {"role": role, "win_role": role, "title": name, "x": x, "y": y, "w": w, "h": h, **more}


def test_an_entry_with_the_name_of_something_else_on_the_page_is_found():
    fields = [c("field", "From", 20, 100), c("field", "To", 20, 140)]
    on_map = c("text", "Train station", 700, 400, 90, 14)
    entry = c("text", "Train station", 22, 185)
    before, after = [*fields, on_map], [*fields, on_map, entry]
    assert controls.suggestions(before, after, fields[0], "Train station", lone=True) == [entry]
    assert controls.suggestions(before, before, fields[0], "Train station", lone=True) == []
    # the same text as before, only moved down, is no entry
    assert controls.suggestions([*fields, entry], [*fields, {**entry, "y": 220}], fields[0], "Train station", lone=True) == []


def test_a_selection_over_list_points_is_told_wrong_by_the_browser():
    from freefall.live.pageact import _in_a_list

    want = "A blanket or a folding table\n\u2022 Small change\n\u2022 Bags for your customers\n\u2022 Something warm to drink"
    assert _in_a_list("blanket or a folding table \u2022 Small change \u2022 Bags for your cu", want)
    assert not _in_a_list("Small", want) and not _in_a_list("another text \u2022 that is long enough to be the most of it, as one can see here", want)
    assert not _in_a_list("half of a sentence with", "half of a sentence with no list")


def test_going_back_and_forth_is_told():
    from types import SimpleNamespace as NS

    from freefall.live.ahead import changes

    a = NS()
    page = lambda t: "Map\nFrom\nTo\nTrain station\nOld Mill\n" + t  # noqa: E731
    said = [changes(a, "Map", page(t)) for t in ("34 min", "19 min", "34 min", "19 min", "34 min")]
    assert said[0] == "" and "before" not in said[1]
    assert "exactly this page before" in said[2] and "exactly this page before" in said[3] and "2 times before" in said[4] and "remember" in said[4]
    assert "before" not in changes(a, "Map", page("22 min"))
