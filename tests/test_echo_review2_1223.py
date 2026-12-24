"""What an independent look at the changes of 2026-12-23 found, one test each."""
import asyncio

import pytest

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.decide.local import risky
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from brain_host import as_brain_host
from test_elements import payload

WORD = 'Want to save your changes to Document1? If you click "Don\u2019t Save", a recent copy of this file will be temporarily available.'


def asks(name, dialog):
    t = parse_table(payload(dict(n=7, role="AXButton", title=name, x=2, y=2, w=24, h=8, dialog=dialog)))
    return asyncio.run(SafetyGate(FakeDecider({"risk": 0}), platform="macos").check(parse_line("press #7", elements=t))).action != "allow"


@pytest.mark.parametrize("name, dialog, ask", [
    ("Save", WORD, False), ("Save", "Your changes will be lost if you don't save them.", False), ("Save As\u2026", WORD, False), ("Guardar", "Si hace clic en No guardar se pierde", False),
    ("Don\u2019t Save", WORD, True), ("OK", WORD, True), ("Cancel", WORD, False),
    ("Save", "Overwrite report.docx?", True), ("Save", "Delete the old one? You can discard it.", True), ("Yes", "Discard changes?", True)])
def test_save_beside_dont_save_does_not_ask(monkeypatch, name, dialog, ask):
    """Every Word file closed with Save asked the user: the dialog's text speaks of the button "Don't Save"."""
    as_brain_host(monkeypatch, "macos")
    assert asks(name, dialog) is ask


@pytest.mark.parametrize("name", ["Close without saving", "Exit without Saving", "Do not save", "\u4e0d\u4fdd\u5b58(N)", "\u4fdd\u5b58\u3057\u306a\u3044(N)", "\uc800\uc7a5 \uc548 \ud568(N)",
                                  "\u041d\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u0442\u044c"])
def test_the_same_button_in_other_words_asks_too(name):
    assert risky(name)
    assert not risky("Save") and not risky("\u4fdd\u5b58") and not risky("\uc800\uc7a5")


@pytest.mark.parametrize("read, code, written", [
    ("The informa-\ntion is here, and the docu-\nment too.", "", "The information is here, and the document too."),
    ("user_name = 1\nprint(user_name)", "", "username = 1\nprint(username)"),
    ("Our web site is new. The web site is good.", 'text(p).replace("web site", "website")', "Our website is new. The website is good."),
    ("\u4eca\u65e5\u306f\u3068\u3066\u3082\n\u3044\u3044\u5929\u6c17\u3067\u3059\n\u306d\u3048\u305d\u3046", "", "\u4eca\u65e5\u306f\u3068\u3066\u3082\u3044\u3044\u5929\u6c17\u3067\u3059\n\u4eca\u65e5\u306f\u3068\u3066\u3082\u3044\u3044\u5929\u6c17\u3067\u3059")])
def test_words_joined_on_purpose_are_saved(tmp_path, read, code, written):
    """A text freed of its hyphens at the line ends was refused each time: "words are stuck together"."""
    from freefall.live import pybox

    t = pybox.Tools({"backup": str(tmp_path), "code": code})
    t.sources.append(read)
    assert t._not_glued(written) == written


def test_words_that_lost_their_space_are_still_refused(tmp_path):
    from freefall.live import pybox

    t = pybox.Tools({"backup": str(tmp_path), "code": 'save_text("b.txt", "".join(parts))'})
    t.sources.append("This is the text\nof chapter one. This is the text of chapter two.")
    with pytest.raises(Exception, match="textof"):
        t._not_glued("This is the textof chapter one. This is the textof chapter two.")


def shop_clicks(line, state):
    from test_echo_true_results_1222 import SHOP

    if line.startswith("click"):
        x, y = map(int, line.split()[1:3])
        hit = next((c for c in SHOP[state["page"]] if c["y"] <= y < c["y"] + c["h"]), {})
        state["page"] = hit.get("title") if hit.get("title") in SHOP else state["page"]


