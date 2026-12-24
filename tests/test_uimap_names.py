"""One map, written with English names, on PCs that show another language."""
from __future__ import annotations

import copy
import json
import struct

import pytest

from freefall.live import uimap, uimap_names as names, uimap_programs as programs, uimap_text as text
from freefall.live.uimap_explore import confirm

V = {"status": "verified", "langs": ["en"], "ok": 2}
MAP = {
    "format": 1, "app": "photos", "exe": ["microsoft.photos"], "title": "Photos", "seen_version": "1",
    "names": {"Resize": {"res": "ResizeText"}, "Width": {"es": "Ancho"}, "Save": {"id": "SaveButton"}, "Resize image": {"es": "Cambiar tama\u00f1o"}, "File": {"es": "Archivo"},
              "Photos": {"any": True}, "ctrl+s": {"es": "ctrl+g"}},
    "screens": {"main": {"kind": "main", "mark": ["menu File", {"kind": "button", "id": "Zoom"}], **V},
                "resize": {"kind": "dialog", "mark": ["window Resize image", "field Width"], **V}},
    "links": [{"from": "main", "how": ["menu File", "item Resize"], "to": "resize", "key": "ctrl+r", "key_ok": True, **V}],
    "facts": [{"text": "A copy keeps the original picture as it was.", **V}, {"text": "Resize changes the picture on the disk only after saving.", **V},
              {"text": "A picture is saved with ctrl+k.", **V}],
    "programs": {
        "resize_to": {"args": ["width"], "needs": {"screen": "main"}, "lines": ['click @"File"', 'click @"Resize"', 'wait for "Resize image" 5', 'fill "Width" "{width}"'],
                      "after": {"equals": {"Width": "{width}"}}, "changes": "document", **V},
        "save_it": {"needs": {"screen": "main"}, "lines": ["press ctrl+s", "wait gone \"Width\""], "after": {"gone": "Width"}, "changes": "document", **V},
        "save_button": {"needs": {"screen": "main"}, "lines": ["press escape", 'click @"Save"'], "after": {"screen": "main"}, "changes": "document", **V},
        "odd": {"needs": {"screen": "main"}, "lines": ["press escape", 'click @"Sparkle"'], "after": {"see_any": ["Done", "Width"]}, "changes": "none", **V},
        "by_key": {"needs": {"screen": "main"}, "lines": ["press f11", "press escape"], "after": {"screen": "main"}, "changes": "none", **V}}}


def read(ref):
    return {"ResizeText": "&Redimensionar..."}.get(ref, "")


def tree(file, extra=(), zoom="Zoom"):
    return uimap.seen([{"role": "menuitem", "title": file}, {"role": "button", "title": zoom, "id": "Zoom"}, *extra], "Photos")


def here(lang, reads=read):
    assert uimap.problems(MAP)[0] == []
    return names.localize(MAP, lang, reads, common={})


def test_english_stays_as_written():
    m = here("en-US")
    assert m is MAP and programs.offered(m, tree("File"), lang="en") == list(MAP["programs"])
    assert programs.expand('do "resize_to" "800"', m, tree("File")).lines[1] == 'click @"Resize"'


def test_spanish_from_the_apps_own_words_the_table_and_the_screen():
    m, v = here("es-ES"), tree("Archivo")
    assert uimap.current_screen(m, v) == "main"
    exp = programs.expand('do "resize_to" "800"', m, v, lang="es")
    assert exp.lines == ('click @"Archivo"', 'click @"Redimensionar"', 'wait for "Cambiar tama\u00f1o" 5', 'fill "Ancho" "800"')
    assert exp.after == {"equals": {"Ancho": "800"}}
    assert programs.expand('do "save_it"', m, v, lang="es").lines[0] == "press ctrl+g"
    assert "odd" not in programs.offered(m, v, lang="es")  # nobody knows what Sparkle is called there
    # Save has a Windows id only: it works while that button is on screen, and only then.
    assert "save_button" not in programs.offered(m, v, lang="es")
    with_save = tree("Archivo", [{"role": "button", "title": "Guardar", "id": "SaveButton"}])
    assert programs.expand('do "save_button"', m, with_save, lang="es").lines == ("press escape", 'click @"Guardar"')
    said = text.now_lines(m, v, "cambiar el ancho de la foto", lang="es")
    assert "Archivo menu, then Redimensionar" in said[1] and "ctrl+r" not in said[1]  # that letter is only known for English


