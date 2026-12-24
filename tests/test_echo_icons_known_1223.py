"""An icon that was looked at is not looked at again while its pixels are the same (2026-12-23: "move up" six times, 0.65 s each)."""
import asyncio
import json
import math
from io import BytesIO
from types import SimpleNamespace as NS

import httpx
from PIL import Image, ImageDraw

from freefall.live import controls, marks, strips
from freefall.live.crop import decode
from freefall.live.resolve import SwoopGrounder
from freefall.types import Frame

W, H = 800, 600


def el(role, title, x, y, w=22, h=22):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h}


CANDS = [el("document", "Shop", 0, 50, W, 500), el("text", "Shop", 14, 62, 28, 16), el("button", "", 100, 100), el("button", "", 130, 100)]


class Desk:
    """A page with two icons, and a click model that counts what it is asked."""

    def __init__(self, monkeypatch, bin_=0.0, fail=False):
        self.asked, self.bin, self.fail = [], bin_, fail
        self.im = Image.new("RGB", (W, H), "white")
        self.draw("black")
        self.cands = CANDS

        async def look(a):
            return self.cands

        monkeypatch.setattr(controls, "_look", look)
        grounder = SwoopGrounder("minicpm:http://127.0.0.1:9/v1", transport=httpx.MockTransport(self.reply))
        self.agent = NS(_marks=marks.of(CANDS), resolver=NS(grounder=grounder),
                        s=NS(ring=NS(newest=self.frame), capabilities={"capture.crop"}, capture_crop=self.crop))

    def draw(self, colour):
        ImageDraw.Draw(self.im).polygon([(111, 104), (118, 118), (104, 118)], fill=colour)

    def frame(self):
        buf = BytesIO()
        self.im.save(buf, "JPEG")
        return Frame(buf.getvalue(), W, H, 1.0, seq=1)

    async def crop(self, f, rect):
        x, y, w, h = rect
        buf = BytesIO()
        self.im.crop((x, y, x + w, y + h)).save(buf, "JPEG", quality=95)
        return decode(buf.getvalue(), list(rect), [W, H], f, rect)

    def reply(self, request):
        if request.url.path.endswith("lora-adapters"):
            return httpx.Response(200, json=[])
        words = json.loads(request.content)["messages"][0]["content"][-1]["text"]
        self.asked.append(words)
        if self.fail:
            return httpx.Response(500, json={})
        if "yes or no" not in words:
            return httpx.Response(200, json={"choices": [{"message": {"content": "arrow"}}]})
        p = min(max(self.bin if "trash" in words else 0.0, 1e-6), 1 - 1e-6)
        top = [{"token": "yes", "logprob": math.log(p)}, {"token": "no", "logprob": math.log(1 - p)}]
        return httpx.Response(200, json={"choices": [{"message": {"content": "no"}, "logprobs": {"content": [{**top[1], "top_logprobs": top}]}}]})

    def click(self, target="#1 (move up)"):
        self.asked.clear()
        hit, why = asyncio.run(marks.find(self.agent, target))
        return hit, why, len(self.asked)


def test_the_same_icon_is_looked_at_once(monkeypatch):
    d = Desk(monkeypatch)
    first, _, n = d.click()
    assert n == 3 and first.shows == "move up, arrow"
    again, _, n = d.click()
    assert n == 0 and (again.x, again.y, again.shows) == (first.x, first.y, first.shows)


def test_one_that_looks_different_is_looked_at_again(monkeypatch):
    d = Desk(monkeypatch)
    d.click()
    d.draw("red")
    d.bin = 0.99  # a bin stands there now
    hit, _, n = d.click()
    assert n and strips.deed(hit.shows)
    hit, _, n = d.click()
    assert n == 0 and strips.deed(hit.shows), "what is known of a bin still reaches the gate"


def test_one_that_moved_is_not_clicked_however_well_it_is_known(monkeypatch):
    d = Desk(monkeypatch)
    d.click()
    d.cands = [{**c, "y": c["y"] + 40} for c in CANDS]
    hit, why, _ = d.click()
    assert hit is None and "not where it was" in why


def test_no_answer_is_not_kept(monkeypatch):
    d = Desk(monkeypatch, fail=True)
    for _ in range(2):
        hit, why, n = d.click()
        assert hit is None and why == strips.NO_ANSWER and n
    d.fail = False
    assert d.click()[0] is not None
