"""Echo: read and make documents without opening an app (used by live/pybox.py, in its own process).

read_text: the words of a text, Word, Excel, PowerPoint, PDF or web file. The save_* helpers make
new files from plain rows or from Markdown. Paths arrive already checked (files.resolve)."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

MAX_FILE = 200_000_000
MAX_UNPACKED = 1_500_000_000
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
_TOTAL = ("total", "totals", "sum", "suma", "")


class DocError(Exception):
    pass


def _check_size(p: Path) -> None:
    if p.stat().st_size > MAX_FILE:
        raise DocError(f"{p.name} is too big to read")
    if p.suffix.lower() in (".docx", ".xlsx", ".xlsm", ".pptx", ".zip"):
        try:
            with zipfile.ZipFile(p) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                    raise DocError(f"{p.name} is too big unpacked")
        except zipfile.BadZipFile:
            raise DocError(f"{p.name} is damaged or not really a {p.suffix} file") from None


def plain(p: Path) -> str:
    raw = p.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if b"\0" in raw[:4000]:
        raise DocError(f"{p.name} is not a text file")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


_BREAKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "section", "article", "dt", "dd", "table", "ul"}
_SILENT = {"script", "style", "noscript", "template", "svg", "head"}


def page_text(html: str) -> list[str]:
    """[title, a web page's text without its menus]."""
    low = html[:200_000].lower()
    a = low.find("<title")
    b = low.find("</title", a) if a >= 0 else -1
    title = html_text("<p>" + html[low.find(">", a) + 1:b]) if b > 0 else ""
    text = html_text(html, only=("main", "article"), off=_MENUS)
    if len(text) < 500:
        text = html_text(html, off=_MENUS)
    if len(text) < 300:  # a page that is all one form, or a menu that is never closed
        text = html_text(html)
    text = text[:400_000]
    return [title.strip()[:120], re.sub(r"(?:^[^\d\n.:,]{1,32}\n){16,}", "", re.sub(r"\[\d+\]", "", text), flags=re.M)]  # a menu: "Deutsch", "English"...


_MENUS = {"nav", "footer", "aside", "form", "button", "select", "sup"}


def html_text(src: str, only=(), off=frozenset()) -> str:
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.out, self.skip, self.within = [], 0, 0

        def handle_starttag(self, tag, attrs):
            if tag in only:
                self.within += 1
            if tag in _SILENT or tag in off:
                self.skip += 1
            elif tag in _BREAKS:
                self.out.append("\n")
            elif tag in ("td", "th"):
                self.out.append("\t")

        def handle_endtag(self, tag):
            if tag in _SILENT or tag in off:
                self.skip = max(0, self.skip - 1)
            elif tag in only:
                self.within = max(0, self.within - 1)

        def handle_data(self, d):
            if not self.skip and (self.within or not only):
                self.out.append(re.sub(r"\s+", " ", d))

    h = P()
    h.feed(src)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", "".join(h.out))
    return re.sub(r"\n{2,}", "\n", re.sub(r"[ \t]{2,}", "\t", text)).strip()


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if hasattr(v, "isoformat"):
        return v.isoformat().removesuffix("T00:00:00").replace("T", " ")
    return str(v)


def _sheets(p: Path):
    """[(sheet name, rows of values)]; a formula without a stored result stays a formula."""
    import openpyxl

    vals = openpyxl.load_workbook(p, data_only=True)
    forms = openpyxl.load_workbook(p)
    out = []
    for ws in vals.worksheets:
        f = forms[ws.title]
        rows = [[c.value if c.value is not None else getattr(f[c.coordinate].value, "text", f[c.coordinate].value) for c in r] for r in ws.iter_rows()]
        while rows and not any(v not in (None, "") for v in rows[-1]):
            rows.pop()
        out.append((ws.title, rows))
    return out


def read_text(p: Path) -> str:
    if not p.is_file():
        raise DocError(f"not found: {p.name}")
    _check_size(p)
    kind = p.suffix.lower()
    if kind in (".html", ".htm"):
        return html_text(plain(p))
    if kind == ".docx":
        import docx
        from docx.table import Table

        out = []
        for b in docx.Document(str(p)).iter_inner_content():
            if isinstance(b, Table):
                out += ["\t".join(c.text.replace("\n", " ") for c in r.cells) for r in b.rows]
            elif b.text.strip():
                level = re.match(r"Heading (\d)", (b.style.name if b.style is not None else "") or "")
                out.append(("#" * int(level[1]) + " " if level else "") + b.text)
        return "\n".join(out)
    if kind in (".xlsx", ".xlsm"):
        return "\n".join(f"[sheet {n}]\n" + "\n".join("\t".join(_cell(v) for v in r) for r in rows) for n, rows in _sheets(p))
    if kind == ".pptx":
        import pptx

        out = []
        for i, s in enumerate(pptx.Presentation(str(p)).slides, 1):
            out.append(f"[slide {i}]")
            for sh in s.shapes:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    out.append(sh.text_frame.text)
                elif getattr(sh, "has_table", False) and sh.has_table:
                    out += ["\t".join(c.text for c in r.cells) for r in sh.table.rows]
        return "\n".join(out)
    if kind == ".pdf":
        import logging

        import pypdf

        logging.disable(logging.CRITICAL)
        r = pypdf.PdfReader(str(p))
        if r.is_encrypted and not r.decrypt(""):
            raise DocError(f"{p.name} is locked with a password")
        pages = [(pg.extract_text() or "").strip() for pg in r.pages]
        if not re.search(r"\w{2}", "".join(pages)):
            raise DocError(f"{p.name} holds only pictures of pages, no text: open it and read it from the screen")
        return pages[0] if len(pages) == 1 else "\n".join(f"[page {i}]\n{t}" for i, t in enumerate(pages, 1))
    if kind == ".zip":
        with zipfile.ZipFile(p) as z:
            return "\n".join(i.filename for i in z.infolist()[:500])
    if kind in PICTURES:
        from PIL import Image

        with Image.open(p) as im:
            when = im.getexif().get(306)
            return f"picture {im.width} x {im.height}" + (f", taken {when}" if when else "")
    return plain(p)


def _value(s: str):
    """A CSV cell as a number when it plainly is one (007, +34..., 1-2 stay text)."""
    t = s.strip()
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})", t):
        return int(t)
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})\.\d+", t):
        return float(t)
    return s


