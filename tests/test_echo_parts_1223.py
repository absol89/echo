import asyncio
from types import SimpleNamespace

from freefall.live.parts import missing, parts


def test_a_request_in_parts():
    assert parts("Tidy my inbox: give every bill the label Finance, and archive all the newsletters and shop offers. Leave everything else alone") == [
        "Tidy my inbox", "give every bill the label Finance", "archive all the newsletters and shop offers", "Leave everything else alone"]
    assert parts("Look up the height of the Eiffel Tower, Burj Khalifa, CN Tower and Tokyo Skytree and save them as a table") == [
        "Look up the height of the Eiffel Tower, Burj Khalifa, CN Tower and Tokyo Skytree", "save them as a table"]
    assert parts("open the calculator") == []
    assert parts("whatever", ["Label Finance: 4 bills", "Archive the rest"]) == ["Label Finance: 4 bills", "Archive the rest"]


class Decider:
    def __init__(self, *ps): self.ps = ps
    async def decide(self, qs, images=()): return [SimpleNamespace(probability=p) for p in self.ps]


def test_only_the_missing_part_is_named():
    ask = lambda *ps, plan=("a b c", "d e f"): asyncio.run(missing(Decider(*ps), object(), "x", list(plan)))
    assert ask(0.9, 0.1) == ["d e f"]
    assert ask(0.9, 0.8) == []
    assert ask(0.1, 0.1, 0.1, 0.2, plan=("a", "b", "c", "d")) == []  # "nothing at all is done" helps nobody


def test_a_check_that_fails_only_loses_the_hint():
    class Broken:
        async def decide(self, *a, **k): raise RuntimeError("down")
    assert asyncio.run(missing(Broken(), object(), "x", ["a", "b"])) == []
    assert asyncio.run(missing(None, object(), "x", ["a", "b"])) == []


def test_select_title_to_title_is_the_title():
    from freefall.live import pageact
    assert pageact.wanted('select "Fernhill jumble sale" to "Fernhill jumble sale"') == pageact.wanted('select "Fernhill jumble sale"')


def test_a_selection_that_had_to_bring_the_keyboard_back_says_so(monkeypatch):
    import base64
    from freefall.live import pageact

    async def ask(job, seconds): return ["ok", "1", base64.b64encode(b"The title").decode(), back]
    async def nothing(): return None
    monkeypatch.setattr(pageact, "_ask", ask)
    a = SimpleNamespace(wait_voice=nothing, steer_notes=[])
    for back in ("", "back"):
        done, why = asyncio.run(pageact.select(a, 'select "The title"'))
        assert not why and ("browser's own bar" in done) == bool(back)


def test_words_the_page_did_not_select_are_dragged_over(monkeypatch):
    import base64
    from freefall.live import pageact
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    asked = []

    async def ask(job, seconds):
        asked.append(job)
        return ["ok", "1", b64("first\n\u2022 last")] if job.get("told") else ["ok", "1", b64("the title"), "back", "1000 2000 3000 4000"]

    async def drag(a, ends): return ends == "1000 2000 3000 4000"
    async def nothing(): return None
    monkeypatch.setattr(pageact, "_ask", ask); monkeypatch.setattr(pageact, "_drag_over", drag)
    a = SimpleNamespace(wait_voice=nothing, steer_notes=[])
    done, why = asyncio.run(pageact.select(a, 'select "first" to "last"'))
    assert not why and "selected" in done and len(asked) == 2


def test_a_style_is_not_switched_off_by_going_over_it_again():
    from types import SimpleNamespace as NS

    from freefall.live.pageact import already

    a = NS(_held_style=("bold",))
    assert "bold already" in already(a, "press ctrl+b") and a._held_style == ()
    a._held_style = ("bold",)
    assert not already(a, "press ctrl+b")  # written again: meant
    for style, line in ((("bold",), "press ctrl+i"), ((), "press ctrl+u"), (("bold",), "press ctrl+c"), (("bold",), 'click @"Bold"')):
        assert not already(NS(_held_style=style), line)


