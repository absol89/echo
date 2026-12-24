"""Buttons that lose work or files for good ask first (2026-12-23)."""
import pytest

from freefall.decide.local import risky


@pytest.mark.parametrize("name", ["Don't Save", "Don\u2019t save", "Discard changes", "Overwrite", "Empty Recycle Bin", "Factory reset", "Reset this PC",
                                  "Clear browsing data", "Clear history", "No guardar", "Vaciar Papelera de reciclaje", "Nicht speichern"])
def test_asks(name):
    assert risky(name)


@pytest.mark.parametrize("name", ["Save", "Reset", "Reset filters", "Clear", "Clear search", "Replace", "Replace all", "Empty cart is fine", "History", "Data", "Discount", "Share"])
def test_does_not_ask(name):
    assert not risky(name)
