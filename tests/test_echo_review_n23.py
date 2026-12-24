"""Findings of the review of the night of 2026-12-23, one test each."""

import asyncio

import pytest
from test_live_agent_refs import _session
from test_live_pending import push


@pytest.mark.parametrize("program,title,again", [
    ("editor", "Save As", True),  # what it is for: the dialog came up between the look and the key
    ("editor", "Notes", False),  # "Do you want to save changes?": alt+n is "Don't save" there
    ("chat", "Ana", False),  # another program took the front
    ("chat", "Save As", False),
])
def test_alt_n_is_only_sent_again_to_the_file_dialog(program, title, again):
    async def run():
        s = _session()
        s.local = False
        s.state.update(front_program="editor", front_title="notes.txt")
        push(s)
        sent = []

        async def request(key, kind, timeout, **data):
            sent.extend(c["line"] for c in data["cmds"])
            if len(sent) > 1:
                return {"ok": True}
            s.state.update(front_program=program, front_title=title)
            push(s, (0, 0, 500, 300), window="b")
            return {"ok": False, "error": "stale_target"}

        s.request = request
        await s.live_start()
        try:
            a = s.live
            a.open_job()
            a.work_program = "editor"
            await a.tool_act("press alt+n")
            assert sent == ["press alt+n"] * (2 if again else 1)
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_what_a_page_said_in_the_last_task_is_not_counted_in_the_next():
    from freefall.live import ahead

    async def run():
        s = _session()
        await s.live_start()
        try:
            a = s.live
            a.open_job(new_request=True)
            for text in ("bus 10\nend", "bike 20\nend") * 3:
                ahead.changes(a, "Map", text)
            assert a._circling
            a._style_said, a._typed_anyway = "bold", 'type "w"'
            a.open_job(new_request=True)
            assert not a._circling and not getattr(a, "_style_said", "") and not a._typed_anyway
            ahead.changes(a, "Map", "bus 10\nend")
            assert "exactly this page" not in ahead.changes(a, "Map", "bike 20\nend")
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_each_selection_that_is_bold_already_is_told_of():
    from types import SimpleNamespace

    from freefall.live import pageact

    a = SimpleNamespace(_held_style=("bold",), _held_text="Title")
    assert pageact.already(a, "press ctrl+b")
    a._held_style = ("bold",)
    assert not pageact.already(a, "press ctrl+b")  # written again: it is meant
    a._held_style, a._held_text = ("bold",), "Another line"
    assert pageact.already(a, "press ctrl+b")


def test_the_same_click_again_looks_at_what_is_there_not_only_at_the_words():
    """`click @"the plus"` twice, and Windows calls it "Add to cart": the first one may only have been slow."""
    from types import SimpleNamespace

    from freefall.live import agent as mod
    from freefall.live.resolve import Found

    cls = next(c for c in vars(mod).values() if isinstance(c, type) and "_asked_for_more" in vars(c))
    line = 'click @"the plus"'
    for title, again in (("Add to cart", False), ("Larger", True)):
        hit = Found(5, 5, title, "ax+choice", 0, element={"role": "AXButton", "title": title, "x": 0, "y": 0, "w": 9, "h": 9})
        a = SimpleNamespace(_dead_now=(line,), last_line=line, last_act_t=2, _step_act=1, _line_targets=[(hit, 5, 5)])
        assert cls._asked_for_more(a, line) is again, title


def test_a_move_does_not_loosen_the_line_after_it():
    """What only points may land on an icon nobody could name; the drag after it may not: it may be the bin."""
    async def run():
        s = _session()
        s.local = False
        push(s)
        await s.live_start()
        try:
            a = s.live
            a.open_job()
            seen = []

            async def find(target, **kw):
                seen.append((target, a._only_points))

            a._find = find
            for line in ('move @"icon 3"', 'drag @"photo" @"icon 4"'):
                await a._resolve_line(line)
            assert dict(seen) == {"icon 3": True, "photo": False, "icon 4": False}
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_two_icons_cut_by_the_edge_of_their_list_are_not_the_same_icon(monkeypatch):
    """Of both only the list's border is seen: the second one, a bin perhaps, was told to the safety gate as the "heart" before it."""
    import json
    from io import BytesIO
    from pathlib import Path
    from types import SimpleNamespace

    from PIL import Image

    from freefall.live import rows, strips
    from freefall.types import Frame

    data = Path(__file__).parent / "data" / "rows_1223"
    im = Image.new("RGB", (1280, 720), "#eeeeee")
    im.paste(Image.open(data / "two_lists.png").convert("RGB"), (242, 75))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=85)
    frame, cands = Frame(buf.getvalue(), 1280, 720, 1.0, seq=1), json.loads((data / "two_lists.json").read_text(encoding="utf-8"))
    looks = []

    async def really(agent, frame, box):
        looks.append(box)
        return {603.5: "heart", 673.5: "bin"}[box[0] + box[2] / 2]

    monkeypatch.setattr(strips, "really", really)
    a, gray = SimpleNamespace(), rows._gray(frame)

    def called(x, y):
        it = next(c for c in cands if rows._mid(c) == (x, y) and c["w"] < 60)
        return asyncio.run(rows._seen_as(a, frame, gray, it))

    assert [called(603.5, 354.5), called(673.5, 354.5)] == ["heart", "bin"]
    assert called(603.5, 231.5) == called(603.5, 281.5) == "heart" and len(looks) == 3  # the same icon in the next row: one look