@pytest.mark.parametrize("lang", ["fi", "ja"])
def test_an_unknown_language_gets_only_what_is_true_everywhere(lang):
    m = here(lang, lambda ref: "")
    v = tree("Tiedosto", zoom="Zoomaus")
    assert programs.offered(m, v, lang=lang) == [] and text.now_lines(m, v, "resize the picture", lang=lang) == []
    for name in MAP["programs"]:
        assert not programs.expand(f'do "{name}" "1"', m, v, lang=lang).ok
    said = text.log_entry(m, "save a copy of the picture, resize it", v, lang=lang)
    assert "A copy keeps the original picture" in said and "Resize" not in said and "ctrl" not in said


def test_two_app_texts_that_differ_are_not_guessed_between():
    m = {**MAP, "names": {"Resize": {"res": ["A", "B"]}}}
    say = lambda reads: names.Names(m, "es", (lambda r: reads.get(r, "")) if isinstance(reads, dict) else reads, common={}).say("Resize")  # noqa: E731
    assert say({"A": "Cambiar", "B": "Ajustar"}) == "" and say(lambda r: "Cambiar") == "Cambiar"


def test_shortcuts_and_quotes():
    n = names.Names(MAP, "es", None, common={})
    assert [n.key(k) for k in ("ctrl+c", "ctrl+s", "ctrl+e", "alt+n", "f5", "ctrl+shift+tab", "enter")] == ["ctrl+c", "ctrl+g", "", "", "f5", "ctrl+shift+tab", "enter"]
    missing: set[str] = set()
    assert n.line('type "Width"', missing) == 'type "Width"' and n.line('wait for "{name}" 5', missing) == 'wait for "{name}" 5' and not missing
    tricky = names.Names({"names": {"Go": {"es": 'Ir "ya"\\'}}}, "es", None, common={})
    assert tricky.line('click @"Go"', missing) == 'click @"Ir \\"ya\\"\\\\"' and not missing


def test_bad_name_tables_are_errors():
    for bad in ({"Save": "Guardar"}, {"Save": {"spanish language": "Guardar"}}, {"Save": {"es": 5}}, {"Save": {"any": "yes"}}, []):
        assert uimap.problems({**MAP, "names": bad})[0]


def test_an_apps_own_translation_file(tmp_path, monkeypatch):
    def mo(pairs):
        ids, texts = zip(*sorted(pairs))
        data, table, off = b"", [[], []], 28 + 16 * len(ids)
        for k, group in enumerate((ids, texts)):
            for t in group:
                raw = t.encode()
                table[k] += [len(raw), off + len(data)]
                data += raw + b"\0"
        return struct.pack("<7I", 0x950412DE, 0, len(ids), 28, 28 + 8 * len(ids), 0, 0) + struct.pack(f"<{4 * len(ids)}I", *table[0], *table[1]) + data

    (tmp_path / "es").mkdir()
    (tmp_path / "es" / "app.mo").write_bytes(mo([("", "Content-Type: text/plain; charset=UTF-8\n"), ("&Tools", "&Herramientas"), ("Tools", "\u00datiles"), ("&Open File...", "Abrir &archivo...")]))
    monkeypatch.setenv("ECHO_WIN_LANG", "es-ES")
    m = {**MAP, "names": {}, "resources": {"gettext": str(tmp_path / "{lang}" / "app.mo")}}
    say = names.Names(m, "es", names.reader(m), common={}).say
    assert say("Open File") == "Abrir archivo" and say("Tools") == "" and say("Unknown") == ""  # two words for Tools: not guessed


def test_a_res_reference_can_only_read_system_texts_and_the_apps_own():
    r = names.reader({"resources": {"package": "Microsoft.Paint"}}, r"C:\Users\x\evil.exe")
    for ref in ("@C:\\temp\\bad.dll,-1", "@..\\bad.dll,-1", "@\\\\server\\share\\x.dll,-1", "{x}", "../../Other/Key", "ResizeText"):
        assert r(ref) == ""


