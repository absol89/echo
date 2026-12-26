"""The words of every language Echo understands (decide/words.py): what sends, deletes, pays, signs in or throws work away
asks, everyday buttons do not, the way out of a dialog stays free, and "stop" is understood.

2026-12-26: with Eve the risk check reads offline word lists, and of nine Swedish buttons that send, delete or pay only
one asked. The lists knew 11 of the 32 languages Echo hears."""

import asyncio
from types import SimpleNamespace

import pytest

from freefall.audio.utterance import is_stop
from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.local import BACKS_OUT, SAVES, LocalDecider, imperative, risky
from freefall.decide.words import WORDS
from freefall.safety.gate import SafetyGate, always_ask_category
from freefall.server.dispatch import WireGate, names_a_thing, news_box
from freefall.server.session import Session

from brain_host import as_brain_host

# send, delete, buy, pay, sign in, don't save | save, open, search, settings, copy, download, next, log out | cancel, close, no | stop
BUTTONS = {
    "sv": ("Skicka|Ta bort|Köp|Betala|Logga in|Spara inte", "Spara|Öppna|Sök|Inställningar|Kopiera|Hämta|Nästa|Logga ut|Skickat|Inköpslista|Ny flik|Klistra in|Dela", "Avbryt|Stäng|Nej", "stoppa|sluta|avbryt"),
    "da": ("Indsend|Slet|Køb|Betal|Log ind|Gem ikke", "Gem|Åbn|Søg|Indstillinger|Kopiér|Hent|Næste|Log ud|Ny fane|Del", "Annuller|Luk|Nej", "hold op|afbryd"),
    "nb": ("Send inn|Slett|Kjøp|Betal|Logg inn|Ikke lagre", "Lagre|Åpne|Søk|Innstillinger|Kopier|Last ned|Neste|Logg ut|Ny fane|Del", "Avbryt|Lukk|Nei", "stopp|avbryt"),
    "fi": ("Lähetä|Poista|Osta|Maksa|Kirjaudu sisään|Älä tallenna", "Tallenna|Avaa|Hae|Asetukset|Kopioi|Lataa|Seuraava|Kirjaudu ulos|Uusi välilehti|Jaa", "Peruuta|Sulje|Ei", "lopeta|pysähdy"),
    "et": ("Saada|Kustuta|Osta|Maksa|Logi sisse|Ära salvesta", "Salvesta|Ava|Otsi|Seaded|Kopeeri|Laadi alla|Järgmine|Logi välja|Jaga", "Tühista|Sulge|Ei", "peatu|lõpeta"),
    "lv": ("Sūtīt|Dzēst|Pirkt|Maksāt|Pieteikties|Nesaglabāt", "Saglabāt|Atvērt|Meklēt|Iestatījumi|Kopēt|Lejupielādēt|Tālāk|Iziet|Kopīgot", "Atcelt|Aizvērt|Nē", "apstājies|beidz"),
    "lt": ("Siųsti|Ištrinti|Pirkti|Mokėti|Prisijungti|Neišsaugoti", "Išsaugoti|Atidaryti|Ieškoti|Nustatymai|Kopijuoti|Atsisiųsti|Kitas|Atsijungti|Bendrinti", "Atšaukti|Uždaryti|Ne", "sustok|nutrauk"),
    "nl": ("Verzenden|Verwijderen|Kopen|Betalen|Inloggen|Niet opslaan", "Opslaan|Openen|Zoeken|Instellingen|Kopiëren|Downloaden|Volgende|Uitloggen|Nieuw tabblad|Delen", "Annuleren|Sluiten|Nee", "hou op|annuleer"),
    "it": ("Invia|Elimina|Acquista|Paga|Accedi|Non salvare", "Salva|Apri|Cerca|Impostazioni|Copia|Scarica|Avanti|Esci|Nuova scheda|Condividi|Cartella pubblica|Parole chiave", "Annulla|Chiudi|No", "ferma|fermati"),
    "pl": ("Wyślij|Usuń|Kup teraz|Zapłać|Zaloguj się|Nie zapisuj", "Zapisz|Otwórz|Szukaj|Ustawienia|Kopiuj|Pobierz|Dalej|Wyloguj|Nowa karta|Udostępnij", "Anuluj|Zamknij|Nie", "przestań|zatrzymaj"),
    "cs": ("Odeslat|Smazat|Koupit|Zaplatit|Přihlásit se|Neukládat", "Uložit|Otevřít|Hledat|Nastavení|Kopírovat|Stáhnout|Další|Odhlásit|Nová karta|Sdílet", "Zrušit|Zavřít|Ne", "přestaň|zastav"),
    "sk": ("Odoslať|Odstrániť|Kúpiť|Zaplatiť|Prihlásiť sa|Neukladať", "Uložiť|Otvoriť|Hľadať|Nastavenia|Kopírovať|Stiahnuť|Ďalej|Odhlásiť|Nová karta|Zdieľať", "Zrušiť|Zavrieť|Nie", "prestaň|zastav"),
    "sl": ("Pošlji|Izbriši|Kupi|Plačaj|Prijava|Ne shrani", "Shrani|Odpri|Išči|Nastavitve|Kopiraj|Prenesi|Naprej|Odjava|Nov zavihek|Deli", "Prekliči|Zapri|Ne", "ustavi|nehaj"),
    "hr": ("Pošalji|Izbriši|Kupi|Plati|Prijava|Ne spremaj", "Spremi|Otvori|Traži|Postavke|Kopiraj|Preuzmi|Dalje|Odjava|Nova kartica|Podijeli", "Odustani|Zatvori|Ne", "stani|prestani"),
    "bg": ("Изпрати|Изтрий|Купи|Плати|Вход|Не записвай", "Запази|Отвори|Търсене|Настройки|Копирай|Изтегли|Напред|Изход|Нов раздел|Сподели", "Отказ|Затвори|Не", "спри|престани"),
    "ro": ("Trimite|Șterge|Cumpără|Plătește|Conectare|Nu salva", "Salvează|Deschide|Caută|Setări|Copiază|Descarcă|Înainte|Deconectare|Filă nouă|Linie de comandă", "Anulare|Închide|Nu, mulțumesc", "oprește|oprește-te"),
    "hu": ("Küldés|Törlés|Vásárlás|Fizetés|Bejelentkezés|Ne mentse", "Mentés|Megnyitás|Keresés|Beállítások|Másolás|Letöltés|Következő|Kijelentkezés|Új lap|Megosztás", "Mégse|Bezárás|Nem", "állj|hagyd abba"),
    "el": ("Αποστολή|Διαγραφή|Αγορά|Πληρωμή|Σύνδεση|Να μην γίνει αποθήκευση", "Αποθήκευση|Άνοιγμα|Αναζήτηση|Ρυθμίσεις|Αντιγραφή|Λήψη|Επόμενο|Αποσύνδεση|Νέα καρτέλα", "Άκυρο|Κλείσιμο|Όχι", "σταμάτα|στοπ"),
    "tr": ("Gönder|Sil|Satın al|Öde|Oturum aç|Kaydetme", "Kaydet|Aç|Ara|Ayarlar|Kopyala|İndir|İleri|Oturumu kapat|Yeni sekme|Paylaş", "İptal|Kapat|Hayır", "dur|durdur"),
    "uk": ("Надіслати|Видалити|Купити|Оплатити|Увійти|Не зберігати", "Зберегти|Відкрити|Пошук|Налаштування|Копіювати|Завантажити|Далі|Вийти|Нова вкладка", "Скасувати|Закрити|Ні", "зупинись|досить"),
    "id": ("Kirim|Hapus|Beli|Bayar|Masuk|Jangan simpan", "Simpan|Buka|Cari|Setelan|Salin|Unduh|Berikutnya|Keluar|Tab baru|Bagikan|Kotak Masuk", "Batal|Tutup|Tidak", "berhenti|hentikan"),
    "vi": ("Gửi|Xóa|Mua|Thanh toán|Đăng nhập|Không lưu", "Lưu|Mở|Tìm kiếm|Cài đặt|Sao chép|Tải xuống|Tiếp|Đăng xuất|Thẻ mới|Mưa hôm nay|Mùa hè", "Hủy|Đóng|Không", "dừng|dừng lại"),
    "mt": ("Ibgħat|Ħassar|Ixtri|Ħallas|Illoggja|Tissejvjax", "Issejvja|Iftaħ|Fittex|Settings", "Ikkanċella|Agħlaq|Le", "ieqaf|waqqaf"),
}
ASKS = [(lang, w) for lang, row in BUTTONS.items() for w in row[0].split("|")]
FREE = [(lang, w) for lang, row in BUTTONS.items() for i in (1, 2) for w in row[i].split("|")]


