"""Echo: dates, suggestions and small controls on real pages in a headless Chrome (chrome_page.py). Only with
ECHO_CHROME_TESTS=1: it starts a browser for each page."""

import asyncio
import os
from types import SimpleNamespace

import pytest

if os.environ.get("ECHO_CHROME_TESTS") != "1":
    pytest.skip("starts a headless Chrome: ECHO_CHROME_TESTS=1", allow_module_level=True)

from chrome_page import Page
from test_echo_long import _agent

CAL = """<style>table td{width:28px;height:24px;text-align:center} .cal{position:absolute;border:1px solid;background:#fff;padding:4px} .g{color:#bbb}</style>
<script>
function cal(input, o) {
  // o: monday, gray, icons, right, lists, lang, order, weeks, min, full, start, linkdays, confirm, zoom
  let at = new Date(o.start || '2026-12-01T12:00'), box = null, mode = 'days';
  const L = o.lang || 'en-US', p = n => String(n).padStart(2, '0');
  const put = d => { input.value = (o.order || 'mdy').split('').map(k => k === 'y' ? d.getFullYear() : p(k === 'm' ? d.getMonth() + 1 : d.getDate())).join(o.sep || '/'); box.remove(); box = null; };
  const go = n => { const t = new Date(at.getFullYear(), at.getMonth() + n, 1, 12); if (o.min && t < new Date(o.min)) return; at = t; draw(); };
  function draw() {
    if (!box) { box = document.createElement('div'); box.className = 'cal'; box.onmousedown = e => { if (e.target.tagName !== 'SELECT') e.preventDefault(); };
      const r = input.getBoundingClientRect(); box.style.left = r.left + 'px'; box.style.top = r.bottom + 4 + 'px'; document.body.append(box); }
    box.innerHTML = '';
    const head = document.createElement('div'); head.style.cssText = 'display:flex;gap:6px;width:' + (o.weeks ? 260 : 230) + 'px'; box.append(head);
    const arrow = (t, n) => { const b = document.createElement(o.icons ? 'button' : 'a'); if (o.icons) b.innerHTML = '<svg width=14 height=14 aria-hidden=true><path d="M2 2L10 7L2 12"/></svg>'; else { b.href = '#'; b.title = t; b.textContent = t; }
      b.onclick = e => { e.preventDefault(); go(n); }; return b; };
    const title = document.createElement(o.zoom ? 'button' : 'div'); title.style.flex = 1;
    const mon = at.toLocaleDateString(L, {month: 'long'});
    if (o.lists) {
      const m = document.createElement('select'), y = document.createElement('select');
      for (let i = 0; i < 12; i++) m.add(new Option(new Date(2020, i, 1).toLocaleDateString(L, {month: 'short'}), i, false, i === at.getMonth()));
      for (let i = 1940; i <= 2030; i++) y.add(new Option(i, i, false, i === at.getFullYear()));
      m.onchange = () => { at = new Date(at.getFullYear(), +m.value, 1, 12); draw(); }; y.onchange = () => { at = new Date(+y.value, at.getMonth(), 1, 12); draw(); };
      title.append(m, y);
    } else if (mode === 'months') title.textContent = at.getFullYear();
    else if (mode === 'years') title.textContent = 'Years';
    else if (o.full || o.zoom) title.textContent = at.toLocaleDateString(L, {month: 'long', year: 'numeric'});
    else title.innerHTML = '<span>' + mon + '</span>&nbsp;<span>' + at.getFullYear() + '</span>';
    const step = mode === 'years' ? 144 : mode === 'months' ? 12 : 1;
    if (o.right) head.append(title, arrow(o.names ? o.names[0] : 'Prev', -step), arrow(o.names ? o.names[1] : 'Next', step));
    else head.append(arrow(o.names ? o.names[0] : 'Prev', -step), title, arrow(o.names ? o.names[1] : 'Next', step));
    if (o.zoom) title.onclick = () => { mode = mode === 'days' ? 'months' : 'years'; draw(); };
    if (mode !== 'days') {
      const g = document.createElement('div'); g.style.width = '230px'; box.append(g);
      const first = Math.floor(at.getFullYear() / 12) * 12;
      for (let i = 0; i < 12; i++) { const b = document.createElement('button'); b.style.width = '70px'; b.textContent = mode === 'months' ? new Date(2020, i, 1).toLocaleDateString(L, {month: 'short'}) : first + i;
        b.onclick = () => { at = mode === 'months' ? new Date(at.getFullYear(), i, 1, 12) : new Date(first + i, at.getMonth(), 1, 12); mode = mode === 'years' ? 'months' : 'days'; draw(); }; g.append(b); }
      return;
    }
    const t = document.createElement('table'); box.append(t);
    const lead = (at.getDay() - 0 + 7 - (o.monday ? 1 : 0)) % 7, first = new Date(at.getFullYear(), at.getMonth(), 1 - ((new Date(at.getFullYear(), at.getMonth(), 1).getDay() + 7 - (o.monday ? 1 : 0)) % 7), 12);
    const h = t.insertRow(); if (o.weeks) h.insertCell().textContent = 'W'; for (let i = 0; i < 7; i++) h.insertCell().textContent = new Date(2024, 0, 7 + i + (o.monday ? 1 : 0)).toLocaleDateString(L, {weekday: 'narrow'});
    for (let w = 0; w < 6; w++) { const r = t.insertRow(); if (o.weeks) r.insertCell().textContent = 48 - 20 + w; for (let i = 0; i < 7; i++) {
      const d = new Date(first); d.setDate(first.getDate() + w * 7 + i); const c = r.insertCell(), other = d.getMonth() !== at.getMonth();
      if (other && !o.gray) continue;
      const a = document.createElement(o.linkdays === false ? 'span' : o.icons ? 'button' : 'a'); if (a.tagName === 'A') a.href = '#'; a.textContent = d.getDate(); if (other) a.className = 'g'; c.append(a);
      a.onclick = e => { e.preventDefault(); if (o.confirm) { at = d; const ok = [...box.querySelectorAll('button')].find(b => b.textContent === 'Apply'); ok.onclick = () => put(d); } else put(d); };
    } }
    if (o.confirm) { const b = document.createElement('button'); b.textContent = 'Apply'; box.append(b); }
  }
  input.addEventListener(o.on || 'focus', () => { if (!box) draw(); });
}
</script>"""


