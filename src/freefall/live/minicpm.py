"""Trained MiniCPM-o turns. Keep image order and prompt wording in sync with training."""

import asyncio
import re
from io import BytesIO

import httpx
from PIL import Image

from ..commands import Command, parse_line, quote
from . import grammars, owl_agent, swoop
from .crop import pixel


def client(grounder, operator):
    if getattr(grounder, "kind", None) == "planner":
        # The planner takes too long for a check (two pictures, about 5 s). Without the vision model nobody checks.
        if not grounder.eyes_up:
            raise ValueError("the vision model is not loaded")
        grounder = grounder.eyes
    # The click LoRA lives on the grounder server. Some setups share the operator URL.
    if getattr(grounder, "kind", None) == "minicpm":
        return httpx.AsyncClient(base_url=grounder.url, transport=grounder.transport, timeout=httpx.Timeout(30, connect=5), trust_env=False)
    if operator.startswith("owl:"):
        return httpx.AsyncClient(base_url=operator.removeprefix("owl:"), timeout=httpx.Timeout(30, connect=5), trust_env=False)
    raise ValueError("MiniCPM server unavailable")


def images(*frames):
    return [image(frame) for frame in frames]


def image(frame):
    with Image.open(BytesIO(frame.jpeg)) as im:
        return swoop.minicpm_image(im.convert("RGB"))


async def check(client, before, after, description):
    prompt = f"Before and after one step. Was this done: {description}? Answer yes or no."
    parts = await asyncio.to_thread(images, before, after)
    body = swoop.minicpm_request(parts, prompt, grammars.CHECK, 5)
    response = await client.post("/chat/completions", json=body)
    response.raise_for_status()
    answer = response.json()["choices"][0]["message"]["content"].strip()
    if answer not in ("yes", "no"):
        raise ValueError("invalid step check")
    return answer


def needs_cloud(goal):
    return "\n(" in goal or bool(re.search(
        r"\b(explain|research|summari[sz]e|recommend|compare|calculate|translate|compose|"
        r"what|who|why|when|where|how|find out|look up|write (?:a|an|the))\b",
        goal, re.I,
    ))


def repeats_cycle(history, proposal):
    """MiG-NJU/MiniSkydive agent/runtime.py: short cycles in recent action signatures."""
    steps = [answer.partition(" | ")[0] for answer in [*history[-7:], proposal]]
    return any(len(steps) >= 2 * n and steps[-n:] == steps[-2 * n:-n] for n in (2, 3))


def prompt(goal, history):
    g = goal[:400].replace("<", "(")
    h = "; ".join(a.split(" | ", 1)[0] for a in history[-8:]) or "nothing yet"
    h = h[:600].replace("<", "(")
    return f"Goal: {g}\nSteps done so far: {h}\nWhat is the next step? Answer with one action."


class Escalate(ValueError):
    def __init__(self, reason, suggestion=None):
        super().__init__(reason)
        self.suggestion = suggestion


class Planner:
    """One action per screenshot. Only a validated local answer can authorize points."""

    def __init__(self, confidence=0.85):
        self.confidence = confidence
        self.history = []
        self.points = ()
        self.action = {}

    async def next(self, client, frame, goal):
        self.points, self.action = (), {}
        parts = await asyncio.to_thread(images, frame)
        body = swoop.minicpm_request(parts, prompt(goal, self.history), grammars.NEXT, 120, scores=True)
        response = await client.post("/chat/completions", json=body)
        response.raise_for_status()
        choice = response.json()["choices"][0]
        raw = choice["message"]["content"]
        if choice.get("finish_reason") == "length" or not grammars.ACTION.fullmatch(raw) or not raw.isprintable():
            raise Escalate("unparseable")
        if raw == "done":
            return [], "done", "", raw
        description, _, coords = raw.partition(" | ")
        verb, _, value = description.partition(": ")
        self.action = {"description": description}
        if verb == "type":
            line = "type " + quote(value)
        elif verb == "key":
            try:
                line = owl_agent.keys_line(value)
            except ValueError as exc:
                raise Escalate("unparseable") from exc
        elif verb == "scroll":
            self.action["direction"] = value
            lines, self.points = owl_agent.commands(
                {"action": "scroll", "pixels": 3 if value == "up" else -3}, frame, None
            )
            line = lines[0]
        else:
            if not value.strip():
                raise Escalate("unparseable")
            command = {"click": "click", "double click": "double", "right click": "click",
                       "move mouse": "move", "drag": "drag"}[verb]
            suffix = " right" if verb == "right click" else ""
            confidence = swoop.digit_confidence(choice)
            if confidence is None or confidence < self.confidence:
                # The cloud can confirm a named click. Never give it the suspect pixels.
                named = f"{command} @{quote(value)}{suffix}" if verb.endswith("click") else None
                raise Escalate("low confidence", named)
            self.points = tuple(pixel(frame, [(int(n) + 0.5) / 1000 for n in pair.split()])
                                for pair in coords.split(" to "))
            self.action["element"] = value
            line = command + "".join(f" {x} {y}" for x, y in self.points) + suffix
        if not isinstance(parse_line(line, width=frame.width, height=frame.height), Command):
            raise Escalate("unparseable")
        return [line], None, "", raw