def read_rows(p: Path, sheet=None) -> list[list]:
    if not p.is_file():
        raise DocError(f"not found: {p.name}")
    _check_size(p)
    kind = p.suffix.lower()
    if kind in (".xlsx", ".xlsm"):
        sheets = _sheets(p)
        for i, (n, rows) in enumerate(sheets):
            if sheet is None or sheet == i or str(sheet).lower() == n.lower():
                return [[_cell(v) if hasattr(v, "isoformat") else v for v in r] for r in rows]
        raise DocError(f"{p.name} has no sheet {sheet!r}: it has {', '.join(n for n, _ in sheets)}")
    if kind == ".docx":
        import docx

        tables = docx.Document(str(p)).tables
        if not tables:
            raise DocError(f"{p.name} has no table")
        t = tables[sheet if isinstance(sheet, int) and sheet < len(tables) else 0]
        return [[_value(c.text) for c in r.cells] for r in t.rows]
    text = plain(p)
    sep = max(",;\t|", key=text.split("\n", 1)[0].count)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=sep) if any(c.strip() for c in r)]
    comma = sep == ";"  # a European file: 12,50
    return [[_value(c.replace(",", ".") if comma and re.fullmatch(r"\s*-?\d+,\d+\s*", c) else c) for c in r] for r in rows]


# ---------------------------------------------------------------- spreadsheets

# Formulas that only calculate. Others can reach the network or other programs (WEBSERVICE, DDE).
_FORMULA_OFF = re.compile(r"\||\[|HYPERLINK|WEBSERVICE|FILTERXML|RTD|CALL|REGISTER|EXEC|IMPORT|IMAGE|CUBE|SQL|INDIRECT", re.I)


def _put(ws, r: int, c: int, v):
    if isinstance(v, (list, tuple, dict, set)):
        v = ", ".join(map(str, v))
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)[:32000]
        if v[:1] == "=" and (len(v) == 1 or _FORMULA_OFF.search(v)):
            cell = ws.cell(r, c, v)
            cell.data_type = "s"
            return cell
        if re.fullmatch(r"\d{4}-\d\d-\d\d", v):
            import datetime

            try:
                cell = ws.cell(r, c, datetime.date.fromisoformat(v))
                cell.number_format = "yyyy-mm-dd"
                return cell
            except ValueError:
                pass
    return ws.cell(r, c, v)


