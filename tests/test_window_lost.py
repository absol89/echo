"""The window a plan was made for has closed: the rest of its lines is not done in whatever is behind it."""
import subprocess
import sys

import pytest

from freefall.live import sight
from freefall.live.agent import _CLOSES

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows")


def test_gone_or_there():
    import ctypes

    front = ctypes.windll.user32.GetForegroundWindow()
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(front, ctypes.byref(pid))
    assert not sight.window_lost(None)
    if front:
        assert not sight.window_lost((front, pid.value))   # still there
        assert not sight.window_lost((0x7FFFFFF1, pid.value))  # a dialog closed, its own program is in front
        assert sight.window_lost((0x7FFFFFF1, pid.value + 1))  # its program is gone from the front


@pytest.mark.parametrize("line, yes", [("press alt+f4", True), ("press ctrl+w", True), ('click @"Close"', True), ("close window", True),
                                       ('click @"Submit"', False), ('click @"box row 1 column 2"', False), ('type "close the door"', False)])
def test_lines_that_close(line, yes):
    assert bool(_CLOSES.search(line)) is yes
