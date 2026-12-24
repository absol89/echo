"""Echo: a browser's own buttons and the page in it are two things.

2026-12-23, on a photo page whose star had no name: `click @"Add to favorites"` pressed Edge's "Add this page to favorites".
The planner had both in one list, and the search took the nearest words."""
from __future__ import annotations

import re

from ..safety.gate import ADDRESS_BAR_NAMES

_SAYS_BAR = re.compile(r"\b(?:browser|edge|chrome|firefox|brave|opera|toolbar|address bar|tabs?|extensions?)\b", re.I)


def _words(s) -> str:
    return " ".join(re.sub(r"\([^)]*\)|[^\w]+", " ", str(s or "").lower()).split())


def _page(cands: list[dict]) -> dict | None:
    """The page under a browser's address bar. None: no browser window, or it does not say."""
    pages = [c for c in cands if (c.get("role") in ("document", "AXWebArea") or c.get("win_role") == "document") and c.get("w", 0) > 100 and c.get("h", 0) > 60]
    for b in cands:
        if (b.get("win_role") or b.get("role")) in ("field", "combobox", "AXTextField", "AXComboBox") and _words(b.get("title") or b.get("label")) in _BARS:
            under = [p for p in pages if p["y"] >= b.get("y", 0) + b.get("h", 0) / 2 and p["x"] - 60 <= b.get("x", 0) <= p["x"] + p["w"]]
            if under:
                return min(under, key=lambda p: p["y"])
    return None


_BUTTONS = ("button", "AXButton", "menuitem", "AXMenuItem", "image", "splitbutton")


def _above(c: dict, p: dict) -> bool:
    return c.get("w", 0) > 0 and c.get("y", 0) + c["h"] / 2 <= p["y"] and p["x"] - 60 <= c.get("x", 0) <= p["x"] + p["w"] + 60


def own(cands: list[dict] | None, roles=_BUTTONS) -> set[int]:
    """id() of the browser's own buttons and menus: what lies above the page in a window with an address bar. The bar itself and
    the tabs are not among them."""
    p = _page(cands or [])
    return {id(c) for c in cands or [] if c.get("role") in roles and not c.get("layer") and not c.get("dialog") and _above(c, p)} if p else set()


def tabs_of(cands: list[dict] | None) -> set[int]:
    """id() of the browser's own tabs."""
    return {id(c) for c in cands or [] if (c.get("win_role") or c.get("role")) == "tab"} & own(cands, tuple({str(c.get("role")) for c in cands or []}))


def on_it(target: str, cands: list[dict] | None, x: float, y: float) -> bool:
    """A spot found by its look lies on the browser's tabs or buttons, and nobody spoke of those. 2026-12-23: "yellow" of a page's
    palette was seen in the icon of another tab, that page came to the front, and the next line was clicked on it."""
    p = _page(cands or [])
    return bool(p) and y < p["y"] and p["x"] - 60 <= x <= p["x"] + p["w"] + 60 and not _SAYS_BAR.search(target)


_BARS = {_words(n) for n in (*ADDRESS_BAR_NAMES, "barra de direcciones y de búsqueda", "buscar o escribir dirección", "adress- und suchleiste", "adresse eingeben oder suchen",
                            "barre d'adresse et de recherche", "rechercher ou saisir une adresse", "barra de endereço e de pesquisa", "barra degli indirizzi e di ricerca")}


def without(target: str, cands: list[dict]) -> list[dict]:
    """The candidates for these words: one of the browser's own buttons only when it is really called that, or the browser is named."""
    tabs = tabs_of(cands)
    if _SAYS_BAR.search(target) or not (mine := own(cands) | tabs):
        return cands
    want = re.sub(r"^(?:the )|(?: (?:button|icon|menu|link))$", "", _words(target))

    def said(c: dict) -> bool:
        name = _words(c.get("title") or c.get("label"))
        return bool(name) and (want == name or name.startswith(want + " ") and (len(want.split()) > 1 or id(c) in tabs))

    return [c for c in cands if id(c) not in mine or said(c)]