def as_rows(rows) -> list[list]:
    rows = list(rows)
    if rows and isinstance(rows[0], dict):
        keys = list(dict.fromkeys(k for r in rows for k in r))
        return [keys] + [[r.get(k) for k in keys] for r in rows]
    return [list(r) if isinstance(r, (list, tuple)) else [r] for r in rows]


def _is_total(r) -> bool:
    return not r or str(r[0] if r[0] is not None else "").strip().lower() in _TOTAL


def save_xlsx(p: Path, sheets, charts=()) -> str:
    """sheets: {name: rows} or rows (first row = header). charts: [(kind, sheet name, title)]:
    the first column gives the labels, the number columns the bars."""
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    if not isinstance(sheets, dict):
        sheets = {"Sheet1": sheets}
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    data = {}
    for name, rows in sheets.items():
        rows = as_rows(rows)
        ws = wb.create_sheet(re.sub(r"[\\/*?:\[\]]", " ", str(name))[:31] or "Sheet")
        data[str(name)] = (ws, rows)
        for i, row in enumerate(rows, 1):
            for j, v in enumerate(row, 1):
                c = _put(ws, i, j, v)
                if isinstance(v, float) or (isinstance(v, str) and v.startswith("=") and c.data_type == "f"):
                    c.number_format = "#,##0.00"
        for j in range(1, max(map(len, rows), default=0) + 1):
            shown = [f"{r[j - 1]:,.2f}" if isinstance(r[j - 1], float) else str(r[j - 1]) for r in rows
                     if len(r) >= j and r[j - 1] is not None and not str(r[j - 1]).startswith("=")]
            ws.column_dimensions[get_column_letter(j)].width = min(60, max([9, *(len(s) + 3 for s in shown)]))
        if len(rows) > 1 and all(isinstance(v, str) for v in rows[0]):
            for c in ws[1]:
                c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="3B4A6B")
            ws.freeze_panes = "A2"
        if len(rows) > 2 and rows[-1] and rows[-1][0] and _is_total(rows[-1]):
            for c in ws[len(rows)]:
                c.font = Font(bold=True)
    if not wb.worksheets:
        raise DocError("nothing to save: give rows")
    below: dict[str, int] = {}
    charts = [charts] if isinstance(charts, dict) or (isinstance(charts, (tuple, list)) and charts and isinstance(charts[0], str)) else list(charts or ())
    for ch in charts:
        kind, name, title = (list(ch.values()) if isinstance(ch, dict) else [*ch, "", ""])[:3]
        name = name if name in data else next(iter(data))
        ws, rows = data[name]
        body = [r for r in rows[1:] if not _is_total(r)]
        nums = [j for j in range(2, len(rows[0]) + 1) if body and all(
            isinstance(r[j - 1], (int, float)) or str(r[j - 1]).startswith("=") for r in body if len(r) >= j and r[j - 1] is not None)]
        if not nums:
            raise DocError(f"the sheet {name!r} has no number columns to draw")
        if kind == "pie":
            nums = nums[:1]
        elif len(nums) > 1 and _is_total([rows[0][nums[-1] - 1]]):
            nums = nums[:-1]  # a total beside its parts would dwarf them
        c = {"line": LineChart, "pie": PieChart}.get(str(kind).lower(), BarChart)()
        for j in nums:
            c.add_data(Reference(ws, min_col=j, min_row=1, max_row=1 + len(body)), titles_from_data=True)
        c.set_categories(Reference(ws, min_col=1, min_row=2, max_row=1 + len(body)))
        c.title, c.height, c.width = str(title) or None, 9, 17
        if kind != "pie":
            c.x_axis.delete = c.y_axis.delete = False
            if len(nums) == 1:
                c.legend = None
        ws.add_chart(c, f"{get_column_letter(len(rows[0]) + 2)}{below.get(name, 2)}")
        below[name] = below.get(name, 2) + 20
    wb.save(p)
    return ", ".join(f"sheet {n}: {len(r)} rows" for n, (_, r) in data.items()) + (f", {len(charts)} chart(s)" if charts else "")


