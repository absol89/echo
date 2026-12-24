"""Drag distances are measured in the picture the planner sees (2026-12-23: 1.2 times too far)."""

from types import SimpleNamespace as NS

from freefall.live import drags, owl_plan


def test_a_pixel_of_the_picture():
    a = NS()
    screen = NS(width=2560, height=1440)
    drags.set_picture(a, NS(width=1568, meta={"sight": [0, 0, 2560, 1392]}), screen, 960)
    assert abs(drags.per_px(a, screen) - 2560 / 1568) < 1e-9
    drags.set_picture(a, NS(width=1200, meta={"sight": [500, 100, 1200, 800]}), screen, 960)  # a window at full size
    assert drags.per_px(a, screen) == 1
    drags.set_picture(a, NS(width=2560, meta={}), screen, 1280)  # the whole screen, made smaller when it is sent
    assert drags.per_px(a, screen) == 2


def test_without_a_picture_the_screen_is_1280_wide():
    assert drags.per_px(NS(), NS(width=2560)) == 2 and drags.per_px(NS(_per_px=None), None) == 1


def test_the_prompt_says_what_is_measured():
    assert owl_plan.SYSTEM.count(drags.OF_SCREEN) == 1
