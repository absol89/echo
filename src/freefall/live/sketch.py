"""Echo: a drawing on the user's screen itself (`screen.draw`), written by the planner as a small SVG picture.

`shapes` turns the SVG into what the client's drawing layer shows: closed or open outlines with a fill and a line,
and words. Curves become short straight pieces here, so the client needs no SVG of its own. Units are those of the
planner's picture: 1280 across the whole screen.
"""

from __future__ import annotations

import math
import re
from typing import Any

WIDTH = 1280
MAX_SHAPES = 160
MAX_POINTS = 6000

_TAG = re.compile(r"<\s*(/?)\s*([a-zA-Z]+)((?:[^<>\"']|\"[^\"]*\"|'[^']*')*)>")
_ATTR = re.compile(r"([a-zA-Z][\w:-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_NAMES = {
    "black": "#000000", "white": "#ffffff", "red": "#ff3b30", "green": "#34c759", "blue": "#2f7bff", "yellow": "#ffd60a",
    "orange": "#ff9500", "purple": "#a55eea", "pink": "#ff6fae", "brown": "#8b5a2b", "gray": "#8e8e93", "grey": "#8e8e93",
    "cyan": "#32d0e6", "teal": "#30b0a0", "gold": "#ffc83d", "silver": "#c7ccd4", "navy": "#1b2a6b", "beige": "#f3e3c3",
    "lightblue": "#9fd3ff", "skyblue": "#87ceeb", "darkgreen": "#1b7a3d", "lightgreen": "#9be7a0", "darkblue": "#173a9c",
    "tan": "#d2b48c", "maroon": "#8a1c2b", "violet": "#b98cff", "magenta": "#ff3bd4", "lime": "#a4e400", "coral": "#ff7f6b",
    "salmon": "#ff9a86", "tomato": "#ff6347", "crimson": "#dc143c", "lightgray": "#d3d6db", "lightgrey": "#d3d6db",
    "darkgray": "#55585f", "darkgrey": "#55585f", "saddlebrown": "#8b4513", "sienna": "#a0522d", "chocolate": "#d2691e",
    "darkorange": "#ff8c00", "forestgreen": "#228b22", "indigo": "#4b0082", "turquoise": "#40e0d0", "ivory": "#fffff0",
}
_OWN = ("fill", "stroke", "stroke-width", "opacity", "fill-opacity", "stroke-opacity", "font-size", "font-weight", "text-anchor")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _nums(text: str) -> list[float]:
    return [v for v in map(float, _NUM.findall(text or "")) if math.isfinite(v)]


def _num(at: dict[str, str], key: str, other: float = 0.0) -> float:
    got = _nums(at.get(key, ""))
    if got and at[key].strip().endswith("%"):
        return got[0] / 100 * WIDTH
    return got[0] if got else other


def _color(said: str, alpha: float) -> list | None:
    """[rgb as a number, how solid 0-1], or None for no paint."""
    s = (said or "").strip().lower()
    if s in ("", "none", "transparent"):
        return None
    s = _NAMES.get(s, s)
    if m := re.fullmatch(r"#([0-9a-f]{3,4})", s):
        s = "#" + "".join(c * 2 for c in m[1])
    if m := re.fullmatch(r"#([0-9a-f]{6})([0-9a-f]{2})?", s):
        a = int(m[2], 16) / 255 if m[2] else 1.0
        return [int(m[1], 16), round(a * alpha, 3)]
    if s.startswith("rgb") and len(v := _nums(s)) >= 3:
        r, g, b = (max(0, min(255, round(x))) for x in v[:3])
        return [r << 16 | g << 8 | b, round((min(1.0, v[3]) if len(v) > 3 else 1.0) * alpha, 3)]
    return [0x2F7BFF, round(alpha, 3)]  # a colour name nobody here knows, a gradient


