"""Per-run bridge from the streaming planner to an acknowledging client."""

import asyncio
import re
import time
import base64
import math
import os
import uuid
from contextlib import suppress
from io import BytesIO

from PIL import Image
from .. import draw
from ..act.quartz import DryRunBackend
from ..act.events import sync_held
from ..act.executor import Executor, ExecResult
from ..brain.loop import STOPPED_BEFORE_SEND, Brain
from ..clock import ActionTiming
from ..commands import COORD_VERBS, ELEMENT_REF_VERBS, GUIDE_VERBS, MUTATING, Command, describe_command, element_describe, element_dialog, element_name, element_names, parse_line
from ..decide.words import SAYS_UNSAVED, UNSAVED as WORDS_UNSAVED
from ..elements import _clean_text
from ..platforms import resolve_platform
from ..act.keys import normalize_key
from ..config import asks_first
from ..safety.gate import (
    CLOSE_REASON, MODIFIER_KEYS, SYSTEM_REASON, SafetyGate, Verdict, _strong_categories, _unside, always_ask_target, presses_return,
)
from ..tasks.routines import Recording
from . import session_ok


def target(cmd, frame):
    if cmd.verb in ELEMENT_REF_VERBS:
        el = cmd.args["element"]
        return dict(x=el["x"] + el["w"] // 2, y=el["y"] + el["h"] // 2, display=frame.meta.get("display", 0))
    if cmd.verb not in COORD_VERBS:
        return None
    a = cmd.args
    return dict(
        x=a.get("x", a.get("x1")),
        y=a.get("y", a.get("y1")),
        display=frame.meta.get("display", 0),
    )


CLIPBOARD_NOTICE = "I copied a picture to your clipboard. It replaced what you had copied before."

# Windows Drive types one character per SendInput call with a 15 ms pause
# (keys.rs TYPE_GAP_MS, public #939, #1129): 1,000 characters take about 15 s,
# inside the 30 s the brain waits for a command. A longer line is refused here
# before it gets a command id, and the model is told to split it.
WINDOWS_DRIVE_TYPE_CHARS = 1_000


def type_too_long(cmd: Command, mode: str, platform: str | None) -> str | None:
    """The refusal for a Windows Drive `type` line over
    WINDOWS_DRIVE_TYPE_CHARS characters, else None."""
    if cmd.verb != "type" or mode != "drive" or resolve_platform(platform) != "windows":
        return None
    n = len(cmd.args.get("text", ""))
    if n <= WINDOWS_DRIVE_TYPE_CHARS:
        return None
    return (
        f"type of {n} characters refused: Windows Drive types at most {WINDOWS_DRIVE_TYPE_CHARS} "
        f"characters in one type line. Nothing was typed. Split the text into type lines of at most "
        f"{WINDOWS_DRIVE_TYPE_CHARS} characters each."
    )


def crop_png(frame, a):
    """`copy X Y W H`: that region of `frame` as a base64 PNG with its size,
    clipped to the frame, or None when nothing of it is inside."""
    try:
        img = Image.open(BytesIO(frame.jpeg))
        box = (max(0, a["x"]), max(0, a["y"]), min(img.width, a["x"] + a["w"]), min(img.height, a["y"] + a["h"]))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        crop = img.crop(box).convert("RGB")
        buf = BytesIO()
        crop.save(buf, "PNG")
    except Exception:
        return None
    return dict(png=base64.b64encode(buf.getvalue()).decode("ascii"), width=crop.width, height=crop.height)


# Coordinate lines that post no input and read the turn's own frame (the
# brain crops inspect's zoom from it before the client runs the line): a
# screen that changed since cannot make them act on the wrong thing.
READS_ITS_FRAME = frozenset({"inspect"})


def stale(cmd, frame, latest, now):
    if cmd.verb in ELEMENT_REF_VERBS:
        return False  # the client re-reads the element itself before acting
    if cmd.verb in READS_ITS_FRAME:
        return False  # posts no input; its zoom comes from the turn's own frame (public #938)
    point = target(cmd, frame)
    if not point or latest is frame or now - frame.t <= 1.5:
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if frame.jpeg == latest.jpeg:
        return False
    x, y = point["x"], point["y"]
    u, v = cmd.args.get("x2", x), cmd.args.get("y2", y)
    box = (min(x, u) - 8, min(y, v) - 8, max(x, u) + 9, max(y, v) + 9)

    def pixels(f):
        with Image.open(BytesIO(f.jpeg)) as im:
            return im.crop(box).tobytes()

    return pixels(frame) != pixels(latest)


def _reported_name(name: str) -> str:
    """A client's held-key name as the gate names it: mouse_left -> mouse,
    ctrl -> control, alt -> option, win -> cmd, rightctrl -> control. A name
    normalize_key does not know stays as sent, lowercased."""
    k = name.strip().lower()
    if k.startswith("mouse"):
        return "mouse"
    return _unside(normalize_key(k) or k)



# A spreadsheet window: Google Sheets in a browser (English or Spanish) or Excel.
# Fields where Enter only takes the value or searches: dates, places, find and replace, page or zoom boxes.
# Whole names only (2026-12-22: "press enter" in a flight's return date asked the user).
HARMLESS_FIELD = re.compile(
    r'the focused element is (?:field|combobox|text field) "(?:'
    r"(?:departure|return|start|end|check[- ]?in|check[- ]?out|arrival)(?: date)?|dates?|from date|to date|where (?:from|to)|"
    r"(?:from|to) where|origin|destination|find|find in page|find what|replace|replace with|filter|go to page|page number|"
    r"zoom|width|height|labels?|tags?|category|priority|sort(?: by)?|order by|etiquetas?|categor[ií]a|prioridad|ordenar por|salida|vuelta|ida|regreso|llegada|entrada|"
    r"fecha(?: de (?:ida|vuelta|salida|entrada|llegada|regreso|inicio|fin))?|desde|origen|destino|a? ?de d[oó]nde|"
    r"find on page|find in (?:document|file|selection)|search|rename|new name|cambiar (?:el )?nombre|umbenennen|renommer|renomear|"
    r"buscar|reemplazar|sustituir|filtrar|anchura|ancho|altura|alto"
    r')\??", where Return may send', re.I)
# A link, row or line of text that is the NAME of a thing, not a command: a search result "How to delete a page in
# Word", a card "Fix login page", a mail "Payment request CS-21" (2026-12-22: opening those asked the user).
# Buttons and menu items are never read this way.
_NAMED = re.compile(r'target is (?:link|text|heading|listitem|treeitem|dataitem|row|cell) "(.+)"', re.S)
_NOUNS = re.compile(r"\b(?:log-?in|password|passcode|credentials?|payments?|submissions?|format|transfer|repl(?:y|ies)|purchase|post|wires?|"
                    r"pagos?|contrase[nñ]as?|env[ií]os?|compra|paiements?|achat|connexion|zahlung(?:en)?|passwort|anmeldung|kauf|pagamentos?|senhas?)\b", re.I)
_LEAD = re.compile(r"^(?:(?:yes|ok(?:ay)?|no|now|please|just|click|tap|press|here|to|and|or|continue|proceed|i|want|would|like|s[ií]|haga|haz|clic|aqu[ií]|para|ja|oui|jetzt|hier)\b[\s,.:!]*)+", re.I)
_OWN = re.compile(r"\b(?:my|your|mine|yours|account|subscription|mi|tu|su|cuenta|suscripci[oó]n|mein\w*|dein\w*|ihr\w*|konto|abo|mon|ma|mes|votre|vos|compte|minha|meu|sua|seu|conta|min|mitt|mina|din|ditt|dina|mit|mine|dit|dine|kontot|kontoen|prenumeration\w*|abonnement\w*|tilini|tilisi|tili|konts?|paskyr\w*|mijn|jouw|uw|mio|mia|tuo|tua|suo|moje|moj\w?|twoje|můj|moje|tvůj|váš|môj|tvoj|račun\w*|nalog\w*|ú[čc]\w?t|моят|твоя|профил\w*|акаунт\w*|contul|meu|tău|fiók\w*|λογαριασμ\w*|hesab\w*|мій|твій|обліков\w*|akun\w*|saya|anda|tài khoản|của (?:tôi|bạn))\b", re.I)


# A tick box that is about being written to ("Send me job news by e-mail", 2026-12-22): ticking it sends nothing.
_NEWS_BOX = re.compile(r'target is (?:checkbox|switch) "(?:(?:yes|please|s[ií]|por favor)[,\s]+)?(?:(?:send|e-?mail|mail|text|call|notify|remind|tell) me|(?:i want|i would like) to (?:receive|get)|'
                       r"env[ií]adme|enviarme|env[ií]ame|quiero recibir|av[ií]same|envoyez-moi|je souhaite recevoir|senden sie mir|ich m[oö]chte .{0,40}erhalten|quero receber|(?:skicka|mejla|meddela) mig|jag vill (?:ha|få)|send meg|jeg vil (?:gerne |gjerne )?(?:have|ha|modtage|motta|få)|stuur mij|ik wil|inviami|voglio ricevere)\b.*\"", re.I | re.S)


# "Confirm and pay with Visa", "Make payment with saved card": a deed with money or a sign-in, whatever the rest of the name says.
_DEED = re.compile(r"\b(?:confirm\w*|complete|authori[sz]e|approve|make|finish|finali[sz]e|start|proceed|reset|change|submit|place|accept|agree|pay|buy|send|"
                   r"confirm(?:ar?|e)|completar?|autori[sz]ar?|aprobar?|hacer|finali[sz]ar?|iniciar?|proceder?|restablecer|cambiar|aceptar?|pagar?|comprar?|enviar?|"
                   r"confirme[rz]|autoriser|effectuer|terminer|accepter|payer|acheter|envoyer|best[aä]tigen|abschlie(?:ß|ss)en|autorisieren|t[aä]tigen|zahlen|bezahlen|kaufen|"
                   r"zur[uü]cksetzen|senden|efetuar|concluir|aceitar)\b", re.I)
_MONEY = re.compile(r"\b(?:payments?|purchases?|pay|wires?|transfers?|orders?|passwords?|passcode|credentials?|pagos?|compras?|pagar|transferencias?|pedidos?|contrase[nñ]as?|"
                    r"paiements?|achats?|payer|virements?|commandes?|zahlung(?:en)?|zahlen|bezahlen|kauf|[uü]berweisung|bestellung|passwort|pagamentos?|senhas?)\b", re.I)


def news_box(name: str) -> bool:
    """A tick box about being written to, and nothing more ("Send me job news and delete my account" is more)."""
    from ..decide.local import risky

    m = _NEWS_BOX.fullmatch(f'target is checkbox "{name}"')
    rest = re.sub(r"^.*?\b(?:(?:send|e-?mail|mail|text|call|notify|remind|tell) me|receive|get|\w*env[ií]\w*|recibir|av[ií]same|envoyez-moi|recevoir|senden sie mir|"
                  r"ich m[oö]chte|receber|(?:skicka|mejla|meddela) mig|jag vill (?:ha|få)|send meg|jeg vil (?:gerne |gjerne )?(?:have|ha|modtage|motta|få)|stuur mij|ik wil|inviami|ricevere)\b", "", name, count=1, flags=re.I | re.S)
    return bool(m) and not risky(re.sub(r"\b(?:e-?mails?|sms|text messages?|messages?|mensajes?|correos?|erhalten)\b", " ", rest, flags=re.I))


def names_a_thing(name: str) -> bool:
    """True for a title that merely holds a risk word. The word at the start or the end ("Delete all 45 messages",
    "Hotel jetzt kostenpflichtig buchen"), a short name, or talk of the user's own account stays a command."""
    from ..decide import words as known
    from ..decide.local import normalize, risky

    words = _LEAD.sub("", name.strip()).split()
    if len(words) >= 4 and (re.match(r"(?:how|why|what|when|where|c[oó]mo|qu[eé]|por|cu[aá]ndo|comment|pourquoi|wie|warum|was|como)\b", words[0], re.I) or known.HOW.match(normalize(words[0]))):
        return not _OWN.search(name)
    plain = normalize(name)
    if (_DEED.search(name) or known.DEEDS.search(plain)) and (_MONEY.search(name) or known.NOUNS.search(plain)):
        return False
    if len(words) < 3 or _OWN.search(name):
        return False
    bare = known.NOUNS.sub(" ", normalize(_NOUNS.sub(" ", " ".join(words))))
    if not risky(bare):
        return not re.match(r"(?:log-?in|transfer|reply|purchase|post|submit|format|compra|env[ií]o)\b", words[0], re.I)
    return len(words) >= 5 and not risky(" ".join(words[:2])) and not risky(" ".join(words[-2:]))


# The whole page or window under a click: what it is called says nothing about the spot that is clicked.
_WHOLE = re.compile(r'target is (?:document|pane|window|group) "(.*)"', re.S)


# "Format" over text is a menu of every editor; over a drive or a card it wipes it.
_DRIVE = re.compile(r"\b(?:disk\w*|diskstation|drive|volume|partition|storage|usb|stick|sd|card|nas|raid|erase|camera|router|recorder|dvr|nvr|quick|low.level|"
                    r"disco|unidad|volumen|partici[oó]n|laufwerk|datentr[aä]ger|disque|lecteur)s?\b|\b[a-z]:", re.I)
_WRITES = ("winword", "excel", "powerpnt", "onenote", "outlook", "soffice", "notepad", "wordpad", "acrobat", "photoshop", "illustrator", "indesign", "obsidian")
_WRITES_ONLINE = re.compile(r"\b(?:google (?:docs|sheets|slides)|word|excel|powerpoint|onenote|notion|canva|figma|documentos de google|hojas de c[aá]lculo de google)\b", re.I)
# What a click on a writing toolbar is after. Nobody wipes a card with "highlight".
_LOOKS = re.compile(r"\b(?:bold|italics?|underline\w*|strike\w*|highlight\w*|cent(?:er|re)\w*|align\w*|justif\w*|indent\w*|bullet\w*|numbered|heading|fonts?|"
                    r"text colou?r|superscript|subscript|negrita|cursiva|subrayad[oa]|centrar|fett|kursiv|gras|italique)\b", re.I)


def formats_text(el: dict, aim: str, program: str, title: str) -> bool:
    """A button or menu "Format" in a program that writes, or on a page where the click was after bold, a list or the like.
    Nothing else about it, its dialog or its window may speak of anything risky or of a drive."""
    from ..decide.local import risky

    names = element_names(el)
    if not any(re.search(r"\bformat\b", n, re.I) for n in names) or element_dialog(el):
        return False
    said = " ".join((*names, title, aim))
    if _DRIVE.search(said) or any(risky(re.sub(r"\bformat\b", " ", n, flags=re.I)) for n in (*names, aim)):
        return False
    return any(p in program for p in _WRITES) or bool(_WRITES_ONLINE.search(title) or _LOOKS.search(aim))


# "PNG picture ... Other format", "Number format": a kind of file or of number, nothing that is wiped (Paint's Save as, 2026-12-23).
_KIND = re.compile(r"\b(?:other|file|picture|image|photo|video|audio|sound|document|text|export|output|number|date|time|page|paper|cell)\s+formats?\b", re.I)


def names_a_format(el: dict, aim: str, title: str) -> bool:
    from ..decide.local import risky

    said = (*element_names(el), element_dialog(el), aim)
    return (any(_KIND.search(t) for t in said) and not any(risky(_KIND.sub(" ", t)) for t in said) and not _DRIVE.search(" ".join((*said, title))))


# These name no thing on the page: they say yes to whatever it asks.
_AGREES = re.compile(r"\b(?:ok|okay|yes|confirm\w*|continue|accept\w*|proceed|agree\w*|allow|submit|apply|finish|done|place|s[ií]|aceptar|continuar|ja|weiter|best[aä]tig\w*|"
                     r"oui|accepter|continuer|sim|aceitar|conferma\w*|bin|trash|paper ?plane|basket|check ?mark|tick)\b", re.I)


def harmless_aim(aim: str) -> bool:
    from ..decide.local import risky

    return bool(aim) and not risky(aim) and not _AGREES.search(aim)


# The button of an app's own "Save your changes?" that throws them away, and the words of a user who wants that.
_DROPS = re.compile(r"(?:do ?n[o'’]?t save|close without saving|discard(?: (?:all )?(?:changes|draft))?|no guardar|descartar(?: (?:los )?cambios)?|"
                    r"nicht speichern|verwerfen|ne pas enregistrer|n[aã]o (?:salvar|guardar)|"
                    rf"{WORDS_UNSAVED.pattern})(?: \(\w\))?", re.I)
_SAID_DROP = re.compile(r"without saving|do ?n[o'’]?t (?:need to )?save|not? sav|discard|throw (?:it|them) away|sin guardar|no (?:lo |la |los )?guard|descart|"
                        r"ohne (?:zu )?speichern|nicht speichern|sans enregistrer|sem (?:salvar|guardar)|"
                        rf"{SAYS_UNSAVED.pattern}", re.I)
# The names of what closes a program, a window or a tab, in a menu or on a button of its own.
_QUITS = re.compile(r"(?:exit|quit(?: [\w .-]{1,30})?|close (?:(?:this |the |all )?(?:window|tab|program|app)s?|all)|cerrar ventana|salir|beenden|fenster schlie(?:ß|ss)en|"
                    r"quitter|fermer la fen[eê]tre|esci|sair|avsluta|st[aä]ng f[oö]nster|avslutt|lukk vindu|afslut|luk vindue)(?:\s*(?:\t|\().*)?", re.I)
_X = re.compile(r"close|cerrar|schlie(?:ß|ss)en|fermer|chiudi|fechar|st[aä]ng|lukk|luk", re.I)
_SIGN_IN = re.compile(r"(?:sign|log)[ -]?in|iniciar sesi[oó]n|anmelden|einloggen|se connecter|entrar|fazer login", re.I)


_ICON_AIM = re.compile(r"\b(?:icon|button|symbol)\b", re.I)


def _risky_aim(name: str) -> bool:
    from ..decide.local import risky

    return risky(name) and not names_a_thing(name)


SPREADSHEET_TITLE = re.compile(r" - (?:Google Sheets|Hojas de c[aá]lculo de Google|Excel)(?:\s|$)")


CONFIRM_S = 60  # how long a question counts down (clients/core/src/safety.rs CONFIRM_LIMIT_S)
CONFIRM_EXTRA_S = 60  # the brain waits this much longer: the countdown stands still while the pointer is on the question


async def ask_user(s, what: str, reason: str = "", risk=None, held: str = "") -> bool:
    """Ask the user on their PC, by click or by voice, and wait. No answer in time is a no."""
    key = uuid.uuid4().hex
    await s.label("Waiting for you")
    # Echo: why it asked, for the step recorder (2026-12-21: a Save-dialog path asked
    # and nothing said why).
    try:
        from ..live import recorder as _rec

        _rec.note_confirm(what, reason, risk)
    except Exception:  # noqa: BLE001 - recording only
        pass
    s.open_confirm = (key, what)  # Echo: a spoken yes/no answers it (live/voice.py)
    try:
        approved = await s.request(
            key,
            "confirm.request",
            CONFIRM_S + CONFIRM_EXTRA_S,
            confirm_id=key,
            cmd_id=getattr(s, "cmd_id", None) or "",
            summary=what + held,
            countdown_s=CONFIRM_S,
        )
    finally:
        s.open_confirm = None
    if approved is None:  # it is over: a click on a question still on the screen would reach nobody
        await s.emit("confirm.voice", confirm_id=key, approved=False)
    await s.label("Working")
    return approved is True


class WireGate(SafetyGate):
    def __init__(self, session, decider):
        self.s = session
        cfg = session.cfg
        live = session.mode != "dry-run"
        super().__init__(
            decider,
            live=live,
            confirm=self.ask,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            # risk_check = "off" only applies to dry runs. In background and
            # drive mode, sends, deletes, purchases, payments and credentials
            # are always risk-checked, whatever the config file says; they ask
            # first unless the user turned confirmations off in the app.
            mode=cfg.risk_check if not live else "mutating",
            confirmations=getattr(session, "confirmations", True),
            platform=getattr(session, "platform", None),
            fast_path=cfg.risk_fast_path,
        )

        # Echo: the client's own word (client.hello), not this host's OS: the
        # Windows-only rules below never apply to a client that did not say so.
        self.echo_windows = getattr(session, "platform", None) == "windows"
        self.held = session.held
        self.line = session.typed_line
        self.never_ask = False  # live/pending.PressLine: a line that would ask does not run

    def text_rules(self, text):
        # Echo (Windows sessions only): it is the user's own PC, so typing a
        # command that deletes, formats or stops things asks the user (Allow /
        # Deny) instead of being refused. Only while confirmations are on:
        # with them off it stays refused, never run unasked. Since 2026-12-17
        # (the user: Echo never refuses, it asks) starting another agent with
        # its checks off asks too.
        v = super().text_rules(text)
        if v is not None and v.action == "deny" and self.echo_windows and self.confirmations:
            if v.reason == "dangerous shell text":
                return Verdict("confirm", "runs a command that can delete files or change the system")
            if v.reason.startswith("starts another Freefall agent"):
                return Verdict("confirm", "starts another agent with its safety checks off")
        return v

    async def assess(self, cmd, frame=None, context="", **kw):
        # Eve's branch: a password is never typed without a yes, also one the
        # user gave in the request ("log in, the password is ...").
        if self.echo_windows and cmd.verb in ("type", "insert"):
            from ..live import secrets

            text = str(cmd.args.get("text", ""))
            names = secrets.PLACEHOLDER.findall(text)
            if names and not secrets.PLACEHOLDER.sub("", text).strip() and all(n in secrets.STORE for n in names):
                self._login_t = time.monotonic()
                return Verdict("confirm", "always asks: credentials: types the password you gave", force=True)
        # ...and then pressing Enter to submit that login, within 30 s, is
        # part of the same request (clicks reach the gate as coordinates, so
        # the planner submits logins with Enter).
        # A batch's lines are checked together, so Enter can be checked before
        # the password line: the time the user gave the password counts too.
        from ..live import secrets as _secrets

        recent = max(getattr(self, "_login_t", -1e9), _secrets.GIVEN_T if _secrets.STORE else -1e9)
        if (self.echo_windows and cmd.verb == "press" and cmd.args.get("keys") == ["return"]
                and time.monotonic() - recent < 120):
            return Verdict("allow", "submits the login the user asked for")
        if self.echo_windows:
            # Echo clicks many things that Windows does not list, found in the
            # picture. Such a click is judged by the name it was written with
            # (`_aimed_at`), not asked about each time.
            kw["blind"] = ""
        v = await super().assess(cmd, frame, context, **kw)
        under, targets = kw.get("under", ""), kw.get("targets", ())
        v = self._relaxed_by_target(cmd, self._aimed_at(cmd, v, under, targets), targets)
        return self._closes_by_click(cmd, self._as_chosen(cmd, self._relaxed_in_editors(cmd, v), under, targets), frame, targets)

    def _closes_by_click(self, cmd, v, frame, targets):
        """Eve's branch: without the user's yes for this session, closing a program asks however it is done: also by its
        own X, or by Exit in a menu. The Close of a banner or a dialog on a page does not."""
        if not self.echo_windows or session_ok.granted() or v is None or v.action != "allow" or cmd.verb not in ("click", "double"):
            return v
        els, aim = self._elements(cmd, targets), getattr(self.s, "aimed_name", "")
        names = [n.replace("&", "").strip() for el in els for n in element_names(el)]
        quits = next((n for n in (*names, aim) if _QUITS.fullmatch(n)), "")
        for el in els:
            corner = frame is not None and el.get("x", 0) + el.get("w", 0) >= frame.width - 6 and el.get("y", 99) <= 6
            if not quits and (el.get("id") == "Close" or corner) and any(_X.fullmatch(n.replace("&", "").strip()) for n in element_names(el)):
                quits = "Close"
        return Verdict("confirm", f"{CLOSE_REASON}: {quits}", v.risk, v.decision_ms, v.backend) if quits else v

    def _leaves_field(self, cmd, targets, app, screen=()):
        """Echo types rows of a table and forms with Tab in between. That asks where the page has a password, card or
        payment on it."""
        why = super()._leaves_field(cmd, targets, app, screen)
        if why and self.echo_windows and not _strong_categories([*screen, *self._elements(cmd, targets)]) & {"credentials", "payment"}:
            return ""
        return why

    def _as_chosen(self, cmd, v, under="", targets=()):
        """Echo (user, 2026-12-23: "closing a tab or an app is not risky at all"): closing, locking and opening a sign-in
        page do not ask unless the menu says so. What is lost for good does: an app's own "Don't save", if the user did not say it."""
        if not self.echo_windows or v is None or v.action == "deny" or asks_first(self.s.cfg) != "risky":
            return v
        if v.force and not v.reason.startswith("always asks: credentials"):
            return v
        names = [n.replace("&", "").strip() for el in self._elements(cmd, targets) for n in element_names(el)]
        if v.action == "allow":
            aim = getattr(self.s, "aimed_name", "") if cmd.verb in ("click", "double") else ""
            drop = next((n for n in (*names, aim) if _DROPS.fullmatch(n)), "")
            if drop and self.confirmations and not _SAID_DROP.search(getattr(getattr(self.s, "live", None), "request_text", "") or ""):
                return Verdict("confirm", f'target is "{drop}"', v.risk, v.decision_ms, v.backend)
            return v
        reason, keys = v.reason or "", self.keys_down(cmd)
        if reason.startswith(CLOSE_REASON):
            # Alt+F4 with nothing open is Windows' own "Shut down".
            # Eve's branch: only with the user's yes for this session (session_ok.py), else it asks each time.
            why = "" if "f4" in keys and self._front_title() == "Program Manager" or not session_ok.granted() else "closes a tab, window or app"
        elif reason.startswith(SYSTEM_REASON):
            why = "locks the PC" if "l" in keys else ""  # Run can start anything
        else:
            said = bool(names) and all(_DROPS.fullmatch(n) for n in names) and _SAID_DROP.search(getattr(getattr(self.s, "live", None), "request_text", "") or "")
            why = "the user said not to save" if said else "opens a sign-in" if cmd.verb in ("click", "move") and " in dialog " not in reason and names and all(_SIGN_IN.fullmatch(n) for n in names) else ""
        if v.force and why != "opens a sign-in":
            return v
        return Verdict("allow", why, v.risk, v.decision_ms, v.backend) if why else v

    def _relaxed_by_target(self, cmd, v, targets):
        """Echo: what the name on the button alone cannot tell. Only here, where all that Windows says about it is known."""
        els = self._elements(cmd, targets)
        if not self.echo_windows or v is None or v.action != "confirm" or len(els) != 1 or cmd.verb not in ("click", "double", "move", "scroll"):
            return v
        el, aim = els[0], getattr(self.s, "aimed_name", "")
        why = f"target is {element_describe(el)}"
        if v.reason != why and not v.reason.startswith(why + " in dialog "):
            return v
        if cmd.verb in ("click", "move") and names_a_format(el, aim, self._front_title()):
            return Verdict("allow", "a kind of file", v.risk, v.decision_ms, v.backend)
        if element_dialog(el):
            return v
        # A page called "Inbox - Post" is no Post button (2026-12-23: opening a mail asked the user and the task ended there).
        # Only when the click was written with a name, and that name is a harmless one.
        if el.get("role") == "document" and harmless_aim(aim):
            return Verdict("allow", "on the page itself, whose title is no button", v.risk, v.decision_ms, v.backend)
        program = str((getattr(self.s, "state", None) or {}).get("front_program") or "").lower()
        if cmd.verb in ("click", "move") and formats_text(el, aim, program, self._front_title()):
            return Verdict("allow", "formats text", v.risk, v.decision_ms, v.backend)
        return v

    def _aimed_at(self, cmd, v, under, targets):
        """Echo: a "Send" that Windows does not list (found in the picture) lies on the page or on nothing, and nothing
        asked: the name the click was written with asks then. Not in editor apps, whose panels are all drawn that way."""
        from ..decide.local import risky
        from ..live.rows import _role, meaningless
        from ..live.strips import deed

        def speaks(e) -> bool:  # "icon", "btn-moon-2" is what the page's code calls it, no name
            said = element_name(e)
            return bool(said) and not meaningless(said, _role(e)) and not all(meaningless(t, _role(e)) for t in said.split())

        name, shows = getattr(self.s, "aimed_name", ""), getattr(self.s, "aimed_shows", "")
        if not self.echo_windows or v is None or v.action != "allow" and not (shows and v.action == "confirm") or cmd.verb not in ("click", "double") or self.mode == "off" or self._front_editor():
            return v
        if shows and (deed(shows) or risky(shows)):  # an icon without a name, or with one that the whole toolbar has: a bin is a "Delete"
            return Verdict("confirm", f'target shows "{shows}"', v.risk, v.decision_ms, v.backend)
        if v.action != "allow":
            return v
        # "Pay now" found in the picture. A click that only opens a sign-in or goes into a field is no deed.
        if not self._elements(cmd, targets) and (why := always_ask_target({"role": "button", "title": name})) and not why.startswith("credentials"):
            return Verdict("confirm", f'always asks: {why.split(":", 1)[0]}: "{name}"', v.risk, v.decision_ms, v.backend, force=True)
        there = self._elements(cmd, targets)
        els = [e for e in there if speaks(e)]  # an icon without a name of its own is not judged by one
        if there and not els and (_ICON_AIM.search(name) or len(name.split()) <= 3) and deed(name):  # also "paper plane" alone
            return Verdict("confirm", f'target is "{name}"', v.risk, v.decision_ms, v.backend)
        if not name or not _risky_aim(name):
            return v
        if (els or under and not there) and not (els and _WHOLE.fullmatch(f"target is {element_describe(els[0])}") or not els and _WHOLE.fullmatch(f"target is {under}")):
            return v  # Windows names what is there: judged by that
        return Verdict("confirm", f'target is "{name}"', v.risk, v.decision_ms, v.backend)

    # Echo: apps where Enter, typing and Ctrl+Alt+S do not send anything.
    # Their fields are invisible to UI Automation (Adobe), so "the focused
    # element is unknown" asked on every Enter and every typed path: 7 of
    # 11 hard-task failures on 2026-12-17. Browsers, mail and chat apps are
    # not here and still ask; a high risk score still asks everywhere.
    EDITOR_APPS = ("photoshop", "premiere", "afterfx", "after effects", "illustrator", "indesign", "audition",
                   "media encoder", "lightroom", "obs", "blender", "code", "explorer", "resolve", "davinci",
                   "mspaint", "paint", "calculator", "settings", "notepad++", "gimp", "krita", "audacity")

    def ordered_verdict(self, cmd, v):
        return self._as_chosen(cmd, self._relaxed_in_editors(cmd, super().ordered_verdict(cmd, v)))

    async def risk(self, cmd, frame, context, under, targets):
        # Echo: in an editor app a click or typed text costs a risk-model call
        # (~0.3 s a line, 2026-12-17) for little: a target named delete, send,
        # pay or credentials still asks by the name floor, and the deny rules
        # still run. Browsers, mail and chat keep the call.
        if self.echo_windows and cmd.verb in ("click", "double", "type", "move", "scroll") and self._front_editor():
            return 0.0, 0.0, "editor app: rules and name floor only"
        return await super().risk(cmd, frame, context, under, targets)

    def _front_editor(self) -> str:
        from ..live.skills import program

        app = program((getattr(self.s, "state", None) or {}).get("front_program"))
        return app if app and any(a in app for a in self.EDITOR_APPS) else ""

    def _relaxed_in_editors(self, cmd, v):
        if not (self.echo_windows and v is not None and v.action == "confirm"):
            return v
        reason = v.reason or ""
        unknown_focus = reason == "the focused element is unknown"
        save_combo = reason.startswith("sends:") and cmd.verb == "press" and set(cmd.args.get("keys") or []) <= {
            "control", "option", "shift", "s", "return"} and "s" in (cmd.args.get("keys") or [])
        if (m := _NAMED.fullmatch(reason)) and cmd.verb not in ("press", "type") and names_a_thing(m[1]):
            return Verdict("allow", "opens an item by its title", v.risk, v.decision_ms, v.backend)
        if cmd.verb == "click" and (m := re.fullmatch(r'target is (?:checkbox|switch) "(.+)"', reason, re.S)) and news_box(m[1]):
            return Verdict("allow", "a tick box about news or messages", v.risk, v.decision_ms, v.backend)
        # A line is judged with the app that was in front when it was planned; Ctrl+W right after `open "Paint"`
        # is Paint's own Resize box.
        if reason == "quits or closes: control+w" and "mspaint" in self._front_editor():
            return Verdict("allow", "Paint: Ctrl+W is Resize", v.risk, v.decision_ms, v.backend)
        if (unknown_focus or save_combo) and (app := self._front_editor()):
            return Verdict("allow", f"{app}: {'saves, sends nothing' if save_combo else 'Enter/typing in an editor'}",
                           v.risk, v.decision_ms, v.backend)
        # Echo: Google Sheets' cell editor is an unnamed box; Return there stores
        # the cell and moves down (real test 2026-12-21: a research table stopped
        # on an empty sheet). Only an unnamed box: a named one (a comment, the
        # Gemini side panel) still asks.
        if (reason in ("the focused element is field, where Return may send", "the focused element is unknown")
                and cmd.verb == "press" and SPREADSHEET_TITLE.search(self._front_title())):
            return Verdict("allow", "Enter in a spreadsheet cell", v.risk, v.decision_ms, v.backend)
        if cmd.verb == "press" and HARMLESS_FIELD.fullmatch(reason) and (
                set(cmd.args.get("keys") or []) <= {"return", "shift"} or self._front_editor()):
            return Verdict("allow", "Enter in a date, place or find field", v.risk, v.decision_ms, v.backend)
        return v

    def in_spreadsheet(self) -> bool:
        return bool(SPREADSHEET_TITLE.search(self._front_title()))

    def _front_title(self) -> str:
        return str((getattr(self.s, "state", None) or {}).get("front_title") or "")

    def needs_risk_check(self, cmd, held=()):
        # Echo (Windows sessions only; the shared gate and its parity fixture
        # are unchanged): opening an app, a folder or a web page sends,
        # deletes and pays nothing by itself, and its decider call cost
        # 0.4-1.5 s a line. The deny rules still run, a mail draft is still
        # checked, and what is done on the page next is checked as usual.
        if (
            self.echo_windows
            and cmd.verb == "open"
            and not str(cmd.args.get("text", "")).strip().lower().startswith("mailto:")
        ):
            return False
        return super().needs_risk_check(cmd, held)

    def reported_held(self) -> set[str]:
        """Keys the client says are down (client.state `held`), named as the
        gate names them (mouse_left is the mouse). The Windows and Linux
        clients send ctrl, alt and win, the gate's rules say control, option
        and cmd, so each name goes through normalize_key and loses its side
        (rightctrl is control). A report the gate cannot read counts as every
        modifier held."""
        names = self.s.state.get("held") or []
        if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
            return set(MODIFIER_KEYS)
        return {_reported_name(k) for k in names}

    # The gate's own held set holds only keys it approved; the client
    # reports what is really down. After a desync (a reconnect with cmd
    # still down, the set cleared on Paused or Listening) either can miss a
    # key, so a key either one holds counts: `press delete` under a reported
    # cmd asks like `press cmd+delete`.
    def held_keys(self, held=()):
        return super().held_keys(set(held) | self.reported_held())

    def mouse_held(self, held=()):
        return super().mouse_held(set(held) | self.reported_held())

    async def ask(self, cmd, verdict):
        s = self.s
        if self.echo_windows and (verdict.reason or "").startswith(CLOSE_REASON) and not verdict.force and asks_first(s.cfg) == "risky":
            # The question for the whole session may still be on the screen: its yes answers this one too.
            if session_ok.is_open() and await session_ok.allowed() and self._front_title() != "Program Manager":
                return True
        # A floor on the target names what the line lands on: `press space
        # (button "Delete selected")`, `press #2 (button "OK" in dialog ...)`.
        target = (
            verdict.reason.removeprefix("target is ")
            if verdict.reason.startswith("target is ")
            else (verdict.reason if verdict.reason.startswith("the focused element") else "")
        )
        what = f"{cmd.raw} ({target})" if target else describe_command(cmd)
        # Credentials, a signature or a payment: say which, it asks even with
        # confirmations off.
        if verdict.force and verdict.reason != target:
            what += f" ({verdict.reason})"
        held = " (held: " + ", ".join(sorted(self.held)) + ")" if self.held else ""
        return await ask_user(s, what, verdict.reason or "", getattr(verdict, "risk", None), held)

    async def finalize(self, cmd, v):
        asks = v.action == "confirm"  # also when confirmations are off
        v = self.ordered_verdict(cmd, v)
        if self.never_ask and (asks or v.action == "confirm"):
            v = Verdict("deny", f"{v.reason} (a repeat never asks)", v.risk, v.decision_ms, v.backend)
        s = self.s
        await s.emit(
            "computer.safety.finished",
            cmd_id=s.cmd_id,
            outcome="block" if v.action == "deny" else v.action,
            risk=v.risk,
            reason=v.reason,
        )
        return await super().finalize(cmd, v)


class DryRunOnly(ValueError):
    """A scripted (fake:) planner asked to act outside dry-run."""

    MESSAGE = (
        "The Demo model is scripted and runs in dry-run only. "
        "Switch to Dry-run, or pick a real model for Background or Drive."
    )

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


# How the apps name each keyed vendor (Settings > Models).
VENDOR_NAMES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "deepseek": "DeepSeek",
    "vercel": "Vercel AI Gateway",
    "typesafe": "Typesafe",
}


