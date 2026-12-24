"""A click found by sight that lands on a sentence which only speaks of the target ("click on Report", 2026-12-22) looks once
more with that sentence painted over, and says so when there is nothing else. No model runs here."""
import asyncio
import base64
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image, ImageDraw

from freefall.live.agent import LiveAgent
from freefall.live.crop import Crop, covered, covering
from freefall.live.mentions import only_said, repeated
from freefall.live.resolve import Resolver, SwoopGrounder, mac_roles
from freefall.types import Frame

ASK = 'For the user @ann, click on the "Report" button. Do this only on the page in front.'


def t(title, x, y, w, h=15, role="text", **k):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h, **k}


# As a browser lists it: the piece over two lines has one box around both.
TOP = [t(', click on the "', 343, 207, 200, 30), t("For the user", 343, 207, 76), t("@ann", 422, 207, 40), t("Report", 388, 222, 44), t('" button.', 432, 222, 60)]
POST = [t("Mia", 350, 270, 30), t("@id", 385, 270, 25), t("Lorem ipsum.", 350, 290, 80), t("Bo", 350, 350, 20), t("@ann", 375, 350, 40), t("Dolor sit.", 350, 370, 60)]
PAGE = t("Some page", 340, 200, 600, 400, role="document")
WORD, POINT = (410, 229), (442, 214)


def picture(*drawn):
    im = Image.new("RGB", (1280, 720), "white")
    for box in drawn:
        ImageDraw.Draw(im).rectangle(box, outline="black", width=3)
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return Frame(jpeg=buf.getvalue(), width=1280, height=720, t=0.0, seq=1)


class Eyes:
    """A click model that points at `spots`, one after the other."""

    name = "eyes"

    def __init__(self, *spots):
        self.spots, self.seen = list(spots), []

    async def locate(self, target, frame):
        self.seen.append(frame)
        return self.spots.pop(0)


def look(target, cands, *spots, request=ASK, drawn=()):
    async def ax():
        return cands

    frame, eyes = picture((388, 222, 432, 236), *drawn), Eyes(*spots)
    r = Resolver(ax, eyes, lambda: frame)
    r.request = request
    hit = asyncio.run(r.find(target, wait_s=0))
    return hit and (hit.x, hit.y), r, eyes


def test_the_word_in_the_request_is_not_the_button():
    hit, r, eyes = look("Report", [PAGE, *TOP, *POST], WORD, (700, 500))
    assert hit is None and len(eyes.seen) == 2 and r.spoken.startswith("For the user @ann")  # the second place is empty paper
    with Image.open(io.BytesIO(eyes.seen[1].jpeg)) as im:
        assert min(im.convert("L").crop((343, 207, 543, 237)).getextrema()) > 240  # painted over
    # a menu Windows does not list: something is drawn there
    assert look("Report", [PAGE, *TOP, *POST], WORD, (700, 500), drawn=[(690, 490, 740, 510)])[0] == (700, 500)
    # it points at something in any case: this one has another name
    assert look("Report", [PAGE, *TOP, *POST, t("Share", 690, 490, 60, role="row")], WORD, (700, 500))[0] is None
    assert look("Report", [PAGE, *TOP, *POST], WORD, WORD)[0] is None and look("Report", [PAGE, *TOP, *POST], WORD, None)[0] is None


def test_a_person_named_in_the_request_is_the_one_in_the_list():
    assert look("Bo @ann", [PAGE, *TOP, *POST], POINT, (395, 357))[0] == (395, 357)
    assert look("@ann", [PAGE, *TOP, *POST])[0] == (395, 357)  # by name, without a look
    close = [t("@ann", 343, 240, 40), t("Dolor sit.", 343, 258, 60)]  # right under the sentence: still not a piece of it
    assert look("@ann", [PAGE, *TOP, *close])[0] == (363, 247)
    up = [t("Report", 700, 300, 50, role="button"), t("Report", 700, 350, 50, role="button")]
    assert look("Report for @ann", [PAGE, *TOP, *POST, *up])[0] == (725, 357)


