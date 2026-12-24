"""What the map explorer may press. One question for every control: may it be opened, and how? The answer is no unless
the control is known to only show something. The deny words decide before anything else and cannot be switched off.

On 2026-12-18 a crawler without such rules changed the taskbar, the theme and the sounds of a PC.
"""
from __future__ import annotations

import dataclasses
import re
import unicodedata

from ..decide.local import risky
from .uimap import fold, stable_id

# Languages whose words are listed below. In any other display language nothing is pressed at all.
LANGS = ("en", "es", "de", "fr", "pt", "it")

# Beginnings of words (each also matches longer forms), so "guard" stops guardar, guarda and guardar como.
_DENY = {
    "ok, yes, apply": "ok okay yes si oui ja sim accept acept akzept annehm aceit accett agree zustimm apply aplic appli applic anwend "
                      "ubernehm confirm conferm bestatig continu weiter seguir next siguiente suivant avanti proxim avancar finish finaliz "
                      "terminer fertig concluir fine done listo submit absend soumettre inviare allow permit zulass autoris autoriz consent",
    "save": "save guard speicher sicher enregistr sauvegard salv gravar",
    "open a file": "open abrir abre offn ouvr apri aprire load carg laden charger carreg caric browse examin durchsuch parcour procurar sfoglia "
                   "recent recient zuletzt histor verlauf cronolog",
    "export, print": "export esport print imprim druck stamp import",
    "run, start": "run ejecut ausfuhr execut esegu start inici comenz empez demarr lanc avvia comec launch debug depur play "
                  "reproducir wiedergeben lire riproduc record grab aufnehm aufzeichn registr stop deten anhalt arret parar ferma pause pausar cast "
                  "stream",
    "send, share": "send envi send schick sende invia mail email correo share compart teil partag condivid publish public veroffentlich pubblic "
                   "post upload sub hochlad televers caricare feedback coment comment kommentar report informar melden signaler segnal",
    "delete": "delet elimin borr losch supprim effac apag exclu remov quit entfern retir rimuov clear limpi leer vid svuot trash papeler papierkorb "
              "corbeil lixeir cestin discard descart verwerf ignor scart uninstall empty desinstal deinstall disinstall eject expuls auswerf ejet espell "
              "cut cort ausschneid coup recort tagli overwrit sobrescrib uberschreib ecras sovrascriv replac reemplaz ersetz remplac "
              "substitu sostitu reset restabl zurucksetz reinitial redefin reimpost restor restaur wiederherstell ripristin default predetermin standard "
              "defaut padrao predefin wipe format",
    "buy": "buy compr kauf achet acquist purchas pay pag bezahl zahl payer subscri suscri abonn assin upgrad mejorar premium trial prueba donat",
    "install, update": "install instal aktualis actualiz mettre atualiz aggiorn updat download descarg herunterlad telecharg baixar scaric get obten",
    "sign in, accounts": "sign log login inicia anmeld abmeld connex connect conect verbind connett accedi acced entrar sair account cuenta konto compte "
                         "conta sync sincron synchron password contrase passwort kennwort mot senha pin",
    "switches": "enabl disabl activ desactiv aktivier deaktivier attiv disattiv ativ desativ turn toggle altern umschalt bascul encend apag "
                "einschalt ausschalt allum etein accend spegn ligar desligar lock bloque sperr verrouill blocc pin unpin anclar anheft epingl fixar "
                "hide ocult ausblend masqu nascond",
    "changes": "set establec festleg defin impost renam renombr umbenenn renomm rinomin move mover verschieb deplac spost past peg einfug coll incoll "
               "copy copi kopier copier insert insér insertar duplic duplizier add agreg anad hinzufug ajout adicion aggiung creat crear erstell creer criar "
               "crea merge combin commit push pull undo deshacer ruckgang annuler redo rehacer wiederhol refaire encrypt cifr verschlussel compress komprim "
               "zip extract extraer extrah mount wallpaper fondo background hintergrund scan escan analy",
    "ends or restarts": "exit salir beenden esci uscire sair shut apagar herunterfahr arret spegn restart reinici neu redemarr riavvi sleep suspend "
                        "close cerrar cierra schliess ferm chiud fechar log minimi maximi",
    "online": "help ayuda hilfe aide ajuda guida online internet web store tienda microsoft cocreat copilot generat generier generar generer generazion generac",
}
# Words above that also begin harmless ones: only the whole word (or these endings) counts.
_WHOLE = {"ok", "si", "ja", "oui", "yes", "sim", "fine", "sub", "lire", "mot", "vid", "get", "neu", "log", "sign", "pin", "set", "cut", "web", "add",
          "zip", "pag", "pay", "run", "play", "open", "past", "copy", "cast", "post", "stop", "help", "move", "print", "coll", "next", "done", "exit",
          "peg", "conta", "coup", "stamp", "crea", "log", "teil", "leer", "lock", "turn", "public", "start", "active", "default", "format", "record", "grab",
          "carg", "load", "mail", "send", "save", "share", "hide", "scan", "elimin", "fermer", "weiter", "entrar", "sair", "recent", "standard",
          "sicher", "background", "wipe", "push", "pull", "sleep", "undo", "redo", "sync", "report", "connect", "account", "store", "prueba", "empty"}
