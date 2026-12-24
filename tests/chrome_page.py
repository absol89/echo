"""A page in a headless Chrome of its own, listed the way Echo's Windows client lists it, for tests that ask for it
(ECHO_CHROME_TESTS=1). No window, no network, its own profile; ended by its own process id."""

import base64
import json
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
ROLES = {"textbox": "field", "searchbox": "field", "Date": "field", "DateTime": "field", "InputTime": "field", "button": "button", "link": "link", "StaticText": "text",
         "heading": "text", "gridcell": "cell", "cell": "cell", "option": "row", "listitem": "row", "menuitem": "menuitem", "MenuListOption": "row", "ListBoxOption": "row",
         "combobox": "combobox", "ComboBoxSelect": "combobox", "ComboBoxMenuButton": "combobox", "TextFieldWithComboBox": "combobox", "checkbox": "checkbox", "switch": "button",
         "radio": "radio", "slider": "slider", "spinbutton": "slider", "image": "image", "img": "image", "LabelText": "text", "tab": "tab"}


class Page:
    marks = True  # False: a client from before `marks`

    def __init__(self, html: str, height: int = 0):
        """`height`: of the window; what lies below it is not listed, as in Echo's client."""
        self.high = height
        self.dir = Path(tempfile.mkdtemp(prefix="echo-chrome-"))
        (self.dir / "page.html").write_text("<!DOCTYPE html><meta charset=utf-8><body>" + html, encoding="utf-8")
        self.proc = subprocess.Popen([CHROME, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir / 'profile'}", "--no-first-run", "--disable-gpu",
                                      "--host-resolver-rules=MAP * ~NOTFOUND", "--window-size=1000,800", "--lang=en-US", (self.dir / "page.html").as_uri()],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self._open()
        except BaseException:
            self.proc.kill()
            raise

    def _open(self):
        port, until, at = self.dir / "profile" / "DevToolsActivePort", time.monotonic() + 20, ""
        while not at:
            assert time.monotonic() < until, "Chrome did not start"
            time.sleep(0.05)
            try:
                at = (port.read_text().split() or [""])[0]
            except OSError:  # not there yet, or being written
                pass
        while not (pages := [t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{at}/json")) if t["type"] == "page" and t["url"].startswith("file")]):
            assert time.monotonic() < until
            time.sleep(0.05)
        self.ws, self.n, self.sent = connect(pages[0]["webSocketDebuggerUrl"], max_size=None), 0, []
        self.call("Accessibility.enable")
        self.call("DOM.enable")
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        if self.high:
            self.call("Emulation.setDeviceMetricsOverride", width=1000, height=self.high, deviceScaleFactor=1, mobile=False)
        while self.js("document.readyState") != "complete":
            time.sleep(0.02)

    def close(self):
        self.ws.close()
        self.proc.kill()
        self.proc.wait(10)
        shutil.rmtree(self.dir, ignore_errors=True)

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            got = json.loads(self.ws.recv(timeout=20))
            if got.get("id") == self.n:
                return got.get("result", {})

    def js(self, code):
        return self.call("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True).get("result", {}).get("value")

    def table(self) -> list[dict]:
        self.call("DOM.getDocument", depth=0)
        out = []
        self.nodes = {}
        for n in self.call("Accessibility.getFullAXTree").get("nodes", []):
            kind = ROLES.get((n.get("role") or {}).get("value"))
            if n.get("ignored") or not kind or "backendDOMNodeId" not in n:
                continue
            props = {p["name"]: p["value"].get("value") for p in n.get("properties", [])}
            box = self.call("DOM.getBoxModel", backendNodeId=n["backendDOMNodeId"]).get("model")
            if box is None:  # a piece of text has its parent's place
                box = self.call("DOM.getContentQuads", backendNodeId=n["backendDOMNodeId"]).get("quads")
                q = box[0] if box else None
            else:
                q = box["border"]
            if not q or q[2] - q[0] <= 0 or q[5] - q[1] <= 0 or q[1] > 780:
                continue
            if self.high:
                q = [*q[:1], max(0, q[1]), *q[2:5], min(self.high, q[5])]
                if q[5] - q[1] < 1:
                    continue
            c = {"role": kind, "title": (n.get("name") or {}).get("value") or None, "x": round(q[0]), "y": round(q[1]), "w": round(q[2] - q[0]), "h": round(q[5] - q[1])}
            if kind in ("field", "combobox", "slider"):
                c["value"] = str((n.get("value") or {}).get("value", ""))
            if kind in ("checkbox",) or (n.get("role") or {}).get("value") == "switch":
                c["value"] = {"true": "on", "mixed": "partly on"}.get(str(props.get("checked")).lower(), "off")
            if props.get("disabled"):
                c["enabled"] = False
            if kind in ("field", "combobox", "slider"):
                about = self.call("DOM.describeNode", backendNodeId=n["backendDOMNodeId"]).get("node", {})
                attrs = dict(zip(about.get("attributes", [])[::2], about.get("attributes", [])[1::2]))
                c["id"] = attrs.get("id")
                # The marks the client gives (uia.rs, field_marks).
                marks = [w for w, on in (("suggests", kind == "combobox" and about.get("nodeName") == "INPUT" or re.search("autocomplete|typeahead|combobox|suggest", attrs.get("class", ""))),
                                         ("invalid", str(props.get("invalid", "false")) == "true")) if on]
                if marks and self.marks:
                    c["marks"] = " ".join(marks)
                if attrs.get("placeholder") and attrs["placeholder"] != c["title"]:
                    c["label"] = attrs["placeholder"]
            self.nodes[(c["role"], c["x"], c["y"], c["w"], c["h"])] = n["backendDOMNodeId"]
            out.append(c)
        return out

    def click(self, x, y):
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="none" if kind == "mouseMoved" else "left", clickCount=1)

    def fill(self, fields):
        """What the Windows client does: the value is set without keys, a field that takes none gets the keyboard."""
        out = []
        for name, text, *more in fields:
            table = self.table()
            words = lambda s: " ".join(re.findall(r"\w+", str(s or "").lower()))  # noqa: E731
            if len(more) > 1:
                hit = next((c for c in table if c["role"] in ("field", "combobox", "slider") and abs(c["x"] + c["w"] // 2 - more[1][0]) <= 2 and abs(c["y"] + c["h"] // 2 - more[1][1]) <= 2), None)
            else:
                hit = next((c for c in table if c["role"] in ("field", "combobox", "slider", "checkbox") and words(name) in (words(c["title"]), words(c.get("label")))), None)
            if hit is None:
                out.append((name, "missing", ""))
                continue
            node = self.call("DOM.resolveNode", backendNodeId=self.nodes[(hit["role"], hit["x"], hit["y"], hit["w"], hit["h"])])["object"]["objectId"]
            said = self.call("Runtime.callFunctionOn", objectId=node, returnByValue=True, arguments=[{"value": text}], functionDeclaration="""function(t) {
                const fire = k => this.dispatchEvent(new Event(k, {bubbles: true}));
                if (this.type === 'checkbox') { const w = !['', 'no', 'off'].includes(t); if (this.checked === w) return 'same'; this.click(); return 'value'; }
                if (this.tagName === 'SELECT') {
                    const o = [...this.options], i = o.findIndex(e => e.text.trim().toLowerCase() === t.toLowerCase());
                    if (i < 0) return 'options: ' + o.map(e => e.text.trim()).join(' | ');
                    if (this.selectedIndex === i) return 'same';
                    this.selectedIndex = i; fire('input'); fire('change'); return 'value';
                }
                if (this.value === t) return 'same';
                if (this.readOnly || !('value' in this)) { this.focus(); return 'focus'; }
                this.focus(); this.value = t; fire('input'); fire('change');  // UI Automation gives it the keyboard too
                if (this.value === t) return 'value';
                this.focus(); return 'focus';
            }""")["result"].get("value", "refused")
            how, _, entries = said.partition(": ")
            out.append((name, how, entries or hit["role"]))
        return out

    def run(self, line: str, refs: dict):
        self.sent.append(line)
        if m := re.fullmatch(r"click @(t\d+)", line):
            self.click(refs[m[1]].x, refs[m[1]].y)
        elif m := re.fullmatch(r'type "(.*)"', line):
            self.call("Input.insertText", text=m[1])
        elif m := re.fullmatch(r"scroll @(t\d+) (-?\d+) (-?\d+)", line):
            self.call("Input.dispatchMouseEvent", type="mouseWheel", x=refs[m[1]].x, y=refs[m[1]].y, deltaX=int(m[2]), deltaY=int(m[3]))
            time.sleep(0.1)
        elif m := re.fullmatch(r'click @"(.*)"', line):
            c = next(c for c in self.table() if m[1] in (c["title"], c.get("label")) and c["role"] != "text")
            self.click(c["x"] + c["w"] // 2, c["y"] + c["h"] // 2)
        elif line == "press ctrl+a":
            self.js("document.activeElement.select && document.activeElement.select()")

    def picture(self, path):
        Path(path).write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))

    def jpeg(self) -> bytes:
        return base64.b64decode(self.call("Page.captureScreenshot", format="jpeg", quality=80)["data"])