def field(options, attrs="readonly", label="<div style='margin-top:40px'>Departure Date</div>"):
    return CAL + f"<p>Leave on 10/29/2016, or 29 October 2016.</p>{label}<input id=datepicker {attrs}><br><button>Search</button><script>cal(document.getElementById('datepicker'), {options})</script>"


@pytest.fixture
def on():
    pages = []

    def start(html, height=0):
        pages.append(Page(html, height))
        return pages[-1]

    yield start
    for p in pages:
        p.close()


def fill(page, line):
    refs = {}
    frame = SimpleNamespace(seq=1, meta={}, width=1000, height=page.high or 800)

    async def ax_fill(fields):
        return page.fill(fields)

    async def ax_query():
        return page.table()

    async def run(lines):
        for ln in lines:
            page.run(ln, refs)
        return {"ok": True, "done": list(lines)}

    async def quiet():
        return None

    a = _agent(s=SimpleNamespace(state={"front_program": "chrome"}, ax_fill=ax_fill, ring=SimpleNamespace(newest=lambda: frame, seq=1)), steer_notes=[], job_id=1,
               resolver=SimpleNamespace(ax_query=ax_query, grounder=None, last_cands=[], elements=None))
    a.wait_voice, a._run_plan_lines = quiet, run

    def ref(hit, target=""):
        refs[f"t{len(refs) + 1}"] = hit
        return f"t{len(refs)}"

    a._ref = ref
    return asyncio.run(a._fill(line))


def value(page, id="datepicker"):
    return page.js(f"document.getElementById('{id}').value")