def test_lines_that_are_boxes_of_their_own_are_marked_with_shift(monkeypatch):
    """A block editor: "selected, 93 characters", and the checklist button went to the line clicked before (2026-12-23)."""
    import base64

    from freefall.live import pageact, sight
    did = []

    ring = SimpleNamespace(now=SimpleNamespace(width=1000, height=1000))
    ring.newest = lambda: ring.now

    def looks_different():  # the picture of it comes a moment later
        asyncio.get_running_loop().call_later(0.1, lambda: setattr(ring, "now", SimpleNamespace(width=1000, height=1000)))

    async def ask(job, seconds):
        looks_different()  # the words are blue
        return ["ok", "1", base64.b64encode(b"first last").decode(), "", "1000 2000 3000 4000", "", "apart"]

    async def nothing(): return None

    async def act(p):
        await asyncio.sleep(0.15)  # the picture that comes in while a click is looked at
        if any(hit.source is not ring.now for hit, *_ in p.targets):
            return ["Live target changed"]
        did.extend(p)
        looks_different()
        return ["(refused)" if line == refused else "(ok)" for line in p]
    monkeypatch.setattr(pageact, "_ask", ask)
    monkeypatch.setattr(sight, "display_of", lambda *_: (0, 0, 1000, 1000))
    monkeypatch.setattr(sight, "stamp", lambda *_: (0, 0, (0, 0, 1000, 1000)))
    a = SimpleNamespace(wait_voice=nothing, steer_notes=[], job_id=1, s=SimpleNamespace(ring=ring, live_act=act))
    monkeypatch.setattr("freefall.live.pending.foreground", lambda s: None)
    for refused in ("", "click 300 400"):
        did.clear()
        done, why = asyncio.run(pageact.select(a, 'select "first" to "last"'))
        assert did == ["click 100 200", "hold shift", "click 300 400", "release shift"]  # the key never stays down
        assert ("marked" in done and not why) if not refused else (not done and "box of its own" in why)


def test_a_cell_is_found_by_the_row_it_is_in():
    """ "15 next to Chives" was left to the click model, which changed the row of Sage (2026-12-23)."""
    from test_echo_controls_1222 import el, mac_roles

    from freefall.live import beside
    from freefall.live.resolve import match_ax
    X = (16, 109, 271, 389, 553, 661)
    rows = [("No.", "Plant", "Kind", "Place", "In stock", "Order amount"), ("219", "Chives", "Herb", "Outdoor beds", "9", "15"), ("220", "Wisteria", "Climber", "Outdoor beds", "35", "20"),
            ("223", "Sage", "Herb", "Outdoor beds", "23", "15"), ("224", "Parsley, flat", "Herb", "Outdoor beds", "15", "15")]
    cells = [el("cell", t, x, 130 + 30 * i, 90, 29) for i, r in enumerate(rows) for x, t in zip(X, r)]
    for form in (list, mac_roles):
        table = form(cells)
        for said, at in (("15 next to Chives", (661, 160)), ("15 next to Sage", (661, 220)), ("20 next to Wisteria", (661, 190)), ("Order amount of Chives", (661, 160)),
                         ("Order amount next to Parsley, flat", (661, 250)), ("In stock for Sage", (553, 220)), ("15 cell next to Chives", (661, 160)), ("15 in the row of Sage", (661, 220))):
            got = match_ax(said, table)
            assert got and (got[0]["x"], got[0]["y"]) == at, said
        for said in ("15 next to Herb", "15 next to Parsley, flat", "20 next to Chives", "Price of Chives", "15 next to Thyme"):
            assert beside.pick(said, table) is None, said
        edit = form([*cells, el("field", "Order amount", 665, 164, 60, 20)])
        assert beside.pick("Order amount of Chives", edit) is not None


def test_a_wide_cell_is_clicked_where_its_words_are():
    import io

    from PIL import Image, ImageDraw

    from freefall.live.shapes import ink
    im = Image.new("RGB", (1000, 400), "white")
    d = ImageDraw.Draw(im)
    d.text((110, 110), "15", fill="black")
    d.line((100, 131, 499, 131), fill="grey")
    d.text((110, 210), "a text that goes on and on over the middle of its cell and further", fill="black")
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=92)
    frame = SimpleNamespace(jpeg=buf.getvalue(), width=500, height=200)  # the picture is twice as sharp as its coordinates
    x, y = ink(frame, dict(x=50, y=50, w=200, h=16))
    assert 54 <= x <= 63 and 53 <= y <= 63
    assert ink(frame, dict(x=50, y=100, w=200, h=16)) is None  # words over the middle
    assert ink(frame, dict(x=50, y=150, w=200, h=16)) is None and ink(None, dict(x=0, y=0, w=200, h=16)) is None  # empty, no picture
