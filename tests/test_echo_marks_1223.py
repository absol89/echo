"""Numbers on icons without a name (the flyer task of 2026-12-23)."""
import asyncio
from io import BytesIO
from types import SimpleNamespace as NS

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from freefall.live import controls, marks, shapes, strips
from freefall.types import Frame


def el(role, title, x, y, w=22, h=22):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h}


BAR = [el("document", "Flyer - Fernhill", 0, 50, 1568, 800), el("text", "Flyer", 14, 62, 28, 16), el("text", "Fernhill jumble sale", 218, 168, 96, 14),
       *[el("button", t, x, 100) for x, t in ((20, ""), (45, ""), (80, "format"), (105, "format"), (131, "format"), (156, "format"), (190, ""), (216, ""))],
       el("button", "Save", 790, 100), el("button", "", 700, 20)]  # the last one is the browser's


def picture(w=1568, h=853):
    buf = BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "JPEG")
    return Frame(buf.getvalue(), w, h, 1.0, seq=1)


def test_every_nameless_icon_of_the_page_has_a_number():
    ms = marks.of(BAR)
    assert [m.box[0] for m in ms] == [20, 45, 80, 105, 131, 156, 190, 216] and [m.n for m in ms] == list(range(1, 9))
    f, inside = marks.draw(picture(), ms, (1568, 853), 1568)
    assert len(inside) == 8 and f.meta["sight"] == [0, 0, 1568, 853]
    im = Image.open(BytesIO(f.jpeg))
    assert im.width == 1568 and 853 + 50 < im.height < 853 + 110  # one row of enlarged icons
    assert im.crop((216, 100, 238, 135)).getextrema()[2][0] < 60  # something dark stands under it
    assert '"#8 (' in marks.words(inside) and marks.words([]) == ""
    part = Frame(picture(600, 400).jpeg, 600, 400, 1.0, seq=1, meta={"sight": [100, 90, 300, 200]})
    assert [m.n for m in marks.draw(part, ms, (1568, 853), 1568)[1]] == [4, 5, 6, 7, 8]


def test_an_icon_that_stays_keeps_its_number():
    side = [el("button", "", 20, 100 + 28 * i) for i in range(4)]
    room = lambda x: [el("button", "", x, 104), el("button", "", x + 30, 104)]  # noqa: E731
    page = [el("document", "House", 0, 50, 1568, 800), el("text", "House", 14, 62, 28, 16)]
    first = marks.of(page + side + room(200))
    assert [m.box[:2] for m in first] == [(20, 100), (20, 128), (20, 156), (20, 184), (200, 104), (230, 104)]  # the column first
    then = marks.numbered(marks.of(page + side + room(400)), first)
    assert [m.n for m in then] == [1, 2, 3, 4, 7, 8]
    again = marks.numbered(marks.of(page + side + room(200)), then)
    assert [m.n for m in again] == [1, 2, 3, 4, 9, 10]
    past = []
    a, b = page + side + room(200), page + side + room(400)
    assert [[m.n for m in marks.again(marks.of(x), past)] for x in (a, b, a, b, a)] == [[1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 7, 8]] * 2 + [[1, 2, 3, 4, 5, 6]]
    other = [el("document", "Else", 0, 50, 1568, 800), el("text", "Else", 14, 62, 28, 16)]
    assert [m.n for m in marks.numbered(marks.of(other + room(700)), again)] == [1, 2]


def test_it_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ECHO_PLAN_MARKS", "0")
    assert marks.of(BAR) == []


@pytest.mark.parametrize("target,want", [
    ("#7 (highlighter)", (7, "highlighter")), ("icon #7", (7, "")), ("#12 bold B", (12, "bold B")), ("icon 7", (7, "")), ("icon 7 (bus)", (7, "bus")),
    ("#3: trash", (3, "trash")), ("icon 2 of mode", None), ("7 days", None), ("highlighter icon", None), ("icon 3 under Mattis amet", None),
])
def test_how_a_number_is_said(target, want):
    assert marks.said(target) == want


def agent(monkeypatch, now, sees="pen", sighted=True):
    async def look(a):
        return now

    async def really(a, frame, box):
        return sees

    monkeypatch.setattr(controls, "_look", look)
    monkeypatch.setattr(strips, "really", really)
    monkeypatch.setattr(shapes, "_sighted", lambda a: sighted)
    return NS(_marks=marks.of(BAR), s=NS(ring=NS(newest=picture)))


