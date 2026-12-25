"""Echo's voice: Supertonic 3 on this computer (audio/local_voice.py), and who may hear it (live/local.py)."""

import asyncio
import sys
import types

import pytest

np = pytest.importorskip("numpy")

from freefall.audio import local_voice as lv
from freefall.live.base import ToolSpec
from freefall.live.local import LocalLiveBackend

SAID = {
    "en": ["I opened Notepad and saved the file on your desktop.", "Okay, stopped.", "I couldn't find the button."],
    "sv": ["Jag öppnade Anteckningar och sparade filen på skrivbordet.", "Filen finns inte."],
    "da": ["Jeg åbnede Notesblok og gemte filen på skrivebordet."],
    "de": ["Ich habe den Editor geöffnet und die Datei gespeichert.", "Das Fenster ist nicht offen."],
    "nl": ["Ik heb Kladblok geopend en het bestand opgeslagen."],
    "fr": ["J'ai ouvert le Bloc-notes et enregistré le fichier."],
    "es": ["He abierto el Bloc de notas y guardado el archivo.", "No he podido encontrar el botón."],
    "pt": ["Abri o Bloco de Notas e guardei o ficheiro no ambiente de trabalho.", "Não encontrei o botão."],
    "it": ["Ho aperto Blocco note e salvato il file."],
    "fi": ["Avasin Muistion ja tallensin tiedoston työpöydälle."],
    "et": ["Avasin Notepadi ja salvestasin faili töölauale, see on valmis."],
    "hu": ["Megnyitottam a Jegyzettömböt, és elmentettem a fájlt."],
    "pl": ["Otworzyłem Notatnik i zapisałem plik na pulpicie."],
    "cs": ["Otevřel jsem Poznámkový blok a uložil soubor na plochu."],
    "sk": ["Otvoril som Poznámkový blok a uložil súbor na plochu."],
    "sl": ["Odprl sem Beležnico in shranil datoteko na namizje."],
    "hr": ["Otvorio sam Blok za pisanje i spremio datoteku na radnu površinu."],
    "ro": ["Am deschis Notepad și am salvat fișierul pe desktop."],
    "tr": ["Not Defteri'ni açtım ve dosyayı masaüstüne kaydettim."],
    "id": ["Saya sudah membuka Notepad dan menyimpan file di desktop."],
    "lt": ["Atidariau užrašinę ir išsaugojau failą darbalaukyje."],
    "lv": ["Es atvēru Piezīmjbloku un saglabāju failu uz darbvirsmas."],
    "vi": ["Tôi đã mở Notepad và lưu tệp trên màn hình."],
    "ru": ["Я открыл Блокнот и сохранил файл на рабочем столе.", "Файл не найден."],
    "uk": ["Я відкрив Блокнот і зберіг файл на робочому столі."],
    "bg": ["Файлът не е намерен."],
    "el": ["Άνοιξα το Σημειωματάριο και αποθήκευσα το αρχείο."],
    "ar": ["فتحت المفكرة وحفظت الملف على سطح المكتب."],
    "hi": ["मैंने नोटपैड खोला और फ़ाइल सहेजी।"],
    "ja": ["メモ帳を開いてファイルを保存しました。", "Notepadを開きました。"],
    "ko": ["메모장을 열고 파일을 저장했습니다."],
    None: ["Jeg åpnet Notisblokk og lagret filen på skrivebordet.", "我打开了记事本。", "Il-fajl huwa miftuħ għal dan.",
           "เปิดไฟล์แล้ว", "من فایل را باز کردم و ذخیره کردم"],
}


@pytest.mark.parametrize("lang", list(SAID))
def test_an_answer_is_read_in_its_own_language(lang):
    for text in SAID[lang]:
        assert lv.language(text) == lang, text


def test_the_users_language_decides_only_where_the_words_do_not():
    assert lv.language("Notepad", "sv-SE") == "sv"
    assert lv.language("Отворих Notepad и запазих файла.", "bg-BG") == "bg"
    assert lv.language("The file is on your desktop.", "sv-SE") == "en"
    assert lv.language("Notepad", "mt-MT") == lv.language("Notepad") == "en"
    assert set(SAID) - {None} == lv.LANGUAGES