def _mul(a: tuple, b: tuple) -> tuple:
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
            a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def _transform(said: str) -> tuple:
    m = IDENTITY
    for name, inner in re.findall(r"(\w+)\s*\(([^)]*)\)", said or ""):
        v = _nums(inner)
        if name == "translate" and v:
            m = _mul(m, (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0))
        elif name == "scale" and v:
            m = _mul(m, (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0))
        elif name == "rotate" and v:
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = v[1:3] if len(v) >= 3 else (0, 0)
            m = _mul(_mul(_mul(m, (1, 0, 0, 1, x, y)), (c, s, -s, c, 0, 0)), (1, 0, 0, 1, -x, -y))
        elif name == "matrix" and len(v) == 6:
            m = _mul(m, tuple(v))
    return m


def _arc(p0, rx, ry, turn, large, sweep, p1) -> list:
    """Points of an SVG elliptical arc, after its start (the specification's own sums, F.6.5)."""
    rx, ry = abs(rx), abs(ry)
    if not rx or not ry or p0 == p1:
        return [p1]
    phi = math.radians(turn)
    c, s = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    if (big := x * x / (rx * rx) + y * y / (ry * ry)) > 1:
        rx, ry = rx * math.sqrt(big), ry * math.sqrt(big)
    under = rx * rx * y * y + ry * ry * x * x
    k = math.sqrt(max(0.0, (rx * rx * ry * ry - under) / under)) * (-1 if large == sweep else 1)
    cx, cy = k * rx * y / ry, -k * ry * x / rx
    mx, my = c * cx - s * cy + (p0[0] + p1[0]) / 2, s * cx + c * cy + (p0[1] + p1[1]) / 2
    a0 = math.atan2((y - cy) / ry, (x - cx) / rx)
    da = math.atan2((-y - cy) / ry, (-x - cx) / rx) - a0
    if sweep and da < 0:
        da += 2 * math.pi
    elif not sweep and da > 0:
        da -= 2 * math.pi
    n = max(2, min(64, math.ceil(abs(da) * 8)))
    ends = [(rx * math.cos(a0 + da * i / n), ry * math.sin(a0 + da * i / n)) for i in range(1, n)]
    return [(c * u - s * v + mx, s * u + c * v + my) for u, v in ends] + [p1]


