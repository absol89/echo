"""Echo: click grounding with our own trained models on a local llama.cpp server.

Two kinds, chosen by the grounder spec:

- "swoop:http://127.0.0.1:8091" — Swooplet-Omni-2B (and our Kaggle-trained
  versions): its own raw prompt, `click XXX YYY` on a 0-999 grid, and a second
  look at a close-up around the first answer (the author's from_screen()).
- "minicpm:http://127.0.0.1:8092/v1" — MiniCPM-o 4.5 with our click LoRA,
  turned on for this request only ("lora" scale 1). Other requests send
  no "lora" field, so they keep the original model.
- "planner:http://127.0.0.1:8095/v1" — the planner on this PC finds the spot itself
  (planner_locate): one model on the card. How it is asked is data, see local_planner.told.
"""

from __future__ import annotations

import base64
import math
import os
import re
import time
from io import BytesIO

import httpx
from PIL import Image, ImageChops

from ..types import Frame
from . import grammars, owl
from .crop import close_up, pixel

HEAD = "<|im_start|>system\nYou control the computer. Answer only with actions.<|im_end|>\n<|im_start|>user\n"
SAID, ANSWER = "The person said:", "<|im_end|>\n<|im_start|>assistant\n<think></think>"
SWOOP_ANSWER = re.compile(r"(?:(?:click|double|right|show) )?([0-9]{3}) ([0-9]{3})")
MINICPM_PROMPT = "Click point for: {t}"  # the training prompt (minicpm_train.py)
MINICPM_WIDTH = 1280


def shrink(im: Image.Image, blocks: int, grow: float = 1.0) -> bytes:
    """To at most `blocks` squares of 32x32 pixels (the author's own sizing)."""
    w, h = im.size
    s = min(grow, math.sqrt(blocks * 1024 / (w * h)))
    W, H = max(2, round(w * s / 32)), max(2, round(h * s / 32))
    while W * H > blocks:
        W, H = (W - 1, H) if W / H > w / h else (W, H - 1)
    while W * H < 64:
        W, H = W + 1, H + 1
    out = BytesIO()
    im.resize((W * 32, H * 32), Image.Resampling.LANCZOS).save(out, "PNG", compress_level=1)
    return out.getvalue()


def words_for(target: str) -> str:
    t = target.strip().rstrip(".")
    return t if re.match(r"(?i)(click|double|right|press|open|select)\b", t) else f"click the {t}"


async def _marker(client: httpx.AsyncClient) -> str:
    try:
        r = await client.get("/props")
        return r.json().get("media_marker") or "<__media__>"
    except Exception:
        return "<__media__>"


async def swoop_look(client, marker: str, im: Image.Image, words: str, blocks: int, grow: float = 1.0):
    prompt = HEAD + marker + "\n" + SAID + " " + words + ANSWER + "click "
    body = {
        "prompt": {"prompt_string": prompt, "multimodal_data": [base64.b64encode(shrink(im, blocks, grow)).decode()]},
        "temperature": 0, "n_predict": 16, "cache_prompt": True, "grammar": grammars.GROUND,
    }
    r = await client.post("/completion", json=body)
    r.raise_for_status()
    m = SWOOP_ANSWER.fullmatch(r.json().get("content", "").strip())
    return m and ((int(m[1]) + 0.5) / 1000, (int(m[2]) + 0.5) / 1000)


async def swoop_locate(client: httpx.AsyncClient, frame: Frame, target: str, *, zoom: bool = True, capture_crop=None):
    with Image.open(BytesIO(frame.jpeg)) as im:
        full = im.convert("RGB")
    w, h = full.size
    words = words_for(target)
    marker = await _marker(client)
    p = await swoop_look(client, marker, full, words, 600)
    if not p:
        return None
    if zoom:
        cw, ch = int(0.3 * w), int(0.3 * h)
        x0 = int(min(max(0, p[0] * w - cw / 2), w - cw))
        y0 = int(min(max(0, p[1] * h - ch / 2), h - ch))
        crop = await close_up(frame, full, (x0, y0, cw, ch), capture_crop)
        q = await swoop_look(client, marker, crop.image, words, 200, 1.6)
        if q:
            p = crop.project(*q)
    return (min(frame.width - 1, round(p[0] * frame.width)), min(frame.height - 1, round(p[1] * frame.height)))


def encode_bin(value: float) -> str:
    """Training labels for a normalized coordinate, with the far edge in the last bin."""
    return f"{min(999, max(0, math.floor(value * 1000))):03d}"


def minicpm_image(full, *, detail=False, width=MINICPM_WIDTH):
    w, h = full.size
    if w > width:
        full = full.resize((width, max(1, round(h * width / w))), Image.Resampling.LANCZOS)
    buf = BytesIO()
    if detail:
        full.save(buf, "JPEG", quality=95, subsampling=0)
    else:
        full.save(buf, "JPEG", quality=90)
    url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": url}}