def test_what_is_said():
    assert lv.spoken("See **https://www.example.com/a?b=1** now") == "See example.com now"
    long = "This is one sentence of many. " * 60
    assert len(lv.spoken(long)) <= lv.SPOKEN_MAX and lv.spoken(long).endswith("many.")
    assert lv.pieces("The first sentence is here. The second. The third.") == ["The first sentence is here.", "The second. The third."]
    assert lv.pieces("...\n\n") == []


def test_the_voice_keeps_its_pitch_and_loses_what_24_khz_cannot_carry():
    t = np.arange(44_100) / 44_100

    def loud(hz):
        pcm = np.frombuffer(lv.pcm16(np.sin(2 * np.pi * hz * t) * 0.5, 44_100), "<i2").astype(float) / 32767
        assert len(pcm) == 24_000
        return float((pcm**2).mean() ** 0.5), int(np.abs(np.fft.rfft(pcm)).argmax())

    level, peak = loud(440)
    assert 0.34 < level < 0.36 and peak == 440
    assert loud(15_000)[0] < 0.01


class FakeTTS:
    made: list = []

    def __init__(self, **kw):
        assert kw["auto_download"] is False  # never the network
        self.sample_rate = 44_100
        checker = types.SimpleNamespace(validate_text=lambda text: ("ʘ" not in text, ["ʘ"] * ("ʘ" in text)))
        self.model = types.SimpleNamespace(text_processor=checker)

    def get_voice_style(self, name):
        self.voice = name
        return name

    def synthesize(self, text, style, lang):
        FakeTTS.made.append((lang, style, text))
        return np.zeros((1, 44_100), np.float32), np.array([1.0])


@pytest.fixture
def engine(monkeypatch):
    FakeTTS.made = []
    monkeypatch.setitem(sys.modules, "supertonic", types.SimpleNamespace(TTS=FakeTTS))
    return FakeTTS


def test_the_first_sentence_is_ready_before_the_rest_is_made(engine, tmp_path):
    said = lv.Voice(tmp_path).speak("Jag öppnade filen på skrivbordet. Den är ʘ tom.")
    assert len(next(said)) == 48_000
    assert engine.made == [("sv", "F1", "Jag öppnade filen på skrivbordet.")]
    assert len(b"".join(said)) == 48_000 + 12_000
    assert engine.made[1] == ("sv", "F1", "Den är   tom.")


def test_silent_for_a_language_without_a_voice(engine, tmp_path):
    assert list(lv.Voice(tmp_path).speak("我打开了记事本。")) == [] and not engine.made


def test_only_a_known_voice_is_loaded(tmp_path):
    assert lv.Voice(tmp_path, "m3").name == "M3"
    assert lv.Voice(tmp_path, "../../x").name == "F1"


def test_the_voice_needs_all_its_files(tmp_path, monkeypatch):
    monkeypatch.setattr(lv, "FILES", {"onnx/a.onnx": (3, ""), "LICENSE": (2, ""), "voice_styles/M1.json": (1, "")})
    (tmp_path / "onnx").mkdir()
    (tmp_path / "onnx/a.onnx").write_bytes(b"123")
    assert not lv.installed(tmp_path)
    (tmp_path / "LICENSE").write_bytes(b"1")
    assert not lv.installed(tmp_path)
    (tmp_path / "LICENSE").write_bytes(b"12")
    assert lv.installed(tmp_path)
    assert not lv.installed(tmp_path, "M1")


def test_the_licence_goes_with_the_voice():
    import hashlib
    from pathlib import Path

    licenses = Path(__file__).parent.parent / "licenses"
    text = (licenses / "Supertonic-3.txt").read_bytes().replace(b"\r\n", b"\n")
    assert (len(text), hashlib.sha256(text).hexdigest()) == lv.FILES["LICENSE"]
    assert lv.REVISION in (licenses / "Supertonic-3-NOTICE.txt").read_text(encoding="utf-8")


def backend(tts, **host):
    b = LocalLiveBackend(tts=tts)
    b.host = types.SimpleNamespace(s=types.SimpleNamespace(), **host)
    return b


def events(b):
    return [b._q.get_nowait() for _ in range(b._q.qsize())]