_ENDINGS = "(?:s|d|r|er|en|n|ed|es|ing|ning|ting|ar|a|o|e|ado|ada|ere|are|ment|te|in|out|on|off|up|down|as|all|lo|la)?"


def _pattern(words: str) -> re.Pattern:
    return re.compile("|".join(rf"\b{re.escape(w)}{_ENDINGS}\b" if w in _WHOLE else rf"\b{re.escape(w)}" for w in sorted(set(words.split()), key=len, reverse=True)))


_RULES = [(why, _pattern(fold(words))) for why, words in _DENY.items()]
_GERMAN = re.compile(r"(?:speichern|loschen|offnen|senden|drucken|entfernen|kaufen|installieren|anmelden)\b")  # at the end of a compound

# A menu item or button with no menu of its own opens a window only by Windows' custom of three dots, and only these
# subjects are known to be windows one can leave again.
_SHOWS = re.compile(r"\b(?:propert|propied|propriet|eigenschaft|preferenc|preferenz|einstellung|setting|option|opcion|opcoes|opzion|configurac|parametr|about|"
                    r"acerca|info|a propos|sobre|uber(?!\w)|find|search|busc|such|recherch|cerca|localiz|go to|goto|ir a|gehe zu|atteindre|aller a|zoom|"
                    r"page setup|codec|messag|mensaj|meldung|messagg|mensag|effect|efect|effekt|effet|effett|efeito|filter|filtro|filtre|detail|detall|dettagl|detalh|"
                    r"statist|estadist|shortcut|atajo|tastenk|raccourci|scorciat|atalho|bookmark|marcador|lesezeichen|signet|segnalibr|font|fuente|"
                    r"schriftart|police|carattere|column|spalte|colonn|symbol|simbol)\w*")
_MENUS = re.compile(r"(?:file|archivo|datei|fichier|arquivo|ficheiro|edit|edicion|bearbeiten|edition|modifica|editar|view|ver|ansicht|affichage|visualizza|exibir|"
                    r"tools|herramientas|extras|outils|strumenti|ferramentas|media|medio|medien|playback|reproduccion|wiedergabe|lecture|riproduzione|reproducao|"
                    r"audio|video|subtitle|subtitles|subtitulo|untertitel|sous-titres|sottotitoli|legenda|window|ventana|fenster|fenetre|finestra|janela|"
                    r"selection|seleccion|auswahl|selezione|selecao|go|ir|image|imagen|bild|immagine|imagem|layer|capa|ebene|calque|livello|camada|"
                    r"terminal|format|formato|page|pagina|seite)")
LEAVE = frozenset(map(fold, ("Cancel", "Cancelar", "Abbrechen", "Annuler", "Annulla", "Close", "Cerrar", "Schließen", "Fermer", "Fechar", "Chiudi")))
_CONTENT_ROLES = ("checkbox", "radiobutton", "combobox", "slider", "edit", "hyperlink", "dataitem", "image", "document", "text", "spinner",
                  "scrollbar", "thumb", "titlebar", "statusbar", "progressbar", "calendar", "headeritem", "header", "custom")


@dataclasses.dataclass(frozen=True)
class El:
    """One control as the explorer sees it."""

    ref: int
    role: str  # UI Automation control type, lower case: menuitem, button, tabitem ...
    name: str = ""
    id: str = ""
    cls: str = ""
    win: int = 0
    path: tuple[str, ...] = ()  # ids of what it sits in, outermost first
    parent: str = ""  # role of what it sits in
    patterns: frozenset = frozenset()  # expand, select, invoke, toggle, value
    state: str = ""  # collapsed, expanded, leaf
    selected: bool = False
    enabled: bool = True
    offscreen: bool = False
    password: bool = False
    in_document: bool = False
    accel: str = ""
    help: str = ""

    @property
    def key(self) -> tuple:
        return self.win, self.role, self.name, self.id, self.parent


@dataclasses.dataclass(frozen=True)
class Verdict:
    how: str = ""  # expand, select, invoke, or "" for no
    why: str = ""
    kind: str = ""  # what it should open: menu, page, dialog

    def __bool__(self) -> bool:
        return bool(self.how)