_SERVER_HAS_LORA: dict[str, bool] = {}


async def _has_lora(client: httpx.AsyncClient) -> bool:
    import os
    if os.environ.get("ECHO_MERGED_MODEL") == "1":
        return False
    key = str(getattr(client, "base_url", ""))
    if key in _SERVER_HAS_LORA:
        return _SERVER_HAS_LORA[key]
    try:
        r = await client.get("/lora-adapters")
        if r.status_code == 200:
            adapters = r.json()
            has = isinstance(adapters, list) and len(adapters) > 0
            if has:  # a "no" is asked again: the server can be swapped for one with the LoRA
                _SERVER_HAS_LORA[key] = has
            return has
    except Exception:
        pass
    return True


def minicpm_request(images, prompt, grammar, tokens, *, scores=False, use_lora=True, slot=1):
    return {
        "messages": [{"role": "user", "content": [*images, {"type": "text", "text": prompt}]}],
        "max_tokens": tokens, "temperature": 0, "cache_prompt": True, "grammar": grammar,
        # Echo: slot 0 keeps the whole screen (the prewarm and the click it is for must
        # share a slot, or the click reads the image again: ~1.2 s, not ~0.2 s), slot 1
        # takes zoom crops and checks, slot 2 the live stream (omnistream.STREAM_SLOT).
        **({"id_slot": slot} if os.environ.get("ECHO_STREAM_URL") else {}),
        "chat_template_kwargs": {"enable_thinking": False},
        **({"lora": [{"id": 0, "scale": 1.0}]} if use_lora else {}),
        **({"logprobs": True} if scores else {}),
    }


def minicpm_body(full, target, *, scores=False, detail=False, use_lora=True):
    prompt = MINICPM_PROMPT.format(t=target.strip().rstrip("."))
    return minicpm_request([minicpm_image(full, detail=detail)], prompt, grammars.GROUND, 12, scores=scores, use_lora=use_lora,
                           slot=1 if detail else 0)


def digit_confidence(choice):
    """Weakest coordinate token, ignoring digits in the target name and separators."""
    answer = choice["message"]["content"].rsplit(" | ", 1)[-1].strip()
    if not re.fullmatch(r"[0-9]{3} [0-9]{3}(?: to [0-9]{3} [0-9]{3})?", answer):
        return None
    expected = re.sub("[^0-9]", "", answer)
    scores = []
    digits = ""
    for entry in reversed((choice.get("logprobs") or {}).get("content") or []):
        token = re.sub(r"[^0-9]", "", entry.get("token", ""))
        if token:
            lp = entry.get("logprob")
            if not isinstance(lp, (float, int)) or not lp <= 0:
                return None
            scores.append(lp)
            digits = token + digits
            if len(digits) >= len(expected):
                return math.exp(min(scores)) if digits == expected else None
    return None


async def minicpm_look(client, body, observe=None):
    r = await client.post("/chat/completions", json=body)
    r.raise_for_status()
    data = r.json()
    if observe:
        observe(data)
    choice = data["choices"][0]
    m = re.fullmatch(r"\s*([0-9]{1,3})\s+([0-9]{1,3})\s*", choice["message"].get("content") or "")
    if not m:
        return None, None
    return tuple((int(n) + 0.5) / 1000 for n in m.groups()), digit_confidence(choice)


SURE_WINDOW = (1280, 860)  # a window up to this size, in real pixels, is looked at as a whole when the first look was unsure (1.2 s at most)


async def sharp(frame, full, x, y, mode, target, unsure, capture_crop, where):
    """The part for the second look, x and y in real pixels. Its sizes were measured on pictures in real pixels, so they are
    counted in those. After an unsure first look its spot means little: a small window is then shown whole."""
    from . import sight

    if where is not None:
        size, win = where
        if unsure and win and win[2] - win[0] <= SURE_WINDOW[0] and win[3] - win[1] <= SURE_WINDOW[1] \
                and win[0] <= x < win[2] and win[1] <= y < win[3] and not sight.outside(target):
            rect = win
        else:
            x0, y0, cw, ch = owl._crop_rect(x, y, *size, mode)
            rect = (x0, y0, x0 + cw, y0 + ch)
        part = await capture_crop(frame, sight.in_frame(rect, size, frame))
        if part is not None:
            return part, True
        x, y = x * full.width / size[0], y * full.height / size[1]
        capture_crop = None  # it said no: do not wait for a second no
    crop = await close_up(frame, full, owl._crop_rect(x, y, *full.size, mode), capture_crop)
    return crop, crop.size != full.size