class MissingKey(ValueError):
    """The chosen model needs an API key that is not set (code `missing_key`).

    The message leads with "No key for <provider>." so it survives the Mac
    overlay's 40 characters."""

    def __init__(self, vendor: str, env: str, platform: str | None = None):
        """`platform`: the client's, from session.create (the Mac app sends none)."""
        self.vendor, self.env = vendor, env
        name = VENDOR_NAMES.get(vendor, vendor)
        if os.environ.get("FREEFALL_APP_KEYS") is not None:
            # Freefall.app started this brain (cli.APP_KEYS_ENV) and strips
            # inherited keys from it: a variable would never reach it.
            super().__init__(f"No key for {name}. Paste it in Settings > Models.")
        elif platform == "windows":
            # The Windows client has no settings screen. The brain keeps the
            # user's environment, and setx keeps the key for every later start.
            super().__init__(f"No key for {name}. Run setx {env} <your key> in a terminal, then start Freefall again.")
        elif platform == "linux":
            super().__init__(f"No key for {name}. Run export {env}=<your key>, then start Freefall from that terminal.")
        else:
            super().__init__(f"No key for {name}. Add it in Settings > Models, or export {env}=<your key>.")


SCRIPTED_VENDORS = {"fake"}


def scripted(spec: str | None) -> bool:
    """True for providers that replay a fixed script instead of looking at the screen."""
    return (spec or "").partition(":")[0].strip().lower() in SCRIPTED_VENDORS


