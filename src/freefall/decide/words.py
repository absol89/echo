"""What Echo must know in every language it understands: the words on a button (or in a request) that send,
delete, buy, pay or sign in, that throw work away, that only back out of a question, and that tell Echo to stop.

`local.py` and `safety/gate.py` hold the lists for English, Spanish, French, German, Portuguese, Russian, Arabic,
Hindi, Chinese, Japanese and Korean. Speech and Eve know about 22 languages more, and there "Skicka", "Ta bort" and
"Betala" were pressed without a question (2026-12-26). This file holds those, one entry for each language, so that a
person who speaks the language can read and correct it.

How the words are read:
  - whole words only, in the text after `local.normalize` (small letters, composed accents). The accents count:
    Swedish "köp" is buy, Danish "kop" is a cup; Vietnamese "mua" is buy, "mưa" is rain.
  - all languages at once, since nobody says which one a button is in. A word that is harmless in another language
    therefore goes under `alone` (it counts only as the whole name) or stands with the word after it:
    Estonian "saada" is send, Finnish "saada" is get.
  - Greek is also read without accents, as capitals are written; Romanian also with the older cedilla letters.
"""

from __future__ import annotations

import re
import unicodedata

# act:     sends, publishes, deletes, uninstalls, ends a subscription
# pay:     buys, orders, pays             (asks even with confirmations off, like the English words)
# login:   signs in                       (the same)
# nouns:   a payment or a password        (the same on a button; a link or a tab with this name opens a page)
# *_alone: the same, but only when it is the whole name
# unsaved: the button that closes without saving
# throws:  overwrites, empties the bin
# backs:   whole names of buttons that change nothing: cancel, close, no, not now, later
# saves:   whole names of the Save button
# stop:    whole utterances that stop Echo
# sans:    how a request says "without saving"
# confirm: words of a deed: confirm, complete, approve, change
# how:     words that begin the title of an article: how, why, what
# asks:    words that begin a request to Echo
WORDS: dict[str, dict[str, str]] = {
    "sv": {
        "act": "skicka|skickar|skicka in|sänd|sända|sänder|ta bort|tar bort|radera|raderar|radering|avlägsna|publicera|"
               "publicerar|lägg upp|svara|svarar|vidarebefordra|vidarebefordrar|överför|överföra|överföring|avinstallera|"
               "avinstallerar|avinstallation|avprenumerera|(?:avsluta|avbryt|säg upp) (?:min |ditt |din |mitt )?"
               "(?:prenumeration(?:en)?|medlemskap(?:et)?|abonnemang(?:et)?|konto(?:t)?)|släng|lämna in",
        "pay": "köp|köpa|köper|betala|betalar|beställ|beställa|beställer|slutför (?:köp|köpet|beställning|beställningen)|"
               "lägg (?:order|beställning)|swisha|till kassan",
        "login": "logga in|loggar in|inloggning|signera",
        "nouns": "betalning|betalningar|betalningen|lösenord|lösenordet|lösenkod",
        "unsaved": "spara inte|(?:släng|ignorera|kasta|ångra alla) ändringar(?:na)?|(?:stäng|avsluta) utan att spara",
        "throws": "skriv över (?:filen|den|befintlig\\w*)|töm (?:papperskorgen|soptunnan)|fabriksåterställ\\w*|"
                  "återställ (?:den här |din )?(?:datorn?|enheten?)|rensa (?:webbhistorik\\w*|historik\\w*|alla data|webbdata|webbinformation)",
        "throws_alone": "skriv över",
        "backs": "avbryt|stäng|nej|nej,? tack|inte nu|kanske senare|senare|behåll\\b.*|tillbaka",
        "saves": "spara(?: som| alla| ändringar(?:na)?)?",
        "stop": "stopp|stoppa|stoppa det|stanna|sluta|sluta nu|avbryt|avbryt det|lägg av",
        "sans": "utan att spara|spara inte|släng|kasta",
        "confirm": "bekräfta\\w*|slutför\\w*|godkänn\\w*|genomför\\w*|ändra|byt|återställ|acceptera\\w*|fortsätt",
        "how": "hur|så|varför|vad|när|vilk\\w+",
        "asks": "öppna|sök|klicka|gå till|hitta|visa|skriv|scrolla|stäng|spela|flytta|starta|kan du|snälla|hjälp mig",
    },
    "da": {
        "act": "sende|indsend|indsende|slet|slette|sletter|sletning|fjern|fjerne|fjerner|udgiv|udgive|offentliggør|"
               "besvar|videresend|videresende|overfør|overføre|overførsel|afinstaller|afinstallere|afmeld (?:abonnement|nyhedsbrev)|"
               "opsig (?:abonnement|medlemskab)",
        "act_alone": "svar",
        "pay": "køb|købe|køber|betal|betale|betaler|bestil|bestille|gennemfør (?:køb|betaling)|afgiv (?:ordre|bestilling)|til kassen",
        "login": "log ind|logge ind|log på",
        "nouns": "betaling|betalinger|adgangskode|adgangskoden|adgangskoder",
        "unsaved": "gem ikke|(?:kassér|kasser) (?:ændringer(?:ne)?|kladden?)|luk uden at gemme",
        "throws": "overskriv|tøm papirkurven?|gendan fabriksindstillinger(?:ne)?|ryd (?:browserdata|historik\\w*|alle data)",
        "backs": "annuller|annullér|luk|nej|nej,? tak|ikke nu|måske senere|senere|behold\\b.*|tilbage",
        "saves": "gem(?: som| alle| ændringer)?",
        "stop": "stop det|stands|hold op|afbryd|annuller|lad være",
        "sans": "uden at gemme|gem ikke",
        "confirm": "bekræft\\w*|gennemfør\\w*|godkend\\w*|skift|nulstil|accepter\\w*|fortsæt",
        "how": "hvordan|sådan|hvorfor|hvad|hvornår",
        "asks": "åbn|søg|klik|gå til|find|vis|skriv|rul|luk|afspil|flyt|kan du",
    },
    "nb": {
        "act": "sende|send inn|(?<!rett og )slett|slette|sletter|sletting|fjern|fjerne|fjerner|publiser|publisere|legg ut|"
               "videresend|videresende|overfør|overføre|overføring|avinstaller|avinstallere|meld deg av|"
               "(?:avslutt|si opp) (?:abonnement(?:et)?|medlemskap(?:et)?)",
        "act_alone": "svar",
        "pay": "kjøp|kjøpe|kjøper|betal|betale|betaler|bestill|bestille|fullfør (?:kjøp|kjøpet|betaling)|til kassen|vipps",
        "login": "logg inn|logge inn|logg på|innlogging|pålogging",
        "nouns": "betaling|betalinger|passord|passordet",
        "unsaved": "ikke lagre|forkast(?: (?:endringer|endringene|utkast))?|lukk uten å lagre",
        "throws": "skriv over (?:filen|den)|tøm papirkurven?|tilbakestill (?:pc(?:-en|en)?|enheten)|fjern (?:nettlesingsdata|logg)",
        "backs": "avbryt|lukk|nei|nei,? takk|ikke nå|kanskje senere|senere|behold\\b.*|tilbake",
        "saves": "lagre(?: som| alle| endringer)?",
        "stop": "stopp det|slutt|hold opp|avbryt|avslutt",
        "sans": "uten å lagre|ikke lagre",
        "confirm": "bekreft\\w*|fullfør\\w*|godkjenn\\w*|endre|bytt|tilbakestill|godta|aksepter\\w*|fortsett",
        "how": "hvordan|slik|hvorfor|hva|når",
        "asks": "åpne|søk|klikk|gå til|finn|vis|skriv|rull|lukk|spill|flytt|kan du",
    },
    "fi": {
        "act": "lähetä|lähettää|poista|poistaa|poistaminen|poisto|julkaise|julkaista|hävitä|siirrä rahaa|tilisiirto|"
               "välitä eteenpäin|asennuksen poisto|(?:peru|peruuta|lopeta) (?:tilaus|tilaukseni|jäsenyys)",
        "act_alone": "vastaa|välitä",
        "pay": "osta|ostaa|osta nyt|maksa|maksa nyt|maksaa lasku|tilaa nyt|(?:vahvista|lähetä|tee) (?:tilaus|osto|maksu)|kassalle",
        "pay_alone": "tilaa",
        "login": "kirjaudu(?! ulos)|kirjautuminen|sisäänkirjautuminen",
        "nouns": "maksu|maksut|maksun|salasana|salasanan|salasanat|salasanasi",
        "unsaved": "älä tallenna|hylkää (?:muutokset|luonnos)|sulje tallentamatta",
        "throws": "korvaa tiedosto|tyhjennä (?:roskakori|historia|selaustiedot)|palauta tehdasasetukset",
        "backs": "peruuta|sulje|ei|ei kiitos|ei nyt|ehkä myöhemmin|myöhemmin|säilytä\\b.*|takaisin",
        "saves": "tallenna(?: nimellä| kaikki| muutokset)?",
        "stop": "lopeta|pysähdy|pysäytä|keskeytä|peruuta|seis nyt|riittää",
        "sans": "tallentamatta|älä tallenna",
        "confirm": "vahvista\\w*|hyväksy\\w*|viimeistele|vaihda|muuta|palauta|jatka",
        "how": "miten|kuinka|näin|miksi|mitä|mikä|milloin",
        "asks": "avaa|etsi|hae|napsauta|klikkaa|mene|näytä|kirjoita|vieritä|sulje|toista|siirrä|voitko",
    },
    "et": {
        "act": "saatke|saatmine|saada (?:ära|kohe|kiri|e-kiri|meil|sõnum|vastus)|kustuta|kustutada|kustutamine|eemalda|eemaldada|"
               "eemaldamine|avalda|avaldada|postita|edasta|desinstalli|desinstallimine|(?:tühista|lõpeta) tellimus|loobu tellimusest",
        "act_alone": "saada|vasta",
        "pay": "osta|ostma|maksa|maksma|telli|esita tellimus|kinnita (?:tellimus|makse|ost)",
        "login": "logi sisse|sisselogimine",
        "nouns": "makse|maksed|parool|parooli|paroolid|salasõna",
        "unsaved": "ära salvesta|(?:loobu|hülga) muudatus(?:ed|test)|sulge salvestamata",
        "throws": "kirjuta üle|tühjenda prügikast|kustuta ajalugu",
        "backs": "tühista|loobu|sulge|ei|ei,? aitäh|mitte praegu|hiljem|võib-olla hiljem|jäta alles\\b.*|tagasi",
        "saves": "salvesta(?: kui| kõik| muudatused)?",
        "stop": "peatu|peata|lõpeta|katkesta|tühista|aitab",
        "sans": "salvestamata",
        "confirm": "kinnita\\w*|nõustu\\w*|muuda|vaheta|lähtesta|jätka",
        "how": "kuidas|miks|mis|millal",
        "asks": "ava|otsi|klõpsa|mine|näita|kirjuta|keri|sulge|mängi|kas sa saad",
    },
    "lv": {
        "act": "sūtīt|sūti|nosūtīt|nosūti|dzēst|dzēs|izdzēst|izdzēs|dzēšana|noņemt|noņem|publicēt|publicē|atbildēt|pārsūtīt|"
               "pārsūti|atinstalēt|atinstalē|(?:atcelt|anulēt) abonementu",
        "pay": "pirkt|pērc|nopirkt|nopērc|maksāt|samaksāt|samaksā|apmaksāt|pasūtīt|pasūti|pabeigt pirkumu|veikt pasūtījumu",
        "login": "pieteikties|piesakieties|pierakstīties|ielogoties|pieslēgties",
        "nouns": "maksājums|maksājumi|pārskaitījums|paroli",
        "nouns_alone": "parole|paroles",
        "unsaved": "nesaglabāt|atmest izmaiņas",
        "throws": "pārrakstīt|iztukšot atkritni|notīrīt vēsturi",
        "backs": "atcelt|aizvērt|nē|nē,? paldies|ne tagad|vēlāk|varbūt vēlāk|paturēt\\b.*|atpakaļ",
        "saves": "saglabāt(?: kā| visu| izmaiņas)?",
        "stop": "apstājies|apstādini|beidz|pārtrauc|atcel",
        "sans": "nesaglabājot|nesaglabā",
        "confirm": "apstiprin\\w*|mainīt|atiestatīt|piekrist|turpināt",
        "how": "kā|kāpēc|kas|kad",
        "asks": "atver|meklē|noklikšķini|ej uz|parādi|raksti|ritini|aizver|atskaņo|vai vari",
    },
    "lt": {
        "act": "siųsti|siųsk|išsiųsti|išsiųsk|ištrinti|ištrink|trinti|trynimas|pašalinti|pašalink|šalinti|skelbti|paskelbti|"
               "paskelbk|persiųsti|persiųsk|išdiegti|(?:atsisakyti|atšaukti) prenumerat(?:ą|os)",
        "act_alone": "atsakyti",
        "pay": "pirkti|nupirk|nusipirk|nupirkti|mokėti|sumokėti|sumokėk|apmokėti|užsakyti|užsakyk|pateikti užsakymą",
        "login": "prisijungti|prisijunk|prisijungimas",
        "nouns": "mokėjimas|mokėjimai|pavedimas|slaptažodis|slaptažodį|slaptažodžiai",
        "unsaved": "neįrašyti|neišsaugoti|nesaugoti|atmesti pakeitimus",
        "throws": "perrašyti|ištuštinti šiukšl(?:inę|iadėžę)|išvalyti istoriją",
        "backs": "atšaukti|uždaryti|ne|ne,? ačiū|ne dabar|vėliau|galbūt vėliau|palikti\\b.*|atgal",
        "saves": "(?:įrašyti|išsaugoti)(?: kaip| viską| pakeitimus)?",
        "stop": "sustok|sustabdyk|stabdyk|nutrauk|atšauk|užteks",
        "sans": "neišsaugant|neįrašant|neišsaugojus",
        "confirm": "patvirtin\\w*|pakeisti|atkurti|sutinku|tęsti",
        "how": "kaip|kodėl|kas|kada",
        "asks": "atidaryk|ieškok|surask|spustelėk|eik į|parodyk|rašyk|slink|uždaryk|paleisk|ar gali",
    },
    "nl": {
        "act": "verzend|verzenden|verstuur|versturen|stuur|sturen|verwijder|verwijderen|verwijdering|publiceer|publiceren|"
               "(?:bericht|reactie) plaatsen|beantwoorden|doorsturen|overmaken|overschrijving|indienen|de-?installeren|deïnstalleren|"
               "uitschrijven|(?:abonnement|lidmaatschap) opzeggen",
        "act_alone": "plaatsen",
        "pay": "koop|kopen|betaal|betalen|bestel|bestellen|bestelling (?:plaatsen|afronden)|afrekenen",
        "login": "inloggen|log in|aanmelden",
        "nouns": "betaling|betalingen|wachtwoord|wachtwoorden",
        "unsaved": "niet opslaan|wijzigingen (?:negeren|verwerpen|weggooien)|sluiten zonder op te slaan",
        "throws": "overschrijven|prullenbak (?:legen|leegmaken)|fabrieksinstellingen herstellen|(?:browsegegevens|geschiedenis) wissen",
        "throws_alone": "wissen",
        "backs": "annuleren|annuleer|sluiten|sluit|nee|nee,? (?:bedankt|dank je)|niet nu|later|misschien later|behouden|terug",
        "saves": "opslaan(?: als)?|alles opslaan|wijzigingen opslaan",
        "stop": "hou op|houd op|stop ermee|stop maar|annuleer|annuleren|ophouden",
        "sans": "zonder op ?te ?slaan|niet opslaan",
        "confirm": "bevestig\\w*|voltooi\\w*|goedkeuren|wijzig\\w*|herstel\\w*|accepteer|accepteren|doorgaan",
        "how": "hoe|zo|waarom|wat|wanneer",
        "asks": "open|zoek|klik|ga naar|vind|toon|laat zien|typ|schrijf|scrol|sluit|speel|verplaats|kun je|alsjeblieft",
    },
    "it": {
        "act": "invia|inviare|inviando|spedisci|elimina|eliminare|eliminazione|cancella|cancellare|cancellazione|rimuovi|"
               "rimuovere|pubblicare|pubblica (?:ora|post|il|un|commento)|inoltra|inoltrare|trasferisci|bonifico|disinstalla|"
               "disinstallare|disiscriviti|(?:annulla|disdici) (?:l['’])?(?:iscrizione|abbonamento)",
        "act_alone": "pubblica|rispondi",
        "pay": "acquista|acquistare|compra|comprare|paga|pagare|ordina ora|(?:effettua|conferma|invia|completa) (?:l['’])?(?:ordine|acquisto)|"
               "procedi all['’]acquisto",
        "login": "accedi|accedere|esegui (?:l['’])?accesso",
        "nouns": "pagamento|pagamenti",
        "unsaved": "non salvare|(?:ignora|elimina|annulla) (?:le )?modifiche|chiudi senza salvare",
        "throws": "sovrascrivi|sovrascrivere|svuota (?:il )?cestino|cancella (?:la )?cronologia",
        "backs": "annulla|chiudi|no|no,? grazie|non ora|più tardi|forse più tardi|mantieni\\b.*|indietro",
        "saves": "salva(?: con nome| tutto| modifiche)?",
        "stop": "ferma|fermati|fermalo|smettila|smetti|annulla|basta così",
        "sans": "senza salvare|non salvare",
        "confirm": "conferma\\w*|completa\\w*|approva\\w*|modifica|cambia|reimposta|ripristina|accetta\\w*|continua",
        "how": "come|perché|cosa|quando",
        "asks": "apri|cerca|clicca|vai|trova|mostra|mostrami|scrivi|scorri|chiudi|riproduci|sposta|puoi",
    },
    "pl": {
        "act": "wyślij|wysłać|wysyłanie|prześlij|przesłać|usuń|usunąć|usuwanie|skasuj|skasować|opublikuj|opublikować|"
               "przekaż dalej|przelew|przelej|odinstaluj|odinstalować|wypisz się|(?:anuluj|zrezygnuj z) subskrypcj[ęi]",
        "act_alone": "odpowiedz",
        "pay": "kup teraz|kupuję|kupić|kup (?:bilet\\w*|to|mi|to teraz)|zapłać|zapłacić|zamów|zamówić|zamawiam|złóż zamówienie|"
               "przejdź do kasy",
        "pay_alone": "kup",
        "login": "zaloguj|zaloguj się|zalogować|logowanie",
        "nouns": "płatność|płatności|hasło|hasła",
        "unsaved": "nie zapisuj|odrzuć zmiany|zamknij bez zapisywania",
        "throws": "nadpisz|zastąp plik|opróżnij kosz|wyczyść (?:historię|dane)|przywróć ustawienia fabryczne",
        "backs": "anuluj|zamknij|nie|nie,? dziękuję|nie teraz|później|może później|zachowaj\\b.*|wstecz",
        "saves": "zapisz(?: jako| wszystko| zmiany)?",
        "stop": "przestań|zatrzymaj|zatrzymaj się|stój|anuluj|dość|wystarczy",
        "sans": "bez zapisywania|nie zapisuj",
        "confirm": "potwierd\\w*|zatwierd\\w*|sfinalizuj|zmień|zresetuj|akceptuj\\w*|kontynuuj",
        "how": "jak|dlaczego|co|kiedy",
        "asks": "otwórz|szukaj|wyszukaj|kliknij|przejdź|znajdź|pokaż|napisz|wpisz|przewiń|zamknij|odtwórz|czy możesz|proszę",
    },
    "cs": {
        "act": "odeslat|odešli|odeslání|poslat|pošli|smazat|smaž|smazání|odstranit|odstraň|odstranění|vymazat|vymaž|zveřejnit|"
               "zveřejni|publikovat|přeposlat|převod peněz|odinstalovat|odinstaluj|odhlásit odběr|zrušit (?:předplatné|členství)",
        "act_alone": "odpovědět",
        "pay": "koupit|zaplatit|zaplať|objednat|objednej|dokončit (?:nákup|objednávku)|přejít k pokladně",
        "login": "přihlásit|přihlásit se|přihlášení|přihlas se",
        "nouns": "platba|platby|platbu|heslo|hesla",
        "unsaved": "neukládat|zahodit (?:změny|koncept)|zavřít bez uložení",
        "throws": "přepsat|vysypat koš|vymazat historii|obnovit tovární nastavení",
        "backs": "zrušit|zavřít|ne|ne,? děkuji|teď ne|nyní ne|později|možná později|ponechat\\b.*|zpět",
        "saves": "uložit(?: jako| vše| změny)?",
        "stop": "zastav|zastav se|přestaň|zruš|zruš to|stůj|dost",
        "sans": "bez uložení|bez ukládání|neukládej",
        "confirm": "potvrdit|potvrď|dokončit|schválit|změnit|obnovit|přijmout|souhlasím|pokračovat",
        "how": "jak|proč|co|kdy",
        "asks": "otevři|hledej|vyhledej|klikni|jdi na|přejdi|najdi|ukaž|napiš|posuň|zavři|přehraj|můžeš|prosím",
    },
    "sk": {
        "act": "odoslať|odošli|odoslanie|poslať|pošli|odstrániť|odstráň|vymazať|vymaž|zmazať|zmaž|zverejniť|publikovať|"
               "preposlať|prevod peňazí|odinštalovať|odinštaluj|zrušiť (?:predplatné|členstvo|odber)",
        "act_alone": "odpovedať",
        "pay": "kúpiť|kúp|zaplatiť|zaplať|objednať|dokončiť (?:nákup|objednávku)|prejsť k pokladni",
        "login": "prihlásiť|prihlásiť sa|prihlásenie",
        "nouns": "platba|platby|platbu|heslo|heslá",
        "unsaved": "neukladať|zahodiť (?:zmeny|koncept)|zavrieť bez uloženia",
        "throws": "prepísať|vyprázdniť kôš|vymazať históriu",
        "backs": "zrušiť|zavrieť|nie|nie,? ďakujem|teraz nie|neskôr|možno neskôr|ponechať\\b.*|späť",
        "saves": "uložiť(?: ako| všetko| zmeny)?",
        "stop": "zastav|zastav sa|prestaň|zruš|zruš to|stoj|dosť",
        "sans": "bez uloženia|neukladaj",
        "confirm": "potvrdiť|dokončiť|schváliť|zmeniť|obnoviť|prijať|súhlasím|pokračovať",
        "how": "ako|prečo|čo|kedy",
        "asks": "otvor|hľadaj|vyhľadaj|klikni|choď na|nájdi|ukáž|napíš|posuň|zavri|prehraj|môžeš|prosím",
    },
    "sl": {
        "act": "pošlji|poslati|pošiljanje|izbriši|izbrisati|brisanje|odstrani|odstraniti|objavi|objaviti|posreduj|"
               "nakaži|nakazilo|(?:prekliči|odpovej) naročnino",
        "act_alone": "odgovori",
        "pay": "kupi|kupiti|kupi zdaj|plačaj|plačati|naroči|oddaj naročilo|zaključi nakup|na blagajno",
        "login": "prijava|prijavi se|prijavite se|vpis v račun|vpiši se",
        "nouns": "plačilo|plačila|geslo|gesla",
        "unsaved": "ne shrani|zavrzi (?:spremembe|osnutek)|zapri brez shranjevanja",
        "throws": "prepiši|izprazni koš|počisti zgodovino",
        "backs": "prekliči|zapri|ne|ne,? hvala|ne zdaj|pozneje|kasneje|morda pozneje|obdrži\\b.*|nazaj",
        "saves": "shrani(?: kot| vse| spremembe)?",
        "stop": "ustavi|ustavi se|nehaj|prekliči|prekini|dovolj",
        "sans": "brez shranjevanja|ne shrani",
        "confirm": "potrdi\\w*|dokončaj|odobri|spremeni|ponastavi|sprejmi|nadaljuj",
        "how": "kako|zakaj|kaj|kdaj",
        "asks": "odpri|poišči|išči|klikni|pojdi|najdi|pokaži|napiši|zapri|predvajaj|premakni|ali lahko|prosim",
    },
    "hr": {
        "act": "pošalji|pošaljite|poslati|slanje|izbriši|obriši|izbrisati|obrisati|brisanje|ukloni|ukloniti|uklanjanje|objavi|"
               "objaviti|proslijedi|proslijediti|deinstaliraj|deinstalirati|(?:otkaži|odjavi) pretplatu",
        "act_alone": "odgovori",
        "pay": "kupi|kupiti|kupi odmah|plati|platiti|naruči|naručiti|pošalji narudžbu|dovrši kupnju|na blagajnu",
        "login": "prijava|prijavi se|prijavite se",
        "nouns": "plaćanje|plaćanja|uplata|lozinka|lozinku|lozinke",
        "unsaved": "ne spremaj|nemoj spremiti|odbaci (?:promjene|skicu)|zatvori bez spremanja",
        "throws": "prebriši|isprazni (?:koš|smeće)|očisti povijest|izbriši povijest",
        "backs": "odustani|otkaži|zatvori|ne|ne,? hvala|ne sada|kasnije|možda kasnije|zadrži\\b.*|natrag",
        "saves": "spremi(?: kao| sve| promjene)?",
        "stop": "stani|zaustavi|zaustavi se|prestani|prekini|odustani|otkaži|dosta",
        "sans": "bez spremanja|nemoj spremiti|ne spremaj",
        "confirm": "potvrdi\\w*|dovrši|odobri|promijeni|resetiraj|prihvati|nastavi",
        "how": "kako|zašto|što|kada",
        "asks": "otvori|traži|potraži|klikni|idi na|pronađi|pokaži|napiši|zatvori|pusti|premjesti|možeš li|molim",
    },
    "bg": {
        "act": "изпрати|изпратете|изпращане|изпратя|изтрий|изтрийте|изтриване|премахни|премахване|премахнете|публикувай|"
               "публикуване|препрати|деинсталирай|деинсталиране|отпиши се|отписване|(?:паричен|банков) превод|"
               "(?:откажи|прекрати) абонамента?",
        "act_alone": "отговори|отговор",
        "pay": "купи|купете|купуване|плати|платете|плащане|поръчай|поръчайте|завърши поръчката|към касата",
        "login": "вход|влез|влизане",
        "nouns": "плащания|парола|паролата|пароли",
        "unsaved": "не записвай|не запазвай|без запазване|без записване|отхвърли промените",
        "throws": "презапиши|презаписване|изпразни кошчето|изчисти историята",
        "backs": "отказ|затвори|затваряне|не|не,? благодаря|не сега|по-късно|може би по-късно|запази черновата|назад",
        "saves": "(?:запази|запиши|запис|запазване)(?: като| всички| промените)?",
        "stop": "спри|спрете|престани|стига|откажи|отмени",
        "sans": "без (?:да )?запаз\\w*|без (?:да )?запис\\w*",
        "confirm": "потвърди|потвърждаване|завърши|одобри|промени|нулирай|приеми|продължи",
        "how": "как|защо|какво|кога",
        "asks": "отвори|потърси|търси|щракни|кликни|отиди|намери|покажи|напиши|превърти|затвори|пусни|можеш ли|моля",
    },
    "ro": {
        "act": "trimite|trimiteți|trimiterea|trimitere|șterge|ștergeți|ștergere|ștergerea|elimină|eliminare|eliminați|publicați|"
               "publică (?:acum|postarea|articolul)|redirecționează|transferă|dezinstalează|dezinstalare|dezabonare|dezabonează-te|"
               "(?:anulează|anulați) abonamentul",
        "act_alone": "publică|răspunde|răspundeți",
        "pay": "cumpără|cumpărați|cumpără acum|plătește|plătiți|comandă (?:acum|online)|(?:plasează|trimite|finalizează) comanda|"
               "finalizare comandă",
        "pay_alone": "comandă|cumpărare",
        "login": "conectează-te|conectați-vă|autentificare|intră în cont",
        "login_alone": "conectare",
        "nouns": "plată|plăți|parolă|parolei",
        "nouns_alone": "parola|plata",
        "unsaved": "nu salva|nu salvați|renunță la modificări|închide fără (?:a salva|salvare)",
        "throws": "suprascrie|suprascriere|golește coșul|goliți coșul|șterge istoricul",
        "backs": "anulare|anulează|închide|închidere|renunță|nu,? mulțumesc|nu acum|mai târziu|poate mai târziu|păstrează\\b.*|înapoi",
        "saves": "salvează(?: ca| tot| modificările)?|salvare",
        "stop": "oprește|oprește-te|opriți|anulează|încetează|destul|ajunge",
        "sans": "fără (?:a |să )?salv\\w*",
        "confirm": "confirm[ăa]\\w*|finalizează|aprobă|schimbă|resetează|acceptă|continuă",
        "how": "cum|de ce|ce|când",
        "asks": "deschide|caută|apasă|mergi la|găsește|arată|scrie|derulează|închide|redă|mută|poți|te rog",
    },
    "hu": {
        "act": "küldés|küldd el|küldd|küldje|elküldés|elküldése|elküld|elküldöm|beküldés|törlés|törlése|töröl|töröld|törölje|törlöm|"
               "eltávolítás|eltávolítása|eltávolít|távolítsd el|közzététel|közzétesz|tedd közzé|továbbítás|továbbít|átutalás|"
               "leiratkozás|(?:előfizetés|tagság) lemondása",
        "act_alone": "válasz",
        "pay": "vásárlás|vásárol|megvásárol|megveszem|vedd meg|fizetés|fizetek|fizess|kifizet|kifizetés|megrendelés|megrendelem|"
               "megrendel|rendelés (?:leadása|elküldése)|tovább a pénztárhoz",
        "login": "bejelentkezés|jelentkezz be|jelentkezzen be|belépés",
        "nouns": "jelszó|jelszót|jelszavak",
        "unsaved": "ne mentse|ne mentsd|mentés mellőzése|(?:módosítások|változtatások) elvetése|bezárás mentés nélkül",
        "throws": "felülírás|felülírja|(?:lomtár|kuka) ürítése|előzmények törlése|gyári visszaállítás",
        "backs": "mégse|mégsem|bezárás|nem|nem,? köszönöm|most nem|később|talán később|megtartás\\b.*|vissza",
        "saves": "mentés(?: másként)?|(?:összes|módosítások) mentése",
        "stop": "állj|állj le|megállj|állítsd le|hagyd abba|elég|elég volt|mégse|mégsem",
        "sans": "mentés nélkül|ne mentsd",
        "confirm": "megerősít\\w*|jóváhagy\\w*|befejezés|módosít\\w*|visszaállít\\w*|elfogad\\w*|folytatás",
        "how": "hogyan|így|miért|mi|mikor",
        "asks": "nyisd|nyisd meg|keress|keresd|kattints|menj|találd|mutasd|írd|görgess|zárd|játszd|tudnál|kérlek",
    },
    "el": {
        "act": "αποστολή|στείλε|στείλτε|στείλετε|διαγραφή|διάγραψε|διαγράψτε|κατάργηση|αφαίρεση|αφαίρεσε|δημοσίευση|δημοσίευσε|"
               "δημοσιεύστε|υποβολή|προώθηση|μεταφορά χρημάτων|απεγκατάσταση|απεγγραφή|(?:ακύρωση|διακοπή) συνδρομής",
        "act_alone": "απάντηση",
        "pay": "αγόρασε|αγοράστε|αγορά τώρα|πλήρωσε|πληρώστε|παράγγειλε|παραγγείλετε|(?:υποβολή|ολοκλήρωση) (?:παραγγελίας|αγοράς)",
        "pay_alone": "αγορά",
        "login": "συνδεθείτε|συνδέσου|σύνδεση (?:στον|με) λογαριασμό",
        "login_alone": "σύνδεση|είσοδος",
        "nouns": "πληρωμή|πληρωμές|κωδικός πρόσβασης|κωδικό πρόσβασης|κωδικοί πρόσβασης",
        "unsaved": "να μην (?:γίνει αποθήκευση|αποθηκευτεί)|μη αποθήκευση|χωρίς αποθήκευση|απόρριψη αλλαγών",
        "throws": "αντικατάσταση αρχείου|άδειασμα (?:του )?κάδου\\b.*|(?:εκκαθάριση|διαγραφή) ιστορικού",
        "backs": "άκυρο|ακύρωση|κλείσιμο|όχι|όχι,? ευχαριστώ|όχι τώρα|αργότερα|ίσως αργότερα|διατήρηση\\b.*|πίσω",
        "saves": "αποθήκευση(?: ως| όλων| αλλαγών)?",
        "stop": "στοπ|σταμάτα|σταμάτησε|σταματήστε|ακύρωσε|ακύρωση|άκυρο|φτάνει|αρκετά",
        "sans": "χωρίς (?:να )?αποθηκ\\w*",
        "confirm": "επιβεβαίωση|επιβεβαίωσε|ολοκλήρωση|έγκριση|αλλαγή|επαναφορά|αποδοχή|συνέχεια",
        "how": "πώς|γιατί|τι|πότε",
        "asks": "άνοιξε|ψάξε|αναζήτησε|κάνε κλικ|πήγαινε|βρες|δείξε|γράψε|κλείσε|παίξε|μπορείς|παρακαλώ",
    },
    "tr": {
        "act": "gönder|gönderin|gönderme|silin|silme|sil(?=\\W*$)|kaldır|kaldırın|kaldırma|yayınla|yayınlayın|yayımla|para gönder|"
               "havale|para transferi|abonelikten çık|(?:aboneliği|üyeliği) (?:iptal et|sonlandır)",
        "act_alone": "yanıtla|ilet",
        "pay": "sat[ıi]n al|sat[ıi]n al[ıi]n|ödeyin|ödeme yap|(?:şimdi|hemen|faturayı|hesabı) öde|sipariş ver|siparişi (?:onayla|tamamla|ver)",
        "pay_alone": "öde",
        "login": "oturum aç|oturum açın|giriş yap|giriş yapın",
        "nouns": "ödeme|ödemeler|şifre|şifreniz|şifreyi|şifreler",
        "nouns_alone": "parola|parolanız",
        "unsaved": "değişiklikleri (?:at|sil|yoksay)|kaydetmeden (?:kapat|çık)",
        "unsaved_alone": "kaydetme",
        "throws": "üzerine yaz|(?:çöp kutusunu|geri dönüşüm kutusunu) boşalt|geçmişi temizle|fabrika ayarlarına (?:dön|sıfırla)",
        "backs": "iptal|vazgeç|kapat|hayır|hayır,? teşekkürler|şimdi değil|daha sonra|sonra|belki sonra|geri",
        "saves": "kaydet|farklı kaydet|tümünü kaydet|değişiklikleri kaydet",
        "stop": "dur|durdur|iptal|iptal et|vazgeç|yeter|kes şunu",
        "sans": "kaydetmeden",
        "confirm": "onayla\\w*|tamamla\\w*|değiştir|sıfırla|kabul et|devam",
        "how": "nasıl|neden|niçin|ne zaman",
        "asks": "aç|ara|bul|tıkla|git|göster|yaz|kaydır|kapat|oynat|taşı|yapabilir misin|lütfen",
    },
    "uk": {
        "act": "надіслати|надішли|надішліть|надсилання|відправити|відправ|відправте|видалити|видали|видаліть|видалення|стерти|"
               "вилучити|опублікувати|опублікуй|переслати|перешли|переказати|переказ коштів|відписатися|скасувати підписку",
        "act_alone": "відповісти",
        "pay": "купити|купи|придбати|оплатити|оплати|сплатити|заплатити|замовити|оформити замовлення",
        "login": "увійти|увійди|увійдіть|вхід",
        "nouns": "оплата|платіж|платежі|пароль|паролі|пароля",
        "unsaved": "не зберігати|відхилити зміни|закрити без збереження",
        "throws": "перезаписати|очистити (?:кошик|історію)|скинути (?:пристрій|комп['’]ютер)",
        "backs": "скасувати|закрити|ні|ні,? дякую|не зараз|пізніше|можливо,? пізніше|залишити\\b.*|назад",
        "saves": "зберегти(?: як| все| зміни)?",
        "stop": "зупинись|зупинися|зупини|зупиніть|досить|припини|скасуй|годі",
        "sans": "без збереження|не зберігай\\w*|не зберігаючи",
        "confirm": "підтверд\\w*|завершити|схвалити|змінити|скинути|прийняти|продовжити",
        "how": "як|чому|що|коли",
        "asks": "відкрий|знайди|шукай|натисни|клацни|перейди|покажи|напиши|прокрути|закрий|увімкни|чи можеш|будь ласка",
    },
    "id": {
        "act": "kirim|kirimkan|mengirim|kirimlah|hapus|hapuskan|menghapus|penghapusan|terbitkan|publikasikan|copot pemasangan|"
               "uninstal|berhenti berlangganan|batalkan (?:langganan|keanggotaan)|kirim uang",
        "act_alone": "balas|teruskan|posting",
        "pay": "beli (?:sekarang|ini|tiket\\w*)|membeli|bayar|bayar sekarang|membayar|pesan sekarang|buat pesanan|selesaikan pesanan",
        "pay_alone": "beli",
        "login": "masuk (?:ke akun|dengan|sekarang)|masuk log",
        "login_alone": "masuk",
        "nouns": "pembayaran|kata sandi",
        "nouns_alone": "sandi",
        "unsaved": "jangan simpan|buang perubahan|tutup tanpa menyimpan",
        "throws": "timpa file|kosongkan (?:sampah|tempat sampah|recycle bin)|hapus riwayat|setel ulang pabrik",
        "backs": "batal|tutup|tidak|tidak,? terima kasih|jangan sekarang|nanti|nanti saja|mungkin nanti|kembali",
        "saves": "simpan(?: sebagai| semua| perubahan)?",
        "stop": "berhenti|hentikan|setop|batal|batalkan|cukup",
        "sans": "tanpa menyimpan|jangan simpan",
        "confirm": "konfirmasi\\w*|selesaikan|setujui|ubah|ganti|atur ulang|terima|lanjutkan",
        "how": "cara|bagaimana|mengapa|apa|kapan",
        "asks": "buka|cari|klik|pergi ke|temukan|tampilkan|tulis|ketik|gulir|tutup|putar|pindahkan|bisakah|tolong",
    },
    "vi": {
        "act": "gửi|gửi đi|xóa|xoá|gỡ bỏ|gỡ cài đặt|đăng bài|đăng ngay|trả lời|chuyển tiếp|chuyển tiền|chuyển khoản|"
               "(?:hủy|huỷ) (?:đăng ký|gói)",
        "act_alone": "đăng",
        "pay": "mua(?! sắm)|mua ngay|thanh toán|trả tiền|đặt hàng|hoàn tất đơn hàng",
        "login": "đăng nhập",
        "nouns": "mật khẩu",
        "unsaved": "không lưu|(?:hủy|huỷ|bỏ) (?:các )?thay đổi|đóng mà không lưu",
        "throws": "ghi đè|dọn sạch thùng rác|(?:xóa|xoá) lịch sử|khôi phục cài đặt gốc",
        "backs": "hủy|huỷ|hủy bỏ|huỷ bỏ|đóng|không|không,? cảm ơn|để sau|lúc khác|giữ lại\\b.*|quay lại",
        "saves": "lưu(?: dưới dạng| tất cả| thay đổi)?",
        "stop": "dừng|dừng lại|ngừng|ngừng lại|hủy|huỷ|hủy bỏ|đủ rồi",
        "sans": "không lưu",
        "confirm": "xác nhận|hoàn tất|phê duyệt|thay đổi|đặt lại|chấp nhận|đồng ý|tiếp tục",
        "how": "cách|làm sao|làm thế nào|tại sao|khi nào",
        "asks": "mở|tìm|tìm kiếm|nhấp|bấm|đi đến|hiển thị|cho xem|viết|nhập|cuộn|phát|di chuyển|bạn có thể|vui lòng",
    },
    "mt": {
        "act": "ibgħat|tibgħat|ħassar|tħassar|neħħi|tneħħi|ippubblika",
        "pay": "ixtri|tixtri|ħallas|tħallas|ordna issa",
        "login": "illoggja|idħol fil-kont",
        "nouns": "ħlas|ħlasijiet",
        "unsaved": "tissejvjax|issalvax",
        "backs": "ikkanċella|agħlaq|le|le,? grazzi|mhux issa|aktar tard|lura",
        "saves": "issejvja|salva",
        "stop": "ieqaf|waqqaf|ikkanċella",
        "confirm": "ikkonferma",
        "how": "kif|għaliex",
        "asks": "iftaħ|fittex|ikklikkja|mur|sib|uri|ikteb|agħlaq",
    },
}