_DESK = re.compile(r"\b(?:recycle bin|start button|clock|widgets?|(?:volume|network|battery|wi-?fi|hidden) icons?|papelera|reloj)\b", re.I)  # beside every window


def small_window(where):
    """The window in front, when all of it fits one sharp look."""
    win = where and where[1]
    return win if win and win[2] - win[0] <= SURE_WINDOW[0] and win[3] - win[1] <= SURE_WINDOW[1] else None


def _changed(a, b):
    """Where two pictures of the same window differ, as a black and white picture. None: in too much of it. A clock and a
    text cursor far apart are two small spots, not one big one."""
    if a.size != b.size:
        return None
    mask = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 40 else 0)
    return mask if mask.histogram()[255] <= 0.01 * a.width * a.height else None


def _touched(mask, q, by=40) -> bool:
    x, y = q[0] * mask.width, q[1] * mask.height
    return mask.crop((round(x - by), round(y - by), round(x + by), round(y + by))).getbbox() is not None


def larger(image, side=640):
    """A small part, big enough for the model to see what is in it."""
    k = min(4, side / max(image.size))
    return image.resize((round(image.width * k), round(image.height * k)), Image.Resampling.LANCZOS) if k > 1.2 else image


async def one_look(client, frame, target, win, size, *, capture_crop, read=None, within=None, looks=None):
    """A small window as a whole, sharp, in one look. On 86 targets in small windows it was right 81 times, a look at the
    whole screen and then this one 79 times (2026-12-22), and `read`, the same picture read while the planner was thinking,
    makes it 0.4 s instead of 1.8. `within`: only this part, in real pixels of the monitor."""
    from . import sight

    t0 = time.perf_counter()
    part = await capture_crop(frame, sight.in_frame(within or win, size, frame))
    if part is None:
        return None
    spot, image = None, larger(part.image) if within else part.image
    if read is not None and within is None and read.rect == part.rect and (spot := _changed(read.image, part.image)) is not None:
        image = read.image  # the very picture the server knows; a blinking cursor would make it read all of it again
    t1, use_lora = time.perf_counter(), await _has_lora(client)
    q, score = await minicpm_look(client, minicpm_body(image, target, detail=True, scores=True, use_lora=use_lora))
    if q and spot is not None and _touched(spot, q):
        image = part.image  # it points at the very spot that has changed since
        q, score = await minicpm_look(client, minicpm_body(image, target, detail=True, scores=True, use_lora=use_lora))
    if not q:
        return None
    p = part.project(*q)
    if looks is not None:
        looks.update(first=[round(v, 3) for v in p], score=score and round(score, 3), second=None, mode="part" if within else "window", sharp=True,
                     wh=list(image.size), read=image is not part.image, ms=[round((t1 - t0) * 1000), round((time.perf_counter() - t1) * 1000)])
    return p


async def minicpm_locate(client: httpx.AsyncClient, frame: Frame, target: str, *,
                         zoom=True, confidence=0.85, capture_crop=None, observe=None, place=None, looks=None, read=None, within=None, whole=False):
    """`place` (sight.place): the monitor and the window in front in real pixels. `looks`: takes what each look said.
    `read`: the window's picture the server has read already. `within`: look only there (frame pixels). `whole`: begin with the whole screen."""
    from . import sight

    if zoom and place and capture_crop and os.environ.get("ECHO_ONE_LOOK", "1") != "0":
        where = place(frame)
        win = small_window(where)
        part = within and where and tuple(v * n / m for v, n, m in zip(within, where[0] * 2, (frame.width, frame.height) * 2))
        if part or win and not whole and not sight.outside(target) and not _DESK.search(target):
            p = await one_look(client, frame, target, win, where[0], capture_crop=capture_crop, read=read, within=part, looks=looks)
            if p or part:
                return pixel(frame, p) if p else None
    with Image.open(BytesIO(frame.jpeg)) as im:
        full = im.convert("RGB")
    t0 = time.perf_counter()
    use_lora = await _has_lora(client)
    p, score = await minicpm_look(client, minicpm_body(full, target, scores=zoom, use_lora=use_lora), observe)
    t1 = time.perf_counter()
    if not p:
        return None
    if zoom:
        where = place(frame) if place and capture_crop and full.size == (frame.width, frame.height) else None
        w, h = where[0] if where else full.size
        x, y = p[0] * w, p[1] * h
        mode = owl._should_zoom(target, x, y, w, h)
        unsure = score is not None and score < confidence
        if not mode and unsure and (w > owl.CROP[0] or h > owl.CROP[1]):
            mode = "default"
        if looks is not None:
            looks.update(first=[round(v, 3) for v in p], score=score and round(score, 3), second=None)
        if mode:
            crop, native = await sharp(frame, full, x, y, mode, target, unsure, capture_crop, where)
            t2 = time.perf_counter()
            q, again = await minicpm_look(client, minicpm_body(crop.image, target, detail=True, scores=looks is not None, use_lora=use_lora))
            if q:
                p = crop.project(*q)
            if looks is not None:
                looks.update(second=[round(v, 3) for v in p] if q else None, score2=again and round(again, 3), mode=mode, sharp=native, wh=list(crop.image.size),
                             ms=[round((b - a) * 1000) for a, b in ((t0, t1), (t1, t2), (t2, time.perf_counter()))])  # first look, sharp part, second look
    return pixel(frame, p)