def test_a_voice_in_parts_arrives_whole_and_never_holds_up_the_work():
    async def run():
        go = asyncio.Event()

        async def tts(text):
            yield b"\x01" * 9601
            await go.wait()
            yield b"\x02" * 3

        b = backend(tts, speak=True)
        await b.connect("", [ToolSpec("operate", "", {})])
        await b._say("Working on it now.", done=False)
        assert [e.kind for e in events(b)] == ["transcript_out", "turn_complete"]
        go.set()
        await asyncio.wait(b._voices)
        audio = [e.audio for e in events(b)]
        assert b"".join(audio) == b"\x01" * 9601 + b"\x02" * 3 and all(len(a) % 2 == 0 for a in audio)

    asyncio.run(run())


def test_nothing_is_made_that_nobody_hears():
    async def run():
        asked = []

        async def tts(text):
            asked.append(text)
            yield b""

        quiet = backend(tts, speak=False)
        await quiet._say("The file is there.")
        b = backend(tts, speak=True)
        await b._handle_self_control("mute_voice")
        await b._say("The file is there.")
        later = backend(tts, speak=True)  # the next request by push to talk
        later.host.s = b.host.s
        await later._say("The file is there.")
        assert not quiet._voices and not b._voices and not later._voices and not asked
        await later._handle_self_control("unmute_voice")
        await asyncio.wait(later._voices)
        assert asked == ["Voice is back on."]

    asyncio.run(run())


def test_the_talk_key_ends_what_echo_was_saying():
    async def run():
        async def tts(text):
            await asyncio.sleep(60)
            yield b"\x01\x01"

        b = backend(tts, speak=True)
        await b._say("One long answer.")
        await b._say("And another.")
        voices = list(b._voices)
        await asyncio.sleep(0)
        b.talk_key(True)
        await asyncio.wait(voices)
        assert all(v.cancelled() for v in voices) and b._voices == []

    asyncio.run(run())


@pytest.fixture
def service(monkeypatch, tmp_path):
    """local-ai/stt_server.py on a free port, without its models."""
    import threading
    from pathlib import Path

    from freefall.audio import local_speech

    monkeypatch.setattr(local_speech, "Model", lambda spec: None)
    monkeypatch.setenv("ECHO_VOICE_DIR", str(tmp_path))
    source = (Path(__file__).parent.parent / "local-ai/stt_server.py").read_text(encoding="utf-8")
    servers = []

    def start():
        ns = {"__name__": "stt_server", "__file__": str(tmp_path / "local-ai/stt_server.py")}
        exec(compile(source.replace("PORT = 8793", "PORT = 0"), "stt_server.py", "exec"), ns)
        ns["SERVER"].RequestHandlerClass = ns["Handler"]
        threading.Thread(target=ns["SERVER"].serve_forever, daemon=True).start()
        servers.append(ns["SERVER"])
        return f"http://127.0.0.1:{ns['SERVER'].server_address[1]}"

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def test_the_speech_service_speaks_or_stays_silent(service, engine, monkeypatch):
    from freefall.live.local import http_tts

    async def said(text, url):
        return b"".join([pcm async for pcm in http_tts(text, url)])

    async def run():
        assert await said("The file is there.", service()) == b""  # no voice installed: silent, and no error
        monkeypatch.setattr(lv, "installed", lambda at, name: True)
        url = service()
        assert len(await said("The file is on your desktop. It has three lines.", url)) == 2 * 48_000 + 12_000
        assert await said("我打开了记事本。", url) == b""

    asyncio.run(run())


@pytest.mark.parametrize("quiet_first", [False, True])
def test_speak_answers_turned_on_again_is_heard_in_the_live_that_runs(quiet_first, capsys):
    import json

    from test_live_control import local_session

    async def run():
        async def tts(text):
            asked.append(text)
            yield b"\x01\x01"

        async def switch(on):
            await s.receive(json.dumps({"type": "live.speak", "data": {"on": on}}))

        asked = []
        s, _ = local_session()
        await s.live_start(speak=True)
        live, fake = s.live, s.live.backend
        live.backend = b = LocalLiveBackend(tts=tts)
        b.host = live
        try:
            if quiet_first:
                await b._handle_self_control("mute_voice")
            await switch(False)
            await b._say("Nobody hears this.")
            assert not asked and not b._voices and "voice: silent, turned off" in capsys.readouterr().err
            await switch(True)
            await b._say("The file is there.")
            await asyncio.wait(b._voices)
            assert asked == ["The file is there."] and s.live is live and live.speak
            assert "voice: started" in capsys.readouterr().err
        finally:
            live.backend = fake
            await s.close()

    asyncio.run(run())
