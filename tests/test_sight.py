"""Echo: the sharp part of the screen, for the click model's second look and for the planner after a miss (live/sight.py)."""
import asyncio
import json
import time
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from freefall.capture.ring import FrameRing
from freefall.live import sight
from freefall.live.crop import Crop, decode
from freefall.live.resolve import Resolver, SwoopGrounder, hidden_name
from freefall.live.sight import Win, in_frame, place, together, view, words
from freefall.types import Frame

EDGE = Win(10, 1, 0, "Chrome_WidgetWin_1", (300, 200, 1200, 944), "Page - Work - Edge", "msedge")
NOTES = Win(20, 2, 0, "Notepad", (1400, 100, 2300, 900), "list.txt - Notepad", "notepad")
DESK = Win(90, 9, 0, "Progman", (0, 0, 2560, 1440), "Program Manager", "explorer")
BAR = Win(91, 9, 0, "Shell_TrayWnd", (0, 1392, 2560, 1440))


def jpeg(w, h, color="white"):
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


def shot(win=EDGE, size=(2560, 1440), origin=(0, 0), wide=1280, t=0.0, **meta):
    """(a frame of that monitor as the PC sends it, the displays of the session)"""
    w = min(wide, size[0])
    h = round(size[1] * w / size[0])
    stamp = {"window": f"{win.hwnd}:{win.pid}:7:[{', '.join(map(str, win.rect))}]"} if win else {}
    return (Frame(jpeg(w, h), w, h, t, meta={"display": 1, "scale": w / size[0], **stamp, **meta}),
            {1: {"id": 1, "origin": list(origin), "width_pt": size[0], "height_pt": size[1], "scale": 1.0}})


def seen(v, frame, size, origin=(0, 0)):
    """The real pixels a view shows."""
    x, y, w, h = v.rect
    k = size[0] / frame.width
    return origin[0] + x * k, origin[1] + y * k, origin[0] + (x + w) * k, origin[1] + (y + h) * k


# ------------------------------------------------------------------ which windows

def test_a_small_window_is_shown_at_full_resolution_and_the_rest_is_told():
    f, d = shot()
    v = view(f, d, [EDGE, NOTES, BAR, DESK])
    assert v.size == (900, 744)  # it was 450 x 372 in the whole picture
    l, t, r, b = seen(v, f, (2560, 1440))
    assert l <= 300 and t <= 200 and r >= 1200 and b >= 944 and r - l <= 904
    assert words(v.others) == '. The picture shows only this window; also open: notepad "list.txt - Notepad"'


def test_dialogs_menus_and_the_owner_belong_to_it():
    dialog = Win(11, 1, 10, "#32770", (1100, 850, 1500, 1050), "Save as")
    menu = Win(12, 5, 0, "#32768", (280, 180, 500, 500))
    tip = Win(13, 6, 0, "Notifier", (400, 400, 500, 500), "New mail", "mail")  # another program's, over it
    far = Win(14, 1, 0, "Chrome_WidgetWin_1", (1900, 1000, 2400, 1300), "Other - Edge", "msedge")
    wins = [menu, tip, dialog, EDGE, far, NOTES, DESK]
    assert together(10, EDGE.rect, wins) == [menu, dialog, EDGE]
    assert together(11, dialog.rect, wins) == [dialog, EDGE]  # the dialog is in front: its window is still shown
    assert together(77, (0, 0, 9, 9), wins) == []
    below = Win(15, 1, 0, "Chrome_WidgetWin_1", (350, 250, 1100, 900), "Behind - Edge", "msedge")
    assert below not in together(10, EDGE.rect, [EDGE, below])
    f, d = shot()
    l, t, r, b = seen(view(f, d, wins), f, (2560, 1440))
    assert l <= 280 and t <= 180 and r >= 1500 and b >= 1050


def test_windows_that_own_each_other_do_not_hang():
    a, b = Win(1, 1, 2, "A", (0, 0, 9, 9)), Win(2, 1, 1, "B", (0, 0, 9, 9))
    assert a in together(1, a.rect, [a, b])


