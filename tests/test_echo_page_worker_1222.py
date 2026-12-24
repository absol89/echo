"""Echo: one page reader that stays, instead of a PowerShell for each look. Anything odd: the page is read as before."""

import asyncio
import base64
import queue

import pytest

from freefall.live import pagetext
from freefall.live.pagetext import PageWorker

PAGE = "TITLE: Shop\nCable\n9 euros ñ"


class Proc:
    """A PowerShell with -Serve: `answer(id)` is its line, None when it says nothing, "end" when it dies."""

    def __init__(self, answer, ready=b"ready\r\n"):
        self.out, self.answer, self.dead = queue.Queue(), answer, False
        self.stdin = self
        self.stdout = iter(self.out.get, None)
        if ready:
            self.out.put(ready)

    def write(self, line):
        if self.dead:
            raise BrokenPipeError
        got = self.answer(int(line))
        if got == "end":
            self.kill()
        elif got is not None:
            self.out.put(got)

    def flush(self):
        pass

    close = flush

    def poll(self):
        return 1 if self.dead else None

    def kill(self):
        self.dead = True
        self.out.put(None)


def says(i, window=7, errors=0, text=PAGE):
    return b"%d %d %d %s\r\n" % (i, window, errors, base64.b64encode(text.encode()))


def worker(*answers, front=lambda: 7, ready=b"ready\r\n", bind=lambda p: "job"):
    started, now = [], [0.0]
    answers = list(answers)

    def popen(args, **kw):
        assert args[-1] == "-Serve" and "creationflags" in kw
        started.append(Proc(answers.pop(0) if len(answers) > 1 else answers[0], ready))
        return started[-1]

    w = PageWorker(popen=popen, bind=bind, front=front, clock=lambda: now[0])
    w.START_S = w.ANSWER_S = 0.05
    return w, started, now


def test_one_process_for_many_looks_and_none_before_the_first():
    w, started, _ = worker(says)
    assert not started
    assert [w.read() for _ in range(5)] == [PAGE.encode()] * 5
    assert len(started) == 1 and not started[0].dead
    w.stop()
    assert started[0].dead and w._job is None


@pytest.mark.parametrize("odd, why", [
    (lambda i: None, "too slow"), (lambda i: "end", "it ended"), (lambda i: says(i - 1), "another answer"),
    (lambda i: b"nonsense\r\n", "another answer"), (lambda i: says(i, errors=1), "errors while reading"),
    (lambda i: b"%d 7 0 ***\r\n" % i, "Error"),
])
def test_an_odd_answer_is_not_used_and_the_next_look_has_a_new_process(odd, why):
    w, started, _ = worker(odd, says)
    assert w.read() is None and why in w.why and started[0].dead
    assert w.read() == PAGE.encode() and len(started) == 2


def test_a_process_that_died_in_between_is_replaced_at_once():
    w, started, _ = worker(says)
    assert w.read()
    started[0].kill()
    assert w.read() == PAGE.encode() and len(started) == 2


def test_the_text_of_another_window_is_not_used():
    w, started, _ = worker(lambda i: says(i, window=8))
    assert w.read() is None and w.why == "another window" and not started[0].dead
    assert worker(says, front=lambda: 0)[0].read() is None


def test_after_three_failures_it_rests():
    w, started, now = worker(says, ready=None)
    assert [w.read() for _ in range(6)] == [None] * 6 and len(started) == 3 and all(p.dead for p in started)
    now[0] = w.REST_S
    w.read()
    assert len(started) == 4


def test_a_process_that_would_outlive_echo_is_not_kept():
    def bind(p):
        raise OSError("no job")

    w, started, _ = worker(says, bind=bind)
    assert w.read() is None and started[0].dead


def test_the_switch_and_a_busy_reader(monkeypatch):
    w, started, _ = worker(says)
    with w._lock:
        assert w.read() is None and w.why == "busy"
    monkeypatch.setenv("ECHO_PAGE_WORKER", "0")
    assert w.read() is None and not started


@pytest.mark.skipif(pagetext.sys.platform != "win32", reason="Windows only")
def test_a_look_takes_the_old_way_when_the_worker_has_nothing(monkeypatch):
    asked = []

    async def once(timeout_s, limit):
        asked.append((timeout_s, limit))
        return "old", "way"

    monkeypatch.setattr(pagetext, "read_front_once", once)
    w, *_ = worker(says)
    monkeypatch.setattr(pagetext, "_WORKER", w)
    assert asyncio.run(pagetext.read_front(limit=None)) == ("Shop", "Cable\n9 euros ñ") and not asked
    w, *_ = worker(lambda i: None)
    monkeypatch.setattr(pagetext, "_WORKER", w)
    assert asyncio.run(pagetext.read_front(limit=None)) == ("old", "way") and asked == [(8.0, None)]


def test_both_ways_are_the_same_script():
    ps = pagetext.SCRIPT.read_text("utf-8")
    assert ps.count("GetText(") == 1 and ps.count("IsPassword)") == 1 and ps.count("Read-Front") >= 3
