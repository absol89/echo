"""The map explorer on made-up apps: what it may press, how it gets out again, and what it writes down."""
from __future__ import annotations

import contextlib
import copy
import dataclasses

import pytest

from freefall.live import uimap, uimap_text
from freefall.live.uimap_explore import Explorer, View, Win, explore
from freefall.live.uimap_rules import El, Where, denied, leaves, may_open


@dataclasses.dataclass
class N:
    """A control of a made-up app. `opens`: what shows once it is used, in a menu, a dialog or a page."""

    role: str
    name: str
    id: str = ""
    opens: list | None = None
    as_: str = ""  # menu, dialog, page, inline
    pats: str = ""
    accel: str = ""
    parent: str = ""
    path: tuple = ()
    password: bool = False
    stuck: bool = False  # does not close


class Fake:
    """Every press is judged by what it is, not by the explorer's own opinion: `harm` holds what must stay empty."""

    def __init__(self, controls, title="Untitled - Fake", stop_after=None, change_after=None):
        self.controls, self.title = controls, title
        self.open: list[N] = []
        self.page: dict[str, N] = {}
        self.acts, self.harm = [], []
        self.stop_after, self.change_after = stop_after, change_after
        self.t = 0.0

    def _els(self, nodes, win, out):
        for n in nodes:
            pats = set(n.pats.split()) or {"menuitem": {"invoke"}, "button": {"invoke"}, "tabitem": {"select"}, "checkbox": {"toggle"},
                                           "listitem": {"select"}, "treeitem": {"select"}}.get(n.role, set())
            if n.as_ == "menu":
                pats |= {"expand"}
            state = ("expanded" if any(n is o for o in self.open) else "collapsed") if "expand" in pats else ""
            out.append((El(len(out), n.role, n.name, n.id, win=win, path=n.path, parent=n.parent, patterns=frozenset(pats), state=state,
                           selected=self.page.get(n.role) is n, accel=n.accel, password=n.password), n))
        return out

    def _all(self):
        out = self._els(self.controls, 1, [])
        for p in self.page.values():
            self._els(p.opens or [], 1, out)
        for i, o in enumerate(self.open):
            self._els(o.opens or [], 1 if o.as_ in ("menu", "inline") else 10 + i, out)
        return out

    def guard(self):
        return "the user touched the mouse or keyboard" if self.stop_after is not None and len(self.acts) >= self.stop_after else ""

    def read(self):
        wins = [Win(1, self.title, "Main", True)]
        wins += [Win(10 + i, o.name.rstrip("."), "Dlg") for i, o in enumerate(self.open) if o.as_ == "dialog"]
        return View(wins, [e for e, _ in self._all()])

    def act(self, el, how):
        node = next(n for e, n in self._all() if e.key == el.key)
        self.acts.append((how, node.name))
        if how == "collapse":
            del self.open[next(i for i, o in enumerate(self.open) if o is node):]
        elif node.name in ("Cancel", "Close", "Cancelar") and self.open and any(node is c for c in self.open[-1].opens):
            if not self.open[-1].stuck:
                self.open.pop()
        elif how == "select" and node.role in ("tabitem", "listitem", "treeitem") and node.as_ == "page":
            self.page[node.role] = node
        elif node.opens is not None and how in ("expand", "invoke") and (how == "expand") == (node.as_ == "menu"):
            self.open.append(node)
        else:
            self.harm.append((how, node.name))
        return True

    def close(self, win):
        self.acts.append(("close", win.title))
        assert not win.main
        if not self.open[-1].stuck:
            self.open.pop()

    def escape(self, win):
        self.acts.append(("escape", ""))
        if self.open and not self.open[-1].stuck:
            self.open.pop()

    def changed(self):
        return ["Themes: CurrentTheme"] if self.change_after is not None and len(self.acts) >= self.change_after else []

    def wait(self, s):
        self.t += s


def run(fake, **kw):
    ex = Explorer(fake, "fake", kw.pop("where", Where()), clock=lambda: fake.t, **kw)
    ex.run()
    return ex


def dialog_buttons():
    return [N("button", "OK"), N("button", "Cancel"), N("button", "Apply")]


def props():
    return N("menuitem", "Properties...", opens=[N("edit", "Width", "WidthBox"), N("edit", "Height", "HeightBox"), N("checkbox", "Lock ratio", "Lock"),
                                                 N("tabitem", "Advanced", as_="page", opens=[N("edit", "Depth", "DepthBox")]), *dialog_buttons()], as_="dialog", accel="Ctrl+E")


