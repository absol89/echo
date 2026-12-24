"""Finds out how an app is put together, without any language model: opens its menus, tabs, trees and "..." windows one
by one, writes down what is there, and leaves with Escape, Cancel or by closing that window. What may be opened is
decided in uimap_rules.py; anything unknown is not pressed. It also tries what an author wrote from documentation and
sets each entry's status.

    python -m freefall.live.uimap_explore --app mspaint --start --passes 2 --minutes 5 --out maps/checked --draft maps/draft/mspaint.json

Touching the mouse or the keyboard stops it at once, and so does any change of the Windows settings it watches.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import re
import time
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from . import uimap
from .uimap import fold, link_steps, mark, public_name, stable_id
from .uimap_rules import El, Where, leaves, may_open

MAX_DEPTH = 4
MAX_ITEMS = 60
_KIND = {"menuitem": "item", "button": "button", "splitbutton": "button", "tabitem": "tab", "checkbox": "checkbox", "radiobutton": "radio",
         "combobox": "list", "edit": "field", "spinner": "field", "slider": "slider", "treeitem": "item", "listitem": "item"}
_PLAIN = frozenset(map(fold, ("OK", "Cancel", "Close", "Apply", "Help", "Yes", "No", "Save", "Back", "Minimize", "Maximize", "Restore", "Aceptar", "Cancelar",
                              "Cerrar", "Aplicar", "Ayuda", "Abbrechen", "Schließen", "Annuler", "Fermer", "Annulla", "Chiudi", "Fechar")))
_FILE_DIALOG_IDS = frozenset({"FileNameControlHost", "FileTypeControlHost", "1148", "1001"})


@dataclasses.dataclass(frozen=True)
class Win:
    id: int
    title: str = ""
    cls: str = ""
    main: bool = False


@dataclasses.dataclass
class View:
    wins: list[Win]
    els: list[El]


class Driver(Protocol):
    """How the explorer reaches an app. The real one is in uimap_windows.py; tests have a made-up one."""

    def guard(self) -> str: ...  # why to stop right now, or ""
    def read(self) -> View: ...  # only this app's own windows
    def act(self, el: El, how: str) -> bool: ...  # expand, collapse, select, invoke
    def close(self, win: Win) -> None: ...
    def escape(self, win: int) -> None: ...
    def changed(self) -> list[str]: ...  # Windows settings that differ from the start
    def wait(self, seconds: float) -> None: ...


class Halt(Exception):
    """Stop now and press nothing more, not even to clean up."""


@dataclasses.dataclass
class Layer:
    """Something that was opened and has to be left again."""

    sid: str
    opener: El
    how: str
    kind: str
    keys: frozenset
    wins: tuple[Win, ...]


class Explorer:
    def __init__(self, driver: Driver, app: str, where: Where, *, private: Iterable[str] = (), max_steps: int = 250, max_seconds: float = 300,
                 dry_run: bool = False, clock=time.monotonic):
        self.d, self.app, self.where = driver, app, where
        self.private = frozenset(fold(p) for p in private)
        self.max_steps, self.max_seconds, self.dry_run, self.clock = max_steps, max_seconds, dry_run, clock
        self.t0 = clock()
        self.log: list[dict] = []
        self.refused: Counter = Counter()
        self.screens: dict[str, dict] = {}
        self.links: list[dict] = []
        self.steps, self.stopped, self.stuck = 0, "", 0
        self.layers: list[Layer] = []
        self._done: set[tuple] = set()

    # ------------------------------------------------------------ one pass

    def run(self) -> dict:
        try:
            self._check()
            v = self.d.read()
            main = next((w for w in v.wins if w.main), None)
            if main is None:
                raise Halt("the app has no window of its own to look at")
            self._screen("main", "main", [e for e in v.els if e.win == main.id], None)
            self._visit("main", [e for e in v.els if e.win == main.id], 0)
        except Halt as e:
            self.stopped = str(e)
        return self.result()

    def result(self) -> dict:
        return {"format": uimap.FORMAT, "app": self.app, "screens": self.screens, "links": self.links, "facts": [], "programs": {}, "recipes": []}

    def report(self) -> dict:
        return {"app": self.app, "dry_run": self.dry_run, "steps": self.steps, "seconds": round(self.clock() - self.t0, 1), "stopped": self.stopped,
                "left_open": [x.sid for x in self.layers], "screens": len(self.screens), "links": len(self.links),
                "refused": dict(self.refused.most_common()), "pressed": self.log}

    def _check(self) -> None:
        if why := self.d.guard():
            raise Halt(why)

    def _spent(self) -> bool:
        if not self.stopped and (self.steps >= self.max_steps or self.clock() - self.t0 >= self.max_seconds):
            self.stopped = "limit reached"
        return bool(self.stopped)

    def _act(self, el: El, how: str, why: str) -> bool:
        self._check()
        self.steps += 1
        ok = self.d.act(el, how)
        self.log.append({"n": self.steps, "how": how, "role": el.role, "name": public_name(el.name, self.private) or "(private name)", "id": stable_id(el.id),
                         "why": why, "ok": ok})
        return ok

    def _settle(self, before: View | None = None) -> View:
        """The screen after a press: read again until it holds still, or the app had its time."""
        self.d.wait(0.25)
        self._check()
        v = self.d.read()
        for _ in range(4):
            self.d.wait(0.2)
            self._check()
            now = self.d.read()
            still = {e.key for e in now.els} == {e.key for e in v.els}
            v = now
            if still and (before is None or {e.key for e in v.els} != {e.key for e in before.els}):
                break
        if diff := self.d.changed():
            raise Halt("a Windows setting changed: " + ", ".join(diff[:5]))
        return v

    def _visit(self, sid: str, els: list[El], depth: int) -> None:
        kind = self.screens[sid]["kind"]
        at = dataclasses.replace(self.where, dialog=kind == "dialog" or (self.where.dialog and kind == "page"))
        todo = []
        for e in els:
            if v := may_open(e, at):
                todo.append((v, e))
            else:
                self.refused[v.why] += 1
        # Menus first and pages last: a page changes what is behind the rest.
        todo.sort(key=lambda x: {"expand": 0, "invoke": 1, "select": 2}[x[0].how])
        first = next((e for e in els if e.selected and any(v.how == "select" and e.role == x.role and e.path == x.path for v, x in todo)), None)
        turned = False
        for v, e in todo:
            tag = (sid, e.role, e.name, e.id)
            if tag in self._done:
                continue
            if self._spent():
                break
            self._done.add(tag)
            if self.dry_run:
                self.log.append({"how": v.how, "role": e.role, "name": public_name(e.name, self.private) or "(private name)", "id": stable_id(e.id), "why": v.why, "dry": True})
                continue
            before, live = self._again(e)
            # Asked again about the control as it is now, not as it was.
            now = may_open(live, at) if live else None
            if not now:
                self.refused["gone or different by now"] += 1
                continue
            turned |= now.how == "select"
            self._open(sid, live, now, before, depth)
        if turned and first is not None:  # back to the tab that was in front
            _, live = self._again(first)
            if live and not live.selected:
                self._act(live, "select", "back to the first tab")
                self._settle()

    def _again(self, e: El) -> tuple[View, El | None]:
        """The control in a fresh read. A menu that closed by itself is opened again on the way."""
        find = lambda v, x: next((y for y in v.els if (y.role, y.name, y.id, y.parent) == (x.role, x.name, x.id, x.parent)), None)  # noqa: E731
        v = self.d.read()
        if (live := find(v, e)) or not self.layers or any(x.kind == "dialog" for x in self.layers):
            return v, live
        for layer in self.layers:
            opener = find(v, layer.opener)
            if opener is None:
                return v, None
            if opener.state != "expanded" and layer.how != "select":
                if not self._act(opener, layer.how, "opened again"):
                    return v, None
                v = self._settle(v)
        return v, find(v, e)

    def _open(self, sid: str, el: El, verdict, before: View, depth: int) -> None:
        if not self._act(el, verdict.how, verdict.why):
            self._link(sid, el, None)
            return
        after = self._settle(before)
        old, old_wins = {e.key for e in before.els}, {w.id for w in before.wins}
        new = [e for e in after.els if e.key not in old]
        wins = tuple(w for w in after.wins if w.id not in old_wins)
        if not new and not wins:
            self._link(sid, el, None)
            return
        kind = self._kind(verdict, new, wins)
        name = public_name(el.name, self.private)
        child = self._id(sid, name or stable_id(el.id) or "unnamed", kind)
        layer = Layer(child, el, verdict.how, kind, frozenset(e.key for e in new), wins)
        self.layers.append(layer)
        if any(e.password for e in new):
            self._leave(layer, new)
            raise Halt("a password field came up")
        if kind == "system":  # the shared Open/Save window: full of the user's names, described once elsewhere
            self.screens.setdefault("file_dialog", {"kind": "system", "mark": [], "items": [], "status": "unverified", "from": "explorer"})
            self._link(sid, el, "file_dialog")
            self._leave(layer, new)
            return
        # The arrow of a button that is one of the user's folders lists the folders beside it, as menu entries.
        users = self.where.private_tabs and el.role == "splitbutton"
        self._screen(child, kind, new, sid, next((w.title for w in wins if w.title), ""), users=users)
        self._link(sid, el, child)
        if depth + 1 < MAX_DEPTH and not users:
            self._visit(child, new, depth + 1)
        if verdict.how == "select":
            self.layers.remove(layer)
        else:
            self._leave(layer, new)

    def _kind(self, verdict, new: list[El], wins: tuple[Win, ...]) -> str:
        if any(e.id in _FILE_DIALOG_IDS for e in new):
            return "system"
        if verdict.how == "select":
            return "page"
        items = sum(e.role == "menuitem" for e in new)
        if verdict.kind == "menu" and not any(leaves(e) for e in new) or items and items >= len(new) / 2:
            return "menu"
        return "dialog" if any(leaves(e) for e in new) or any(w.title for w in wins) else "page"

    def _leave(self, layer: Layer, new: list[El]) -> None:
        """Out again: the menu's own collapse, Cancel or Close by exact name in the window that came up, closing that window,
        Escape. Never OK."""
        def gone(v: View) -> bool:
            left = sum(e.key in layer.keys for e in v.els)
            return left <= len(layer.keys) * 0.2 and not {w.id for w in layer.wins} & {w.id for w in v.wins}

        v = self.d.read()
        for way in ("collapse", "button", "close", "escape", "escape"):
            if gone(v):
                break
            if way == "collapse":
                live = next((e for e in v.els if e.key == layer.opener.key and e.state == "expanded"), None)
                if live is None:
                    continue
                self._act(live, "collapse", "leave")
            elif way == "button":
                # Only in a window that this press opened. In the app's own window such a button can belong to anything
                # that came up just then (an upload) or close the document (Office's File page): there it is Escape.
                exits = [e for e in v.els if e.key in layer.keys and leaves(e) and e.win in {w.id for w in layer.wins if not w.main}]
                if len({e.win for e in exits}) != 1:
                    continue
                self._act(min(exits, key=lambda e: fold(e.name) in map(fold, ("Close", "Cerrar", "Schließen", "Fermer", "Fechar", "Chiudi"))), "invoke", "leave")
            elif way == "close":
                own = [w for w in layer.wins if not w.main and any(x.id == w.id for x in v.wins)]
                if len(own) != 1 or layer.kind == "menu":
                    continue
                self._check()
                self.steps += 1
                self.log.append({"n": self.steps, "how": "close", "name": public_name(own[0].title, self.private), "why": "leave"})
                self.d.close(own[0])
            else:
                self._check()
                self.steps += 1
                self.log.append({"n": self.steps, "how": "escape", "why": "leave"})
                self.d.escape(next((w.id for w in reversed(layer.wins) if any(x.id == w.id for x in v.wins)), layer.opener.win))
            v = self._settle(v)
        if gone(v):
            self.layers.remove(layer)
            return
        self.stuck += 1
        if layer.kind == "dialog" or self.stuck > 3:
            raise Halt(f"could not get out of {layer.sid}")
        self.layers.remove(layer)  # a panel that simply stays: the rest of the app is still there

    # ------------------------------------------------------------ what is written down

    def _id(self, parent: str, name: str, kind: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "_", fold(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name))).strip("_")[:40] or "x"
        slug = f"menu_{slug}" if kind == "menu" else slug
        if slug == "main" or (slug in self.screens and self.screens[slug].get("_parent") != parent):
            slug = f"{parent}_{slug}"[:60]
        return slug

    def _item(self, e: El) -> dict | None:
        kind = "menu" if e.role == "menuitem" and e.parent == "menubar" else _KIND.get(e.role)
        name, ident = public_name(e.name, self.private), stable_id(e.id)
        if not kind or not name or (e.in_document and not self.where.web_ui):
            return None
        if ident and not public_name(ident.replace(".", " "), self.private):
            ident = ""
        out = {"kind": kind, **({"id": ident} if ident else {}), "names": {self.where.lang: name.split("\t")[0]}}
        key = (e.accel or (e.name.split("\t") + [""])[1]).strip().lower().replace(" ", "")
        if key and uimap.KEY.fullmatch(key):
            out["key"] = key
        return out

    def _screen(self, sid: str, kind: str, els: list[El], parent: str | None, title: str = "", users: bool = False) -> None:
        # Rows of lists, trees and the main window's tabs can be the user's; in a dialog they are the app's.
        own = kind == "dialog" or (kind == "page" and self.where.dialog)
        items, seen = [], set()
        for e in els:
            nav = any(p in ("MenuItemsHost", "FooterMenuItemsHost") for p in e.path)
            if e.role in ("treeitem", "listitem") and not own and not nav:
                continue
            if e.role == "tabitem" and not own and not nav and (self.where.private_tabs or not stable_id(e.id)) and fold(e.name) not in self.where.known:
                continue
            if users and not stable_id(e.id) and fold(e.name) not in self.where.known:
                continue
            item = self._item(e)
            tag = item and (item["kind"], item["names"][self.where.lang], item.get("id"))
            if item and tag not in seen and len(items) < MAX_ITEMS:
                seen.add(tag)
                items.append(item)
        telling = [x for x in items if fold(x["names"][self.where.lang]) not in _PLAIN]
        rank = {"menu": 0, "tab": 1, "field": 1, "list": 2, "checkbox": 2, "radio": 2, "slider": 2, "button": 3, "item": 0 if kind == "menu" else 4}
        telling.sort(key=lambda x: (rank[x["kind"]], "id" not in x))
        marks = [{k: v for k, v in x.items() if k != "key"} for x in telling[:5]]
        if name := public_name(title, self.private):
            marks.insert(0, {"kind": "window", "names": {self.where.lang: name}})
        self.screens[sid] = {"kind": kind, "mark": marks, "items": items, "status": "unverified", "from": "explorer", "langs": [self.where.lang],
                             "ok": 1, **({"_parent": parent} if parent else {})}

    def _link(self, sid: str, el: El, to: str | None) -> None:
        item = self._item(el)
        if item is None:
            return
        name = item["names"][self.where.lang]
        link = {"from": sid, "how": [f"{'menu' if item['kind'] == 'menu' or to and self.screens.get(to, {}).get('kind') == 'menu' else item['kind']} {name}"],
                "to": to, "names": {self.where.lang: [name]}, **({"ids": [item["id"]]} if item.get("id") else {}), "risk": "open",
                "ok": int(bool(to)), "bad": int(not to), "status": "unverified", "source": "explorer", "langs": [self.where.lang]}
        if item.get("key"):
            link.update(key=item["key"], key_ok=True)
        self.links.append(link)


# ---------------------------------------------------------------- several passes, and an author's draft

def together(passes: list[dict]) -> dict:
    """The same screens and links seen in several passes, each from a fresh start. Two good passes make one verified."""
    out = copy.deepcopy(passes[0])
    for other in passes[1:]:
        for sid, s in other["screens"].items():
            mine = out["screens"].get(sid)
            if mine is None:
                out["screens"][sid] = copy.deepcopy(s)
            else:
                mine["ok"] = mine.get("ok", 0) + s.get("ok", 0)
                # Only what was there each time can tell this screen from others.
                there = [json.dumps(m, sort_keys=True) for m in s["mark"]]
                mine["mark"] = [m for m in mine["mark"] if json.dumps(m, sort_keys=True) in there] or mine["mark"]
        for link in other["links"]:
            same = next((x for x in out["links"] if (x["from"], x["how"]) == (link["from"], link["how"])), None)
            if same is None:
                out["links"].append(copy.deepcopy(link))
            else:
                same["ok"] += link["ok"]
                same["bad"] += link["bad"]
                same["to"] = same["to"] or link["to"]
    for s in out["screens"].values():
        s.pop("_parent", None)
        s["status"] = "verified" if s.get("ok", 0) >= uimap.TRUST_AFTER and len(s["mark"]) >= 2 else "unverified"
    out["links"] = [x for x in out["links"] if x["to"]]  # pressed without any effect: nothing worth telling
    for link in out["links"]:
        good = link["ok"] >= uimap.TRUST_AFTER and link["ok"] > link["bad"] and out["screens"].get(link["to"], {}).get("status") == "verified"
        link["status"] = "verified" if good else "unverified"
    return out


def _alike(a: uimap.Mark, b: uimap.Mark) -> bool:
    return bool(a.id and a.id == b.id) or bool({n for _, n in a.names} & {n for _, n in b.names})


def confirm(draft: dict, found: dict, *, lang: str, version: str = "", here_: Any = None) -> tuple[dict, dict]:
    """An author's map after the visit to the real app: (the map with its statuses, what happened to its entries).

    verified: opened, twice, and led where it says. seen: its last control is there, but it may not be pressed.
    refuted: that menu or window was read completely and the control is not in it. Anything else stays unverified.
    Names are only compared in the language the app was seen in: `here_` gives the draft with its names as they are here
    (uimap_names.localize). Programs and recipes are not run here."""
    out = uimap.tidy(draft)
    local = here_(out) if here_ else out
    marks_here = {sid: s["mark"] for sid, s in local["screens"].items()}
    same = {"main": "main"} if "main" in out["screens"] else {}  # a draft's screen -> the screen found
    links = found["links"]

    def follow(link: dict, as_here: dict) -> tuple[str, str | None, list[dict], dict | None]:
        here, taken = same[link["from"]], []
        steps = link_steps(as_here)
        for i, step in enumerate(steps):
            hit = next((x for x in links if x["from"] == here and _alike(step, link_steps(x)[0])), None)
            if hit:
                taken.append(hit)
                here = hit["to"]
                continue
            screen = found["screens"].get(here, {})
            item = next((x for x in screen.get("items", []) if _alike(step, mark(x))), None)
            if item and i == len(steps) - 1:
                return "seen", None, taken, item
            named = any(la in ("", lang) for la, _ in step.names) or step.id
            whole = screen.get("status") == "verified" and screen.get("kind") in ("menu", "dialog")
            return ("refuted" if not item and named and whole else "unverified"), None, taken, None
        good = taken and all(x["status"] == "verified" for x in taken)
        return ("verified" if good else "unverified"), here, taken, None

    for _ in range(len(out["links"]) + 1):  # a link from a screen that another link has to find first
        before = dict(same)
        for link, as_here in zip(out["links"], local["links"]):
            if link.get("from") in same and link_steps(link):
                status, to, taken, item = follow(link, as_here)
                link["status"] = status
                last = item or (taken[-1] if taken else {})
                if status in ("verified", "seen"):
                    link["langs"] = [lang]
                    link["ok"], link["bad"] = min((x["ok"] for x in taken), default=0), 0
                    if last.get("key"):  # the app says it itself
                        link["key"], link["key_ok"] = last["key"], True
                        link.pop("keys", None)
                    if status == "verified":
                        link["names"] = {**(link.get("names") or {}), lang: [x["names"][lang][0] for x in taken]}
                        if all(x.get("ids") for x in taken):
                            link["ids"] = [x["ids"][0] for x in taken]
                if to and link.get("to") in out["screens"] and link["to"] not in same:
                    same[link["to"]] = to
        if same == before:
            break
    for sid, screen in out["screens"].items():
        real = found["screens"].get(same.get(sid, ""))
        if not real:
            continue
        good = []
        for m in marks_here[sid]:  # the app's own id and name, with the author's names in other languages
            hit = next((x for x in [*real["mark"], *real["items"]] if _alike(mark(m), mark(x))), None)
            if hit:
                names = m.get("names") if isinstance(m, dict) and isinstance(m.get("names"), dict) else {}
                good.append({**{k: v for k, v in hit.items() if k != "key"}, "names": {**names, **hit["names"]}})
        screen["mark"] = [*good, *(m for m in real["mark"] if not any(_alike(mark(m), mark(g)) for g in good))][:6]
        screen["kind"], screen["langs"], screen["items"] = real["kind"], [lang], real["items"]
        screen["status"] = real["status"]
    back = {v: k for k, v in same.items()}
    for sid, screen in found["screens"].items():
        if sid not in back:
            back[sid] = sid if sid not in out["screens"] else f"{sid}_seen"
            out["screens"][back[sid]] = copy.deepcopy(screen)
    for link in links:
        a, b = back[link["from"]], back[link["to"]]
        if not any(x["from"] == a and x.get("to") == b and x["status"] == "verified" for x in out["links"]):
            out["links"].append({**copy.deepcopy(link), "from": a, "to": b})
    for f in out["facts"]:
        if f.get("check") and (sid := f["check"].get("screen") or f.get("screen")):
            f["status"] = _fact(f["check"], out["screens"].get(sid) or {}, lang)
            f["langs"] = [lang]
    out["seen_version"] = version or out.get("seen_version")
    n = {k: Counter(e["status"] for e in (out[k].values() if isinstance(out[k], dict) else out[k])[: len(draft.get(k) or [])]
                    ) if isinstance(out[k], list) else Counter(out[k][e]["status"] for e in draft.get(k) or {}) for k in ("screens", "links", "facts", "programs", "recipes")}
    return out, {k: dict(v) for k, v in n.items()}


def _fact(check: dict, screen: dict, lang: str) -> str:
    if screen.get("status") != "verified":
        return "unverified"
    see = check.get("see") or []
    names = {fold(x["names"].get(lang)) for x in screen.get("items") or [] if isinstance(x, dict)}
    if set(check) - {"screen", "see"}:
        return "unverified"  # needs more than looking
    return "verified" if all(fold(t) in names for t in ([see] if isinstance(see, str) else see)) else "refuted"


def explore(make_driver, app: str, where: Where, *, passes: int = 2, draft: dict | None = None, here_: Any = None, private: Iterable[str] = (), version: str = "",
            **limits: Any) -> tuple[dict, dict]:
    """(map, report). `make_driver()` gives a driver on a fresh start of the app, once for each pass."""
    maps, reports = [], []
    for _ in range(1 if limits.get("dry_run") else max(1, passes)):
        with make_driver() as driver:
            ex = Explorer(driver, app, where, private=private, **limits)
            maps.append(ex.run())
            reports.append(ex.report())
            if ex.stopped and ex.stopped != "limit reached":
                driver.leave_open = True  # the user is there, or something is not as expected: touch nothing more
        if ex.stopped and ex.stopped != "limit reached":
            break  # something was wrong: no second try by itself
    found = together(maps)
    found["seen_version"] = version
    report: dict[str, Any] = {"passes": reports}
    if draft is not None:
        found, report["draft"] = confirm(draft, found, lang=where.lang, version=version, here_=here_)
    return found, report


def main(argv: list[str] | None = None) -> int:
    from . import uimap_apps
    from .app_maps import canonical_app, private_names
    from .workflows import detect_win_lang

    ap = argparse.ArgumentParser(description="Explore one app and write its map.")
    ap.add_argument("--app", required=True)
    ap.add_argument("--start", action="store_true", help="needed: open a fresh window for each pass and close it afterwards")
    ap.add_argument("--dry-run", action="store_true", help="read the main window and say what would be pressed; press nothing")
    ap.add_argument("--passes", type=int, default=2)
    ap.add_argument("--minutes", type=float, default=5.0, help="for each pass")
    ap.add_argument("--steps", type=int, default=250, help="for each pass")
    ap.add_argument("--draft", type=Path, help="an author's map to confirm or refute")
    ap.add_argument("--out", type=Path, required=True, help="folder for the map and the report")
    a = ap.parse_args(argv)

    profile, key = uimap_apps.app(a.app), canonical_app(a.app)
    lang = uimap.lang_of(detect_win_lang())
    if profile.exe in uimap_apps.REFUSED:
        ap.error(f"{key} is never explored: it holds the user's private life or runs commands")
    if not profile.start:
        ap.error(f"it is not known how to open a fresh window of {key} that holds nothing of the user's: add it to uimap_apps first")
    if not a.start:
        ap.error("use --start: a window that is already open is the user's own")
    draft = uimap.load(a.draft) if a.draft else None
    if a.draft and draft is None:
        ap.error(f"{a.draft} cannot be used: check it with python -m freefall.live.uimap")
    from .uimap_names import localize, reader
    from .uimap_windows import Snapshot, WindowsDriver, app_version

    where = Where(lang=lang, web_ui=profile.web_ui, private_tabs=profile.private_tabs, known=uimap_apps.known(profile), nav_only=profile.nav_only)
    private, before = private_names(), Snapshot.take(profile)
    found, report = explore(lambda: WindowsDriver(profile, start=a.start), key, where, passes=a.passes, draft=draft, private=private,
                            here_=lambda m: localize(m, lang, reader(m, WindowsDriver.last_exe)), max_steps=a.steps, max_seconds=a.minutes * 60, dry_run=a.dry_run)
    found["seen_version"] = app_version(profile) or found.get("seen_version") or ""
    time.sleep(1.0)  # an app writes its settings when it closes
    report["settings_changed"], report["settings_unreadable"] = before.compare(Snapshot.take(profile))
    err, _ = uimap.problems(found, private=private)
    report["map_errors"] = err
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"{key}.report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    if not err and not a.dry_run:
        (a.out / f"{key}.json").write_text(json.dumps(found, indent=1, ensure_ascii=False), encoding="utf-8")
    for r in report["passes"]:
        print(f"{key}: {r['steps']} presses in {r['seconds']} s, {r['screens']} screens, {r['links']} links" + (f"; STOPPED: {r['stopped']}" if r["stopped"] else "")
              + (f"; left open: {', '.join(r['left_open'])}" if r["left_open"] else ""))
        if a.dry_run:
            for p in r["pressed"]:
                print(f"  would {p['how']} {p['role']} {p['name']!r} ({p['why']})")
            for why, n in r["refused"].items():
                print(f"  not pressed: {n} x {why}")
    if draft:
        print("draft:", json.dumps(report["draft"]))
    print("settings that changed:", ", ".join(report["settings_changed"]) or "none", "| could not be read:", len(report["settings_unreadable"]))
    for e in err:
        print("  map not written:", e)
    return 1 if err or any(r["stopped"] not in ("", "limit reached") for r in report["passes"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