def test_the_request_is_found_in_one_piece_and_in_many():
    assert [len(p) for _, p in repeated([PAGE, *TOP, *POST], ASK)] == [5]
    one = [t('For the user @ann, click on the "Report" button. Good luck!', 343, 207, 400), *POST]
    assert repeated(one, ASK)[0][1] == one[:1] and only_said(one, 400, 214, "Report", ASK)
    assert repeated(POST, ASK) == [] and repeated(None, ASK) == [] and repeated(TOP, "") == [] and repeated(TOP, "Click Report") == []


def test_a_sentence_that_is_not_the_request():
    said = [t("Read the rules first and then click Submit.", 100, 100, 300)]
    assert only_said(said, 380, 107, "Submit", "send it") and only_said(said, 380, 107, "the Submit button", "send it")
    assert only_said([t('Press "Save" to keep what you wrote', 100, 100, 300)], 140, 107, "Save", "x")


@pytest.mark.parametrize("cands,target", [
    ([t("Report", 100, 100, 60)], "Report"),  # the text is the target: a cell, a heading, a button listed as text
    ([t("Lorem ipsum", 40, 100, 58), t("dolor", 100, 100, 60), t("sit amet, and so on it goes.", 162, 100, 200)], "dolor"),  # a clickable word
    ([t('Read "', 60, 100, 40), t("the rules", 100, 100, 60), t('" before you go on.', 160, 100, 200)], "the rules"),
    ([t("Quarterly report for the whole north region", 100, 100, 300)], "report"),  # a title, no sentence
    ([t("Report what you have seen to us.", 100, 100, 300)], "Report"),
    ([t("Read the rules first and then click Submit.", 100, 100, 300), t("", 90, 90, 330, 40, role="link")], "Submit"),
    ([t("Read the rules first and then click Submit.", 100, 100, 300), t("", 90, 95, 330, 24, role="group")], "Submit"),
    ([t("Read the rules first and then click Submit.", 100, 100, 300, role="button")], "Submit"),
    ([t("Read the rules first and then click Submit.", 100, 100, 300)], "the blue arrow"),
    ([PAGE], "Report"), ([], "Report"), (None, "Report"),
])
def test_what_stays_as_it_was(cands, target):
    assert only_said(cands, 120, 107, target, ASK) is None and only_said(mac_roles(cands or []), 120, 107, target, ASK) is None


def test_one_look_when_the_first_is_fine_and_nothing_at_all_without_a_click():
    hit, _, eyes = look("Report", [PAGE, *TOP], (700, 500))
    assert hit == (700, 500) and len(eyes.seen) == 1
    hit, r, eyes = look("Report", [PAGE, *TOP], WORD, request="")  # a scroll, a drag, a selection
    assert hit == WORD and len(eyes.seen) == 1 and not r.spoken
    hit, _, eyes = look("Report", [], WORD)  # an app that lists nothing
    assert hit == WORD and len(eyes.seen) == 1


def test_our_own_click_model_gets_every_picture_painted_over():
    sent, says = [], ["320 318", "546 694"]

    def handle(req):
        if req.url.path.endswith("/lora-adapters"):
            return httpx.Response(200, json=[])
        if req.url.path == "/health":
            return httpx.Response(200)
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": says.pop(0)}}]})

    async def ax():
        return [PAGE, *TOP, *POST]

    g = SwoopGrounder("minicpm:http://127.0.0.1:8081/v1", transport=httpx.MockTransport(handle), zoom=False)
    frame = picture((388, 222, 432, 236), (690, 490, 740, 510))
    r = Resolver(ax, g, lambda: frame)
    r.request = ASK
    hit = asyncio.run(r.find("Report", wait_s=0))
    assert (hit.x, hit.y) == (700, 500) and len(sent) == 2 and g._asked == ["report"]
    first, second = (Image.open(io.BytesIO(base64.b64decode(b["messages"][0]["content"][0]["image_url"]["url"].partition(",")[2]))).convert("L")
                     .crop((343, 207, 543, 237)).getextrema()[0] for b in sent)
    assert first < 60 and second > 240

    async def part(_, rect):
        return Crop(Image.new("RGB", (400, 200), "red"), (600, 400, 400, 200), (2560, 1440))

    crop = asyncio.run(covering(part, (343, 207, 543, 237))(frame, None))
    assert crop.image.getpixel((100, 30)) == (255, 0, 0) and covering(None, (0, 0, 1, 1)) is None
    im = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(im).rectangle((200, 20, 210, 30), fill="black")

    async def drawn(_, rect):
        return Crop(im, (600, 400, 400, 200), (2560, 1440))

    crop = asyncio.run(covering(drawn, (343, 207, 543, 237))(frame, None))  # there: x 86 to 486, y 14 to 74
    assert crop.image.getpixel((205, 25)) == (255, 255, 255)
    assert covered(frame, (-5, -5, 3, 3)).seq == frame.seq and covered(frame, (2000, 9, 2100, 20)).width == 1280