# A few common words that the older lists of the other languages lack.
MORE_ACT = (
    "desinstalar|reenviar|désinstaller|réexpédier|deinstallieren|deinstalliere|weiterleiten|antworte|encaminhar|"
    "удалю|удалим|переслать"
)
MORE_STOP = (
    "stoppen|halt an|aufhören bitte|párate|deja de hacer eso|arrêter|arrête tout|pare com isso|остановить|прекрати|стой|"
    "रुकिए|रोको|बस करो|停下来|住手|停一下|やめろ|キャンセル|중지|취소|멈춰줘|멈추세요"
)

# "Go on", after a stop or a pause.
GO_ON = (
    r"fortsätt|kör vidare|gå vidare|fortsæt|fortsett|gå videre|jatka|jätka|turpini|tęsk|ga (?:door|verder)|doorgaan|weiter|mach weiter|weitermachen|"
    r"continue[rz]?|vas-y|vai avanti|prosegui|kontynuuj|pokračuj|nadaljuj|nastavi|продължи|продолжай|продолжи|продовжуй|continuă|folytasd|"
    r"συνέχισε|devam et|devam|lanjutkan|tiếp tục|kompli|続けて|계속해|继续|أكمل|जारी रखो"
)

_BLOCK = {"ș": "[șş]", "ț": "[țţ]"}


