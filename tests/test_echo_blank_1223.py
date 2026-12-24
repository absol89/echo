"""The empty part of a box is empty (2026-12-23: Paint filled letters)."""

import asyncio
from io import BytesIO
from types import SimpleNamespace as NS

from PIL import Image, ImageDraw

from freefall.live import blank
from freefall.live.resolve import Found
from freefall.types import Frame


def picture():
    im = Image.new("RGB", (400, 200), (240, 240, 240))
    d = ImageDraw.Draw(im)
    d.rectangle((100, 60, 190, 110), fill="white", outline="black", width=2)
    d.text((128, 78), "Tilda", fill="black", font_size=15)
    return im


def test_the_words():
    for t in ("empty white part of the box Tilda", "the empty corner inside the box Tilda", "white box Tilda, empty space beside the name", "white area of the seat Tilda, just under the name", "lower white edge of the seat Dario"):
        assert blank.ASKS.search(t), t
    for t in ("Tilda", "Save", "White", "Blank document", "Free trial", "Empty trash"):
        assert not blank.ASKS.search(t), t


def test_the_nearest_plain_ground():
    im = picture()
    x, y = blank.plain(im, 145, 86)
    assert 102 < x < 188 and 62 < y < 108
    assert {im.getpixel((i, j)) for i in range(x - 4, x + 5) for j in range(y - 4, y + 5)} == {(255, 255, 255)}
    assert blank.plain(im, 170, 100) == (170, 100)  # good already


def test_only_when_it_was_asked_for_and_only_the_click_models_point():
    buf = BytesIO(); picture().save(buf, "JPEG", quality=92)
    f = Frame(buf.getvalue(), 400, 200, 1.0, seq=1)
    a = NS(s=NS(ring=NS(newest=lambda: f)))
    go = lambda t, via: (lambda h: (h.x, h.y))(asyncio.run(blank.spot(a, t, Found(145, 86, t, via, 1, source=f))))  # noqa: E731
    assert go("Tilda", "grounder:x") == (145, 86) == go("empty part of the box Tilda", "ax")
    assert go("empty part of the box Tilda", "grounder:x") != (145, 86)
    assert asyncio.run(blank.spot(a, "empty part of the box", None)) is None


def test_the_empty_part_is_in_the_same_box():
    im = Image.new("RGB", (400, 200), (240, 240, 240))
    d = ImageDraw.Draw(im)
    for i, n in enumerate(("Tilda", "Mio", "Dario")):
        d.rectangle((100, 60 + 22 * i, 140, 82 + 22 * i), fill="white", outline="black", width=1)
        d.text((103, 62 + 22 * i), n, fill="black", font_size=15)
    for y in (71, 93, 115):
        at = blank.plain(im, 120, y)
        assert at is None or 100 < at[0] < 140 and y - 11 < at[1] < y + 11, (y, at)
    wide = picture()  # a box with room in it, and the point on a letter
    x, y = blank.plain(wide, 133, 86)
    assert 102 < x < 188 and 62 < y < 108