def test_the_planner_is_told_why_and_what_to_do():
    async def ax():
        return [PAGE, *TOP, *POST]

    def agent(*spots):
        a = LiveAgent.__new__(LiveAgent)
        frame = picture()
        a.resolver = Resolver(ax, Eyes(*spots), lambda: frame)
        a.s = SimpleNamespace(ring=SimpleNamespace(newest=lambda: frame), state={}, displays={}, capabilities=())
        a.job_id, a.lookahead, a.refs, a.ref_targets, a._ref_serial, a._line_targets, a._goal_text = 1, None, {}, {}, 0, [], ASK
        a._app = lambda: "app"
        return a

    a = agent(WORD, None)
    line, why = asyncio.run(a._resolve_line('click @"Report"'))
    assert line is None and why.startswith("could not find 'Report' on screen") and "closed menu" in why[:160] and "scroll" in why[:160] and a.resolver.request == ""
    a = agent(WORD)
    assert asyncio.run(a._resolve_line('double @"Report"'))[0] == "double 410 229"  # a word is selected that way


# ------------------------------------------------------------------ a name that several things have

def icon(name, x, y, **k):
    return {"role": "image", "title": "", "id": name, "x": x, "y": y, "w": 14, "h": 14, **k}


def mail(who, y, about, more):
    return [t(who, 350, y, 40), icon("star", 466, y + 1), icon("trash", 488, y + 1), t(about, 350, y + 15, 60), t(more, 350, y + 29, 90)]


MAILS = [PAGE, *mail("Dana", 270, "Nibh.", "Habitasse ut fe.."), *mail("Claude", 314, "Ac diam.", "Etiam lectus or.."), *mail("Mia", 358, "Purus.", "Morbi in purus ..")]
SHOP = [t("Save", 700, y, 50, role="button") for y in (100, 300)] + [t("Profile", 600, 100, 60), t("Billing", 600, 300, 60)]


def ask(target, cands, *spots, sure="copied", again=1):
    async def ax():
        return cands

    frame, eyes = picture(), Eyes(*spots)
    r = Resolver(ax, eyes, lambda: frame)
    for _ in range(again):
        r.sure, r.several = sure, ""
        hit = asyncio.run(r.find(target, wait_s=0))
    return hit and (hit.x, hit.y), r.several, len(eyes.seen)


@pytest.mark.parametrize("target", ["image trash x3", "trash x3", "image 'trash' x3"])
def test_a_name_copied_with_its_count_is_asked_about(target):
    hit, asked, looks = ask(target, MAILS)
    assert hit is None and looks == 0
    assert asked == ("3 things here are called 'trash' and nothing was clicked. Say which: click @\"trash next to <words>\", <words> is one of: "
                     '"Dana" | "Claude" | "Mia"')
    for who, y in (("Dana", 278), ("Claude", 322), ("Mia", 366)):  # what it is told to say finds that very one, without a look
        assert f'"{who}"' in asked and ask(f"trash next to {who}", MAILS)[0] == ask(f"image trash next to {who}", MAILS)[0] == (495, y)


def test_two_items_with_the_same_words():
    twice = [PAGE, *mail("Dana", 270, "Nibh.", "Habitasse ut fe.."), *mail("Dana", 314, "Ac diam.", "Etiam lectus or.."), *mail("Mia", 358, "Purus.", "Morbi in purus ..")]
    asked = ask("trash x3", twice)[1]  # never by the words of the mail before
    assert "Habitasse" not in asked and '"Dana"' not in asked and '"Mia"' in asked and 'click @"first trash", or click @"second trash"' in asked
    assert ask("second trash", twice)[0] == (495, 322)