class WireSink(Executor):
    def __init__(self, session, scripted=False):
        super().__init__(DryRunBackend(), session.clock)
        self.s = session
        # Set when a scripted planner drives this sink: its lines never leave dry-run.
        self.scripted = scripted
        self.clipboard_said = False
        # The brain's stop check (SessionBrain sets it): asked again after the
        # last await before a line is posted.
        self.stopping = lambda: False
        self.releasing = lambda: False
        self.pending_line = None

    async def live_problem(self, cmd):
        if self.pending_line is not None and cmd.verb != "release" and not self.releasing():
            return await self.pending_line.check()
        return None

    async def execute(self, cmd, frame):
        s = self.s
        if self.scripted and not s.scripted_ok(s.mode):
            return ExecResult(cmd, error="dry_run_only")
        if s.mode == "guide" and cmd.verb not in GUIDE_VERBS:
            # The brain refuses these first; this holds even if a caller skips it.
            return ExecResult(cmd, error="guide_mode: Guide never acts")
        if cmd.verb == "say":
            await s.emit("say", text=cmd.args["text"])
        if cmd.verb == "task":
            await s.publish_tasks()
        if s.local:
            if problem := await self.live_problem(cmd):
                return ExecResult(cmd, error=problem)
            s.sent_cmd_id = s.cmd_id  # runs here, in the brain: not withdrawn
            res = await super().execute(cmd, frame)
            if cmd.verb == "scroll" and res.error is None:
                s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            return res
        s.validate_mode(s.mode)
        if stale(cmd, frame, s.ring.newest(), s.clock.now()):
            return ExecResult(cmd, error="stale_target")
        if cmd.verb == "inspect":
            await s.emit("ink.draw", shape="rect", params=cmd.args, color="#4285ff", ttl_ms=1200)
        line = cmd.raw
        if "{{" in line and cmd.verb in ("type", "insert"):
            # Echo: a password the user gave goes in only here, on its way to
            # the client; the gate, the decider and every log saw the placeholder.
            from ..live import secrets

            line, missing = secrets.fill(line)
            if missing:
                return ExecResult(cmd, error=missing)
        item = dict(
            cmd_id=s.cmd_id,
            line=line,
            seq=frame.seq,
            frame_seq=frame.seq,
            mode=s.mode,
        )
        if point := target(cmd, frame):
            item["target"] = point
        if cmd.verb == "copy":
            # The picture is cut from the frame the model looked at, so it is
            # exactly what it asked for and nothing the client did not send.
            image = crop_png(frame, cmd.args)
            if image is None:
                return ExecResult(cmd, error="bad_command: nothing to copy in that region")
            item["image"] = image
        if cmd.verb in ELEMENT_REF_VERBS:
            if cmd.args.get("table") is None:
                return ExecResult(cmd, error="no element table")
            # The client resolves #N in this table and re-reads the element.
            item["element"] = dict(table=cmd.args["table"], n=cmd.args["el"])
            if cmd.args.get("ax_only"):
                # The line took the gate's fast path: no click or keys at the
                # element's centre if AX focus fails (ax_focus_failed).
                item["ax_only"] = True
        if cmd.args.get("confirmed"):
            # The user said yes to this line: the client types into a
            # password field only then.
            item["confirmed"] = True
        if cmd.verb == "type" and getattr(self.pending_line, "go_on", False):
            item["go_on"] = True  # the rest of a line that the user cut short
        if cmd.verb == "open" and getattr(self.pending_line, "new_window", False):
            item["new_window"] = True
        decided = s.clock.now()
        await s.label("Working")
        if problem := await self.live_problem(cmd):
            return ExecResult(cmd, error=problem)
        if self.pending_line is not None and cmd.verb not in ("release", "open") and not self.releasing():
            if self.pending_line.window:
                item["window"] = self.pending_line.window
                if self.pending_line.targets:
                    # Windows compares the current owner at the endpoint with
                    # the original capture, even if a newer frame passed the gate.
                    item["frame_seq"] = self.pending_line.targets[0][0].frame_seq
        if self.stopping():
            # A stop or interrupt landed while the label went out: post nothing.
            return ExecResult(cmd, error=STOPPED_BEFORE_SEND)
        if cmd.verb != "release" and not self.releasing() and s.frame_hold(frame) is not None:
            # A hold can arrive during the gate, confirmation or label. Even
            # after recovery this line still belongs to its pre-hold frame.
            return ExecResult(cmd, error=s.held_message())
        s.sent_cmd_id = s.cmd_id
        reply = await s.request(s.cmd_id, "computer.commands", 30, cmds=[item])
        if not reply or reply.get("ok") is not True:
            return ExecResult(cmd, error=(reply or {}).get("error") or "no acknowledgement")
        if cmd.verb in MUTATING:
            acked = s.clock.now()
            s.acted.append((acked, cmd.verb, cmd.raw))
            s.action_times.append(
                dict(
                    line=cmd.raw,
                    frame_t=frame.t,
                    decided_t=decided,
                    posted_t=client_to_session(reply.get("at"), s.ring.newest()),
                    acked_t=acked,
                )
            )
        if cmd.verb == "copy" and s.mode != "dry-run" and not self.clipboard_said:
            # The picture replaced whatever the user had copied: say so, once per task.
            self.clipboard_said = True
            await s.emit("say", text=CLIPBOARD_NOTICE)
        if cmd.verb == "scroll":  # "again" / "a little more" repeat it (instant.py)
            s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
        at = reply.get("at")
        client_t = (
            float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at) else None
        )
        result = ExecResult(cmd, posted_t=s.clock.now(), posted_client_t=client_t)
        observed = reply.get("observed")
        if cmd.verb == "open" and isinstance(observed, dict) and observed.get("open") in OPEN_KINDS:
            result.opened_kind = observed["open"]
        if cmd.verb == "open" and s.mode == "drive" and isinstance(observed, dict):
            display = observed.get("opened_app")
            if isinstance(display, str) and display.isprintable() and len(display) <= 256:
                result.opened_app = display
        if cmd.verb == "open" and isinstance(observed, dict):
            said = observed.get("note")
            if isinstance(said, str) and said.isprintable() and len(said) <= 120 and not set(said) & set('"()'):
                result.note = said
        return result