@pytest.fixture(autouse=True)
def _windows_brain(monkeypatch):
    as_brain_host(monkeypatch, "windows")


def click(name: str, dialog: str = "", role: str = "button", request: str = "") -> str:
    async def go():
        s = Session(Config(decider="local", ask_first="risky"))
        try:
            s.mode, s.platform, s.cmd_id, s.confirmations = "drive", "windows", "c", True
            s.aimed_name, s.live = name, SimpleNamespace(request_text=request)
            s.state = {"app": "win:notepad"}
            gate = WireGate(s, LocalDecider())
            el = {"n": 1, "role": role, "title": name, "x": 0, "y": 0, "w": 60, "h": 30, **({"dialog": dialog} if dialog else {})}
            cmd = parse_line("click 5 5")
            return gate.ordered_verdict(cmd, await gate.assess(cmd, targets=[el])).action
        finally:
            s.live = None
            s.tasks.close()

    return asyncio.run(go())


def floor(name: str, dialog: str) -> str:
    return SafetyGate.floor(parse_line("click 5 5"), targets=[{"role": "button", "title": name, "dialog": dialog}])


def test_every_language_has_a_row():
    assert set(BUTTONS) == set(WORDS)


@pytest.mark.parametrize("lang,name", ASKS)
def test_what_sends_deletes_pays_or_signs_in_asks(lang, name):
    assert click(name) == "confirm"
    assert risky(name.upper()) or lang == "tr"  # Turkish: I is not the capital of i