def edit_xlsx(p: Path, cells=None, rows=(), sheet=None) -> str:
    """Change cells {"B2": 5, "Sheet2!A1": "x"} and add rows under the last one."""
    import openpyxl
    from openpyxl.utils import column_index_from_string

    wb = openpyxl.load_workbook(p, keep_vba=p.suffix.lower() == ".xlsm")
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[sheet] if isinstance(sheet, int) else wb.active
    for ref, v in (cells or {}).items():
        name, _, at = str(ref).rpartition("!")
        m = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d{1,7})", at)
        if not m:
            raise DocError(f"{ref!r} is not a cell like B2")
        _put(wb[name.strip("'")] if name else ws, int(m[2]), column_index_from_string(m[1].upper()), v)
    rows = as_rows(rows or [])
    last = ws.max_row
    while last and all(c.value is None for c in ws[last]):
        last -= 1
    for i, r in enumerate(rows, last + 1):
        for j, v in enumerate(r, 1):
            _put(ws, i, j, v)
    wb.save(p)
    return f"{len(cells or {})} cell(s) changed, {len(rows)} row(s) added"


# ---------------------------------------------------------------- Markdown -> Word, PowerPoint, PDF

def blocks(md: str) -> list[tuple]:
    """[("h", level, text) | ("p", text) | ("li", text, numbered, depth) | ("table", rows) | ("img", path) | ("br",)]"""
    out: list[tuple] = []
    table: list[list[str]] = []
    para: list[str] = []

    def flush():
        if para:
            # A short line ends where it ends (an address, one fact under the other); a long one was only wrapped.
            out.append(("p", "".join(s + ("" if i == len(para) - 1 else " " if len(s) > 65 else "\n") for i, s in enumerate(para))))
            para.clear()
        if table:
            out.append(("table", [r[:] for r in table]))
            table.clear()

    for ln in str(md).replace("\r", "").split("\n"):
        s = ln.strip()
        if s.startswith("|") and s.count("|") >= 2:
            if para:
                flush()
            if not re.fullmatch(r"[|\s:\-]+", s):
                table.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s.strip("|"))])
            continue
        if table:
            flush()
        if not s:
            flush()
        elif m := re.match(r"(#{1,6})\s+(.*)", s):
            flush()
            out.append(("h", len(m[1]), m[2].strip("# ")))
        elif re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", s):
            flush()
            out.append(("br",))
        elif m := re.fullmatch(r"!\[[^\]]*\]\((.+?)\)", s):
            flush()
            out.append(("img", m[1]))
        elif m := re.match(r"(?:[-*•+]|(\d+)[.)])\s+(.*)", s):
            flush()
            out.append(("li", m[2], bool(m[1]), min(2, (len(ln) - len(ln.lstrip())) // 2)))
        else:
            para.append(s)
    flush()
    return out


def _runs(text: str) -> list[tuple[str, bool, bool]]:
    """**bold** and *italic* parts."""
    out = []
    for part in re.split(r"(\*\*.+?\*\*|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))", text):
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append((part[2:-2], True, False))
        elif len(part) > 2 and part[0] == part[-1] == "*":
            out.append((part[1:-1], False, True))
        elif part:
            out.append((part, False, False))
    return out


def save_docx(p: Path, md: str, picture) -> str:
    """picture: gives the checked full path of a picture named in the text."""
    import docx
    from docx.shared import Cm, Pt, RGBColor

    parts = blocks(md)
    if not parts:
        raise DocError("nothing to save: the text is empty")
    d = docx.Document()
    for s in d.sections:
        s.left_margin = s.right_margin = Cm(2.3)
        s.top_margin = s.bottom_margin = Cm(2)
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "Calibri", Pt(11)
    for i, size in ((1, 20), (2, 15), (3, 12.5)):
        f = d.styles[f"Heading {i}"].font
        f.name, f.size, f.color.rgb = "Calibri", Pt(size), RGBColor(0x26, 0x34, 0x57)
        rf = d.styles[f"Heading {i}"].element.rPr.rFonts
        for k in [k for k in rf.attrib if "Theme" in k]:
            del rf.attrib[k]

    def fill(par, text):
        for t, b, i in _runs(text):
            r = par.add_run(t)
            r.bold, r.italic = b or None, i or None

    for b in parts:
        if b[0] == "h":
            fill(d.add_heading(level=min(b[1], 3)), b[2])
        elif b[0] == "p":
            fill(d.add_paragraph(), b[1])
        elif b[0] == "li":
            fill(d.add_paragraph(style=("List Number" if b[2] else "List Bullet") + (f" {b[3] + 1}" if b[3] else "")), b[1])
        elif b[0] == "br":
            d.add_page_break()
        elif b[0] == "img":
            d.add_picture(str(picture(b[1])), width=Cm(15))
        else:
            w = max(map(len, b[1]))
            t = d.add_table(rows=0, cols=w)
            t.style = "Light Grid Accent 1"
            for k, row in enumerate(b[1]):
                for c, v in zip(t.add_row().cells, row + [""] * (w - len(row))):
                    fill(c.paragraphs[0], v if k or not v or "**" in v else f"**{v}**")
            d.add_paragraph()
    d.save(str(p))
    return f"{len(parts)} parts (headings, paragraphs, lists, tables, pictures)"


_LOOKS = {"light": ("FFFFFF", "1F2A44", "3D4560", "3B6FF0"), "dark": ("12172A", "FFFFFF", "D5DAEA", "7C9BFF"),
          "warm": ("FFF9F2", "4A2B1A", "6B5244", "E2703A"), "green": ("F5FAF6", "163B2A", "3C5A4B", "2E9E6B")}


def paragraphs(p: Path):
    """A Word or PowerPoint file and every paragraph in it, tables and groups included."""
    if p.suffix.lower() == ".docx":
        import docx

        d = docx.Document(str(p))
        return d, list(d.paragraphs) + [q for t in d.tables for r in t.rows for c in r.cells for q in c.paragraphs]
    import pptx

    d = pptx.Presentation(str(p))

    def inside(shapes):
        for sh in shapes:
            if hasattr(sh, "shapes"):
                yield from inside(sh.shapes)
            elif sh.has_text_frame:
                yield from sh.text_frame.paragraphs
            elif getattr(sh, "has_table", False) and sh.has_table:
                yield from (q for r in sh.table.rows for c in r.cells for q in c.text_frame.paragraphs)
    return d, [q for s in d.slides for q in inside(s.shapes)]


def swap(runs, old: str, new: str) -> int:
    """old becomes new, also where it is spread over several runs; every run keeps its look."""
    runs, n = list(runs), 0
    end = len("".join(r.text for r in runs))
    while old and (at := "".join(r.text for r in runs).rfind(old, 0, end)) >= 0:
        n, end, left, put, begin = n + 1, at, len(old), new, 0
        for r in runs:
            text, here = r.text, max(0, at - begin)
            begin += len(text)
            if left and here < len(text):
                gone = min(left, len(text) - here)
                r.text = text[:here] + put + text[here + gone:]
                left, put, at = left - gone, "", at + gone
    return n


def edit_pptx(p: Path, order=None, add=None):
    """order: the numbers of the slides that stay, in the order wanted. add: {number: line or lines} at the end of that
    slide's text. All numbers are those of the file as it is now."""
    import copy

    import pptx

    if p.suffix.lower() != ".pptx":
        raise DocError(f"edit_slides changes .pptx files, not {p.suffix or 'this'}")
    d = pptx.Presentation(str(p))
    slides, ids, did = list(d.slides), list(d.slides._sldIdLst), []
    nums = [int(x) for x in (order or range(1, len(slides) + 1))]
    lines = {int(k): [v] if isinstance(v, str) else list(v) for k, v in (add or {}).items()}
    if bad := [x for x in (*nums, *lines) if not 1 <= x <= len(slides)] or [x for x in nums if nums.count(x) > 1]:
        raise DocError(f"there is no slide {bad[0]}: it has {len(slides)}" if not 1 <= bad[0] <= len(slides) else f"slide {bad[0]} stands twice in order")
    for k, new in lines.items():
        s = slides[k - 1]
        boxes = [sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()
                 and not (sh.is_placeholder and sh.placeholder_format.type.name in ("TITLE", "CENTER_TITLE", "VERTICAL_TITLE", "DATE", "FOOTER", "HEADER", "SLIDE_NUMBER"))]
        if not boxes:
            raise DocError(f"slide {k} has no text under its title to add to")
        body = max(boxes, key=lambda sh: (sh.is_placeholder, len(sh.text_frame.paragraphs), len(sh.text_frame.text)))
        last = [q for q in body.text_frame.paragraphs if q.text.strip()][-1]
        for line in new:
            el = copy.deepcopy(last._p)
            last._p.addnext(el)
            last = next(q for q in body.text_frame.paragraphs if q._p is el)
            for r in last.runs[1:]:
                r._r.getparent().remove(r._r)
            if last.runs:
                last.runs[0].text = str(line)
            else:
                last.text = str(line)
        did.append(f"added to slide {k}: " + "; ".join(map(str, new)))
    if nums != list(range(1, len(slides) + 1)):
        holder = d.slides._sldIdLst
        for el in ids:
            holder.remove(el)
        for x in nums:
            holder.append(ids[x - 1])
        for x, el in enumerate(ids, 1):
            if x not in nums:
                d.part.drop_rel(el.rId)
        did.append(f"slides now in the order {nums} of their old numbers" + (f", {len(slides) - len(nums)} taken out" if len(nums) < len(slides) else ""))
    if not did:
        raise DocError("say what to change: order=[1, 3, 2] or add={2: 'one more line'}")
    return d, "; ".join(did)


def save_pptx(p: Path, md: str, picture, look: str = "light") -> str:
    """One slide per # or ## heading; lists, paragraphs, a table or pictures under it."""
    import pptx
    from PIL import Image
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches, Pt

    slides: list[list] = []
    for b in [x for b in blocks(md) for x in ([("p", s) for s in b[1].split("\n")] if b[0] == "p" else [b])]:
        if b[0] == "br":
            continue
        if b[0] == "h" and b[1] <= 2:
            slides.append([b[2], []])
        elif slides:
            slides[-1][1].append(b)
        else:
            slides.append(["", [b]])
    if not slides:
        raise DocError("nothing to save: write # headings, one for each slide")
    bg, ink, soft, accent = (RGBColor.from_string(x) for x in _LOOKS.get(str(look).lower(), _LOOKS["light"]))
    d = pptx.Presentation()
    d.slide_width, d.slide_height = Inches(13.333), Inches(7.5)

    def put(par, text, size, color, bold=False):
        for t, b, i in _runs(text):
            r = par.add_run()
            r.text = t
            r.font.size, r.font.bold, r.font.italic, r.font.name = Pt(size), b or bold, i, "Calibri"
            r.font.color.rgb = color

    for k, (title, body) in enumerate(slides):
        words = [b for b in body if b[0] in ("p", "li", "h")]
        pics = [b for b in body if b[0] == "img"][:3]
        tables = [b for b in body if b[0] == "table"]
        cover = k == 0 and not tables and len(words) <= 3
        side = bool(pics) and bool(words or cover)  # words left, pictures right
        wide = 6.2 if side else 11.7
        s = d.slides.add_slide(d.slide_layouts[1 if words else 5])
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = bg

        def place(shape, x, y, w, h):
            shape.left, shape.top, shape.width, shape.height = Inches(x), Inches(y), Inches(w), Inches(h)

        place(s.shapes.title, .8, 2.0 if cover else .5, wide if cover else 11.7, 1.9 if cover else 1.0)
        tf = s.shapes.title.text_frame
        tf.word_wrap, tf.vertical_anchor = True, MSO_ANCHOR.BOTTOM if cover else MSO_ANCHOR.MIDDLE
        put(tf.paragraphs[0], title, 44 if cover and len(title) < 40 else 34, ink, True)
        tf.paragraphs[0].alignment = 1
        bar = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(.88), Inches(4.05 if cover else 1.5), Inches(1.3), Inches(.07))
        bar.fill.solid()
        bar.fill.fore_color.rgb = accent
        bar.line.fill.background()
        top = 1.9
        if words:
            room = 2.6 if cover else 1.8 if tables else 5.0
            place(s.placeholders[1], .8, 4.3 if cover else top, wide, room)
            tf = s.placeholders[1].text_frame
            tf.word_wrap = True
            size = 24 if len(words) <= 6 else 20 if len(words) <= 9 else 16
            for i, b in enumerate(words):
                par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                par.level = b[3] if b[0] == "li" else 0
                par.space_after = Pt(10 if len(words) <= 6 else 5)
                if b[0] != "li":  # no bullet
                    pp = par._p.get_or_add_pPr()
                    pp.set("marL", "0")
                    pp.set("indent", "0")
                    pp.append(pp.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}buNone", {}))
                put(par, b[2] if b[0] == "h" else b[1], size, soft, b[0] == "h")
            top += room if tables else 0
        if tables:
            rows = tables[0][1]
            w = max(map(len, rows))
            t = s.shapes.add_table(len(rows), w, Inches(.8), Inches(top), Inches(11.7), Inches(min(.5 * len(rows), 7.2 - top))).table
            for i, r in enumerate(rows):
                for j in range(w):
                    c = t.cell(i, j)
                    c.fill.solid()
                    c.fill.fore_color.rgb = bg if i else accent
                    put(c.text_frame.paragraphs[0], r[j] if j < len(r) else "", 16 if len(rows) < 9 else 12, ink if i else RGBColor(255, 255, 255), not i)
        for i, b in enumerate(pics):
            f, n = picture(b[1]), len(pics)
            with Image.open(f) as im:
                ratio = im.width / im.height
            if side:
                bx, by, bw, bh = 7.4, .9 if cover else 1.9, 5.1, 5.7 if cover else 5.0
                by, bh = by + i * bh / n, bh / n - (.15 if n > 1 else 0)
            else:
                bx, by, bw, bh = .8 + i * 11.7 / n, 1.9, 11.7 / n - (.2 if n > 1 else 0), 5.0
            w = min(bw, bh * ratio)
            s.shapes.add_picture(str(f), Inches(bx + (bw - w) / 2), Inches(by + (bh - w / ratio) / 2), Inches(w), Inches(w / ratio))
    d.save(str(p))
    return f"{len(slides)} slide(s): " + ", ".join(t or "(no title)" for t, _ in slides)[:300]


def html_page(md: str, picture) -> str:
    """The page that Edge prints to a PDF."""
    import base64
    import html

    def line(t):
        return "".join(("<b>" if b else "<i>" if i else "") + html.escape(x) + ("</b>" if b else "</i>" if i else "") for x, b, i in _runs(t))

    out, lst = [], ""
    for b in blocks(md):
        kind = ("ol" if b[2] else "ul") if b[0] == "li" else ""
        if kind != lst:
            out.append((f"</{lst}>" if lst else "") + (f"<{kind}>" if kind else ""))
            lst = kind
        if b[0] == "h":
            out.append(f"<h{min(b[1], 4)}>{line(b[2])}</h{min(b[1], 4)}>")
        elif b[0] in ("p", "li"):
            out.append(f"<{b[0]}>{line(b[1]).replace(chr(10), '<br>')}</{b[0]}>")
        elif b[0] == "br":
            out.append('<div style="break-after:page"></div>')
        elif b[0] == "img":
            f = picture(b[1])
            ext = f.suffix.lower()[1:].replace("jpg", "jpeg")
            out.append(f'<img src="data:image/{ext};base64,{base64.b64encode(f.read_bytes()).decode()}">')
        else:
            out.append("<table>" + "".join("<tr>" + "".join(f"<t{'d' if i else 'h'}>{line(c)}</t{'d' if i else 'h'}>" for c in r) + "</tr>"
                                           for i, r in enumerate(b[1])) + "</table>")
    out.append(f"</{lst}>" if lst else "")
    if not any(out):
        raise DocError("nothing to save: the text is empty")
    return ("<!doctype html><meta charset=utf-8><style>@page{margin:18mm}body{font:11pt/1.5 'Segoe UI',sans-serif;color:#222}"
            "h1,h2,h3{color:#263457;line-height:1.2}h1{font-size:22pt}h2{font-size:15pt}table{border-collapse:collapse;margin:12px 0;width:100%}"
            "th{background:#3b4a6b;color:#fff;text-align:left}td,th{border:1px solid #c9d0e0;padding:6px 10px}tr,img{break-inside:avoid}"
            "img{max-width:100%;max-height:220mm}</style>" + "".join(out))


# ---------------------------------------------------------------- pictures

def picture(src: Path, dst: Path, size=None, rotate=0, gray=False, crop=None, quality=88) -> str:
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if crop:
            im = im.crop(tuple(int(v) for v in crop))
        if rotate:
            im = im.rotate(-float(rotate), expand=True)
        if gray:
            im = im.convert("LA" if "A" in im.mode else "L")
        if isinstance(size, (tuple, list)):
            im = im.resize((int(size[0]), int(size[1])), Image.Resampling.LANCZOS)
        elif size and (k := float(size) / max(im.size)) < 1:
            im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.Resampling.LANCZOS)
        if dst.suffix.lower() in (".jpg", ".jpeg"):
            if "A" in im.mode or im.mode == "P":
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, "white")
                flat.paste(im, mask=im.getchannel("A"))
                im = flat
            im.convert("RGB").save(dst, "JPEG", quality=int(quality))
        else:
            im.save(dst)
        return f"{im.width} x {im.height}"


