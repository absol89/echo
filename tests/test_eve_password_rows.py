"""A password box comes to the brain as a role and a place, without a name."""

from freefall.live import controls

LABEL = {"n": 1, "role": "text", "title": "Password", "x": 100, "y": 200, "w": 80, "h": 20}
BOX = {"n": 2, "role": "password", "x": 190, "y": 196, "w": 220, "h": 28}


def test_a_click_on_the_words_beside_a_password_box_finds_it_and_a_form_fill_does_not():
    assert controls.labelled([LABEL, BOX], "Password") is BOX
    assert controls.find_field([LABEL, BOX], "Password") is None
