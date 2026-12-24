"""What Echo says when a task is over (2026-12-23)."""

from freefall.live import local
from freefall.live.local import _short_done_reply as short


def test_what_was_left_out_is_said():
    s = "Moved the three invoices to Paid, but Budget.xlsx is open in Excel and could not be moved"
    assert short(s, "move the invoices and the budget to Paid") == s
    assert short("Opened the settings page and changed the picture of the account to the new one", "change my picture") == "Done."


def test_what_was_done_is_said_when_the_check_did_not_see_it():
    cls = next(c for c in vars(local).values() if isinstance(c, type) and "_not_seen" in vars(c))
    me = type("T", (), {"_summary": "Done. The ten paid seats are green. Olga has no seat."})()
    said = cls._not_seen(me)
    assert said.startswith("The ten paid seats are green. Olga has no seat.") and "couldn't confirm" in said
    me._summary = "Done."
    assert cls._not_seen(me) == ""


def test_nothing_to_do_is_looked_at_once_more():
    from freefall.live.agent import _NOTHING_DONE as n

    for s in ("No bike can move yet: all three still need parts.", "No bike moved. Each of them lacks a part.", "Nothing to do: every invoice is paid", "None of the files were older than a year."):
        assert n.search(s), s
    for s in ("The three bikes are in repair now.", "Done. Olga has no seat on the plan.", "It is 18 degrees in the bedroom.", "The note is saved."):
        assert not n.search(s), s