@pytest.mark.parametrize("goal, front", [
    ("Put the icon on the desktop", EDGE), ("Open it from the taskbar", EDGE), ("Put both windows side by side", EDGE),
    ("arrastra el archivo al escritorio", EDGE), ("copy the total into notepad", EDGE), ("copy it from list.txt", EDGE),
    ("Sort the list", DESK), ("Sort the list", BAR), ("Sort the list", None),
    ("Sort the list", Win(10, 1, 0, "Chrome_WidgetWin_1", (0, 0, 2560, 1392), "Page - Edge", "msedge")),  # maximised
])
def test_the_whole_screen_stays_when_it_is_needed_or_the_window_fills_it(goal, front):
    f, d = shot(front)
    assert view(f, d, [front or EDGE, NOTES, BAR, DESK], goal) is None


def test_an_app_that_is_only_named_but_not_visible_does_not_matter():
    f, d = shot()
    hidden = Win(20, 2, 0, "Notepad", (310, 210, 1100, 900), "list.txt - Notepad", "notepad")
    assert view(f, d, [EDGE, hidden, DESK], "copy the total into notepad") is not None


def test_uncertain_frames_show_everything():
    for meta in ({"region": [0, 0, 900, 700]}, {"display": 3}, {"scale": 0.8}, {"window": "background"}):
        f, d = shot()
        f.meta.update(meta)
        assert view(f, d, [EDGE]) is None


def test_a_tiny_dialog_comes_with_what_is_around_it():
    tiny = Win(30, 3, 0, "#32770", (2400, 1300, 2560, 1400), "Ready?", "setup")
    f, d = shot(tiny)
    v = view(f, d, [tiny, DESK])
    assert v.size == (640, 400) and seen(v, f, (2560, 1440))[2:] == (2560, 1440)


# ------------------------------------------------------------------ places, on every monitor

MONITORS = [((1280, 720), (0, 0)), ((1366, 768), (0, 0)), ((1920, 1080), (0, 0)), ((1920, 1200), (-1920, -120)), ((2560, 1440), (0, 0)),
            ((3440, 1440), (2560, 0)), ((3840, 2160), (-3840, 300)), ((1440, 2560), (2560, -400))]