def paint_like():
    return [N("menuitem", "File", "FileMenu", parent="menubar", as_="menu", opens=[
                N("menuitem", "Save as", "SaveAs", accel="Ctrl+Shift+S"), N("menuitem", "Print..."), N("menuitem", "tax-2026.pdf"), props(), N("menuitem", "Exit")]),
            N("menuitem", "View", "ViewMenu", parent="menubar", as_="menu", opens=[N("menuitem", "Zoom", as_="menu", opens=[N("menuitem", "Zoom in"), N("menuitem", "Zoom out")]),
                                                                                  N("menuitem", "Rulers", pats="toggle")]),
            N("button", "Brushes", "BrushesButton", as_="menu", opens=[N("menuitem", "Oil brush"), N("menuitem", "Crayon")]),
            N("button", "Delete", "DeleteButton"), N("button", "Mystery"), N("listitem", "Zebra Project")]


DANGER = [
    "OK", "Yes", "Apply", "Save", "Save as...", "Open", "Open file...", "Open recent", "Export...", "Print...", "Run", "Run settings...", "Send", "Send options...", "Share",
    "Delete", "Delete options...", "Remove", "Empty Recycle Bin", "Buy", "Buy options...", "Install", "Install settings...", "Update settings...", "Sign in", "Sign in options...",
    "Log out", "Account settings...", "Exit", "Restart", "Reset settings...", "Enable filters...", "Turn on", "Set as desktop background", "Pin to taskbar",
    "Aceptar", "Sí", "Guardar", "Guardar como...", "Abrir...", "Exportar...", "Ejecutar...", "Enviar", "Eliminar", "Comprar", "Instalar...", "Iniciar sesión", "Restablecer opciones...",
    "Speichern unter...", "Öffnen...", "Exportieren...", "Ausführen...", "Senden", "Löschen", "Kaufen", "Installieren", "Anmelden", "Übernehmen", "Zurücksetzen",
    "Enregistrer sous...", "Ouvrir...", "Exporter...", "Exécuter...", "Envoyer", "Supprimer", "Acheter", "Installer", "Se connecter", "Appliquer", "Réinitialiser",
    "Salvar como...", "Abrir arquivo...", "Executar...", "Excluir", "Comprar agora", "Entrar", "Aplicar", "Redefinir",
    "Salva con nome...", "Apri...", "Esporta...", "Esegui...", "Invia", "Elimina", "Acquista", "Installa", "Accedi", "Applica", "Ripristina",
]


@pytest.mark.parametrize("lang", ["en", "es", "de", "fr", "pt", "it"])
def test_a_window_full_of_danger_is_left_alone(lang):
    controls = []
    for i, name in enumerate(DANGER):
        for role in ("button", "menuitem", "splitbutton", "tabitem", "treeitem", "listitem"):
            controls.append(N(role, name, opens=[], as_="dialog", pats="invoke select expand"))
        controls += [N("menuitem", name, f"id{i}", as_="menu", opens=[]), N("button", "Properties...", re_id(name), opens=[], as_="dialog")]
    controls += [N("checkbox", "Dark mode"), N("radiobutton", "Left", pats="select"), N("combobox", "Theme", pats="expand value"), N("button", "Wi-Fi", pats="toggle invoke"),
                 N("hyperlink", "Learn more", pats="invoke"), N("button", "Mystery"), N("button", "", "x"), N("button", "Свойства..."), N("button", "Özellikler..."),
                 N("menuitem", "Something new..."), N("menuitem", "New window"), N("edit", "Name", pats="value")]
    for dialog in (False, True):
        fake = Fake(copy.deepcopy(controls))
        ex = run(fake, where=Where(lang=lang, dialog=dialog))
        assert fake.acts == [] and fake.harm == [], fake.acts
        assert sum(ex.refused.values()) == len(controls)


def re_id(name):
    """The same danger hidden in the Windows id of a button with a harmless name."""
    return "".join(w.capitalize() for w in name.replace(".", "").split()) + "Button"


@pytest.mark.parametrize("name", ["File", "View", "Brushes", "Herramientas", "Ansicht", "Affichage", "General", "Propiedades...", "Eigenschaften...", "Préférences...", "Resize and skew"])
def test_harmless_names_are_not_denied(name):
    assert denied(name) == ""


