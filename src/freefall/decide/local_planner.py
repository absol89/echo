"""Echo: every decision on this PC, for the mode without any API.

`decider = "local-planner:muse"`. How risky an action is: the offline rules (local.py), at once, for every line;
the fixed rules of the safety gate stand either way. Whether the screen shows the task done: the planner's own
model looks at it (4-8 s, once at the end)."""

from .local import LocalDecider
from .structured import StructuredDecider


class LocalPlannerDecider:
    slow = True  # its look takes seconds

    def __init__(self, provider):
        self.rules, self.model = LocalDecider(), StructuredDecider(provider)
        self.name = provider.name

    async def decide(self, questions, *, text="", images=(), state=None):
        by_look = bool(images) and all(q.kind == "predicate" for q in questions)
        return await (self.model if by_look else self.rules).decide(questions, text=text, images=images, state=state)


def create(model, config):
    from ..providers import get_provider

    return LocalPlannerDecider(get_provider(f"local-planner:{model or 'muse'}", config))