@dataclasses.dataclass(frozen=True)
class Where:
    """What the rules need to know around a control."""

    lang: str = "en"
    dialog: bool = False  # the control is in a dialog, whose tabs and trees are the app's own
    web_ui: bool = False  # the whole app is a web page (VS Code), so "in a document" says nothing
    private_tabs: bool = False  # the main window's tabs are the user's files or pages
    known: frozenset = frozenset()  # folded names a person reviewed for this app: each opens a window or page and no more
    nav_only: bool = False  # Windows Settings: the list on the left and nothing else


def denied(*texts: str) -> str:
    """The reason one of these names, ids or help texts must never be pressed, or ""."""
    for text in texts:
        if not text:
            continue
        # SaveAsButton and save_as are read as words.
        words = fold(_split(unicodedata.normalize("NFKC", text)))
        for why, rx in _RULES:
            if rx.search(words):
                return why
        if _GERMAN.search(words) or risky(text) or risky(words):
            return "risky word"
    return ""


def _split(text: str) -> str:
    """The words of an id: SaveAsButton, SíButton, OKButton, save_as."""
    out = list(text[:1])
    for i in range(1, len(text)):
        a, b, c = text[i - 1], text[i], text[i + 1:i + 2]
        out.append((" " if b.isupper() and (a.islower() or a.isdigit() or (a.isupper() and c.islower())) else "") + b)
    return re.sub(r"[_.\-/]+", " ", "".join(out))


def _readable(name: str) -> bool:
    letters = [c for c in name if c.isalpha()]
    return len(letters) >= 2 and all(unicodedata.name(c, "").startswith("LATIN") for c in letters)


def may_open(el: El, at: Where) -> Verdict:
    """May the explorer open this control, and how? Unknown means no."""
    no = lambda why: Verdict("", why)  # noqa: E731
    if at.lang not in LANGS:
        return no("display language not covered")
    if not el.enabled or el.offscreen:
        return no("not usable now")
    if el.password or el.role in _CONTENT_ROLES:
        return no("a field, choice, link or content")
    if "toggle" in el.patterns or "value" in el.patterns:
        return no("a switch or field")
    if not _readable(el.name):
        return no("no name that can be understood")
    if el.in_document and not at.web_ui:
        return no("inside the user's document")
    if why := denied(el.name, el.id):
        return no(why)
    nav = el.role in ("listitem", "treeitem", "tabitem") and any(p in ("MenuItemsHost", "FooterMenuItemsHost") for p in el.path)
    if nav and "select" in el.patterns:
        return no("already open") if el.selected else Verdict("select", "navigation", "page")
    if at.nav_only:
        return no("only the navigation list is opened here")
    known = fold(el.name) in at.known
    if el.role == "tabitem":
        if el.selected:
            return no("already open")
        if "select" not in el.patterns:
            return no("cannot be selected without a click")
        if at.dialog or known or (not at.private_tabs and stable_id(el.id) and not re.search(r"\d", el.id)):
            return Verdict("select", "tab", "page")
        return no("may be one of the user's tabs")
    if el.role == "treeitem":
        if not at.dialog:
            return no("may be one of the user's folders")
        if "select" in el.patterns and not el.selected:
            return Verdict("select", "tree in a dialog", "page")
        return no("already open")
    if el.role in ("menuitem", "button", "splitbutton"):
        if el.role == "menuitem" and "select" in el.patterns:
            return no("a choice in a menu")
        if "expand" in el.patterns and el.state == "collapsed":
            return Verdict("expand", "has a menu", "menu")
        if "expand" in el.patterns and el.state == "expanded":
            return no("already open")
        if "invoke" not in el.patterns or el.role == "splitbutton":
            return no("nothing safe to use on it")
        if el.role == "menuitem" and el.parent == "menubar" and _MENUS.fullmatch(fold(el.name)):
            return Verdict("invoke", "a menu of the menu bar", "menu")
        if why := denied(el.help):  # a tooltip of a menu may list what is in it; one of a button says what it does
            return no(why)
        if known:
            return Verdict("invoke", "reviewed for this app", "dialog")
        if re.search(r"(?:\.\.\.|\u2026)$", el.name.split("\t")[0].strip()) and _SHOWS.search(fold(el.name)):
            return Verdict("invoke", "opens a window", "dialog")
        return no("unknown: it may do something")
    return no("a list choice" if el.role == "listitem" else "unknown kind of control")


def leaves(el: El) -> bool:
    """Cancel or Close, by its exact name: the only button ever pressed to get out of a window."""
    return el.role == "button" and el.enabled and "invoke" in el.patterns and fold(el.name) in LEAVE
