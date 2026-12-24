"""The same click again in one reply: a loop, or the same button for the next item?"""
from freefall.live.owl_plan import parse


def lines(*ls):
    return parse("\n".join(ls))[0]


def test_the_same_button_for_every_item_stays():
    # 2026-12-23: of six mails only the first was archived, the other "Archive" and "Back" were taken for a loop.
    want = [f'click @"{x}"' for m in ("Winter in the Alps", "Three soups", "50% off boots") for x in (m, "Archive", "Back to Inbox")]
    assert lines(*want) == want


def test_a_loop_is_still_cut():
    assert lines(*['click @"X"'] * 5) == ['click @"X"']
    assert len(lines(*['click @"X"', 'click @"Y"'] * 6)) == 3
