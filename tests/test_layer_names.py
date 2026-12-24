"""A page's unseen layer is no name to aim at; real pictures keep theirs."""
import pytest

from freefall.live.owl_plan import names_from

INSIDE = [{"role": "text", "title": t, "x": 110 + 40 * i, "y": 150, "w": 20, "h": 20} for i, t in enumerate("123")]


def picture(**k):
    return {"role": "image", "x": 100, "y": 100, "w": 300, "h": 300, **k}


def names(p, rest=INSIDE):
    return " ".join(names_from([p, *rest]))


@pytest.mark.parametrize("code", ["click-canvas", "overlay_layer", "drawArea"])
def test_a_layer_over_things_is_not_listed(code):
    said = names(picture(id=code))
    assert code not in said and "text '1'" in said


@pytest.mark.parametrize("p, rest", [
    (picture(title="click-canvas"), INSIDE),            # said aloud by the page: somebody wrote it for people
    (picture(id="drawing-canvas"), []),                 # nothing on it: it is the thing itself
    (picture(id="drawing-canvas"), INSIDE[:1]),
    (picture(id="Map"), INSIDE),                        # a word, not code
    ({**picture(id="save-button"), "role": "button"}, INSIDE),
])
def test_everything_else_stays(p, rest):
    assert (p.get("title") or p["id"]) in names(p, rest)


def test_a_picture_without_a_place_stays():
    assert "click-canvas" in names({"role": "image", "id": "click-canvas"})
