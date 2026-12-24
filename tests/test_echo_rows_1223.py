"""Echo: the small controls in the row of a list, by the words of the row. The page is the one of the run of 2026-12-23
("music"): a library with four icons in each row, a queue beside it with an X, and names like "icon", "btn-moon-2"."""

import asyncio
from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.elements import ElementStore
from freefall.live import pageact, rows, shapes
from freefall.live.agent import LiveAgent
from freefall.live.local import LocalLiveBackend
from freefall.live.owl_plan import names_from
from freefall.live.resolve import Resolver
from freefall.types import Frame

W, H = 1280, 720
SONGS = [("After the Rain", "Lila Kern \u00b7 3:12"), ("Autumn Ferry", "Dana Reed \u00b7 4:01"), ("Big Yellow Van", "The Porch Cats \u00b7 2:48"), ("Blue Kitchen", "Mara Voss \u00b7 3:33"),
         ("Moonlight Bus", "Dana Reed \u00b7 3:39"), ("Moonlight Bus", "Otto & the Keys \u00b7 3:14"), ("Cold Coffee", "The Porch Cats \u00b7 2:59"), ("Come Home Early", "Dana Reed \u00b7 3:41")]
AT = {"heart": 596, "add": 619, "down": 642, "dots": 665}


def text(words, x, y, h=11, role="text"):
    return {"role": role, "title": words, "x": x, "y": y, "w": int(5.6 * len(words)), "h": h}


