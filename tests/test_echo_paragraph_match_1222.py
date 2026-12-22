"""Echo: `click @"Cheapest"` while the page was still loading matched a word inside the page's note on prices,
clicked it, and its "payment fees" asked the user for permission (2026-12-22)."""

from freefall.live.resolve import match_ax

NOTE = {"role": "AXStaticText", "title": "Prices are final prices and include all taxes and fees, including payment fees for the "
        "cheapest common payment method", "x": 600, "y": 1300, "w": 900, "h": 40}
TAB = {"role": "AXButton", "title": "Cheapest from €415", "x": 1300, "y": 340, "w": 400, "h": 50}
LINK = {"role": "AXStaticText", "title": "Show the cheapest flights", "x": 10, "y": 10, "w": 90, "h": 20}


def test_a_word_in_a_paragraph_is_no_button():
    assert match_ax("Cheapest", [NOTE]) is None
    assert match_ax("Cheapest", [NOTE, TAB])[0] is TAB


def test_short_texts_and_quoted_sentences_still_match():
    assert match_ax("Cheapest", [LINK])[0] is LINK
    assert match_ax("Prices are final prices and include all taxes", [NOTE])[0] is NOTE


def test_how_do_i_is_a_task_not_general_knowledge():
    from freefall.live.agent import classify_question

    assert classify_question("How do I get from Madrid Airport to the Prado Museum by metro?") is None
    assert classify_question("How do planes fly?") == "general"