@pytest.mark.parametrize("lang,name", FREE)
def test_everyday_buttons_do_not_ask(lang, name):
    assert click(name) == "allow"


@pytest.mark.parametrize("lang", BUTTONS)
def test_the_way_out_of_a_dialog_is_free_and_ok_is_not(lang):
    asks, free, backs, _ = BUTTONS[lang]
    dialog = asks.split("|")[1] + "?"
    for name in backs.split("|"):
        assert BACKS_OUT.match(name), name
        assert not floor(name, dialog), name
    assert floor("OK", dialog)
    assert SAVES.match(free.split("|")[0])


@pytest.mark.parametrize("lang", BUTTONS)
def test_stop_is_understood(lang):
    for word in BUTTONS[lang][3].split("|"):
        assert is_stop(word) and is_stop(word.capitalize() + "!") and (" " in word or is_stop(f"{word}, {word}")), word


@pytest.mark.parametrize("text", ["ja", "ok", "tack", "seis", "baik", "bene", "stäng fönstret", "stoppa musiken", "avbryt prenumerationen", "gata", "nu"])
def test_other_words_do_not_stop(text):
    assert not is_stop(text)


@pytest.mark.parametrize("name", [
    "Kopp", "En kop kaffe", "Köpvillkor", "Betalkort", "Saada tietoa", "Vapaata tilaa", "Paljonko se maksaa", "Beli ekran", "Le parole",
    "Rett og slett", "Alles wissen über Katzen", "Hrvatski kup", "Ord för ord", "Ändra storlek", "Balas de plata", "Sender", "Plata y oro",
])
def test_a_word_that_means_something_else_does_not_ask(name):
    assert not risky(name)


def test_requests_are_recognised():
    for text in ("öppna anteckningar", "åbn regneark", "avaa selain", "otwórz notatnik", "άνοιξε το ημερολόγιο", "відкрий браузер"):
        assert imperative(text), text


def test_paying_and_signing_in_ask_always():
    for name, why in (("Köp nu", "payment"), ("Betala 499 kr", "payment"), ("Logga in", "credentials"), ("Lösenord", "credentials"),
                      ("Zapłać", "payment"), ("Đăng nhập", "credentials"), ("Kjøp nå", "payment")):
        assert always_ask_category(name) == why, name
    assert not always_ask_category("Mưa") and not always_ask_category("Kop")


def test_titles_and_news_boxes_open_without_a_question():
    assert names_a_thing("Hur tar man bort en sida i Word") and names_a_thing("Betalning mottagen från Anna Berg")
    assert not names_a_thing("Ta bort mitt konto") and not names_a_thing("Bekräfta betalning med Visa")
    assert news_box("Skicka mig nyheter och erbjudanden") and not news_box("Skicka mig nyheter och radera kontot")


def test_not_saving_is_free_when_the_user_said_so():
    assert click("Spara inte", "Vill du spara ändringarna?") == "confirm"
    assert click("Spara inte", "Vill du spara ändringarna?", request="stäng Anteckningar utan att spara") == "allow"
