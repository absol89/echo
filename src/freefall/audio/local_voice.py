"""Echo's voice on this computer: Supertonic 3, run by ONNX Runtime on the CPU.

It reads an answer aloud in the language of the answer, in 31 languages. The
model is about 400 MB and is not in this repository or in Echo's package: who
installs Echo puts the files below in one folder, unchanged (Eve downloads them
from the release "voice-supertonic-3" of this repository). Without them, or for a language that the model does
not speak, Echo stays silent: the words are on the screen either way.

Nothing is downloaded from here and nothing leaves the machine. It needs numpy,
onnxruntime and the `supertonic` package, which run on Windows, macOS and Linux.

The model has its own licence with rules for its use: licenses/Supertonic-3.txt
and licenses/Supertonic-3-NOTICE.txt.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Iterator

RATE = 24_000  # what Echo's clients play
THREADS = 2
VOICE = "F1"
SPOKEN_MAX = 700  # characters: about 45 s. The whole answer is on the screen

SOURCE = "Supertone/supertonic-3"
REVISION = "724fb5abbf5502583fb520898d45929e62f02c0b"
FILES: dict[str, tuple[int, str]] = {  # name: (bytes, sha256)
    "onnx/vector_estimator.onnx": (256534781, "883ac868ea0275ef0e991524dc64f16b3c0376efd7c320af6b53f5b780d7c61c"),
    "onnx/vocoder.onnx": (101424195, "085de76dd8e8d5836d6ca66826601f615939218f90e519f70ee8a36ed2a4c4ba"),
    "onnx/text_encoder.onnx": (36416150, "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff"),
    "onnx/duration_predictor.onnx": (3700147, "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db"),
    "onnx/unicode_indexer.json": (277676, "9bf7346e43883a81f8645c81224f786d43c5b57f3641f6e7671a7d6c493cb24f"),
    "onnx/tts.json": (8253, "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09"),
    "voice_styles/F1.json": (292046, "bbdec6ee00231c2c742ad05483df5334cab3b52fda3ba38e6a07059c4563dbc2"),
    "voice_styles/F2.json": (292423, "7c722c6a72707b1a77f035d67f0d1351ba187738e06f7683e8c72b1df3477fc6"),
    "voice_styles/F3.json": (290794, "12f6ef2573baa2defa1128069cb59f203e3ab67c92af77b42df8a0e3a2f7c6ab"),
    "voice_styles/F4.json": (291808, "c2fa764c1225a76dfc3e2c73e8aa4f70d9ee48793860eb34c295fff01c2e032b"),
    "voice_styles/F5.json": (291479, "45966e73316415626cf41a7d1c6f3b4c70dbc1ba2bee5c1978ef0ce33244fc8d"),
    "voice_styles/M1.json": (291748, "e35604687f5d23694b8e91593a93eec0e4eca6c0b02bb8ed69139ab2ea6b0a5b"),
    "voice_styles/M2.json": (292055, "b76cbf62bac707c710cf0ae5aba5e31eea1a6339a9734bfae33ab98499534a50"),
    "voice_styles/M3.json": (290198, "ea1ac35ccb91b0d7ecad533a2fbd0eec10c91513d8951e3b25fbba99954e159b"),
    "voice_styles/M4.json": (291522, "ca8eefad4fcd989c9379032ff3e50738adc547eeb5e221b82593a6d7b3bac303"),
    "voice_styles/M5.json": (291469, "dd22b92740314321f8ae11c5e87f8dd60d060f15dd3a632b5adf77f471f77af2"),
    "LICENSE": (15007, "0d944a9110fed9a9602d60e0423a272903e7bd21ab060490774efc77c2275e9f"),
}

LANGUAGES = frozenset(
    "ar bg cs da de el en es et fi fr hi hr hu id it ja ko lt lv nl pl pt ro ru sk sl sv tr uk vi".split()
)

# Frequent short words. A word counts for less the more languages share it. Norwegian, Maltese and Catalan are here
# although the model does not speak them: they are not read aloud as if they were Danish, Italian or Spanish.
_WORDS = {
    "en": "the is are was were it its to of and in on for that this with you your i have has had not no can could will "
          "be at by from there here what which open opened done okay stopped cancelled heard nothing back found",
    "es": "el la los las de del que y en un una está están es son no he ha se lo por para con su al más pero como "
          "abierto listo hecho hay ya todo puedo",
    "pt": "o os as um uma de do da dos das que e em no na não é são está com para por se foi mais mas você seu sua ao "
          "já aberto pronto feito há",
    "fr": "le la les un une des du de et est sont en dans que qui ne pas pour sur avec je tu il elle vous nous ce "
          "cette au aux plus mais ouvert fait j c l d n",
    "it": "il lo la gli le un una di del della che e è sono in nel non per con ho ha si al alla più ma come questo "
          "aperto fatto ci",
    "de": "der die das den dem ein eine einen ist sind und in im zu mit auf für nicht ich du sie es von hat habe wird "
          "auch aber wie noch geöffnet fertig",
    "nl": "de het een is zijn en in op van te met voor niet ik je u dat die er heb heeft wordt aan ook maar naar "
          "geopend klaar",
    "sv": "och är det att en ett i på som för med av till inte jag du den har kan om men så från var nu öppnade öppen "
          "klart finns",
    "da": "og er det at en et i på som for med af til ikke jeg du den har kan om men så fra var nu åbnet åben hvad "
          "blev der",
    "no": "og er det at en et i på som for med av til ikke jeg du den har kan om men så fra var nå åpnet åpen hva "
          "ble der",
    "fi": "ja on ei se että en olen ovat oli tämä mutta kun niin myös voi voin sen ole avattu valmis tiedosto joka "
          "avasin",
    "et": "ja on ei see et ma olen oli aga kui ka seda oma või selle avatud valmis fail mis avasin",
    "hu": "a az és egy hogy nem is van volt meg ez de ha már csak vagy el megnyitva kész fájl",
    "pl": "i w na z się nie do to jest że o jak po co ale za od są przez dla ma otwarty gotowe plik już",
    "cs": "a je se na v že to s z do i o jsem ale jak pro za by jsou nebo soubor otevřen hotovo už není",
    "sk": "a je sa na v že to s z do i o som ale ako pre za by sú alebo súbor otvorený hotovo už nie",
    "sl": "in je se na v da ne za so z pa sem ki kot tudi bi ali datoteka odprta končano ni že",
    "hr": "i je se na u da ne za su s sam koji kao ali ili datoteka otvorena gotovo nije od već",
    "ro": "și şi a în de la nu este sunt cu pe un o că care din se am pentru mai fișierul deschis gata",
    "tr": "ve bir bu için ile da de değil var yok çok ne ama olarak dosya açıldı tamam hazır şu",
    "id": "yang dan di ke dari ini itu tidak dengan untuk pada adalah saya anda sudah ada akan file dibuka selesai",
    "lt": "ir yra kad ne su iš į tai bet kaip aš jau nuo buvo ar failas atidarytas baigta nėra",
    "lv": "un ir ka ne ar no uz tas bet kā es jau bija vai fails atvērts pabeigts nav",
    "vi": "là và của có không được cho trong một này đã với các những tôi bạn tệp mở xong",
    "mt": "il li ta f u huwa hija mhux dan din għal minn ma tal kien fil lest miftuħ",
    "ca": "el la els les de que i en un una és són no amb per ho hi al més però està obert fet",
}
# Letters that few of these languages use.
_LETTERS = {
    "es": "ñ¿¡", "pt": "ãõ", "fr": "œèêëùûç", "de": "ßäöü", "sv": "åäö", "da": "æøå", "no": "æøå", "fi": "äö",
    "et": "õäöü", "hu": "őűöü", "pl": "ąćęłńśźż", "cs": "ěřůčšž", "sk": "ľĺŕôčšž", "sl": "čšž", "hr": "đćčšž",
    "ro": "ășțşţâî", "tr": "ğışç", "lt": "ėųįūąęčšž", "lv": "āēīūļņķģčšž",
    "vi": "ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ", "mt": "ħġżċ", "ca": "ŀçèòï", "it": "ìòèù",
}
_BG_WORDS = frozenset("и на се да е от за не с това по са ще го като но има беше отворен готово файлът няма съм".split())
_RU_WORDS = frozenset("и на не что я с это он в как по но из у за открыт готово файл нет для был от уже его".split())


def _weights(table: dict[str, set[str]]) -> dict[str, dict[str, float]]:
    share: dict[str, list[str]] = {}
    for lang, items in table.items():
        for item in items:
            share.setdefault(item, []).append(lang)
    return {item: dict.fromkeys(langs, 1 / len(langs)) for item, langs in share.items()}


_WORD_WEIGHTS = _weights({k: set(v.split()) for k, v in _WORDS.items()})
_LETTER_WEIGHTS = _weights({k: set(v) for k, v in _LETTERS.items()})


def language(text: str, prefer: str = "") -> str | None:
    """The language to read `text` in, or None for one that the voice does not speak. `prefer` (the user's language,
    such as "sv-SE") decides where the words do not."""
    prefer = prefer.replace("_", "-").split("-")[0].lower()
    fallback = prefer if prefer in LANGUAGES else "en"
    low = text.lower()

    def count(pattern: str) -> int:
        return len(re.findall(pattern, low))

    latin = count(r"[a-z\u00c0-\u024f\u1e00-\u1eff]")
    scripts = {
        "ko": count(r"[\uac00-\ud7af\u1100-\u11ff]"), "kana": count(r"[\u3040-\u30ff]"), "han": count(r"[\u4e00-\u9fff]"),
        "ar": count(r"[\u0600-\u06ff]"), "el": count(r"[\u0370-\u03ff\u1f00-\u1fff]"), "hi": count(r"[\u0900-\u097f]"),
        "cyrillic": count(r"[\u0400-\u04ff]"),
    }
    other = sum(c.isalpha() for c in low) - latin - sum(scripts.values())
    script, most = max(scripts.items(), key=lambda kv: kv[1])
    if scripts["kana"]:  # Japanese mixes both, and a sign says more than a letter
        script, most = "kana", scripts["kana"] + scripts["han"]
    # The name of an app or a file is often in Latin letters inside a sentence that is not.
    if max(other, most) * 2 <= latin:
        return _latin(low, fallback)
    if other > most:
        return None  # Thai, Hebrew, Georgian ...
    if script == "kana":
        return "ja"
    if script == "han":
        return "ja" if prefer == "ja" else None  # Chinese
    if script == "ar":
        return None if re.search("[پچژگکیٹڈےں]", low) else "ar"  # Persian and Urdu
    if script != "cyrillic":
        return script
    if re.search("[ўђћљњџјќѓѕәөүұқңғһ]", low):
        return None  # Belarusian, Serbian, Macedonian, Kazakh ...
    if re.search("[іїєґ]", low):
        return "uk"
    if re.search("[ыэё]", low):
        return "ru"
    if re.search("ъ[б-дж-зк-тф-щ]", low):
        return "bg"  # a vowel there; Russian writes it only before е, ю, я
    words = re.findall(r"[а-я]+", low)
    bg, ru = (sum(w in known for w in words) for known in (_BG_WORDS, _RU_WORDS))
    if bg == ru:
        return prefer if prefer in ("bg", "ru", "uk") else "ru"
    return "bg" if bg > ru else "ru"


def _latin(low: str, fallback: str) -> str | None:
    score: dict[str, float] = {}
    for word in re.findall(r"[^\W\d_]+", low):
        for lang, w in _WORD_WEIGHTS.get(word, {}).items():
            score[lang] = score.get(lang, 0.0) + w
    for letter in low:
        for lang, w in _LETTER_WEIGHTS.get(letter, {}).items():
            score[lang] = score.get(lang, 0.0) + w
    if not score:
        return fallback
    if fallback in score:
        score[fallback] += 0.3
    best = max(score, key=lambda k: score[k])
    return best if best in LANGUAGES else None


_URL = re.compile(r"\bhttps?://(?:www\.)?([^\s/?#]+)\S*", re.I)
_MARKS = re.compile(r"[*_`#|<>\[\]{}\\^~\ufffd]+")
_SENTENCE = re.compile(r"(?<=[.!?…])[\"'»”)]*\s+(?=[^\sa-z])|(?<=[。！？])|\n+")


def spoken(text: str) -> str:
    """The words to say: no marks of formatting, a link as the name of its site, and not more than SPOKEN_MAX."""
    text = _MARKS.sub(" ", _URL.sub(r"\1", text))
    text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    if len(text) <= SPOKEN_MAX:
        return text
    cut = text[:SPOKEN_MAX]
    ends = [m.start() for m in _SENTENCE.finditer(cut)]
    return cut[: ends[-1]] if ends and ends[-1] > SPOKEN_MAX // 3 else cut.rsplit(" ", 1)[0]


def pieces(text: str) -> list[str]:
    """The first sentence by itself, so that it is heard soon, and the rest in groups of sentences."""
    out: list[str] = []
    for part in (p.strip() for p in _SENTENCE.split(text)):
        if not any(c.isalnum() for c in part):
            continue
        if out and (len(out[-1]) < 20 or len(out) > 1 and len(out[-1]) + len(part) < 200):
            out[-1] += " " + part
        else:
            out.append(part)
    return out


def folder() -> Path | None:
    """Where Echo looks: ECHO_VOICE_DIR, else local-ai/voices/supertonic-3 beside the speech service."""
    if own := os.environ.get("ECHO_VOICE_DIR", "").strip():
        return Path(own)
    return None


def voice_name(name: str = "") -> str:
    name = name.strip().upper()
    return name if f"voice_styles/{name}.json" in FILES else VOICE


def installed(at: Path, name: str = "") -> bool:
    """Every file for this voice is there with its size. Their hashes are checked by who downloads them."""
    own = f"voice_styles/{voice_name(name)}.json"
    try:
        return all((at / file).stat().st_size == size for file, (size, _) in FILES.items()
                   if file == own or not file.startswith("voice_styles/"))
    except OSError:
        return False


def pcm16(wav, rate: int) -> bytes:
    """Mono floats at `rate` as PCM16 at RATE."""
    import numpy as np

    x = np.asarray(wav, dtype=np.float32).reshape(-1)
    if rate != RATE and x.size:
        if rate > RATE:  # what the lower rate cannot carry would come back as noise
            n = np.arange(-32, 33)
            cut = 0.92 * RATE / rate
            taps = np.sinc(n * cut) * np.blackman(n.size)
            x = np.convolve(x, (taps / taps.sum()).astype(np.float32), "same")
        x = np.interp(np.arange(int(x.size * RATE / rate)) * (rate / RATE), np.arange(x.size), x)
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


class Voice:
    """One voice, loaded at its first use. One answer is read at a time."""

    def __init__(self, at: Path, name: str = "", prefer: str = ""):
        self.at = Path(at)
        self.name = voice_name(name)
        self.prefer = prefer
        self._tts = self._style = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            self._load()

    def _load(self) -> None:
        if self._tts is None:
            from supertonic import TTS

            tts = TTS(model="supertonic-3", model_dir=str(self.at), auto_download=False, intra_op_num_threads=THREADS,
                      inter_op_num_threads=1)
            self._style = tts.get_voice_style(self.name)
            self._tts = tts

    def speak(self, text: str) -> Iterator[bytes]:
        """PCM16 mono at RATE, a sentence or a few at a time. Nothing: a language that it does not speak."""
        text = spoken(text)
        lang = language(text, self.prefer)
        if lang is None:
            return
        for i, piece in enumerate(pieces(text)):
            with self._lock:
                self._load()
                ok, unknown = self._tts.model.text_processor.validate_text(piece)
                if not ok:
                    piece = "".join(" " if c in unknown else c for c in piece)
                    if not any(c.isalnum() for c in piece):
                        continue
                wav, _ = self._tts.synthesize(piece, self._style, lang=lang)
                pcm = pcm16(wav, self._tts.sample_rate)
            yield bytes(RATE // 4 * 2) * (i > 0) + pcm  # a breath of a quarter of a second between them