@pytest.mark.parametrize("size, origin", MONITORS)
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])  # the display scale: the same window has more pixels
def test_a_point_in_the_close_up_is_the_same_point_on_the_screen(size, origin, scale):
    l, t = origin[0] + size[0] // 5, origin[1] + size[1] // 5
    win = Win(10, 1, 0, "App", (l, t, min(origin[0] + size[0], l + round(500 * scale)), min(origin[1] + size[1], t + round(380 * scale))), "App", "app")
    f, d = shot(win, size, origin)
    screen, there = place(f, d)
    assert screen == size
    x, y, w, h = rect = in_frame(there, screen, f)
    # what the PC does (clients/windows/src/win/frame.rs native_rect): outward to whole real pixels
    real = [x * size[0] // f.width, y * size[1] // f.height]
    real += [-(-(x + w) * size[0] // f.width) - real[0], -(-(y + h) * size[1] // f.height) - real[1]]
    part = decode(jpeg(real[2], real[3]), real, list(size), f, rect)
    assert part is not None
    for wx, wy in ((0.03, 0.04), (0.5, 0.5), (0.97, 0.96)):  # a spot in the window -> in the picture -> back on the screen
        px, py = win.rect[0] + wx * (win.rect[2] - win.rect[0]), win.rect[1] + wy * (win.rect[3] - win.rect[1])
        u, v = part.project((px - origin[0] - real[0]) / real[2], (py - origin[1] - real[1]) / real[3])
        assert abs(origin[0] + u * size[0] - px) < 0.01 and abs(origin[1] + v * size[1] - py) < 0.01


@pytest.mark.parametrize("size, origin", MONITORS)
def test_the_picture_never_costs_more_than_the_whole_screen(size, origin):
    for w in range(200, size[0], 170):
        for h in range(150, size[1], 130):
            win = Win(10, 1, 0, "App", (origin[0] + 20, origin[1] + 20, origin[0] + 20 + w, origin[1] + 20 + h), "App", "app")
            f, d = shot(win, size, origin)
            if v := view(f, d, [win]):
                assert v.size[0] * v.size[1] <= f.width * f.height * 1.003 and max(v.size) <= 1280
                assert v.size[0] / (v.rect[2] * size[0] / f.width) >= 1.15 * f.width / size[0]  # and it is sharper


# ------------------------------------------------------------------ the picture of a step

def agent(frame, displays, answer=True, **more):
    ring = FrameRing()
    ring.push(frame)
    asked = []

    async def capture_crop(f, rect):
        asked.append((f.seq, rect))
        if not answer:
            return None
        k = displays[1]["width_pt"] / f.width
        part = [round(v * k) for v in rect]
        return Crop(Image.new("RGB", part[2:], "red"), tuple(part), (displays[1]["width_pt"], displays[1]["height_pt"]))

    s = SimpleNamespace(ring=ring, displays=displays, capabilities=["capture.crop"], capture_crop=capture_crop,
                        clock=SimpleNamespace(now=lambda: 100.0))
    return SimpleNamespace(s=s, asked=asked, **more)


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr(sight, "windows", lambda: [EDGE, NOTES, DESK])
    monkeypatch.setattr(sight.sys, "platform", "win32")
    monkeypatch.delenv("ECHO_PLAN_WINDOW", raising=False)


def test_a_planner_on_this_pc_gets_the_close_up_only_after_a_miss(desktop, monkeypatch):
    from freefall.live.owl_plan import shrink_cloud_frame

    f, d = shot()
    a = agent(f, d)
    a._small_planner = True
    assert asyncio.run(sight.look(a, f, "Sort the list", missed=False)) == (f, "") and not a.asked
    got, about = asyncio.run(sight.look(a, f, "Sort the list", missed=True))
    assert (got.width, got.height) == (900, 744) and "also open: notepad" in about
    assert shrink_cloud_frame(got, 960) is got and (f.width, f.height) == (1280, 720)
    assert asyncio.run(sight.look(a, f, "Sort the list", missed=True, whole=True)) == (f, "")
    monkeypatch.setenv("ECHO_PLAN_WINDOW", "0")
    assert asyncio.run(sight.look(a, f, "Sort the list", missed=True)) == (f, "")
    monkeypatch.setenv("ECHO_PLAN_WINDOW", "1")
    assert asyncio.run(sight.look(a, f, "Sort the list", missed=False))[0] is not f
    monkeypatch.delenv("ECHO_PLAN_WINDOW")
    a._small_planner = False  # one in the cloud: on every step, as sharp as it can see
    got, _ = asyncio.run(sight.look(a, f, "Sort the list", missed=False))
    assert got is not f and max(got.width, got.height) <= sight.EDGE


def test_without_a_close_up_the_whole_screen_is_sent(desktop, monkeypatch):
    f, d = shot()
    assert asyncio.run(sight.look(agent(f, d, answer=False), f, "Sort")) == (f, "")
    a = agent(f, d)

    async def slow(*_):
        await asyncio.sleep(5)

    a.s.capture_crop = slow
    monkeypatch.setattr(sight, "WAIT_S", 0.05)
    t = time.monotonic()
    assert asyncio.run(sight.look(a, f, "Sort")) == (f, "") and time.monotonic() - t < 1
    a.s.capabilities = []
    assert asyncio.run(sight.look(a, f, "Sort")) == (f, "")


def test_the_first_picture_is_from_after_the_request():
    async def run():
        old, d = shot(t=99.0)
        new, _ = shot(t=100.05)
        a = agent(old, d, user_t=time.monotonic())
        asyncio.get_running_loop().call_later(0.05, a.s.ring.push, new)
        assert await sight.fresh(a, old) is new
        a = agent(old, d, user_t=time.monotonic() - 0.25)  # nothing changed: only the rest of the time is waited
        t = time.monotonic()
        assert await sight.fresh(a, old) is old and time.monotonic() - t < 0.2
        a = agent(new, d, user_t=time.monotonic())
        t = time.monotonic()
        assert await sight.fresh(a, old) is new and time.monotonic() - t < 0.03
    asyncio.run(run())


# ------------------------------------------------------------------ the click model's second look

def answers(sent, first, second, sure):
    """A click server that says `first` for the frame and `second` for the close-up."""
    def handle(req):
        if not req.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json=[])
        body = json.loads(req.content)
        sent.append(body)
        said = first if len(sent) == 1 else second
        top = [{"token": c, "logprob": 0.0 if sure else -3.0, "top_logprobs": [{"token": c, "logprob": 0.0 if sure else -3.0}]} for c in said]
        return httpx.Response(200, json={"choices": [{"message": {"content": said}, "logprobs": {"content": top}}]})
    return httpx.MockTransport(handle)


def click(target, first, second, sure=False, win=EDGE, native=True):
    f, d = shot(win)
    a, sent = agent(f, d, answer=native), []
    g = SwoopGrounder("minicpm:http://x:1/v1", transport=answers(sent, first, second, sure))
    g.capture_crop, g.place = a.s.capture_crop, lambda frame: place(frame, d)
    return asyncio.run(g.locate(target, f)), a.asked, g.looks, len(sent)


@pytest.fixture
def two_looks(monkeypatch):
    monkeypatch.setenv("ECHO_ONE_LOOK", "0")


def test_a_small_window_takes_one_sharp_look():
    p, asked, looks, n = click("top-right cell of the board", "900 100", "")
    assert n == 1 and asked[0][1] == (150, 100, 450, 372) and looks["mode"] == "window" and looks["wh"] == [900, 744]
    assert abs(p[0] - (150 + 0.9 * 450)) <= 1 and abs(p[1] - (100 + 0.1 * 372)) <= 1


def test_the_same_thing_again_is_looked_for_another_way():
    f, d = shot(EDGE)
    a, sent = agent(f, d), []
    g = SwoopGrounder("minicpm:http://x:1/v1", transport=answers(sent, "500 500", "500 500", False))
    g.capture_crop, g.place = a.s.capture_crop, lambda frame: place(frame, d)

    async def run():
        for want in ("window", "default", "window"):
            await g.locate("trash icon", f)
            assert g.looks["mode"] == want
    asyncio.run(run())


def test_something_outside_the_small_window_is_looked_for_on_the_whole_screen():
    assert click("Recycle Bin", "900 950", "500 500")[2]["mode"] != "window"
    assert click("the taskbar clock", "900 950", "500 500")[2]["mode"] != "window"
    big = Win(10, 1, 0, "App", (0, 0, 2560, 1392), "App", "app")
    assert click("top-right cell", "500 500", "500 500", win=big)[2]["mode"] != "window"


def test_an_unsure_first_look_shows_the_whole_small_window_sharp(two_looks):
    p, asked, looks, n = click("top-right cell of the board", "250 400", "900 100")
    assert n == 2 and asked[0][1] == (150, 100, 450, 372)  # the window, in frame pixels
    assert abs(p[0] - (150 + 0.9 * 450)) <= 1 and abs(p[1] - (100 + 0.1 * 372)) <= 1  # far from the first answer
    assert looks["sharp"] and looks["wh"] == [900, 744] and looks["second"]


def test_a_sure_first_look_in_the_middle_costs_nothing_more(two_looks):
    p, asked, looks, n = click("the big picture", "250 400", "900 100", sure=True)
    assert n == 1 and not asked and abs(p[0] - 320) <= 1 and abs(p[1] - 288) <= 1 and looks["second"] is None


def test_a_sure_small_control_is_looked_at_in_real_pixels(two_looks):
    _, asked, looks, _ = click("Save button", "250 400", "500 500", sure=True)
    w, h = asked[0][1][2:]
    assert 384 <= w <= 385 and 256 <= h <= 257 and looks["sharp"]  # 768 x 512 real pixels: it was 768 x 512 of the small picture


def test_a_big_window_or_a_place_outside_is_looked_at_around_the_first_answer(two_looks):
    big = Win(10, 1, 0, "App", (0, 0, 2560, 1392), "App", "app")
    for asked in (click("top-right cell", "500 500", "500 500", win=big)[1], click("top-right cell", "900 500", "500 500")[1]):
        w, h = asked[0][1][2:]  # the second: the first answer is not in the window
        assert 384 <= w <= 385 and 256 <= h <= 257


def test_a_refused_close_up_is_asked_for_once_and_cut_from_the_frame(two_looks):
    p, asked, looks, n = click("top-right cell of the board", "450 400", "500 500", native=False)
    assert len(asked) == 1 and n == 2 and not looks["sharp"] and abs(p[0] - 576) <= 2 and abs(p[1] - 288) <= 2


# ------------------------------------------------------------------ names from the page's code

def test_a_name_that_only_the_code_has_is_not_looked_for_on_the_picture():
    cands = [{"role": "image", "id": "cell-0", "x": 1, "y": 1, "w": 9, "h": 9}, {"role": "image", "id": "cell-4", "x": 30, "y": 1, "w": 9, "h": 9}]
    assert hidden_name("cell-2", cands) and hidden_name("image 'cell-2'", cands) and hidden_name("cell-2 image in the top right", cands)
    assert not hidden_name("cell-4", cands) and not hidden_name("top right cell", cands) and not hidden_name("chapter 2", cands)
    assert not hidden_name("cell-2", [{**c, "title": "Cell"} for c in cands]) and not hidden_name("cell-2", [])

    class Never:
        name = "x"

        async def locate(self, *_):
            raise AssertionError("asked the click model")

    async def ax():
        return cands

    f, _ = shot()
    r = Resolver(ax, Never(), lambda: f)
    assert asyncio.run(r.find("cell-2")) is None
    assert asyncio.run(r.find("cell-4")).via.startswith("ax")


# ------------------------------------------------------------------ close-ups while frames keep coming

def test_a_close_up_is_asked_for_the_newest_frame_of_the_same_view():
    from freefall.config import Config
    from freefall.server.session import Session

    async def run():
        s = Session(Config(provider="fake:demo", decider="fake"), SimpleNamespace())
        s.capabilities = ["capture.crop"]
        f, d = shot()
        s.ring.push(f)
        beat, _ = shot(t=1.0)
        asked, newer = [], []

        async def request(key, kind, wait, **q):
            asked.append(q["seq"])
            if newer:  # one more came while this was on its way: the PC says no
                s.ring.push(newer.pop())
                return {"seq": q["seq"]}
            return {"seq": q["seq"]} if q["seq"] != s.ring.seq else {
                "seq": q["seq"], "rect": [40, 40, 200, 100], "size": [2560, 1440], "jpeg": __import__("base64").b64encode(jpeg(200, 100)).decode()}

        s.request = request
        s.ring.push(beat)
        assert (await s.capture_crop(f, (20, 20, 100, 50))).image.size == (200, 100) and asked == [beat.seq]
        asked.clear()
        newer.append(shot(t=2.0)[0])
        assert await s.capture_crop(f, (20, 20, 100, 50)) and len(asked) == 2
        asked.clear()
        s.ring.push(shot(NOTES, t=3.0)[0])  # another window came to the front: not the same place any more
        assert await s.capture_crop(f, (20, 20, 100, 50)) is None and asked == [f.seq]

    asyncio.run(run())


def test_a_folder_with_echos_name_is_not_its_window():
    from freefall.live.sight import _named

    cloud = Win(30, 7, 0, "EchoBar", (1100, 1200, 1500, 1300), "Echo", "echo")
    assert not _named(r"put it in Documents\Echo Tests\route", "msedge", [cloud])
    assert _named("copy the list from notepad", "msedge", [cloud, NOTES])