# Client refusals the planner can work around. Nothing was posted for any of
# them, so another turn is safe. A safety denial, a failed post or anything
# unknown still stops the task, and so does every refusal in Drive mode, where
# the real pointer and keyboard are in play.
# What a client's `observed.open` may say an `open` opened (docs/PROTOCOL.md).
OPEN_KINDS = frozenset({"app", "folder", "url", "draft"})

RECOVERY_HINTS = {
    "no_target_app": 'no app is receiving input yet. Write open "App name" for the app you need, or click '
    "inside one of its windows first; system-wide shortcuts such as Spotlight do not work here.",
    "open_not_found": "no app or folder has that name on this computer. Use the exact app name, or do the job "
    "in an app that is already open.",
    "off_target_app": "this session is limited to one app, so another app or a folder cannot be opened. Do the "
    "task inside the shared app, or tell the user with say what you need them to share.",
    "element_disabled": "that element is disabled right now. Look at the screenshot for what must happen first.",
    "off_target_element": "that element is not in the app you are working in. Use the elements listed this turn.",
    "background_focus": "focusing that element would bring its app to the front, which Background mode never "
    "does. Click it by its position, or type into it with type #N; for a password field, click it, then type "
    '(type "text", not type #N); if it really needs focus, say so with say and ask the user to switch to Drive '
    "mode.",
    # Echo (Windows): background keys are posted window messages, which carry
    # no modifier state, so the client refuses ctrl/alt/shift/win combinations.
    "background_shortcut": "key combinations with ctrl, alt, shift or win do not reach a window in Background "
    "mode on Windows. Use single keys (end, home, arrows, return, tab), click where the text cursor should go, "
    "or type into an element with type #N; if the task really needs the shortcut, say so with say and ask the "
    "user to switch to Drive mode.",
    # Echo (Windows): the point is not inside any window of the shared app.
    "off_target_window": "that point is not inside the shared app's window. Click inside the app's window as it "
    "appears in the screenshot, or use the listed elements.",
}
MAX_RECOVERIES = 2  # refusals in a row before the task stops
FOCUS_REPORT_LAG_S = 1.2  # a client.state this long after a focus move reflects it