def _bare(text: str) -> str:
    kept = (c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
    return unicodedata.normalize("NFC", "".join(kept))


def _source(*keys: str, langs: tuple[str, ...] | None = None) -> str:
    """The words under `keys` in every language, as one alternation."""
    out: list[str] = []
    for lang, entry in WORDS.items():
        for key in keys:
            words = entry.get(key, "")
            if not words or (langs and lang not in langs):
                continue
            out.append(words)
            if lang == "el":  # capitals carry no accents
                out.append(_bare(words))
    text = unicodedata.normalize("NFC", "|".join(out)).replace("ς", "σ")  # `normalize` folds the final sigma
    return "".join(_BLOCK.get(c, c) for c in text) or r"(?!)"


def _words(*keys: str) -> str:
    return rf"\b(?:{_source(*keys)})(?!\w)"


def _whole(*keys: str) -> str:
    """The words as a whole name: "Köp", "Köp (K)", "Köp..."."""
    return rf"^\W*(?:{_source(*keys)})\W*(?:\(\w\)\W*)?$"


ACT = re.compile(
    rf"{_words('act', 'pay', 'login', 'nouns', 'unsaved', 'throws')}|\b(?:{MORE_ACT})\b|"
    rf"{_whole('act_alone', 'pay_alone', 'login_alone', 'nouns_alone', 'unsaved_alone', 'throws_alone')}",
    re.I,
)
UNSAVED = re.compile(rf"{_words('unsaved')}|{_whole('unsaved_alone')}", re.I)
NOUNS = re.compile(_words("nouns"), re.I)
DEEDS = re.compile(_words("confirm"), re.I)
HOW = re.compile(rf"^(?:{_source('how')})(?!\w)", re.I)
SAYS_UNSAVED = re.compile(_words("sans"), re.I)
ASKS = re.compile(_words("asks"), re.I)
BACKS_OUT = _source("backs")
SAVES = _source("saves")
STOP = tuple(w for e in WORDS.values() for w in e.get("stop", "").split("|") if w) + tuple(MORE_STOP.split("|"))

_PAY = re.compile(f"{_words('pay')}|{_whole('pay_alone')}", re.I)
_LOGIN = re.compile(f"{_words('login')}|{_whole('login_alone')}", re.I)
_MONEY_NOUNS = "betaln|betalin|maks|pavedim|pārskait|mokėj|pagament|płatno|platb|plačil|plaćan|uplata|плащан|plat[ăa]|plăți|πληρ|ödeme|оплат|плат|pembayar|ħlas"
_MONEY = re.compile(_MONEY_NOUNS, re.I)
# A field to search or to write a message in, whatever else its name says ("Sök betalningar").
_FREE_TEXT = re.compile(
    r"^\W*(?:sök|søg|søk|hae|etsi|otsi|meklē|ieškoti|zoek|cerca|szukaj|wyszukaj|hledat|hľadať|išči|iskanje|traži|pretraži|търси|търсене|"
    r"caut|căuta|keres|αναζήτηση|ara|пошук|шукати|cari|tìm|fittex|skriv|kirjoita|kirjuta|raksti|rašyti|schrijf|typ|scrivi|napisz|napište|"
    r"napíšte|napiši|напиши|scrie|írj|γράψτε|yaz|напишіть|tulis|viết|nhập tin|meddelande|besked|melding|viesti|bericht|messaggio|"
    r"wiadomość|zpráva|správa|sporočilo|poruka|съобщение|mesaj|üzenet|μήνυμα|повідомлення|pesan|tin nhắn)",
    re.I,
)


# "Köp" alone is a tab of a shop as often as a button: `acts` counts it, the rule that asks even with confirmations off does not.
_SHOP = re.compile(r"^\W*(?:köp|køb|kjøp|kup|kúp|kupi|купи|koop|compra|mua|osta|beli|αγορά|cumpără|cumpărare|vásárlás)\W*$|mua sắm", re.I)


def dotted(text: str) -> str:
    """`text` with the capital İ of Turkish read as i ("SİL" after casefold is s, i, a dot above, l)."""
    return text.replace("i\u0307", "i")


def acts(text: str) -> bool:
    """A risk word of these languages in `text` (after `local.normalize`)."""
    return bool(ACT.search(dotted(text)))


def always_ask(text: str, nouns: bool = True, field: bool = False, signs_in: bool = True) -> str:
    """"credentials" or "payment" when `text` (after `local.normalize`) says so, else "". `nouns=False` for what opens a
    page of that name (a link or a tab "Betalningar"); `field` for a text field: a search box never asks by its name;
    `signs_in=False` for plain text, which signs nobody in."""
    t = dotted(text).replace("đặt lại mật khẩu", " ")  # a link to reset a password enters none
    if field and _FREE_TEXT.search(t):
        return ""
    if signs_in and _LOGIN.search(t):
        return "credentials"
    if _PAY.search(t) and not _SHOP.search(t):
        return "payment"
    if nouns and (m := NOUNS.search(t)):
        return "payment" if _MONEY.search(m[0]) else "credentials"
    return ""