_COLORS = ["#3b6ff0", "#f08a3b", "#2e9e6b", "#b14ed0", "#d8485f", "#38a3b8", "#8a8f9f", "#c9a227"]


def chart(dst: Path, rows, kind: str = "bar", title: str = "") -> str:
    """A bar, line or pie picture. rows: header, then (label, number, number...)."""
    import math

    from PIL import Image, ImageDraw, ImageFont

    rows = as_rows(rows)
    head, body = rows[0] if rows else [], [r for r in rows[1:] if not _is_total(r)]
    series = [j for j in range(1, len(head)) if body and all(isinstance(r[j], (int, float)) for r in body)]
    if not series:
        raise DocError("a chart needs a header row, then rows with a label and numbers")
    W, H, S = 1200, 700, 2
    im = Image.new("RGB", (W * S, H * S), "white")
    d = ImageDraw.Draw(im)

    def say(x, y, t, n=20, fill="#333", anchor="la", bold=False):
        for f in (("segoeuib.ttf",) if bold else ()) + ("segoeui.ttf", "arial.ttf"):
            try:
                font = ImageFont.truetype(f, n * S)
                break
            except OSError:
                font = ImageFont.load_default(n * S)
        d.text((x * S, y * S), str(t), fill=fill, font=font, anchor=anchor)

    def num(v):
        return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"

    def box(x0, y0, x1, y1, fill, r=0):
        d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], r * S, fill=fill)

    say(50, 28, title, 30, "#1f2a44", bold=True)
    if kind == "pie":
        vals = [max(0, r[series[0]]) for r in body]
        total, a = sum(vals) or 1, -90.0
        for i, v in enumerate(vals):
            e = a + 360 * v / total
            d.pieslice([90 * S, 120 * S, 610 * S, 640 * S], a, e, fill=_COLORS[i % 8], outline="white", width=3 * S)
            mid = math.radians((a + e) / 2)
            if v / total > .05:
                say(350 + 175 * math.cos(mid), 380 + 175 * math.sin(mid), f"{100 * v / total:.0f}%", 20, "white", "mm", True)
            box(700, 150 + 44 * i, 724, 174 + 44 * i, _COLORS[i % 8], 4)
            say(738, 162 + 44 * i, f"{str(body[i][0])[:34]}  {num(v)}", 20, anchor="lm")
            a = e
    else:
        hi = max(0, *(r[j] for j in series for r in body))
        lo = min(0, *(r[j] for j in series for r in body))
        base = 10 ** math.floor(math.log10((hi - lo) or 1))
        step = next(s for s in (base / 5, base / 2, base, base * 2, base * 5) if (hi - lo) / s <= 6)
        hi, lo = math.ceil(hi / step) * step or step, math.floor(lo / step) * step
        x0, x1, y0, y1 = 120, W - 40, H - 90, 130 if len(series) > 1 else 100

        def ypos(v):
            return y0 - (v - lo) / (hi - lo) * (y0 - y1)

        for k in range(round((hi - lo) / step) + 1):
            v = lo + k * step
            d.line([x0 * S, ypos(v) * S, x1 * S, ypos(v) * S], fill="#e3e6ee", width=S)
            say(x0 - 12, ypos(v), num(v), 17, "#667", "rm")
        slot = (x1 - x0) / len(body)
        for i in range(0, len(body), math.ceil(len(body) / 14)):
            say(x0 + slot * (i + .5), y0 + 14, str(body[i][0])[:max(4, int(slot / 10))], 17, "#445", "ma")
        for n, j in enumerate(series):
            if kind == "line":
                pts = [((x0 + slot * (i + .5)) * S, ypos(r[j]) * S) for i, r in enumerate(body)]
                d.line(pts, fill=_COLORS[n % 8], width=4 * S, joint="curve")
                for x, y in pts:
                    d.ellipse([x - 6 * S, y - 6 * S, x + 6 * S, y + 6 * S], fill=_COLORS[n % 8])
                continue
            w = min(90, slot * .72 / len(series))
            for i, r in enumerate(body):
                x = x0 + slot * (i + .5) + (n - (len(series) - 1) / 2) * w - w / 2 + 1
                top, bot = sorted((ypos(r[j]), ypos(0)))
                box(x, top, x + max(1, w - 2), max(bot, top + 1), _COLORS[n % 8], min(5, w / 4))
                if len(body) * len(series) <= 12:
                    say(x + w / 2, top - 6, num(r[j]), 17, "#333", "mb")
        x = x0
        for n, j in enumerate(series if len(series) > 1 else []):
            box(x, 86, x + 18, 104, _COLORS[n % 8], 4)
            say(x + 26, 95, str(head[j])[:24], 18, anchor="lm")
            x += 60 + 10 * min(24, len(str(head[j])))
    im.resize((W, H), Image.Resampling.LANCZOS).save(dst)
    return f"{kind} chart of {len(body)} rows"