@pytest.mark.parametrize("options, given, holds", [
    ("{start: '2016-12-01T12:00'}", "2016-10-29", "10/29/2016"),
    ("{start: '2016-12-01T12:00'}", "10/29/2016", "10/29/2016"),
    ("{start: '2016-08-01T12:00', gray: 1, monday: 1, icons: 1, full: 1}", "2016-10-29", "10/29/2016"),
    ("{start: '2016-08-01T12:00', gray: 1, icons: 1, full: 1, right: 1}", "2016-10-31", "10/31/2016"),
    ("{start: '2016-12-01T12:00', gray: 1, monday: 1, weeks: 1, lang: 'es-ES', order: 'dmy', names: ['Mes anterior', 'Mes siguiente'], full: 1}", "2016-10-29", "29/10/2016"),
    ("{start: '2016-12-01T12:00', gray: 1, monday: 1, lang: 'de-DE', order: 'dmy', sep: '.', names: ['Zurück', 'Weiter']}", "2017-01-30", "30.01.2017"),
    ("{lists: 1, start: '2026-12-01T12:00'}", "1994-03-07", "03/07/1994"),
    ("{zoom: 1, gray: 1, start: '2026-12-01T12:00', icons: 1}", "1994-03-07", "03/07/1994"),
    ("{on: 'click', confirm: 1, start: '2026-12-01T12:00', full: 1}", "2027-02-01", "02/01/2027"),
    ("{gray: 1, start: '2016-10-01T12:00', full: 1, names: ['«', '»'], lang: 'ja-JP', order: 'ymd'}", "2016-09-01", "2016/09/01"),
])
def test_a_date_is_picked_in_the_calendar_its_field_opens(on, options, given, holds):
    page = on(field(options))
    out = fill(page, f'fill "datepicker" "{given}"')
    assert value(page) == holds, (out, page.sent)
    assert not out.get("replan") and holds in out["done"][0]
    assert not any(ln.startswith("type") for ln in page.sent)


def test_a_button_in_the_place_of_a_field_opens_the_calendar(on):
    """Its words are the date it holds: there is no field at all."""
    page = on(CAL + "<button id=b>Check-in date</button><script>const b = document.getElementById('b'); Object.defineProperty(b, 'value', {set(v) { this.textContent = v; }}); "
              "cal(b, {start: '2016-12-01T12:00', full: 1, on: 'click'})</script>")
    assert not fill(page, 'fill "Check-in date" "2016-10-29"').get("replan") and page.js("b.textContent") == "10/29/2016"


def test_the_words_above_a_nameless_field_name_it_too(on):
    page = on(field("{start: '2016-10-01T12:00'}"))
    assert not fill(page, 'fill "Departure Date" "2016-10-29"').get("replan") and value(page) == "10/29/2016"


def test_a_calendar_that_does_not_go_so_far_is_said_with_what_the_field_holds(on):
    page = on(field("{start: '2016-12-01T12:00', min: '2016-10-01'}"))
    out = fill(page, 'fill "datepicker" "2016-08-03"')
    assert out["replan"] and '"datepicker" is still empty: its calendar shows 2016-10' in out["done"][0], out


def test_a_read_only_field_without_a_calendar_is_not_ok(on):
    page = on("<label>Code <input id=datepicker readonly></label>")
    out = fill(page, 'fill "Code" "AB12"')
    assert out["replan"] and "NOT set" in out["done"][0] and "is still empty" in out["done"][0] and "takes no typing" in out["done"][0], out
    out = fill(page, 'fill "Code" "2016-10-29"')
    assert out["replan"] and "is still empty" in out["done"][0]


@pytest.mark.parametrize("attrs, script, holds", [
    ("placeholder='dd/mm/yyyy'", "", "29/10/2016"),
    ("placeholder='MM-DD-YYYY'", "", "10-29-2016"),
    ("value='22.12.2026'", "", "29.10.2016"),
    ("", "this.value = new Date(this.value + 'T12:00').toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'})", "29 Oct 2016"),
])
def test_a_text_field_gets_the_date_as_it_asks_for_it_and_may_write_it_its_own_way(on, attrs, script, holds):
    page = on(f"<label>Day <input id=datepicker {attrs} onchange=\"if (/^\\d{{4}}-/.test(this.value)) {{ {script} }}\"></label>")
    out = fill(page, 'fill "Day" "2016-10-29"')
    assert value(page) == holds and not out.get("replan"), out
    assert holds in out["done"][0]