def button(x, y, name=None, side=19, **more):
    return {"role": "button", **({"title": name} if name else {}), "x": x - side // 2, "y": int(y) - side // 2, "w": side, "h": side, **more}


def song(i, x, y):
    return [text(SONGS[i][0], x, int(y - 9)), text(SONGS[i][1], x, int(y + 1), 9)]


def music(queue=(0, 0, 1, 6), page=True):
    out = [{"role": "button", "title": "Video of the taxi tab group", "x": 646, "y": 38, "w": 60, "h": 14}] if page else []
    out += [{"role": "document", "title": "Music", "x": 242, "y": 75, "w": 932, "h": 548}] if page else []
    out += [text("Library", 262, 117), text("Up next", 707, 117)]
    for i in range(len(SONGS)):
        y = 143 + 24.5 * i
        out += [*song(i, 262, y), button(AT["heart"], y), button(AT["add"], y, "icon"), button(AT["down"], y), button(AT["dots"], y)]
    for n, i in enumerate(queue):
        out += [*song(i, 723, 143 + 24.5 * n), button(892, 143 + 24.5 * n)]
    return out + [button(513 + 23 * k, 382, {2: "button", 5: "btn-moon-2"}.get(k)) for k in range(7)]


def draw(cands, cards=True):
    im = Image.new("RGB", (W, H), "#f4f5f7")
    d = ImageDraw.Draw(im)
    if cards:
        for box in ((254, 109, 690, 358), (701, 109, 909, 358), (254, 366, 909, 399)):
            d.rounded_rectangle(box, 6, fill="white", outline="#dcdfe4")
    else:
        d.rectangle((242, 75, 1174, 623), fill="white")
    for c in cands:
        x, y = c["x"], c["y"]
        if c["role"] == "text":
            d.text((x, y - 1), c["title"], fill="black", font_size=10)
        elif c["role"] == "button" and c["w"] == 19:
            kind = {596: 0, 619: 1, 642: 2, 665: 3}.get(x + 9, 4)
            [lambda: d.ellipse((x + 5, y + 5, x + 14, y + 14), outline="black", width=2), lambda: [d.line((x + 4, y + k, x + 14, y + k), fill="black") for k in (5, 9, 13)],
             lambda: d.polygon([(x + 5, y + 8), (x + 14, y + 8), (x + 9, y + 14)], fill="black"), lambda: [d.point((x + k, y + 9), fill="black") for k in (5, 9, 13)],
             lambda: d.line((x + 5, y + 5, x + 14, y + 14), fill="black", width=2)][kind]()
    return im


def frame(im, t=1.0):
    buf = BytesIO()
    im.save(buf, "JPEG", quality=85)
    return Frame(buf.getvalue(), W, H, t, meta={"settled": True, "window": "w"})


def table(cands, cards=True, picture=True):
    cands = rows.clean(cands)
    return rows.table(cands, np.asarray(draw(cands, cards).convert("L")) if picture else None), cands


def meant(target, cands=None, **how):
    got, cands = table(cands or music(), **how)
    said = rows.which(target, got, cands)
    return said, said.row and (said.row.texts[0]["title"], "library" if said.row.texts[0]["x"] < 700 else "queue", [c["x"] + 9 for c in said.row.controls])


# ------------------------------------------------------------------ names that are none

@pytest.mark.parametrize("name, role", [("icon", "button"), ("Button", "button"), ("btn-moon-2", "button"), ("svg", "image"), ("image", "image"), ("iconTrash", "button"),
                                        ("\ue74d", "button"), ("close-btn", "button"), ("link", "link")])
def test_a_name_from_the_code_is_no_name(name, role):
    assert rows.meaningless(name, role)
    (c,) = rows.clean([{"role": role, "title": name, "x": 0, "y": 0, "w": 9, "h": 9}])
    assert "title" not in c and c["help"] == name  # the safety gate still reads "btn-delete"


@pytest.mark.parametrize("name, role", [("Image", "button"), ("Icons and widgets", "button"), ("Link", "button"), ("Send", "button"), ("X", "button"), ("+", "button"), ("IMG_3101", "image"),
                                        ("Button up", "link"), ("7d13f80", "link"), ("SVG", "radio"), ("", "button")])
def test_a_real_name_stays(name, role):
    assert not rows.meaningless(name, role)


def test_what_is_written_on_the_page_is_never_taken_away():
    c = {"role": "text", "title": "icon", "x": 0, "y": 0, "w": 9, "h": 9}
    assert rows.clean([c]) == [c]


def test_of_a_place_in_the_code_the_last_part_is_told():
    from freefall.live.owl_plan import names_from
    from freefall.live.resolve import match_ax

    def one(role, last, x):
        return {"role": role, "id": f"DemoApp.DemoMainWindow.settingsPages.videoPage.{last}", "x": x, "y": 40, "w": 60, "h": 20}

    cands = [one("combobox", "baseResolution", 10), one("combobox", "outputResolution", 90), one("button", "resetAll", 170),
             {"role": "link", "id": "docs.python.org", "title": "docs.python.org", "x": 10, "y": 90, "w": 60, "h": 20}]
    said = " | ".join(names_from(cands))
    assert "'baseResolution'" in said and "'outputResolution'" in said and "DemoApp" not in said and "docs.python.org" in said
    assert [match_ax(t, cands)[0]["x"] for t in ("baseResolution", "combobox 'outputResolution'", "button 'resetAll'")] == [10, 90, 170]


def test_hashed_ids_are_no_names():
    (a, b) = rows.clean([{"role": "button", "id": "radix-1f3a9c2e77"}, {"role": "button", "id": "send-forward"}])
    assert "id" not in a and b["id"] == "send-forward"


# ------------------------------------------------------------------ the rows

@pytest.mark.parametrize("cards", [True, False])
def test_two_lists_side_by_side_are_two(cards):
    got, _ = table(music(), cards)
    lib = [r for r in got if r.heading and r.heading["title"] == "Library"]
    up = [r for r in got if r.heading and r.heading["title"] == "Up next"]
    assert len(lib) == 8 and len(up) == 4 and all(len(r.own) == 4 for r in lib) and all(len(r.own) == 1 for r in up)
    if cards:  # the ground between the cards says it for certain
        assert all(len(r.controls) == 4 for r in lib) and all(len(r.controls) == 1 for r in up)


@pytest.mark.parametrize("target, row", [
    ("add to queue icon next to Blue Kitchen", ("Blue Kitchen", "library")),
    ("X button next to Cold Coffee in Up next", ("Cold Coffee", "queue")),
    ("X button next to Cold Coffee (in the Up next list)", ("Cold Coffee", "queue")),
    ("heart icon beside Cold Coffee in the Library", ("Cold Coffee", "library")),
    ("add to queue icon next to Moonlight Bus by Otto & the Keys", ("Moonlight Bus", "library")),
    ("list icon right of the heart icon in the Blue Kitchen row", ("Blue Kitchen", "library")),
    ("heart icon in the row of Big Yellow Van", ("Big Yellow Van", "library")),
    ("remove from queue button, first row of Up next", ("After the Rain", "queue")),
    ("X icon in the last row of Up next", ("Cold Coffee", "queue")),
    ("remove icon at the right end of the first After the Rain row in Up next", ("After the Rain", "queue")),
    ("X button next to After the Rain in Up next", ("After the Rain", "queue")),  # twice, one like the other: the first
])
def test_the_row_a_target_means(target, row):
    said, got = meant(target)
    assert got and got[:2] == row and not said.asked


def test_the_other_words_of_the_row_tell_two_rows_apart():
    assert meant("add icon next to Moonlight Bus by Otto & the Keys")[0].row.y > meant("add icon next to Moonlight Bus by Dana Reed")[0].row.y
    said, got = meant("add icon next to Moonlight Bus")
    assert got is None and 'click @"add icon next to Moonlight Bus by Dana Reed' in said.asked and "Otto & the Keys" in said.asked


def test_the_same_words_in_two_lists_are_asked_about():
    said, got = meant("heart icon next to Cold Coffee")
    assert got is None and said.asked == ('"Cold Coffee" stands in 2 lists and nothing was clicked. Say which: click @"heart icon next to Cold Coffee in Library", '
                                          'or click @"heart icon next to Cold Coffee in Up next"')
    for way in ("Library", "Up next"):  # what it proposes is understood
        assert meant(f"heart icon next to Cold Coffee in {way}")[1]


def test_words_that_are_not_in_that_list():
    said, got = meant("X button next to Blue Kitchen in Up next")
    assert got is None and 'only in "Library"' in said.asked


def test_a_row_that_does_not_show_is_not_another_row():
    said, got = meant("add to queue icon next to Harbour Lights")
    assert got is None and said.absent == "Harbour Lights" and not said.asked
    assert meant("the arrow next to the profile picture")[0].absent == ""  # a description, not the words of a row


@pytest.mark.parametrize("target", ["Up next", "sleep timer icon", "Save in Documents", "Library", "Play", "search icon in Google Chrome", "blue square, top row, second"])
def test_other_targets_are_left_alone(target):
    said, got = meant(target)
    assert got is None and not said.asked and not said.absent


def test_a_table_with_lines_between_its_columns_is_one_row():
    cands = [text(t, x, 40) for t, x in (("Name", 40), ("Size", 300), ("Changed", 420))]
    for i, n in enumerate(("Report.pdf", "Holiday plan.docx", "Budget.xlsx")):
        y = 70 + 30 * i
        cands += [text(n, 40, y - 5), text("214 KB", 300, y - 5), text("Yesterday", 420, y - 5), button(560, y), button(584, y)]
    im = Image.new("L", (W, H), 255)
    for x in (290, 410, 540):
        ImageDraw.Draw(im).line((x, 0, x, 200), fill=200)
    got = rows.table(cands, np.asarray(im))
    assert len(got) == 3 and all(len(r.controls) == len(r.own) == 2 for r in got)
    assert rows.which("trash icon next to Holiday plan.docx", got, cands).row is got[1]


def test_one_list_under_the_other():
    cands = [text("Today", 40, 20)]
    for i, n in enumerate(("Buy milk", "Call Ana")):
        cands += [text(n, 40, 50 + 26 * i), button(300, 55 + 26 * i)]
    cands.append(text("Tomorrow", 40, 120))
    for i, n in enumerate(("Buy milk", "Pay rent")):
        cands += [text(n, 40, 150 + 26 * i), button(300, 155 + 26 * i)]
    got = rows.table(cands)
    assert [r.heading["title"] for r in got] == ["Today", "Today", "Tomorrow", "Tomorrow"]
    assert rows.which("bin icon next to Buy milk in Tomorrow", got, cands).row is got[2] and "Today" in rows.which("bin icon next to Buy milk", got, cands).asked


# ------------------------------------------------------------------ what the planner reads

def planner_list(cands):
    async def go():
        a = SimpleNamespace(s=SimpleNamespace(displays={}, capabilities=()), _shapes=None)
        cands_ = rows.clean(cands)
        return names_from(cands_), await shapes.names(a, frame(draw(cands_)), cands_)
    return asyncio.run(go())


def test_the_lists_are_told_by_their_rows_and_not_by_the_browsers_bar():
    named, more = planner_list(music())
    assert more[-2:] == ['each of the 8 rows of "Library" has 4 icons without names: say "<what it shows> icon next to After the Rain in Library"',
                         'each of the 4 rows of "Up next" has 1 icon without a name: say "<what it shows> icon next to After the Rain in Up next"']
    assert not any("taxi" in m or "squares" in m for m in more)
    assert not any("'icon'" in n or "'button'" in n or "btn-" in n for n in named)


# ------------------------------------------------------------------ in a task

class Screen:
    """The page: the plus puts a song into the queue, the X takes one out."""

    def __init__(self, queue=(0, 0, 1, 6)):
        self.queue, self.liked, self.sent, self.ring = list(queue), [], [], FrameRing()
        self.push()

    def cands(self):
        return music(self.queue)

    def push(self):
        self.ring.push(frame(draw(self.cands()), len(self.sent) + 1.0))

    async def act(self, lines):
        if hasattr(lines, "check") and (problem := await lines.check()):
            return [f"{lines[0]} (error: {problem})"]
        self.sent.append(lines[0])
        x, y = map(int, lines[0].split()[1:3])
        n = round((y - 143) / 24.5)
        if abs(x - 892) < 10 and n < len(self.queue):
            del self.queue[n]
        elif abs(x - AT["add"]) < 10:
            self.queue.append(n)
        elif abs(x - AT["heart"]) < 10:
            self.liked.append(n)
        self.push()
        return [f"{lines[0]} (ok)"]


def run(screen, lines, sight=None, monkeypatch=None, whole=None, yes=None, asked=None):
    looks = []

    async def shows(agent, frame_, box, what, brief=False):
        if asked is not None:
            asked.append((what, tuple(map(int, box))))
        return yes(what, box) if yes else (None, "")

    async def look_at(agent, frame_, box, margin, what, cells=None):
        looks.append((what, tuple(map(int, box))))
        return sight(what, box) if sight else None

    async def go():
        async def ax_query():
            return screen.cands()

        async def emit(*a, **k):
            pass

        class NoModel:
            name, down = "test", False

            async def locate(self, target, frame):
                if whole:
                    return whole
                pytest.fail(f"the whole screen was searched for {target!r}")

        session = SimpleNamespace(ring=screen.ring, clock=SessionClock(), state={"front_program": "chrome.exe"}, capabilities={"settled"}, displays={},
                                  cfg=SimpleNamespace(operator="owl:http://127.0.0.1:9", provider="fake:plan"), emit=emit, held=set(),
                                  live_turn=lambda: nullcontext(True), live_act=screen.act)
        a = LiveAgent(session, LocalLiveBackend("owl"), Resolver(ax_query, NoModel(), screen.ring.newest, ring=screen.ring, elements=ElementStore()), None)
        return await a._run_lines(tuple(lines))

    monkeypatch.setattr(shapes, "look_at", look_at)
    monkeypatch.setattr(shapes, "shows", shows)
    return asyncio.run(go()), looks


def test_the_one_control_of_a_row_is_looked_at_once_and_x_times_finds_it_again(monkeypatch):
    s, asked = Screen((0, 0, 0, 1, 6)), []
    out, looks = run(s, ['click @"X button next to Autumn Ferry in Up next"', 'click @"X button next to After the Rain in Up next"'], monkeypatch=monkeypatch,
                     yes=lambda what, box: (0.9, ""), asked=asked)
    assert out["ok"] and s.queue == [0, 0, 6] and not looks
    assert [a[0] for a in asked] == ["x"], "the same drawing in the next row is known"
    s = Screen((1, 0, 6, 0, 0))
    out, _ = run(s, pageact.spelled_out('click @"X button next to After the Rain in Up next" x3'), monkeypatch=monkeypatch, yes=lambda what, box: (0.9, ""))
    assert out["ok"] and s.queue == [1, 6], (out, s.sent)


def test_the_one_control_of_a_row_that_shows_something_else_is_not_clicked(monkeypatch):
    s = Screen((0, 1, 6))
    out, _ = run(s, ['click @"heart icon next to Autumn Ferry in Up next"'], monkeypatch=monkeypatch, yes=lambda what, box: (0.004, "trash can"))
    assert not out["ok"] and not s.sent and '"trash can"' in out["error"] and 'click @"icon 1 next to Autumn Ferry"' in out["error"]


def test_nobody_could_look_then_it_goes_the_old_way(monkeypatch):
    s = Screen((0, 1, 6))
    out, _ = run(s, ['click @"heart icon next to Autumn Ferry in Up next"'], monkeypatch=monkeypatch, whole=(300 / W, 600 / H, 0.9))
    assert s.queue == [0, 1, 6], (out, s.sent)


@pytest.mark.parametrize("said, named, p", [("heart icon", "Like", 0.004), ("Add to cart button", "Add", 0.004), ("edit icon", "Rename", 0.004), ("edit icon", "Rename", 0.2)])
def test_the_bin_is_not_taken_for_the_named_button_beside_it(monkeypatch, said, named, p):
    """A review of 2026-12-23: a named button and one icon without a name in each row; the bin was clicked for all of these."""
    class Shop(Screen):
        def cands(self):
            out = [{"role": "document", "title": "Shop", "x": 242, "y": 75, "w": 932, "h": 548}]
            for i in range(5):
                out += [*song(i, 262, 143 + 30 * i), button(560, 143 + 30 * i, named), button(892, 143 + 30 * i)]
            return out

    s = Shop(())
    run(s, [f'click @"{said} next to {SONGS[2][0]}"'], monkeypatch=monkeypatch, yes=lambda what, box: (p, "trash can"), whole=(300 / W, 600 / H, 0.9))
    assert not any(abs(int(x.split()[1]) - 892) < 12 for x in s.sent if x.startswith("click")), s.sent


def test_only_the_row_is_looked_at_and_the_nearest_icon_is_taken(monkeypatch):
    s = Screen(())
    out, looks = run(s, [f'click @"add to queue icon next to {SONGS[i][0]}"' for i in (3, 2, 7)], lambda what, box: (AT["add"] + 9, box[1] + 5), monkeypatch)
    assert out["ok"] and s.queue == [3, 2, 7]
    assert len(looks) == 1 and looks[0][0] == "add to queue icon", "the same icon in the next row is known"
    assert looks[0][1][1] >= 200 and looks[0][1][3] <= 24, "one row, not the screen"


def test_no_answer_is_a_question_and_no_click(monkeypatch):
    s = Screen(())
    out, looks = run(s, ['click @"add to queue icon next to Blue Kitchen"'], monkeypatch=monkeypatch)
    assert not out["ok"] and not s.sent and "4 icons" in out["error"] and "Blue Kitchen" in out["error"] and len(looks) == 2


def test_two_lists_nothing_clicked(monkeypatch):
    s = Screen()
    out, looks = run(s, ['click @"heart icon next to Cold Coffee"'], monkeypatch=monkeypatch)
    assert not out["ok"] and not s.sent and not looks and "in Up next" in out["error"]


def test_a_row_that_does_not_show_is_no_click(monkeypatch):
    s = Screen()
    out, looks = run(s, ['click @"add to queue icon next to Harbour Lights"'], monkeypatch=monkeypatch)
    assert not out["ok"] and not s.sent and not looks and 'scroll to @"Harbour Lights"' in out["error"]


def test_a_thing_with_that_name_elsewhere_is_left_to_the_usual_way(monkeypatch):
    s = Screen(())
    usual = s.cands
    s.cands = lambda: [*usual(), {"role": "menuitem", "title": "Show the album", "x": 700, "y": 450, "w": 120, "h": 20}]
    out, looks = run(s, ['click @"Show the album next to Blue Kitchen"'], lambda what, box: (AT["add"], box[1]), monkeypatch, whole=(760, 460))
    assert out["ok"] and s.sent == ["click 760 460"], (out, s.sent)


def test_the_number_and_the_words_of_the_code_need_no_look(monkeypatch):
    s = Screen(())
    out, looks = run(s, ['click @"heart, icon 1 next to Blue Kitchen"'], monkeypatch=monkeypatch)
    assert out["ok"] and s.liked == [3] and not looks


@pytest.mark.parametrize("answer, x", [("200 500", 596), ("410 500", 619), ("990 500", 665), ("none", None)])
def test_the_click_model_sees_the_icons_of_the_row_apart(answer, x):
    """A close-up in the screen's real pixels, twice as fine as the frame: the four icons of one row, and nothing else."""
    import httpx

    from freefall.live.crop import decode
    from freefall.live.resolve import SwoopGrounder

    seen, asked = [], []
    cands = music(())
    whole = draw(cands).resize((2 * W, 2 * H))

    def reply(request):
        if request.url.path.endswith("lora-adapters"):
            return httpx.Response(200, json=[])
        seen.append(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    async def capture_crop(frame_, rect):
        asked.append(rect)
        x0, y0, w, h = (2 * v for v in rect)
        buf = BytesIO()
        whole.crop((x0, y0, x0 + w, y0 + h)).save(buf, "JPEG", quality=95)
        return decode(buf.getvalue(), [x0, y0, w, h], [2 * W, 2 * H], frame_, rect)

    async def go():
        grounder = SwoopGrounder("minicpm:http://127.0.0.1:9/v1", transport=httpx.MockTransport(reply))
        a = SimpleNamespace(s=SimpleNamespace(capabilities=("capture.crop",), capture_crop=capture_crop), resolver=SimpleNamespace(grounder=grounder))
        r = next(r for r in table(cands)[0] if r.texts[0]["title"] == "Blue Kitchen")
        f = frame(draw(cands))
        return await rows._by_sight(a, f, np.asarray(draw(cands).convert("L")), r, r.own, "add to queue icon")

    hit = asyncio.run(go())
    assert (hit and hit["x"] + 9) == x and len(seen) == (1 if x else 2) and asked[0][3] <= 32 and asked[0][2] <= 110
