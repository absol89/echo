"""Echo: questions are not ended early by the "is it done?" check."""

from freefall.brain.loop import asks_answer


def test_questions_want_an_answer():
    assert asks_answer("How tall is the Eiffel Tower? Look it up on Wikipedia and tell me")
    assert asks_answer("What is the weather in Madrid")
    assert asks_answer("is the shop open today?")


def test_plain_actions_do_not():
    assert not asks_answer("Open Edge and look up the Eiffel Tower on Wikipedia")
    assert not asks_answer("Create a new folder on my Desktop called Echo Test")
    assert not asks_answer("Show me the weather in Madrid in Edge")