@pytest.mark.parametrize("line", ['click @"Add to cart"', 'next click @"Add to cart button"'])
def test_a_second_click_on_add_to_cart_is_told_as_it_is(monkeypatch, line):
    """A shop asked for a size first: "so it is in the cart" was not true. And `next click` by another wording was held, but told as clicked."""
    from test_echo_true_results_1222 import SHOP, play

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    replies = ['click @"Long cable"\nclick @"Add to cart"', 'click @"Home"\nclick @"Cables"\nclick @"Long cable"', line, 'done "ok"']
    _, prompts, sent = play(monkeypatch, replies, SHOP, "Cables", on_line=shop_clicks)
    assert sum(" 212" in s for s in sent) == 1
    assert "-> clicked" not in prompts[3] and "so it is in the cart" not in prompts[3]
    assert 'was already clicked on "Long cable" earlier in this task' in prompts[3] and "a size had to be chosen first" in prompts[3]


def test_a_button_of_the_task_before_is_forgotten():
    """The last click of a task was a button: the first words typed in the next one were held because of it."""
    from test_live_plan_recovery import _make_agent

    async def act(lines):
        return []

    agent = _make_agent(act)[0]
    agent._pressed = "Submit"
    agent.open_job(new_request=True)
    assert agent._pressed == ""


def test_a_link_that_is_called_like_the_day_is_the_one_that_is_clicked():
    """A blog with a small calendar beside it: "9 August 2027" over a post went to the 9 in the calendar."""
    from freefall.live import dates
    from test_echo_controls_1222 import el, month_grid

    table = [el("text", "August 2027", 60, 60), *month_grid(2027, 8)]
    link, day = el("link", "9 August 2027", 700, 300), dates.calendars(table)[0].days[9]
    assert dates.day_shown("9 August 2027", [*table, link]) is None  # found by its own name, as any other link
    assert dates.day_shown("9 August", [*table, link]) is day
    assert dates.day_shown("9 August 2027", [*table, el("text", "9 August 2027", 700, 300)]) is day  # the date chosen now, as text
    assert dates.day_shown("9 August 2027", [{"role": None, "title": None, "x": 0, "y": 0, "w": 9, "h": 9}, *table]) is day


LONG = ("Open the page with the ten stories of today and share the one about the new bridge with Ana, but only when it is not older than two days, "
        "and otherwise share the one below it")


@pytest.mark.parametrize("goal, replies, held", [
    ("Which story is at the top of the page?", ['done "The bridge opens on Monday"'], []),  # a list of results is nothing to do
    ("Tell me what the page says and do it all", ['done "ok"', 'done "ok"'], ["10 numbered items"]),
    (LONG, ['click @"Ana"', 'done "ok"', 'done "ok"', 'done "ok"'], ["10 numbered items", "from its first word to its last"]),
    (LONG, ['click @"Ana"', 'done "ok"', '# 1 "bridge" -> shared\n# 2 "mill" -> not yet\nclick @"Bo"', 'done "ok"', 'done "ok"'], ["10 numbered items"])])
def test_a_list_of_results_is_no_list_of_things_to_do(monkeypatch, goal, replies, held):
    """Ten results on a page: a question cost a step more, and a long request lost its check word by word."""
    from freefall.live import agent as live_agent
    from test_echo_true_results_1222 import box, play

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    monkeypatch.setattr(live_agent, "_to_do", lambda history: 10)
    monkeypatch.setattr(live_agent, "MUCH_DONE", 1)
    _, prompts, _ = play(monkeypatch, replies, {"Stories": [box("link", "Ana", 100), box("link", "Bo", 200)]}, "Stories", on_line=lambda *a: None, goal=goal)
    assert [t for t in ("10 numbered items", "from its first word to its last") if t in prompts[-1]] == held


@pytest.mark.parametrize("request_, again", [
    ("When is the next train to York?", True), ("Which is cheaper, the train or the bus?", True), ("Quel est le vol le moins cher ?", True), ("Qual \u00e8 il volo pi\u00f9 economico?", True),
    ("Welcher ist der fr\u00fcheste Zug?", True), ("Qual \u00e9 o pr\u00f3ximo comboio?", True), ("How much is the flight?", False), ("How tall is the Eiffel Tower?", False), ("Wie hoch ist der Turm?", False)])
