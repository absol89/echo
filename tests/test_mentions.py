"""A quoted word in a sentence is not the thing it names: not in the planner's list, not for a click."""
from freefall.live.mentions import mend
from freefall.live.owl_plan import names_from
from freefall.live.resolve import mac_roles, match_ax


def t(title, x, y, w, h=16, role="text", **k):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h, **k}


ASK = [t('Click on the item labeled "', 10, 10, 200), t("7", 210, 10, 8), t('".', 218, 10, 6)]
ITEM = t("7", 90, 120, 8)


def test_the_item_and_not_the_question():
    assert match_ax("7", mac_roles([*ASK, ITEM]))[0]["y"] == 120
    assert match_ax("7", mac_roles(ASK)) is None
    whole = t('Press "Save" to go on', 10, 10, 200)
    assert match_ax("Save", mac_roles([whole])) is None and match_ax("go on", mac_roles([whole]))[0]["title"] == whole["title"]
    assert names_from([*ASK, ITEM])[:2] == ["text 'Click on the item labeled \"7\".'", "text '7'"]


def test_over_two_lines_and_two_words():
    wrapped = [t('Expand the menu below and click on the item labeled "', 10, 10, 200, 34), t("7", 80, 28, 8), t('".', 88, 28, 6)]
    assert [c["title"] for c in mend(wrapped)] == ['Expand the menu below and click on the item labeled "7".']
    two = [t('Press "', 10, 10, 50), t("Yes", 60, 10, 20), t('" and "', 80, 10, 40), t("No", 120, 10, 15), t('".', 135, 10, 6)]
    assert [c["title"] for c in mend(two)] == ['Press "Yes" and "No".']


def test_what_stays_as_it_is():
    link = [t("Lorem ipsum", 10, 10, 80), t("dolor", 92, 10, 30), t("sit amet", 125, 10, 50)]  # a link that Windows calls text
    assert mend(link) == link and match_ax("dolor", mac_roles(link))[0]["x"] == 92
    button = [t('Now press "', 10, 10, 60), t("Save", 70, 10, 30, role="button"), t('".', 100, 10, 6)]
    assert mend(button) == button and match_ax("Save", mac_roles(button))[0]["title"] == "Save"
    far = [t('He said "', 10, 10, 60), t("7", 300, 10, 8), t('"', 500, 10, 6)]
    assert mend(far) == far and mend(None) == [] and mend([]) == []


def test_the_button_a_sentence_speaks_of():
    from freefall.live.mentions import in_a_sentence

    assert in_a_sentence(t(" and then click Submit.", 0, 0, 9), "Submit")
    assert not in_a_sentence(t("Submit", 0, 0, 9), "Submit") and not in_a_sentence(t("Submit it all right now", 0, 0, 9), "Submit")
    assert not in_a_sentence(t("From Lissie", 0, 0, 9), "Lissie") and not in_a_sentence(t("and then click Submit.", 0, 0, 9, role="link"), "Submit")
    assert not in_a_sentence(None, "Submit") and not in_a_sentence(t("one two three resubmit four", 0, 0, 9), "Submit")


def test_a_label_stands_for_its_field():
    from freefall.live.controls import labelled

    form = [t("to:", 10, 10, 20), {"role": "field", "x": 34, "y": 8, "w": 150, "h": 20}, t("subject:", 10, 40, 40)]
    assert labelled(form, "to: ") is form[1] and labelled(form, "to") is form[1] and labelled(form, "subject:") is None
    secret = [t("Password", 10, 10, 60), {"role": "field", "x": 10, "y": 28, "w": 150, "h": 20}]
    assert labelled(secret, "Password") is secret[1] and labelled([*secret, t("Password", 10, 90, 60, role="button")], "Password") is None
    assert labelled([{**form[1], "title": "other"}, form[0]], "to:") is None and labelled(None, "to:") is None


def test_a_form_laid_out_as_a_table():
    """Labels in cells, boxes without a name: `fill "Director"` said there is no such field (2026-12-22)."""
    from freefall.live.controls import find_field, labelled

    rows = [("Director", 283), ("Year", 309), ("Genre", 334)]
    form = [t(n, 362, y, 42, role="cell") for n, y in rows] + [t("", 406, y - 3, 98, role="field") for _, y in rows]
    for i, (n, _) in enumerate(rows):
        assert find_field(form, n) is form[3 + i] and labelled(form, n) is form[3 + i]
    grid = [t("Name", 10, 10, 80, role="cell"), t("Total", 100, 10, 80, role="cell"), t("Total", 400, 200, 80, role="button")]
    assert labelled(grid, "Name") is None and labelled(grid, "Total") is None


def test_a_label_whose_words_stand_beside_it_is_no_field():
    from freefall.live.controls import find_field

    mail = [t("to:", 10, 10, 20), t("", 34, 8, 150, role="field"), t("subject:", 10, 40, 40), t("Viverra.", 54, 40, 50), t("", 10, 62, 170, role="field")]
    assert find_field(mail, "to:") is mail[1] and find_field(mail, "subject:") is None
    assert find_field([t("Message:", 10, 40, 50), t("", 10, 62, 170, role="field")], "Message:")["y"] == 62


def test_a_thing_named_as_the_list_shows_it():
    from freefall.live.resolve import mac_roles, match_ax

    bar = [t("", 360, 252, 14, role="image", id="close-forward"), t("", 496, 252, 14, role="image", id="send-forward"), t("Send", 10, 10, 40)]
    for said in ("image send-forward", "image 'send-forward'"):
        assert match_ax(said, mac_roles(bar))[0]["x"] == 496
    assert match_ax("button send-forward", mac_roles(bar)) is None or match_ax("button send-forward", mac_roles(bar))[0]["x"] != 360


def test_words_of_the_page_that_hold_the_text_already():
    from freefall.live.controls import stands_there

    mail = [t("to:", 10, 10, 20), t("subject:", 10, 40, 40), t("Ultricies varius.", 54, 40, 90), t("Total: 12", 10, 70, 60)]
    assert stands_there(mail, "subject", "Ultricies varius.") and stands_there(mail, "Subject:", "Ultricies varius") and stands_there(mail, "Total", "12")
    assert not stands_there(mail, "subject", "Hello") and not stands_there(mail, "to", "Ultricies varius.") and not stands_there(mail, "", "x") and not stands_there(mail, "subject", "")