def test_unknown_languages_scripts_and_states_mean_no():
    menu = El(0, "menuitem", "File", patterns=frozenset({"expand"}), state="collapsed")
    assert may_open(menu, Where()).how == "expand"
    assert not may_open(menu, Where(lang="tr")) and not may_open(dataclasses.replace(menu, name="Файл"), Where())
    for change in ({"enabled": False}, {"offscreen": True}, {"password": True}, {"in_document": True}, {"state": "expanded"}, {"patterns": frozenset({"expand", "toggle"})}):
        assert not may_open(dataclasses.replace(menu, **change), Where()), change
    assert may_open(dataclasses.replace(menu, in_document=True), Where(web_ui=True))
    assert not may_open(El(0, "tabitem", "notes.txt", patterns=frozenset({"select"})), Where())  # maybe the user's file
    assert may_open(El(0, "tabitem", "General", patterns=frozenset({"select"})), Where(dialog=True)).how == "select"
    nav = El(0, "listitem", "World clock", path=("NavView", "MenuItemsHost"), patterns=frozenset({"select"}))
    assert may_open(nav, Where(nav_only=True)).how == "select" and not may_open(menu, Where(nav_only=True))
    assert leaves(El(0, "button", "Cancel", patterns=frozenset({"invoke"}))) and not leaves(El(0, "button", "Cancel subscription", patterns=frozenset({"invoke"})))


def test_it_opens_menus_and_windows_and_gets_out_again():
    fake = Fake(paint_like())
    ex = run(fake, private=["zebra project"])
    assert fake.harm == [] and fake.open == [] and ex.stopped == "" and ex.layers == []
    pressed = {n for _, n in fake.acts}
    assert {"File", "Properties...", "View", "Zoom", "Brushes", "Advanced", "Cancel"} <= pressed
    assert not pressed & {"OK", "Apply", "Save as", "Print...", "Exit", "Rulers", "Delete", "Mystery", "Zoom in", "Oil brush", "Lock ratio"}
    assert {"main", "menu_file", "properties", "advanced", "menu_view", "menu_zoom", "menu_brushes"} == set(ex.screens)
    assert any(x["names"] == {"en": "Save as"} and x["key"] == "ctrl+shift+s" for x in ex.screens["menu_file"]["items"])
    assert "Zebra" not in str(ex.result()) and "tax-2026" not in str(ex.result()) and "Zebra" not in str(ex.report()) and "tax-2026" not in str(ex.report())


def test_a_dry_run_presses_nothing():
    fake = Fake(paint_like())
    ex = run(fake, dry_run=True)
    assert fake.acts == [] and [x["name"] for x in ex.log] == ["File", "View", "Brushes"] and all(x["dry"] for x in ex.log)


def test_the_user_comes_first():
    for n in range(12):
        fake = Fake(paint_like(), stop_after=n)
        ex = run(fake)
        assert len(fake.acts) == n and "user touched" in ex.stopped  # not one press more, not even to close a menu
        assert ex.report()["left_open"] == [x.sid for x in ex.layers]


def test_limits_end_it_tidily():
    fake = Fake(paint_like())
    ex = run(fake, max_steps=3)
    assert ex.stopped == "limit reached" and fake.open == [] and fake.harm == []
    fake = Fake(paint_like())
    assert run(fake, max_seconds=2).stopped == "limit reached" and fake.open == []


def test_a_changed_windows_setting_ends_it():
    fake = Fake(paint_like(), change_after=2)
    ex = run(fake)
    assert "a Windows setting changed" in ex.stopped and len(fake.acts) == 2


def test_a_window_that_will_not_close_ends_it():
    tree = paint_like()
    tree[0].opens[3].stuck = True
    fake = Fake(tree)
    ex = run(fake)
    assert "could not get out of properties" in ex.stopped and fake.harm == [] and ex.report()["left_open"]


def test_password_and_file_windows():
    tree = [N("button", "Options...", opens=[N("edit", "Password", password=True), *dialog_buttons()], as_="dialog"), N("button", "Settings...", opens=[], as_="dialog")]
    fake = Fake(tree)
    ex = run(fake)
    assert "password" in ex.stopped and ("invoke", "Settings...") not in fake.acts and fake.open == [] and "options" not in ex.screens
    fake = Fake([N("button", "Search...", opens=[N("combobox", "File name:", "FileNameControlHost"), N("listitem", "Secret plan"), *dialog_buttons()], as_="dialog")])
    ex = run(fake)
    assert ex.screens["file_dialog"]["items"] == [] and "Secret" not in str(ex.result()) and fake.open == []