def test_process_names_find_their_map(tmp_path):
    for name, d in (("photos.json", MAP), ("clock.json", {"app": "clock"}), ("premiere-pro.json", {"app": "adobe premiere pro"}), ("chrome.json", {"app": "chrome"}),
                    ("file_dialog.json", {"app": "file_dialog", "screens": {"dlg": {"kind": "dialog", "mark": ["button Save", "field File name"], **V}},
                                          "facts": [{"text": "A full path typed into the file name works in every folder.", **V}]}),
                    ("web_patterns.json", {"patterns": {"login": {"mark": ["field Email", "field Password"], "facts": [{"text": "Ask the user for a password.", **V}]}}})):
        (tmp_path / name).write_text(json.dumps(d), encoding="utf-8")
    lib = uimap.MapLibrary(tmp_path)
    for process, app in (("Microsoft.Photos.exe", "photos"), ("Time.exe", "clock"), ("Adobe Premiere Pro.exe", "adobe premiere pro"), ("adobe premiere pro (beta)", "adobe premiere pro"),
                         ("brave.exe", "chrome")):
        assert lib.get(process)["app"] == app, process
    assert lib.get("web_patterns") is None and lib.get("nothing.exe") is None
    save = uimap.seen([{"role": "button", "title": "Save"}, {"role": "field", "title": "File name:"}], "Save as")
    got = text.entries_for(lib, "photos", "save the picture", save)
    assert [k for k, _ in got] == ["photos", "file_dialog"] and "full path" in got[1][1]
    assert text.entries_for(lib, "photos", "save the picture", save, sent={"photos", "file_dialog"}) == []
    page = uimap.seen([{"role": "field", "title": "Email"}, {"role": "field", "title": "Password"}], "Shop")
    assert [k for k, _ in text.entries_for(lib, "chrome", "log in", page)] == ["web:login"]


def test_a_draft_is_checked_by_the_names_on_this_pc():
    draft = copy.deepcopy(MAP)
    for e in [*draft["screens"].values(), *draft["links"]]:
        e["status"] = "unverified"
    ok = {"status": "verified", "ok": 2, "langs": ["es"]}
    found = {"screens": {"main": {"kind": "main", "mark": [{"kind": "menu", "names": {"es": "Archivo"}}, {"kind": "button", "id": "Zoom", "names": {"es": "Zoom"}}], "items": [], **ok},
                         "menu_archivo": {"kind": "menu", "mark": [{"kind": "item", "names": {"es": "Redimensionar"}}], "items": [], **ok},
                         "x": {"kind": "dialog", "mark": [{"kind": "field", "names": {"es": "Ancho"}}, {"kind": "window", "names": {"es": "Cambiar tama\u00f1o"}}], "items": [], **ok}},
             "links": [{"from": "main", "how": ["menu Archivo"], "names": {"es": ["Archivo"]}, "to": "menu_archivo", "bad": 0, **ok},
                       {"from": "menu_archivo", "how": ["item Redimensionar"], "names": {"es": ["Redimensionar"]}, "to": "x", "bad": 0, **ok}]}
    out, report = confirm(draft, found, lang="es", here_=lambda m: names.localize(m, "es", read, common={}))
    assert out["links"][0]["status"] == "verified" and out["links"][0]["how"] == ["menu File", "item Resize"] and out["links"][0]["names"]["es"] == ["Archivo", "Redimensionar"]
    assert out["screens"]["resize"]["status"] == "verified" and report["screens"] == {"verified": 2}


def test_the_shared_table_points_at_windows_own_words():
    table = names.shared()
    assert {"OK", "Cancel", "Save", "Open", "File name"} <= set(table) and names.problems(table) == []
    m = {"app": "x", "programs": {"p1": {"lines": ['click @"Save"', 'click @"Sparkle"'], "after": {"gone": "Save as"}, "changes": "file"}}}
    assert names.names_in(m) == ["Save", "Save as", "Sparkle"]
    assert names.localize(m, "de", lambda r: {"@comdlg32.dll,-369": "&Speichern", "@comdlg32.dll,-385": "Speichern unter"}.get(r, ""))["programs"]["p1"]["missing_names"] == ["Sparkle"]
