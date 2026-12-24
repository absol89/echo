"""Recipes that Echo finished on this PC, in ~/.freefall/maps_tried.json. The shipped maps stay as they are.

Only a short hash of each recipe is kept, with how often it worked: no request, no name, nothing from the screen. A
recipe that is changed by its author has another hash, and starts again as not tried.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

FILE = Path.home() / ".freefall" / "maps_tried.json"


def key(recipe: dict) -> str:
    said = [recipe.get("goal"), recipe.get("needs"), [[s.get("do"), s.get("check")] for s in recipe.get("steps") or []]]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()[:16]


def read(path: Path = FILE) -> dict[str, dict[str, dict]]:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return {a: {k: v for k, v in r.items() if isinstance(v, dict)} for a, r in got.items() if isinstance(r, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def note(app: str, recipe: dict, lang: str, *, path: Path = FILE) -> None:
    """Echo finished a task it was given this recipe for."""
    got = read(path)
    e = got.setdefault(app, {}).setdefault(key(recipe), {"ok": 0, "langs": []})
    e["ok"] = int(e.get("ok") or 0) + 1
    e["langs"] = sorted({*(x for x in e.get("langs") or [] if isinstance(x, str)), lang})
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(got, indent=1), encoding="utf-8")
    os.replace(part, path)


def apply(app_map: dict | None, app: str, tried: dict) -> dict | None:
    """The map with the recipes that worked here marked as such. A refuted one stays refuted."""
    here = tried.get(app) if app_map else None
    if not here or not any(key(r) in here for r in app_map["recipes"]):
        return app_map
    out = {**app_map, "recipes": copy.deepcopy(app_map["recipes"])}
    for r in out["recipes"]:
        if (e := here.get(key(r))) and int(e.get("ok") or 0) >= 1 and r.get("status") != "refuted":
            r["status"], r["langs"], r["from"] = "verified", sorted({*(r.get("langs") or []), *(e.get("langs") or [])}), "use"
    return out
