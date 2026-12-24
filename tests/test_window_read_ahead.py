"""The small window in front is read while the planner thinks, and the click asks about that very picture."""
import asyncio

from PIL import Image, ImageDraw

from freefall.live import swoop
from freefall.live.crop import Crop


def test_where_two_pictures_differ():
    a = Image.new("RGB", (900, 700), "white")
    b = a.copy()
    ImageDraw.Draw(b).rectangle((100, 100, 102, 116), fill="black")  # a text cursor
    ImageDraw.Draw(b).rectangle((700, 600, 730, 612), fill="black")  # and a clock, far away
    assert swoop._changed(a, a.copy()).getbbox() is None
    spots = swoop._changed(a, b)
    assert spots and swoop._touched(spots, (110 / 900, 110 / 700)) and not swoop._touched(spots, (.5, .5))
    ImageDraw.Draw(b).rectangle((300, 200, 800, 600), fill="black")  # a dialog
    assert swoop._changed(a, b) is None and swoop._changed(a, a.crop((0, 0, 10, 10))) is None


def look(monkeypatch, before, now, answers):
    asked, said = [], iter(answers)

    async def minicpm_look(client, body, observe=None):
        asked.append(body)
        return next(said)

    async def crop(frame, rect):
        return Crop(now, (0, 0, *now.size), (2560, 1440))

    async def lora(client):
        return True

    monkeypatch.setattr(swoop, "minicpm_look", minicpm_look)
    monkeypatch.setattr(swoop, "_has_lora", lora)
    from freefall.types import Frame
    looks = {}
    asyncio.run(swoop.one_look(None, Frame(b"", 1280, 720, 0.0), "Save", (0, 0, 900, 700), (2560, 1440), capture_crop=crop,
                               read=Crop(before, (0, 0, *before.size), (2560, 1440)), looks=looks))
    return looks, len(asked)


def test_a_blinking_cursor_keeps_the_picture_and_a_new_dialog_does_not(monkeypatch):
    a = Image.new("RGB", (900, 700), "white")
    b, c = a.copy(), a.copy()
    ImageDraw.Draw(b).rectangle((100, 100, 102, 116), fill="black")
    ImageDraw.Draw(c).rectangle((300, 200, 800, 600), fill="black")
    assert look(monkeypatch, a, b, [((.8, .8), .1)])[0]["read"] is True
    assert look(monkeypatch, a, c, [((.8, .8), .1)])[0]["read"] is False
    looks, n = look(monkeypatch, a, b, [((101 / 900, 108 / 700), .1), ((.5, .5), .1)])  # it points at what has changed
    assert n == 2 and looks["read"] is False
