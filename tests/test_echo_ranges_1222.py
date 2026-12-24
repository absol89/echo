"""Echo: "5" for a drop-down list of ranges is its entry "4 to 6", and only when nothing else can be meant."""

import asyncio

import pytest
from test_echo_long import _filler

from freefall.live.forms import range_for

YEARS = "Choose | Less than 1 | 1 to 3 | 4 to 6 | More than 6"


@pytest.mark.parametrize("n, said, want", [
    ("5", YEARS, "4 to 6"), ("0", YEARS, "Less than 1"), ("1", YEARS, "1 to 3"), ("6", YEARS, "4 to 6"), ("7", YEARS, "More than 6"),
    ("30", "Under 18 | 18-24 | 25–34 | 35+ | Prefer not to say", "25–34"),
    ("35", "Under 18 | 18-24 | 25–34 | 35+ | Prefer not to say", "35+"),
    ("60000", "$0 - $25,000 | $25,001 - $75,000 | $75,001 or more", "$25,001 - $75,000"),
    ("5", "menos de 1 año | 1 a 3 años | entre 4 y 6 años | más de 6 años", "entre 4 y 6 años"),
    ("5", "bis 3 Jahre | 4 bis 6 Jahre | mehr als 6 Jahre", "4 bis 6 Jahre"),
    ("12", "1-10 employees | 11-50 employees | 50 or more employees", "11-50 employees"),
])
def test_the_range_that_holds_the_number(n, said, want):
    assert range_for(n, said) == want


@pytest.mark.parametrize("n, said", [
    ("5", "1 to 5 | 5 to 10"),  # two hold it
    ("5", "Up to 5 | Up to 10"),
    ("6.5", "4 to 6 | 7 to 9"),  # none does
    ("8", "1 to 11 months | 1 to 3 years"),  # of what?
    ("5", "Size 4-6 | 7 to 9"),  # one that is not understood
    ("3", "5 ou menos | 1 to 4"),
    ("2", "1.000 - 3.000 | 1 to 4"),
    ("5", "6 to 4 | 5 to 7"),
    ("five", YEARS), ("5 years", YEARS), ("-5", YEARS), ("", YEARS), ("2024-05-05", YEARS), ("5", "Red | Blue"), ("5", ""),
    ("5", "write the date as 1994-03-07, a time as 14:30"),
    ("5", " | ".join(["Choose", "4 to 6", *(str(i) for i in range(100, 160))])),  # the client tells only the first 60
])
def test_else_the_planner_chooses(n, said):
    assert range_for(n, said) is None


def test_fill_picks_the_range_and_says_so():
    name = ("Name", "value", "field")
    a, sent, _ = _filler([[name, ("Years", "options", YEARS)], [name, ("Years", "value", "combobox")]])
    out = asyncio.run(a._fill('fill "Name" "Ana" "Years" "5"'))
    assert out["ok"] and not out.get("replan") and sent[1] == [("Name", "Ana"), ("Years", "4 to 6")]
    assert '(the range 5 is in)' in out["done"][0] and '4 to 6' in out["done"][0]
    assert out["done"][0].count("the range") == 1


def test_fill_still_asks_when_it_is_not_clear():
    got = [("Years", "options", "1 to 5 | 5 to 10")]
    a, sent, _ = _filler([got, got])
    out = asyncio.run(a._fill('fill "Years" "5"'))
    assert out["replan"] and "1 to 5 | 5 to 10" in out["replan_note"] and sent[1] == [("Years", "5")]