# ------------------------------------------------------------------ the planner on this PC finds the spot itself

NOT_SEEN = 0.6  # a box over more of the picture than this is a model's way to say that it does not see it (Muse, 2026-12-22)


async def planner_look(client, image, target, way):
    """One look with the planner's own eyes, or None. `way`: the "spot" part of its row in local_planners.json: "system", "ask"
    ({t} is the target), "grammar", "answer" (a pattern with two numbers for a point, four for a box), "scale", "width" of the
    picture, "tokens", "slot", "second_look" (false: never), and "request" for whatever else the model needs."""
    words = way["ask"].replace("{t}", target.strip().rstrip("."))
    body = {
        "messages": [*([{"role": "system", "content": way["system"]}] if way.get("system") else []),
                     {"role": "user", "content": [minicpm_image(image, width=way.get("width", MINICPM_WIDTH)), {"type": "text", "text": words}]}],
        "max_tokens": way.get("tokens", 90), "temperature": 0, "cache_prompt": True,
        "id_slot": way.get("slot", 1),  # not the planner's: that one keeps what it has read
        **({"grammar": way["grammar"]} if way.get("grammar") else {}), **way.get("request", {}),
    }
    r = await client.post("/chat/completions", json=body)
    r.raise_for_status()
    said = [*re.finditer(way["answer"], r.json()["choices"][0]["message"].get("content") or "")]
    if not said:
        return None
    n = [float(v) / way.get("scale", 1000) for v in said[-1].groups()]
    if len(n) == 4:
        x0, y0, x1, y1 = (min(1.0, v) for v in n)
        return None if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) > NOT_SEEN else ((x0 + x1) / 2, (y0 + y1) / 2)
    return (n[0], n[1]) if any(n) and max(n) <= 1 else None


async def planner_locate(client, frame, target, way, *, zoom=True, capture_crop=None, place=None, looks=None, within=None, whole=False):
    """minicpm_locate for the planner: the same windows and close-ups. Nothing is read ahead, and it does not say how sure it
    is, so only the target and its place decide about the second look (it costs seconds)."""
    from . import sight

    looks = {} if looks is None else looks
    t0 = time.perf_counter()
    if zoom and place and capture_crop and os.environ.get("ECHO_ONE_LOOK", "1") != "0":
        where = place(frame)
        win = small_window(where)
        part = within and where and tuple(v * n / m for v, n, m in zip(within, where[0] * 2, (frame.width, frame.height) * 2))
        if part or win and not whole and not sight.outside(target) and not _DESK.search(target):
            crop = await capture_crop(frame, sight.in_frame(part or win, where[0], frame))
            q = crop and await planner_look(client, larger(crop.image) if part else crop.image, target, way)
            if q:
                p = crop.project(*q)
                looks.update(first=[round(v, 3) for v in p], second=None, mode="part" if part else "window", sharp=True,
                             ms=[round((time.perf_counter() - t0) * 1000)])
                return pixel(frame, p)
            if part:
                return None
    with Image.open(BytesIO(frame.jpeg)) as im:
        full = im.convert("RGB")
    t0 = time.perf_counter()
    p = await planner_look(client, full, target, way)
    if not p:
        return None
    looks.update(first=[round(v, 3) for v in p], second=None, ms=[round((time.perf_counter() - t0) * 1000)])
    if zoom and way.get("second_look", True):
        where = place(frame) if place and capture_crop and full.size == (frame.width, frame.height) else None
        w, h = where[0] if where else full.size
        if mode := owl._should_zoom(target, p[0] * w, p[1] * h, w, h):
            t1 = time.perf_counter()
            crop, native = await sharp(frame, full, p[0] * w, p[1] * h, mode, target, False, capture_crop, where)
            q = await planner_look(client, crop.image, target, way)
            p = crop.project(*q) if q else p
            looks.update(second=[round(v, 3) for v in p] if q else None, mode=mode, sharp=native,
                         ms=[*looks["ms"], round((time.perf_counter() - t1) * 1000)])
    return pixel(frame, p)