def _bezier(pts: list) -> list:
    """Points of a quadratic or cubic curve, after its start."""
    long = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    n = max(4, min(40, round(long / 7)))
    out = []
    for i in range(1, n + 1):
        t, row = i / n, pts
        while len(row) > 1:
            row = [((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(row, row[1:])]
        out.append(row[0])
    return out


def _path(d: str) -> list[tuple[list, bool]]:
    """(points, closed) of each part of a path."""
    parts: list[tuple[list, bool]] = []
    toks = _PATH.findall(d or "")
    i, op, at, start, ctrl, pts = 0, "", (0.0, 0.0), (0.0, 0.0), None, []

    def take(n: int) -> list[float] | None:
        nonlocal i
        got = [t[1] for t in toks[i:i + n]]
        if len(got) < n or not all(got):
            return None
        i += n
        return [float(g) for g in got]

    def end(closed: bool) -> None:
        nonlocal pts
        if len(pts) > 1:
            parts.append((pts, closed))
        pts = []

    while i < len(toks):
        if toks[i][0]:
            op = toks[i][0]
            i += 1
            if op in "Zz":
                end(True)
                at, ctrl = start, None
                continue
        if not op or op in "Zz":
            break
        rel, kind = op.islower(), op.upper()
        # Flags of an arc may be written together with what follows ("a5 5 0 1010 0").
        if kind == "A" and i + 4 < len(toks) and len(toks[i + 3][1]) > 1 and re.fullmatch(r"[01][01]?[-+.\d]*", toks[i + 3][1]):
            word = toks[i + 3][1]
            rest = [("", c) for c in word[:2]] + ([("", word[2:])] if word[2:] else [])
            toks[i + 3:i + 4] = rest
        v = take({"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7}[kind])
        if v is None:
            break
        ox, oy = at if rel else (0.0, 0.0)
        if kind == "M":
            end(False)
            at = start = (v[0] + ox, v[1] + oy)
            pts, ctrl, op = [at], None, "l" if rel else "L"
            continue
        if not pts:
            pts = [at]
        if kind in "LHV":
            to = (v[0] + ox, at[1]) if kind == "H" else (at[0], v[0] + oy) if kind == "V" else (v[0] + ox, v[1] + oy)
            pts.append(to)
            at, ctrl = to, None
        elif kind == "A":
            to = (v[5] + ox, v[6] + oy)
            pts += _arc(at, v[0], v[1], v[2], bool(v[3]), bool(v[4]), to)
            at, ctrl = to, None
        else:
            pairs = [(v[j] + ox, v[j + 1] + oy) for j in range(0, len(v), 2)]
            if kind in "ST":
                same = ctrl is not None and ctrl[1] == ("C" if kind == "S" else "Q")
                pairs.insert(0, (2 * at[0] - ctrl[0][0], 2 * at[1] - ctrl[0][1]) if same else at)
            pts += _bezier([at, *pairs])
            at, ctrl = pairs[-1], (pairs[-2], "C" if kind in "CS" else "Q")
    end(False)
    return parts


def _ring(cx: float, cy: float, rx: float, ry: float) -> list:
    n = max(16, min(72, round((rx + ry) / 3)))
    return [(cx + rx * math.cos(2 * math.pi * i / n - math.pi / 2), cy + ry * math.sin(2 * math.pi * i / n - math.pi / 2)) for i in range(n)]


def _box(x: float, y: float, w: float, h: float, r: float) -> list:
    r = max(0.0, min(r, w / 2, h / 2))
    if not r:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    out = []
    for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        out += [(cx + r * math.cos(math.radians(a + 15 * i)), cy + r * math.sin(math.radians(a + 15 * i))) for i in range(7)]
    return out


def shapes(svg: str) -> list[dict[str, Any]]:
    """What to draw, in order. Tags that draw nothing (or that this does not know) are left out."""
    out: list[dict[str, Any]] = []
    svg = re.sub(r"<!--.*?-->|<!\[CDATA\[|\]\]>|<[?!][^>]*>", "", svg or "", flags=re.S)
    first: dict[str, str] = {}
    stack: list[tuple[str, dict[str, str], tuple, bool]] = [("", first, IDENTITY, False)]
    points = 0
    for m in _TAG.finditer(svg):
        shut, tag, inner = m[1], m[2].lower(), m[3]
        if shut:
            while len(stack) > 1 and stack[-1][0] != tag and any(t[0] == tag for t in stack):
                stack.pop()
            if len(stack) > 1 and stack[-1][0] == tag:
                stack.pop()
            continue
        at = {k.lower(): a or b for k, a, b in _ATTR.findall(inner)}
        for k, _, val in (p.partition(":") for p in at.pop("style", "").split(";")):
            if val.strip():
                at[k.strip().lower()] = val.strip()
        _, above, matrix, hidden = stack[-1]
        look = {**{k: v for k, v in above.items() if k != "opacity"}, **{k: at[k] for k in _OWN if k in at}}
        look["opacity"] = str(_num(at, "opacity", 1.0) * _num(above, "opacity", 1.0))
        matrix = _mul(matrix, _transform(at.get("transform", "")))
        hidden = hidden or tag in ("defs", "clippath", "mask", "pattern", "lineargradient", "radialgradient", "symbol", "title", "desc")
        if not inner.rstrip().endswith("/") and tag in ("g", "svg", "defs", "clippath", "mask", "pattern", "lineargradient", "radialgradient", "symbol", "a"):
            if tag == "svg" and len(v := _nums(at.get("viewbox", ""))) == 4 and v[2] > 0 and v[2] != WIDTH:
                k = WIDTH / v[2]  # it drew on a sheet of its own size: that sheet is the screen
                matrix = _mul(matrix, (k, 0, 0, k, -v[0] * k, -v[1] * k))
            stack.append((tag, look, matrix, hidden))
            continue
        if hidden or len(out) >= MAX_SHAPES or points >= MAX_POINTS:
            continue
        parts: list[tuple[list, bool]] = []
        if tag in ("circle", "ellipse"):
            rx, ry = (_num(at, "r"),) * 2 if tag == "circle" else (_num(at, "rx"), _num(at, "ry"))
            if rx > 0 and ry > 0:
                parts = [(_ring(_num(at, "cx"), _num(at, "cy"), rx, ry), True)]
        elif tag == "rect":
            w, h = _num(at, "width"), _num(at, "height")
            if w > 0 and h > 0:
                parts = [(_box(_num(at, "x"), _num(at, "y"), w, h, max(_num(at, "rx"), _num(at, "ry"))), True)]
        elif tag == "line":
            parts = [([(_num(at, "x1"), _num(at, "y1")), (_num(at, "x2"), _num(at, "y2"))], False)]
        elif tag in ("polyline", "polygon"):
            v = _nums(at.get("points", ""))
            pts = list(zip(v[::2], v[1::2]))
            parts = [(pts, tag == "polygon")] if len(pts) > 1 else []
        elif tag == "path":
            parts = _path(at.get("d", ""))
        alpha = max(0.0, min(1.0, float(look["opacity"])))
        size = math.sqrt(abs(matrix[0] * matrix[3] - matrix[1] * matrix[2])) or 1.0
        fill = _color(look.get("fill", "" if tag in ("line", "polyline") or not _closes(parts) else "#ffffff" if not look.get("stroke") else ""),
                      alpha * _num(look, "fill-opacity", 1.0))
        line = _color(look.get("stroke", ""), alpha * _num(look, "stroke-opacity", 1.0))

        def put(p) -> list[float]:
            return [round(matrix[0] * p[0] + matrix[2] * p[1] + matrix[4], 1), round(matrix[1] * p[0] + matrix[3] * p[1] + matrix[5], 1)]

        if tag == "text":
            words = re.sub(r"<[^>]*>", "", svg[m.end():].partition("</text")[0])
            words = re.sub(r"\s+", " ", words.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")).strip()
            if words:
                out.append({"text": words[:200], "at": put((_num(at, "x"), _num(at, "y"))), "size": round(max(8.0, min(300.0, _num(look, "font-size", 28) * size)), 1),
                            "bold": bool(re.search(r"bold|[6-9]00", look.get("font-weight", ""))), "anchor": look.get("text-anchor", "start"),
                            "fill": fill or line or [0xFFFFFF, 1.0]})
            continue
        if not parts:
            continue
        if fill is None and line is None:
            if at.get("fill", "").strip().lower() in ("none", "transparent") or "stroke" in look:
                continue  # it wanted nothing seen
            line = [0xFF3B30, alpha]
        lines = [[[put(p) for p in pts], closed] for pts, closed in parts]
        points += sum(len(pts) for pts, _ in lines)
        out.append({"parts": lines, "fill": fill, "line": line, "width": round(max(0.5, min(80.0, _num(look, "stroke-width", 4 if fill is None else 2) * size)), 1)})
    return out


def _closes(parts: list) -> bool:
    return any(closed for _, closed in parts)


_LINE = re.compile(r"^\s*screen\.draw\b\s*(.*)$", re.I | re.S)


def read(line: str) -> tuple[str, str, bool]:
    """(id, svg, stays) of a `screen.draw "id" "<svg...>"` line, however its quotes came out."""
    body = _LINE.match(line)[1]
    a, b = body.find("<"), body.rfind(">")
    svg = body[a:b + 1].replace("\\n", " ").replace('\\"', '"').replace("\\/", "/") if 0 <= a < b else ""
    rest = f"{body[:a]} {body[b + 1:]}" if svg else body
    name = re.search(r"[\w-]{1,24}", re.sub(r"\b(?:id|svg|keep)\b", " ", rest))
    return (name[0] if name else "drawing"), svg, bool(re.search(r"\bkeep\b", rest, re.I))