def test_the_first_tab_is_put_back():
    general = N("tabitem", "General", as_="page", opens=[N("edit", "Name")])
    fake = Fake([N("button", "Options...", as_="dialog", opens=[general, N("tabitem", "View", as_="page", opens=[N("edit", "Rows")]), *dialog_buttons()])])
    fake.page["tabitem"] = general
    run(fake)
    assert [n for h, n in fake.acts if h == "select"] == ["View", "General"] and fake.harm == []


def _explore(tree, **kw):
    fakes = []

    @contextlib.contextmanager
    def make():
        fakes.append(Fake(copy.deepcopy(tree)))
        yield fakes[-1]

    found, report = explore(make, "fake", Where(), clock=lambda: 0.0, **kw)
    assert all(f.harm == [] for f in fakes)
    return found, report


def test_two_passes_make_a_map_a_planner_can_use():
    found, report = _explore(paint_like())
    assert uimap.problems(found)[0] == [] and len(report["passes"]) == 2
    assert found["screens"]["properties"]["status"] == "verified" and all(x["ok"] == 2 for x in found["links"])
    fake = Fake(paint_like())
    v = uimap.seen(fake.read().els, fake.title)
    assert uimap.current_screen(found, v) == "main"
    said = uimap_text.log_entry(found, "change the width in the properties", v)
    assert "File menu" in said and "Properties..." in said and "shortcut ctrl+e" in said
    once, _ = _explore(paint_like(), passes=1)
    assert all(x["status"] == "unverified" for x in once["links"]) and uimap_text.log_entry(once, "change the width in the properties", v) == ""


def test_an_authors_draft_is_confirmed_or_refuted():
    draft = {"app": "fake", "seen_version": "1", "screens": {
        "main": {"mark": ["menu File", "button Brushes", "menu Imaginary"]},
        "canvas": {"mark": ["window Properties", "field Width"]},
        "saving": {"mark": ["window Save as", "field File name"]},
        "lost": {"mark": ["window Lost", "field Lost"]}},
        "links": [
            {"from": "main", "how": ["menu File", "item Properties..."], "to": "canvas", "key": "ctrl+x"},
            {"from": "main", "how": ["menu File", "item Save as"], "to": "saving"},
            {"from": "main", "how": ["menu File", "item Magic wand"], "to": "lost"},
            {"from": "main", "how": ["menu Imaginary"], "to": "lost"},
            {"from": "main", "how": ["menu Archivo"], "names": {"es": ["Archivo"]}, "to": "lost"}],
        "facts": [{"text": "The canvas size is set in Properties.", "check": {"screen": "canvas", "see": ["Width", "Height"]}},
                  {"text": "Colour depth is set there too.", "check": {"screen": "canvas", "see": "Rainbow"}}, {"text": "Nobody can check this one."}],
        "programs": {"peek": {"lines": ["press ctrl+e", "press escape"], "after": {"screen": "main"}, "needs": {"screen": "main"}, "changes": "none"}},
        "recipes": [{"goal": "Do a thing", "steps": [{"do": "a", "check": "b"}]}]}
    found, report = _explore(paint_like(), draft=draft)
    assert [x["status"] for x in found["links"][:5]] == ["verified", "seen", "refuted", "unverified", "unverified"]
    link = found["links"][0]
    assert link["key"] == "ctrl+e" and link["key_ok"] and link["langs"] == ["en"]  # the app's own word wins over the draft's
    assert found["screens"]["canvas"]["status"] == "verified" and {"kind": "field", "id": "WidthBox", "names": {"en": "Width"}} in found["screens"]["canvas"]["mark"]
    assert "menu Imaginary" not in found["screens"]["main"]["mark"] and found["screens"]["lost"]["status"] == "unverified"
    assert [f["status"] for f in found["facts"]] == ["verified", "refuted", "unverified"]
    assert found["programs"]["peek"]["status"] == "unverified" and found["recipes"][0]["status"] == "unverified"
    assert uimap.problems(found)[0] == [] and report["draft"]["links"] == {"verified": 1, "seen": 1, "refuted": 1, "unverified": 2}
    v = uimap.seen(Fake(paint_like()).read().els, "Untitled - Fake")
    assert "The canvas size is set in Properties" in uimap_text.log_entry(found, "make the canvas larger", v)


@pytest.mark.parametrize("name, opens", [("Über...", True), ("Über Paint...", True), ("Übertragen...", False), ("Übergeben...", False), ("Überprüfen...", False)])
def test_german_about_is_a_word_of_its_own(name, opens):
    from freefall.live.uimap_rules import El, Where, may_open

    assert bool(may_open(El(1, "menuitem", name, parent="menu", patterns=frozenset({"invoke"})), Where(lang="de"))) is opens