def test_one_of_a_list_that_was_still_loading_is_looked_up_again(monkeypatch, request_, again):
    """"The next train" from a list half loaded was answered at once: its number stood in the finished list too, further down."""
    from types import SimpleNamespace

    from freefall.live import agent, folds, pagetext

    async def read():
        return "Trains", "Trains\n9:15 costs 20\n10:40 costs 15\n" + "words of the page " * 20

    async def none(*a):
        return []

    monkeypatch.setattr(pagetext, "read_settled", read)
    monkeypatch.setattr(folds, "look", none)
    monkeypatch.setattr(folds, "first_time", lambda *a: None)
    monkeypatch.setattr(folds, "line", lambda *a: "")
    a = SimpleNamespace(request_text=request_, last_act_t=5.0, _read_t=-1.0, _file_sink=[], trace=[], _app=lambda: "msedge.exe", s=SimpleNamespace(clock=SimpleNamespace(now=lambda: 6.0)))
    assert asyncio.run(agent.LiveAgent._read_before_answer(a, "10:40, for 15")) is again


@pytest.mark.parametrize("goal, said, told", [
    ("Send Amabelle the minutes", "I couldn't find Amabelle's email address on this page. What is it?", True),
    ("Manda las actas a Ana", "No encuentro el correo de Ana. \u00bfCu\u00e1l es?", True),
    ("Find the email address of the school on its site", "I can't find the school's email address there. Where should I look?", False),
    ("Sign me up for the newsletter and share it with Ana", "I need your email address to sign up, there is no way around it. What is it?", False)])
def test_only_who_writes_a_mail_is_sent_to_the_to_field(monkeypatch, goal, said, told):
    """"Find the school's e-mail address" was told: write the name into the To field."""
    from test_echo_true_results_1222 import box, play

    monkeypatch.setenv("ECHO_PLAN_CLOUD", "always")
    monkeypatch.setenv("ECHO_STEP_CHECK", "off")
    _, prompts, _ = play(monkeypatch, [f'ask "{said}"'] * 2, {"School": [box("link", "Contact", 100)]}, "School", on_line=lambda *a: None, goal=goal)
    assert len(prompts) == 2 and ("into the To field" in prompts[1]) is told


def test_a_last_question_before_it_acts_is_asked_at_once():
    """"Shall I send it like this, or change something else?" was taken for "not found" and held back."""
    from freefall.live.agent import _NOT_FOUND_ASK

    assert not _NOT_FOUND_ASK.search("Here is the mail to Ana. Should I send it like this, or change something else?")
    assert _NOT_FOUND_ASK.search("The shop has the A5 classic. Shall I take that, or do you want something else?")


def test_another_page_in_the_place_of_the_icon_is_not_its_colour():
    """A gear was clicked and its page came up: "it went from grey to blue" was a picture on the new page."""
    from io import BytesIO
    from types import SimpleNamespace

    from PIL import Image, ImageDraw

    from freefall.live.shapes import turned

    def frame(ink, words=(), back="white"):
        im = Image.new("RGB", (400, 300), back)
        d = ImageDraw.Draw(im)
        for box in words:
            d.rectangle(box, fill="#333")
        d.ellipse((60, 40, 84, 64), fill=ink)
        out = BytesIO()
        im.save(out, "JPEG", quality=85)
        return SimpleNamespace(jpeg=out.getvalue(), width=400, height=300)

    icon = (54.0, 34.0, 36.0, 36.0)
    assert turned(frame("#a0a0a0"), frame("#2060e0", words=[(20, 10, 120, 24), (95, 30, 125, 80), (20, 80, 125, 95)]), icon) == ""
    assert turned(frame("#a0a0a0"), frame("#2060e0"), icon) == "it went from grey to blue"
    assert turned(frame("#a0a0a0"), frame("#2060e0", words=[(100, 50, 112, 58)]), icon) == "it went from grey to blue"  # a counter beside it
    assert turned(frame("#a0a0a0"), frame("#2060e0"), (0.0, 30.0, 40.0, 36.0)) == ""  # at the edge of the screen