SUGGEST = """<style>ul{position:absolute;margin:0;padding:0;background:#fff;border:1px solid;list-style:none;width:220px} input{width:216px;display:block;margin:30px 0 0}</style>
<input id=from placeholder="From:"><input id=to placeholder="To:"><button style="margin-top:150px">Search</button><script>
const all = ['Healy Lake, AK (HKB)', 'Decatur, IL (DEC)', 'Rome, GA (RMG)', 'Rome, NY (RME)', 'Paris, TX (PRX)'];
for (const i of document.querySelectorAll('input')) { let ul; i.addEventListener('input', () => { clearTimeout(i.t); ul && ul.remove(); i.t = setTimeout(() => {
  if (window.shared && window.shared !== ul) window.shared.remove();
  const got = all.filter(x => x.toLowerCase().includes(i.value.toLowerCase())); if (!i.value || !got.length) return;
  ul = document.createElement('ul'); if (window.one) window.shared = ul; const r = i.getBoundingClientRect(); ul.style.left = r.left + 'px'; ul.style.top = r.bottom + 'px';
  for (const x of got) { const li = document.createElement('li'); li.textContent = x; li.onclick = () => { i.value = x; i.dataset.chosen = 1; ul.remove(); }; ul.append(li); } document.body.append(ul); }, 300); }); }
</script>"""


@pytest.mark.parametrize("one", ["", "<script>window.one = 1</script>"])
def test_the_entry_of_a_suggestion_list_is_chosen_not_only_typed(on, one):
    page = on(SUGGEST + one)
    out = fill(page, 'fill "From:" "HKB" "To:" "Decatur, IL"')
    assert (value(page, "from"), value(page, "to")) == ("Healy Lake, AK (HKB)", "Decatur, IL (DEC)"), (out, page.sent)
    assert not out.get("replan") and "Healy Lake, AK (HKB)" in out["done"][0]


def test_two_entries_that_fit_are_told_and_the_whole_words_choose_one(on):
    page = on(SUGGEST)
    out = fill(page, 'fill "From:" "Rome"')
    assert out["replan"] and "Rome, GA (RMG) | Rome, NY (RME)" in out["replan_note"]
    assert not fill(page, 'fill "From:" "Rome, NY (RME)"').get("replan") and value(page, "from") == "Rome, NY (RME)"
    assert page.js("document.getElementById('from').dataset.chosen") == "1"


def test_a_table_row_with_the_same_words_is_no_suggestion(on):
    page = on("<label>Name <input id=n oninput=\"document.getElementById('hello').textContent = 'Hello ' + this.value\"></label><p id=hello></p>"
              "<table><tr><td>Ana Ruiz<td>1</table>")
    out = fill(page, 'fill "Name" "Ana"')
    assert not out.get("replan") and value(page, "n") == "Ana" and not page.sent, page.sent


def test_a_slow_switch_is_not_turned_back_and_a_dead_one_is_told(on):
    page = on("<label><input type=checkbox id=a onclick=\"event.preventDefault(); setTimeout(() => this.checked = !this.checked, 350)\">News</label>"
              "<label><input type=checkbox id=b onclick=\"event.preventDefault()\">Night</label>")
    out = fill(page, 'fill "News" "yes" "Night" "yes"')
    assert page.js("document.getElementById('a').checked") is True
    assert out["replan"] and '"Night" is still off' in out["done"][0] and "News = " in out["done"][0]


def test_a_number_the_page_changes_is_told(on):
    page = on("<label>Guests <input id=g onchange=\"if (+this.value > 4) setTimeout(() => this.value = 4, 0)\"></label><label>Price <input id=p onchange=\"setTimeout(() => this.value = '1,000.00', 0)\"></label>")
    out = fill(page, 'fill "Guests" "5" "Price" "1000"')
    assert out["replan"] and '"Guests" holds "4"' in out["done"][0] and '"Price" holds' not in out["done"][0], out


# ------------------------------------------------------------------ a calendar that is cut off, lists that close at once