def test_the_numbered_icon_is_clicked_when_it_is_still_there(monkeypatch):
    a = agent(monkeypatch, BAR)
    hit, why = asyncio.run(marks.find(a, "#8 (highlighter)"))
    assert (hit.x, hit.y, why) == (227, 111, "") and hit.shows == "highlighter, pen"
    assert asyncio.run(marks.find(a, "highlighter icon")) == (None, "")
    assert "no icon" in asyncio.run(marks.find(a, "#40 (x)"))[1]


def test_what_it_really_shows_reaches_the_gate(monkeypatch):
    hit, _ = asyncio.run(marks.find(agent(monkeypatch, BAR, sees="trash can"), "#8 (highlighter)"))
    assert strips.deed(hit.shows)
    hit, _ = asyncio.run(marks.find(agent(monkeypatch, BAR, sighted=False), "#8 (paper plane)"))
    assert strips.deed(hit.shows)
    hit, why = asyncio.run(marks.find(agent(monkeypatch, BAR, sees=None), "#8 (highlighter)"))
    assert hit is None and why == strips.NO_ANSWER, "nobody could say whether it is the bin"
    assert "say what icon #8 shows" in asyncio.run(marks.find(agent(monkeypatch, BAR, sighted=False), "#8"))[1]


def test_a_page_that_moved_is_not_clicked(monkeypatch):
    down = [{**c, "y": c["y"] + 40} for c in BAR]
    assert "not where it was" in asyncio.run(marks.find(agent(monkeypatch, down), "#8 (highlighter)"))[1]
    other = [c for c in BAR if not c["title"] or c["title"] == "format"] + [el("text", "Another post", 14, 62, 28, 16)]
    assert "not where it was" in asyncio.run(marks.find(agent(monkeypatch, other), "#8 (highlighter)"))[1]  # the same place, another item


@pytest.mark.parametrize("name", ["12", "7", "2", "10:30", "5 - Tuesday", "1: Introduction", "3, Main Street", "24 (Thursday)", "button 7", "No. 5", "number 9"])
def test_a_day_an_hour_or_a_page_is_not_the_number_of_an_icon(name):
    assert marks.said(name) is None


def test_something_that_really_has_that_name_is_no_icon(monkeypatch):
    issues = [*BAR, el("link", "#8 Fix the login", 300, 300, 120, 16), el("link", "#3", 300, 330, 20, 16)]
    for name in ("#8 Fix the login", "#8 Fix", "#3"):
        assert asyncio.run(marks.find(agent(monkeypatch, issues), name)) == (None, ""), name
    assert asyncio.run(marks.find(agent(monkeypatch, issues), "#8 (highlighter)"))[0].x == 227


def people(*names):
    out = [el("document", "Contacts", 0, 0, 1000, 800), el("text", "Contacts", 20, 20, 90, 20)]
    for i, n in enumerate(names):
        out += [el("text", n, 20, 100 + 40 * i, 80, 16), el("button", "Edit", 300, 100 + 40 * i), el("button", "", 330, 100 + 40 * i)]
    return out


@pytest.mark.parametrize("now,ok", [
    (("Bob", "Cara", "Dora"), ()),  # Alice was deleted, and Bob's bin stands where hers was
    (("Alice", "Cara", "Dora"), (1,)),
    (("Alice", "Bob", "Cara"), (1, 2, 3)),
    (("Xaver", "Yves", "Zoe", "Willi"), ()),
])
def test_the_icon_of_another_row_is_not_clicked(monkeypatch, now, ok):
    a = agent(monkeypatch, people(*now), sees="trash can")
    a._marks = marks.of(people("Alice", "Bob", "Cara", "Dora"))
    assert [n for n in (1, 2, 3, 4) if asyncio.run(marks.find(a, f"#{n} (bin)"))[0]] == list(ok)


def test_a_row_that_moved_up_does_not_get_the_number_of_the_one_before():
    menu = el("button", "", 130, 20)  # above the list, and stays
    old = marks.of([*people("Alice", "Bob", "Cara"), menu])
    now = {(m.box[0], m.box[1]): m.n for m in marks.numbered(marks.of([*people("Bob", "Cara"), menu]), old)}
    was = {(m.box[0], m.box[1]): m.n for m in old}
    assert now[130, 20] == was[130, 20]
    assert not {n for at, n in now.items() if at != (130, 20)} & set(was.values())
    assert {(m.box[0], m.box[1]): m.n for m in marks.numbered(marks.of([*people("Alice", "Bob", "Cara"), menu]), old)} == was