def _cmd_serial(cmd_id) -> int:
    """c_000000000012 -> 12; 0 for anything else (no command run yet)."""
    if isinstance(cmd_id, str) and cmd_id.startswith("c_") and cmd_id[2:].isdigit() and len(cmd_id) <= 24:
        return int(cmd_id[2:])
    return 0


# Echo: refusals that never touch the pointer or keyboard, so another turn is
# safe in Drive mode too. A local planner wrote `open "<a window title>"` and
# the whole task stopped on it (measured with Qwen3.5-9B).
DRIVE_RECOVERABLE = frozenset({"open_not_found"})


def recoverable(error, mode):
    """The planner hint for a client refusal it may recover from, else None."""
    if not isinstance(error, str):
        return None
    code = error.split(":")[0].strip()
    if mode not in ("background", "dry-run") and not (mode == "drive" and code in DRIVE_RECOVERABLE):
        return None
    return RECOVERY_HINTS.get(code)


def client_to_session(at, frame):
    """A client-clock time on the session clock, offset by the newest frame
    (its client timestamp vs when it reached the brain; on loopback the
    upload time, a few ms, is the error). None without both."""
    client_ts = frame.meta.get("client_ts") if frame is not None else None
    if not isinstance(at, (int, float)) or not isinstance(client_ts, (int, float)):
        return None
    return at + (frame.t - client_ts)