# What the usual widgets do: the list comes 0.3 s after the last letter, it closes when the field loses the keyboard, and
# only an entry chosen from it counts; the button outlines in red what does not.
STRICT = """<style>ul{position:absolute;margin:0;padding:0;background:#fff;border:1px solid;list-style:none;width:220px} input{width:216px;display:block;margin:14px 0 0;border:1px solid #333}
input.bad{border:1px solid #d10000} button{margin-top:60px}</style>
<input id=from class="CLASS" placeholder="From:"><input id=to class="CLASS" placeholder="To:"><input id=note placeholder="Note"><button>Search</button><p id=out></p><script>
const all = ['Healy Lake, AK (HKB)', 'Decatur, IL (DEC)', 'Rome, GA (RMG)', 'Rome, NY (RME)', 'Paris, TX (PRX)']; let presses = 0;
for (const id of ['from', 'to']) { const i = document.getElementById(id); let ul, t, picked = '';
  const shut = () => { clearTimeout(t); ul && ul.remove(); ul = null; };
  i.addEventListener('blur', shut); i.ok = () => picked && i.value === picked;
  i.addEventListener('input', () => { shut(); t = setTimeout(() => { const got = all.filter(x => x.toLowerCase().includes(i.value.toLowerCase())); if (!i.value || !got.length) return;
    ul = document.createElement('ul'); const r = i.getBoundingClientRect(); ul.style.left = r.left + 'px'; ul.style.top = r.bottom + 'px';
    for (const x of got) { const li = document.createElement('li'); li.textContent = x; li.onmousedown = e => e.preventDefault(); li.onclick = () => { i.value = picked = x; shut(); }; ul.append(li); }
    document.body.append(ul); }, 300); }); }
document.querySelector('button').onclick = () => { presses++; let good = true; for (const id of ['from', 'to']) { const i = document.getElementById(id); i.className = i.className.replace(' bad', '') + (i.ok() ? '' : OUTLINE); good &&= i.ok(); }
  if (good) document.getElementById('out').textContent = '3 flights found'; };
</script>"""


def strict(css="", outline="' bad'", button="Search"):
    return STRICT.replace("CLASS", css).replace("OUTLINE", outline).replace(">Search<", f">{button}<")


def session(page):
    """An agent on this page whose clicks say whether they changed anything, as the real one's do."""
    refs, seq = {}, [1]

    def frame():
        seq[0] += 1
        return SimpleNamespace(seq=seq[0], meta={}, width=1000, height=page.high or 800, jpeg=page.jpeg())

    async def ax_fill(fields):
        return page.fill(fields)

    async def ax_query():
        return page.table()

    async def in_turn(lines, **_):
        dead = []
        for ln in lines:
            before = page.js("document.body.innerHTML.replace(/ bad/g, '')")
            page.run(ln, refs)
            if ln.startswith('click @"') and page.js("document.body.innerHTML.replace(/ bad/g, '')") == before:
                dead.append(ln)
        return {"ok": True, "done": [f"{ln} (ok)" for ln in lines], **({"dead": dead} if dead else {})}

    async def quiet():
        return None

    a = _agent(s=SimpleNamespace(state={"front_program": "chrome"}, ax_fill=ax_fill, ring=SimpleNamespace(newest=frame, seq=1)), steer_notes=[], job_id=1, speculative=None,
               resolver=SimpleNamespace(ax_query=ax_query, grounder=None, last_cands=[], elements=None), _looked="", _pages=None, _keys_only=frozenset())
    a.wait_voice, a._run_lines_in_turn = quiet, in_turn
    a._app = lambda: "chrome"

    def ref(hit, target=""):
        refs[f"t{len(refs) + 1}"] = hit
        return f"t{len(refs)}"

    a._ref = ref
    return a


HKB, DEC = "Healy Lake, AK (HKB)", "Decatur, IL (DEC)"


@pytest.mark.parametrize("css", ["flight ui-autocomplete-input", "form-control tt-input typeahead"])
def test_a_field_known_for_its_list_gets_its_entry_before_the_next_one(on, css):
    page = on(strict(css))
    out = asyncio.run(session(page)._fill('fill "From:" "HKB" "To:" "Decatur, IL" "Note" "window seat"'))
    assert (value(page, "from"), value(page, "to"), value(page, "note")) == (HKB, DEC, "window seat"), (out, page.sent)
    assert not out.get("replan") and HKB in out["done"][0]


@pytest.mark.parametrize("outline", ["' bad'", "''"])
def test_a_dead_search_gets_the_entries_chosen_and_is_clicked_once_more(on, outline):
    """Nothing tells beforehand that these fields have a list: an own widget without a telling class."""
    page = on(strict(outline=outline))

    async def go():
        a = session(page)
        first = await a._fill('fill "From:" "HKB" "To:" "Decatur, IL" "Note" "window seat"')
        return first, await a._run_plan_lines(['click @"Search"'])

    first, out = asyncio.run(go())
    assert (value(page, "from"), value(page, "to")) == (HKB, DEC), (out, page.sent)
    assert page.js("presses") == 2 and page.js("document.getElementById('out').textContent") == "3 flights found"
    assert "chosen now: From =" in out["replan_note"] and '"Search" was clicked again: go on' in out["replan_note"]
    assert len(out["replan_note"]) < 400


