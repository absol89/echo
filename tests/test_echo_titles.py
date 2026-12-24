"""Echo: an item opened by its title is not a command (server/dispatch.py)."""
import pytest

from freefall.decide.local import BACKS_OUT
from freefall.server.dispatch import HARMLESS_FIELD, names_a_thing


@pytest.mark.parametrize("name", [
    "Fix login page", "Payment request CS-21", "How to delete a page in Word - Microsoft Support",
    "Why your phone keeps sending texts by itself late at night"[4:].replace("your ", ""),
    "Git - how to remove a branch from the server", "Cómo eliminar una página en blanco de Word"])
def test_titles(name):
    assert names_a_thing(name)


@pytest.mark.parametrize("name", [
    "Send", "Delete", "Delete all 45 selected messages forever", "Yes, delete all of the files", "Click here to delete your account",
    "Pay now", "Payment methods", "Login with Google today", "Sign in to continue reading this", "Konto endgültig und sofort löschen",
    "Alle Dateien auf dem Laufwerk löschen", "Transfer 500 euros now", "Log in", "Buy the blue lamp today", "Reply to all people",
    "Yes, I want to permanently delete everything here", "登录 删除", "Cancel my subscription right now please", "Remove this item from the cart"])
def test_commands_still_ask(name):
    assert not names_a_thing(name)


def test_ways_out_of_a_dialog():
    assert BACKS_OUT.match("Close Dialog") and BACKS_OUT.match("Decline Offer") and not BACKS_OUT.match("Close account")
    assert not BACKS_OUT.match("Decline")


def test_rename_and_find_boxes():
    f = 'the focused element is field "{}", where Return may send'.format
    assert all(HARMLESS_FIELD.fullmatch(f(n)) for n in ("Find on page", "Cambiar nombre", "Rename", "Find"))
    assert not any(HARMLESS_FIELD.fullmatch(f(n)) for n in ("Message", "Search or send a message", "Name"))


def test_a_box_about_news_is_only_ticked():
    from freefall.server.dispatch import _NEWS_BOX

    assert _NEWS_BOX.fullmatch('target is checkbox "Send me job news by e-mail"') and _NEWS_BOX.fullmatch('target is checkbox "Quiero recibir ofertas"')
    assert not _NEWS_BOX.fullmatch('target is button "Send me the money"') and not _NEWS_BOX.fullmatch('target is checkbox "Send usage data"')