class SessionBrain(Brain):
    recording: Recording | None = None
    _recoveries = 0
    stops_on_refused_line = False  # _dispatch below stops or recovers on each line
    # Echo: the client reports focus after each line (FOCUS_REPORT_LAG_S
    # after a focus move at the latest): wait a little longer than that.
    FOCUS_WAIT_S = FOCUS_REPORT_LAG_S + 0.8

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if isinstance(self.executor, WireSink):
            self.executor.stopping = self._stopping
            self.executor.releasing = lambda: self._releasing

    SETTLED_WAIT_S = 2.0  # the client marks a frame settled 1.5 s after a batch at the latest

    def _sends_settled(self):
        """The client said (capability `settled`) that it marks frames at rest."""
        return "settled" in getattr(self.executor.s, "capabilities", ())

    def _settled_after_last_action(self):
        t = self._last_dispatch_t
        return self.ring.latest(16) and next(
            (f for f in self.ring.latest(16) if f.meta.get("settled") is True and t is not None and f.t >= t), None
        )

    async def _before_next_turn(self):
        # Echo (Windows): the client watches the screen after each batch and
        # marks the frame that shows it at rest. The done check and the next
        # turn read that frame, not one from mid-redraw, with no fixed wait.
        if not self._sends_settled() or self.cfg.dry_run or self._last_dispatch_t is None:
            return
        start = self.clock.now()
        t = self._last_dispatch_t
        f = await self.ring.wait_for(lambda f: f.meta.get("settled") is True and f.t >= t, self.SETTLED_WAIT_S)
        self._log("settled", ms=round((self.clock.now() - start) * 1000), seen=f is not None)

    def _response_timeout(self):
        # Echo: once the client said the screen is at rest after the last
        # action, a frame that changed after it is already in the ring or
        # will never come: no reason to wait the full timeout for it.
        if self._sends_settled() and self._settled_after_last_action():
            return 0.05
        return super()._response_timeout()

    def frontmost_app(self):
        """The client's last report (client.state); None in Private mode when
        another app is in front, or before the first report."""
        name = self.executor.s.state.get("frontmost_app")
        return name if isinstance(name, str) else None

    def notes_app(self):
        """The target app when the session has one (input goes only there),
        else the app the client reports in front."""
        return self.executor.s.target_app or self.frontmost_app()

    def clicks_keep_app(self):
        """Keys go to the target's process whatever a click hits: Background
        mode with a target app, or Private capture (Drive posts keys to the
        target's pid there). In Drive with Screen capture, or without a
        target, keys follow the app in front or the app last pointed at, and a
        click on a covered part of a window moves them."""
        s = self.executor.s
        return bool(s.target_app) and (s.mode == "background" or bool(s.private_capture))

    async def front_bundle(self):
        """The bundle id the client reports for the app input goes to
        (client.state `frontmost_bundle`: in Private mode the target's, only
        while it is in front). Trusted only from a report whose focus was read
        after the last command this session sent finished (`after_cmd` is that
        command): an older one may name Notes while a scroll since sent keys
        to Slack (a move or scroll does not mark focus as moved). No report
        that fresh: None, and Return asks."""
        s = self.executor.s
        bundle = s.state.get("frontmost_bundle")
        program = s.state.get("front_program")
        if bundle is None and getattr(s, "platform", None) == "windows" and isinstance(program, str) and program:
            # Echo: the Windows client names the foreground window's
            # executable (from the OS, in the same report as its focus).
            bundle = "win:" + program.lower()
        if not isinstance(bundle, str) or len(bundle) > 255 or self.client_focus() is None:
            return None
        focus = s.state.get("ax_focus")
        if not isinstance(focus, dict) or _cmd_serial(focus.get("after_cmd")) != s.serial:
            return None
        return bundle

    def _note_focus_moved(self):
        # Kept on the session, not this brain: each task (and each Insert)
        # gets a new brain, and the client's report may predate any of them.
        super()._note_focus_moved()
        s = self.executor.s
        s.focus_moved_t = self._focus_moved_t
        s.focus_moved_serial = s.serial

    def _focus_wait_s(self):
        # Only for a client that reports focus at all (the Windows client
        # does); without reports there is nothing to wait for.
        return self.FOCUS_WAIT_S if getattr(self.executor.s, "focus_reported", False) else 0.0

    def _focus_debug(self, plan):
        # Echo: when and for which line the client last reported focus, for
        # the local run log (role only, never the element's name).
        s = self.executor.s
        f = s.state.get("ax_focus")
        f = f if isinstance(f, dict) else {}
        now = time.monotonic()
        return (
            super()._focus_debug(plan)
            + f" role={f.get('role')} after={f.get('after_cmd')} moved_serial={getattr(s, 'focus_moved_serial', 0)}"
            + f" state_age={now - getattr(s, 'state_t', 0.0):.2f} since_move={now - getattr(s, 'focus_moved_t', 0.0):.2f}"
        )

    def client_focus(self):
        """The focused element of the target app (the frontmost app without
        one) from the client's last client.state `ax_focus`: {role, title,
        context?}, where context is the title and text of the dialog around
        it. Untrusted app text, read only by the safety gate.

        None when the report may predate the last line that moved focus.
        `after_cmd` names the last command the client had run when it started
        reading focus; a focus-moving line with a later id makes the report
        stale however recently it arrived (a slow read reports old focus).
        A report without `after_cmd` counts only before any line moved focus.
        Also, a report counts only once it arrived FOCUS_REPORT_LAG_S after
        that line ran, unless (Echo) the client read it once the app had
        handled the input (`settled`): then it counts at once."""
        s = self.executor.s
        f = s.state.get("ax_focus")
        if not isinstance(f, dict):
            return None
        settled = f.get("settled") is True
        if not settled and getattr(s, "state_t", 0.0) < getattr(s, "focus_moved_t", 0.0) + FOCUS_REPORT_LAG_S:
            return None
        after = _cmd_serial(f.get("after_cmd"))
        if after < getattr(s, "focus_moved_serial", 0) or after > s.serial:
            # Older than the last focus move, or naming a command this
            # session never sent (c_999999999999): not a report to trust.
            return None
        role, title, context = (_clean_text(f.get(k)) for k in ("role", "title", "context"))
        if not role:
            return None
        el = {"role": role[:64]}
        if title:
            el["title"] = title
        if context:
            el["dialog"] = context
        if f.get("page") is True:  # Echo: a page to write on, told by its kind and not by its name
            el["page"] = True
        return el

    async def _dispatch(self, cmd, timing, frame, assessment=None, plan=None):
        prev, self._echo_prev_verb = getattr(self, "_echo_prev_verb", None), cmd.verb
        if cmd.verb == "wait" and prev == "open" and getattr(self.gate, "echo_windows", False):
            # Echo (Windows): open already waited until the app was in front;
            # a wait the planner added after it only costs time.
            if assessment is not None:
                assessment.cancel()
            timing.dispatched_t = self.clock.now()
            timing.extra["verdict"] = "allow"
            timing.extra["wait_skipped"] = True
            self.confirmed.append(f"{cmd.as_written} (skipped: open already waited for the app)")
            self._log("wait_skipped", line=cmd.raw)
            self._finish_timing(timing)
            return
        if cmd.verb == "point" or self.refuses(cmd):
            # Not sent to the client: the pointer lane returns lines, and each
            # one comes back through this method (cmd id, gate, client ack).
            # Guide mode refuses acting lines before they get a command id.
            return await Brain._dispatch(self, cmd, timing, frame, assessment, plan)
        s = self.executor.s
        if (self.interrupted.is_set() or self.killswitch.stopped) and not self._releasing:
            self._not_run(cmd)
            if assessment:
                assessment.cancel()
            return
        if self.refuses_draw(cmd, timing, assessment):
            return  # over a limit or not drawable on this client: no command id, the run goes on
        if self.skips_past_stroke_limit(cmd, timing, assessment):
            return  # past this turn's mouse-drawing limit: no command id, the run goes on next turn
        if self.refuses_long_type(cmd, timing, assessment):
            return  # too long for Windows Drive: no command id, the model splits it next turn
        if not s.local:
            sync_held(self.executor.held, s.state.get("held", []))
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        # Where the line will act, so the overlay can fly there while the gate
        # decides (feedback only: nothing is posted before the gate allows it,
        # and a denied or stopped line never reaches the client).
        preview = target(cmd, frame) if cmd.verb in MUTATING and cmd.verb != "copy" and s.mode != "guide" else None
        cmd_id = s.cmd_id
        if preview:
            await s.emit("computer.safety.started", cmd_id=cmd_id, target=preview, frame_seq=frame.seq)
        else:
            await s.emit("computer.safety.started", cmd_id=cmd_id)
        try:
            await super()._dispatch(cmd, timing, frame, assessment, plan)
        finally:
            if preview and s.sent_cmd_id != cmd_id:
                # It showed where it would act but never went out (blocked,
                # declined, stale target, repeat guard, stopped): the client
                # takes the overlay back instead of leaving it on that target.
                with suppress(Exception):
                    await s.emit("computer.safety.finished", cmd_id=cmd_id, withdrawn=True)
        timing.extra["cmd_id"] = s.cmd_id
        await self.report(timing)
        if timing.extra.get("repeat_skipped") or timing.extra.get("skipped"):
            # The repeat guard skipped it, or a stop landed while it was gated
            # and it was never sent: the stop or interrupt already in force
            # decides what happens next.
            return
        error = timing.extra.get("error")
        if error and (cmd.verb in draw.ALL_DRAW_VERBS or cmd.verb in READS_ITS_FRAME):
            # A drawing the client could not show (over a password field, too
            # many on screen, drawing paused), or an inspect the client failed:
            # the model gets the feedback line, nothing was acted on, the run
            # goes on. Interrupting here dropped the turn's `done` (public #938).
            return
        if error or timing.extra.get("verdict") == "deny":
            self._done_summary = None
            # A previous click may have succeeded. Its screen cannot verify the refused step.
            self._refused_turn = True
            self.interrupt("command rejected")
            if str(error).split(":")[0] == "stale_target":  # Echo: also "stale_target: typed 2 of 14 characters, ..."
                if not await s.ring.wait_for(lambda f: f.seq > frame.seq, 5):
                    self.killswitch.trigger("no fresh frame")
            elif (hint := recoverable(error, s.mode)) and self._recoveries < MAX_RECOVERIES:
                # The client refused the line and posted nothing: tell the
                # planner why and let it try another way on the next turn.
                self._recoveries += 1
                self.feedback.append(f"{cmd.raw} did not run ({error.split(':')[0]}): {hint}")
            else:
                self.killswitch.trigger("command failed or denied")
        elif cmd.verb == "note":
            await s.publish_tasks()
        elif cmd.verb in MUTATING:
            self._recoveries = 0
            if self.recording is not None and timing.extra.get("verdict") in ("allow", "confirm"):
                hit = None
                if cmd.verb in COORD_VERBS:
                    x, y = ("x1", "y1") if cmd.verb == "drag" else ("x", "y")
                    hit = self._hit(cmd.args[x], cmd.args[y])
                self.recording.acknowledge(cmd, hit)

    def refuses_long_type(self, cmd, timing, assessment) -> bool:
        """A Windows Drive `type` line over WINDOWS_DRIVE_TYPE_CHARS is refused
        before it gets a command id or reaches the gate. The rest of the turn
        is skipped (a Return after it must not submit half a text) and the
        model is told to split the line; refused too often in a row, the task
        stops, as for a client refusal."""
        s = self.executor.s
        why = type_too_long(cmd, s.mode, s.platform)
        if why is None:
            return False
        self._not_run(cmd)
        if assessment is not None:
            assessment.cancel()
        timing.dispatched_t = self.clock.now()
        timing.extra["verdict"] = "deny"
        timing.extra["type_too_long"] = True
        self.confirmed.append(f"type ({len(cmd.args['text'])} characters) (refused: too long for Windows Drive)")
        self.print(f"  REFUSED type of {len(cmd.args['text'])} characters: over {WINDOWS_DRIVE_TYPE_CHARS}")
        self._log("type_too_long", chars=len(cmd.args["text"]))
        self._finish_timing(timing)
        self._done_summary = None
        self._refused_turn = True
        self.interrupt("command rejected")
        if self._recoveries < MAX_RECOVERIES:
            self._recoveries += 1
            self.feedback.append(why)
        else:
            self.killswitch.trigger("command failed or denied")
        return True

    async def report(self, timing):
        cmd_id = timing.extra.get("cmd_id")
        if cmd_id is None:
            # Refused in the brain before it got a command id (a system
            # shortcut in Background mode, guide mode, a drawing past its
            # limit): the client never ran it, so there is nothing to time.
            # Outside dry-run such a line still gets an app-response watcher,
            # and report_updates used to crash the task here (public #1226).
            return
        c = timing.clocks()
        await self.executor.s.emit(
            "clock.report",
            cmd_id=cmd_id,
            obs=c["observation"],
            net=c["transport"],
            inf=c["inference"],
            line=c["line"],
            disp=c["dispatch"],
            app=c["app_response"],
            fb=c["feedback"],
        )

    async def report_updates(self):
        """Re-send clocks that gained app response or feedback since."""
        for t in self.timings:
            if t.app_response_t is not None and t.extra.get("reported") != (
                t.app_response_t,
                t.feedback_t,
            ):
                await self.report(t)
                t.extra["reported"] = (t.app_response_t, t.feedback_t)

    async def _turn(self, turn):
        result = await super()._turn(turn)
        await self.report_updates()
        return result

    async def run(self, task):
        result = await super().run(task)
        await self.report_updates()
        return result

    async def raw(self, lines):
        frame = self.ring.newest()
        if not frame or not lines:
            raise ValueError("need a frame and at least one command")
        # Only wait for an element table before parsing when a line references
        # an element (#N); non-element keyboard/open lines never use it.
        needs_parse_table = any("#" in line for line in lines)
        table = (
            await self.elements.wait_for(frame.seq, frame.width, frame.height)
            if (self.elements and needs_parse_table)
            else None
        )
        commands = [parse_line(line, width=frame.width, height=frame.height, elements=table) for line in lines]
        if any(not isinstance(c, Command) or "\n" in line or "\r" in line for c, line in zip(commands, lines)):
            raise ValueError("invalid command batch")
        self.executor.pending_line = lines if hasattr(lines, "check") else None
        self.gate.never_ask = getattr(lines, "never_ask", False)
        self.task = "Direct commands"
        # The gate names what a pixel click lands on from this table (a
        # password field, a Pay button), as in a model turn.
        self.table, self._table_for = table, frame.seq
        # Keys an earlier act holds down turn these lines into chords, as in a turn.
        self._planned_held = set(self.gate.held)
        with self.acting():
            try:
                for i, cmd in enumerate(commands, 1):
                    if self.elements and cmd.verb in ("click", "double", "drag", "point_at"):
                        # The gate names what a pixel click lands on from this
                        # table (`_plan`, then the name and dialog floors). A
                        # direct command has no task words for the offline
                        # decider to score, so without it a click on Send ran
                        # as an ordinary click (public #1573). Each line reads
                        # the table for the newest frame: an earlier line of
                        # the batch may have opened a dialog.
                        newest = self.ring.newest() or frame
                        if i == 1 and needs_parse_table and newest.seq == frame.seq:
                            self.table = table
                        else:
                            self.table = await self.elements.wait_for(newest.seq, frame.width, frame.height)
                        self._table_for = newest.seq
                    elif self.elements:
                        self.table = self.elements.for_frame(frame.width, frame.height)
                    # Echo: the app keys go to, read as a planner turn reads
                    # it at its start; later lines keep it (or lose it, see
                    # keeps_app) unless a fresh focus report names one again.
                    fresh = await self.front_bundle()
                    if fresh is None and presses_return(cmd) and self.executor.s.serial:
                        # Before Return only: the client's report after the
                        # previous line may still be on its way (bounded wait).
                        end = time.monotonic() + self._focus_wait_s()
                        while fresh is None and time.monotonic() < end and not self.interrupted.is_set():
                            await asyncio.sleep(0.05)
                            fresh = await self.front_bundle()
                    if i == 1 or fresh is not None:
                        self._plan_app = fresh
                    t = self.clock.now()
                    await self._dispatch(cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame)
                    last = self.timings[-1].extra
                    if self.interrupted.is_set() or last["verdict"] == "deny" and not last.get("soft"):
                        break
            finally:
                # MCP act, Live act and Insert end here, and the caller then goes
                # back to Listening: never leave the mouse button down.
                self.executor.pending_line = None
                await self._let_go_bounded("direct commands ended")
        return self.confirmed

    async def _release_after_stalled_move(self):
        """The move back stalled: send `release mouse` without waiting for
        its acknowledgement. The client runs lines in order, so the button
        goes up after the move, where it went down."""
        s = self.executor.s
        frame = self.ring.newest()
        if s.local or frame is None:
            return
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        item = dict(cmd_id=s.cmd_id, line="release mouse", seq=frame.seq, frame_seq=frame.seq, mode=s.mode)
        await s.emit("computer.commands", cmds=[item])