def test_a_button_that_books_is_not_clicked_again(on):
    page = on(strict(button="Book flight"))

    async def go():
        a = session(page)
        await a._fill('fill "From:" "HKB" "To:" "Decatur, IL" "Note" "window seat"')
        return await a._run_plan_lines(['click @"Book flight"'])

    out = asyncio.run(go())
    assert page.js("presses") == 1 and value(page, "from") == HKB
    assert "It was not clicked again" in out["replan_note"]


def test_words_no_list_has_are_told_with_the_fields_that_look_rejected(on):
    page = on(strict())

    async def go():
        a = session(page)
        await a._fill('fill "From:" "Atlantis" "To:" "Decatur, IL" "Note" "window seat"')
        one = await a._run_plan_lines(['click @"Search"'])
        await a._fill('fill "From:" "Rome"')
        return one, await a._run_plan_lines(['click @"Search"'])

    one, two = asyncio.run(go())
    assert page.js("presses") == 2  # each time only the click that was asked for
    assert "From looks rejected" in one["replan_note"] and f'To = "{DEC}"' in one["replan_note"], one
    assert "Rome, GA (RMG) | Rome, NY (RME)" in two["replan_note"], two


@pytest.mark.parametrize("html", [
    "<label>City <input id=c></label><label>Street <input id=s></label><button onclick=\"document.getElementById('p').textContent = 'Saved'\">Search</button><p id=p></p>",
    "<style>input{border:1px solid #d10000}</style><label>City <input id=c></label><label>Street <input id=s></label><button onclick=\"document.getElementById('p').textContent = 'Saved'\">Search</button><p id=p></p>",
])
def test_an_ordinary_form_is_filled_at_once_and_its_button_clicked_once(on, html):
    """Also when all fields of the page are red from the start."""
    page = on(html)

    async def go():
        a = session(page)
        await a._fill('fill "City" "Rome" "Street" "Via Appia"')
        return await a._run_plan_lines(['click @"Search"'])

    out = asyncio.run(go())
    assert not out.get("replan") and page.sent == ['click @"Search"'] and value(page, "c") == "Rome"


def cut(start, room, day="2016-10-29", more="", height=300):
    """A date field `room` pixels above the lower edge of the window."""
    page = field(f"{{start: '{start}T12:00'{more}}}", label=f"<div style='height:{height - room - 80}px'></div>")
    return page + "<div style='height:900px'></div>", day


@pytest.mark.parametrize("room", [150, 110, 60, 12])
@pytest.mark.parametrize("start", ["2016-10-01", "2016-12-01"])
def test_a_day_below_the_edge_of_the_window_is_brought_into_view(on, room, start):
    html, day = cut(start, room)
    page = on(html, 300)
    out = fill(page, f'fill "datepicker" "{day}"')
    assert value(page) == "10/29/2016" and not out.get("replan") and "10/29/2016" in out["done"][0], (out, page.sent)


def test_a_greyed_out_day_and_one_that_never_shows_are_told_apart(on):
    grey = "<script>new MutationObserver(() => document.querySelectorAll('.cal td a').forEach(a => { if (+a.textContent > 20) { const s = document.createElement('span'); s.textContent = a.textContent; a.replaceWith(s); } })).observe(document.body, {childList: true, subtree: true})</script>"
    page = on(field("{start: '2016-10-01T12:00'}") + grey)
    out = fill(page, 'fill "datepicker" "2016-10-29"')
    assert out["replan"] and "greyed out" in out["done"][0], out
    page = on(field("{start: '2016-10-01T12:00'}") + grey.replace("s.textContent = a.textContent; a.replaceWith(s)", "a.remove()"))
    out = fill(page, 'fill "datepicker" "2016-10-29"')
    assert out["replan"] and "day 29 is not visible to me" in out["done"][0] and "greyed" not in out["done"][0], out