def test_a_number_beside_it_may_change(monkeypatch):
    def bar(zoom):
        return [el("document", "Flyer", 0, 50, 1568, 800), el("text", "Flyer", 14, 62, 28, 16), el("text", zoom, 230, 102, 40, 16),
                el("button", "", 200, 100), el("button", "Save", 790, 100), el("text", "Page one", 400, 300, 60, 16)]
    a = agent(monkeypatch, bar("110 %"))
    a._marks = marks.of(bar("100 %"))
    assert asyncio.run(marks.find(a, "#1 (plus)"))[0].x == 211


def test_the_number_is_not_saved_for_the_next_time():
    from freefall.live.skills import Recipe

    r = Recipe(0)
    r.record("chrome", 'click @"Flyer"')
    r.record("chrome", 'click @"#7 (highlighter)"')
    r.record("chrome", 'click @"#9"')
    assert r.partial and not any("#" in t for t in [*r.raw_lines, *sum(r.steps.values(), [])])
    assert 'click @"highlighter icon"' in r.steps["chrome"]


def drawn(boxes, more=(), w=600, h=400):
    """A page with a small cross in the middle of each box, and `more`: filled rectangles."""
    im = Image.new("RGB", (w, h), "white")
    pen = ImageDraw.Draw(im)
    for x, y, bw, bh in boxes:
        pen.rectangle((x + 4, y + bh // 2 - 1, x + bw - 5, y + bh // 2 + 1), fill="black")
        pen.rectangle((x + bw // 2 - 1, y + 4, x + bw // 2 + 1, y + bh - 5), fill="black")
    for r in more:
        pen.rectangle(r, fill="black")
    buf = BytesIO()
    im.save(buf, "PNG")
    return Frame(buf.getvalue(), w, h, 1.0, seq=1)


def changed(frame, boxes, places):
    """Which of these places look different once the numbers are drawn."""
    out, _ = marks.draw(frame, [marks.Mark(i, "button", b, ()) for i, b in enumerate(boxes, 1)], (frame.width, frame.height), frame.width)
    a, b = (np.asarray(Image.open(BytesIO(f.jpeg)).convert("L"), dtype=int) for f in (frame, out))
    return [i for i, (x, y, w, h) in enumerate(places) if (np.abs(a[y:y + h, x:x + w] - b[y:y + h, x:x + w]) > 90).sum() > 8]


def test_a_number_does_not_lie_on_the_icon_below_or_beside_it():
    inner = lambda boxes: [(x + 4, y + 4, w - 8, h - 8) for x, y, w, h in boxes]  # noqa: E731
    column = [(20, 60 + 25 * i, 24, 24) for i in range(6)]
    small = [(20, 60 + 19 * i, 19, 19) for i in range(6)]
    tight = [(100 + 24 * i, 60, 24, 24) for i in range(6)]
    for boxes in (column, small, tight):
        assert changed(drawn(boxes), boxes, inner(boxes)) == [], boxes[1]
    out, _ = marks.draw(drawn(tight), [marks.Mark(i, "button", b, ()) for i, b in enumerate(tight, 1)], (600, 400), 600)
    below = np.asarray(Image.open(BytesIO(out.jpeg)).convert("L"), dtype=int)[82:90, 100:244]
    assert (below < 60).sum() > 6 * 30  # in a plain toolbar they all stay under their icons


def test_a_number_does_not_hide_the_words_under_its_icon():
    boxes = [(100, 100, 30, 30), (200, 100, 30, 30)]
    label = [(x - 8 + 5 * i, 132, x - 7 + 5 * i, 141) for x in (100, 200) for i in range(9)]  # strokes, like letters
    assert changed(drawn(boxes, label), boxes, [(x - 8, 131, 46, 12) for x in (100, 200)]) == []


def strip_of(im, box):
    return np.asarray(marks._enlarged(im, None, [marks.Mark(1, "button", box, ())], (0, 0, im.width, im.height), ImageFont.load_default()).convert("L"), dtype=int)[:marks.CELL - 4, :marks.CELL]


def test_only_an_empty_rim_is_cut_off_in_the_strip():
    im = Image.new("RGB", (300, 200), "white")
    pen = ImageDraw.Draw(im)
    pen.polygon([(20, 20), (59, 20), (40, 59)], fill="black")  # fills its box of 40, down to the tip
    pen.ellipse((100, 20, 139, 59), fill=(235, 238, 245))  # a round button with a small drawing in its middle
    pen.rectangle((112, 32, 127, 47), fill="black")
    full = strip_of(im, (20, 20, 40, 40))
    assert (full[4] < 90).sum() > 60 and (full[71] < 90).sum() < 14  # the whole upper edge is there, and it still ends in a tip
    small = strip_of(im, (100, 20, 40, 40))
    assert (small[36] < 40).sum() > 1.4 * 72 * 16 / 40  # larger than the button as a whole would show it