def test_words_above_and_none_at_all():
    posts = [PAGE, t("Ann", 350, 260, 30), t("Lorem ipsum.", 350, 280, 80), icon("share", 400, 300), t("Bo", 350, 340, 30), t("Dolor sit.", 350, 360, 60), icon("share", 400, 380)]
    asked = ask("image share x2", posts)[1]
    assert '"Lorem ipsum." (Ann) | "Dolor sit." (Bo)' in asked
    assert ask("share next to Lorem ipsum.", posts)[0] == (407, 307) and ask("share under Dolor sit", posts)[0] == (407, 387)
    bare = [PAGE, icon("share", 400, 300), icon("share", 400, 380)]
    assert ask("share x2", bare)[1].endswith('Say which: click @"first share", or click @"second share"') and ask("second share", bare)[0] == (407, 387)
    many = [PAGE, *(c for i in range(9) for c in (t(f"Row {'abcdefghi'[i]}{'abcdefghi'[i]}", 350, 210 + 30 * i, 60), icon("share", 500, 210 + 30 * i)))]
    asked = ask("image share x9", many)[1]
    assert asked.startswith("9 things") and asked.count(" | ") == 5 and asked.endswith("; and 3 more") and len(asked) < 640


def test_what_is_settled_stays_settled():
    close = [t("Close", 1200, 5, 20, role="button"), t("Close", 800, 300, 60, role="button"), PAGE]
    assert ask("button Close x2", close)[:2] == ((830, 307), "")  # the page's own, not the window's
    assert ask("Save x2", [SHOP[0], t("Save", 705, 101, 30)])[:2] == ((725, 107), "")  # a button and its own words
    assert ask("trash x3", MAILS[:6])[:2] == ((495, 278), "")  # the others are gone
    assert ask("Pack x3", [t("Pack x3", 100, 100, 60, role="button"), *SHOP])[:2] == ((130, 107), "")  # that is its name
    assert ask("image trash x3", MAILS, (7, 7), sure="")[1:] == ("", 1)  # a scroll


def test_a_plain_name_is_asked_about_once_and_only_by_the_planner_on_this_pc():
    assert ask("Save", SHOP, (725, 107))[1:] == ("", 1)  # the cloud planner: as ever
    hit, asked, looks = ask("Save", SHOP, sure="all")
    assert hit is None and looks == 0 and '"Profile" | "Billing"' in asked
    assert ask("Save", SHOP, (725, 107), sure="all", again=2)[1:] == ("", 1)
    board = [t("x", 100 + 40 * i, 100 + 40 * j, 30, 30, role="cell") for i in range(3) for j in range(3)]
    assert ask("x", board, (115, 115), sure="all")[1] == "" and ask("Ann", [t("Ann", 9, 9, 30), t("Ann", 9, 90, 30)], (20, 15), sure="all")[1] == ""


def test_the_question_reaches_the_planner_whole(monkeypatch):
    from freefall.live import agent as mod
    from freefall.live.owl_plan import Planner

    async def ax():
        return MAILS

    a = LiveAgent.__new__(LiveAgent)
    frame = picture()
    a.resolver = Resolver(ax, Eyes(), lambda: frame)
    a.s = SimpleNamespace(ring=SimpleNamespace(newest=lambda: frame), state={}, displays={}, capabilities=())
    a.job_id, a.lookahead, a.refs, a.ref_targets, a._ref_serial, a._line_targets, a._goal_text = 1, None, {}, {}, 0, [], "Delete the mail by Claude"
    a._app = lambda: "app"
    for line in ('click @"image trash x3"', 'double @"trash x3"', 'drag @"image trash x3" @"Dana"'):
        out, why = asyncio.run(a._resolve_line(line))
        assert out is None and '"Claude"' in why and mod.is_replan_refusal(why) and a.resolver.sure == ""
    monkeypatch.setattr(mod, "planner_here", lambda _: True)
    assert '"Claude"' in asyncio.run(a._resolve_line('click @"trash"'))[1]
    assert asyncio.run(a._resolve_line('click @"trash next to Claude"'))[0] == "click 495 322"
    p = SimpleNamespace(history=[])
    Planner.note_refused(p, [], 'click @"trash"', "short", whole=why)
    assert '"Mia"' in p.history[0]
