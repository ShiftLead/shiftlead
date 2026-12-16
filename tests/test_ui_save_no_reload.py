"""design §4.5 *Responsiveness*, rule 3 (TD-3196): no save loads the page again. A save on the Settings, team,
Tools and built-in seats' pages draws its result in place (`AO.drawAgain`), keeping the scroll, the focus and every
other field as typed; the Flows page draws its own. Other loads are not this test's: a scheduled session's, a
reconnect's, a retry's."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from shiftlead.ui import app as ui

STATIC = Path(ui.__file__).parent / "static"
TEMPLATES = Path(ui.__file__).parent / "templates"
# the save handlers of those pages' scripts in app.js: each function's body, to its closing line at its own indent
SAVES = ("AO.drawAgain", "AO.cures", "AO.tools", "AO.settings", "AO.pushCard", "AO.briefs")
NOT_A_SAVE = "// not a save:"


def _body(src: str, name: str) -> str:
    start = re.search(rf"^  {re.escape(name)} = ", src, flags=re.M)
    assert start, name
    end = src.index("\n  };\n", start.start())
    return src[start.start() : end]


@pytest.mark.unit
def test_no_save_handler_loads_the_page_again():
    """`location.reload` is in no save handler of `app.js`, `flows.js`, `team.js` or `builtins.js`; a load that is not
    a save says so on its line (*Reset this browser* clears this browser's own keys, the theme among them)."""
    for name in ("flows.js", "team.js", "builtins.js"):
        assert "location.reload" not in (STATIC / name).read_text(encoding="utf-8"), name
    src = (STATIC / "app.js").read_text(encoding="utf-8")
    # each a name of its own: `AO.redraw` is a row press's, which a second definition would take over
    for name in ("AO.drawAgain", "AO.onDraw", "AO.drawInits"):
        assert len(re.findall(rf"^  {re.escape(name)} = ", src, flags=re.M)) == 1, name
    left = []
    for name in SAVES:
        for line in _body(src, name).splitlines():
            if "location.reload" in line and NOT_A_SAVE not in line:
                left.append(f"{name}: {line.strip()}")
    assert left == []
    # and no save waits on a timer to draw what it wrote
    for name in ("AO.settings", "AO.tools", "AO.cures"):
        assert not re.search(r"setTimeout\([^)]*reload", _body(src, name)), name


@pytest.mark.unit
def test_each_page_registers_the_inits_a_redraw_runs_again():
    """A region drawn again is bound again: each page's init is registered through `AO.onDraw`, which runs it too."""
    pages = (
        ("settings.html", "AO.settings"),
        ("team.html", "AO.settings"),
        ("tools.html", "AO.tools"),
        ("briefs.html", "AO.briefs"),
    )
    for page, init in pages:
        assert f"<script>AO.onDraw({init});</script>" in (TEMPLATES / page).read_text(encoding="utf-8"), page
    for name in ("team.js", "builtins.js"):
        assert re.search(r"^AO\.onDraw\(function \w+\(\) \{", (STATIC / name).read_text(encoding="utf-8"), flags=re.M)


# A page under a real browser, its own URL served by the route: a field typed in another card, a fold left open, the
# scroll and the focus are kept; the card the save wrote is drawn as the read says; the init runs on the new region;
# the page is never loaded again (its `window.loaded` mark stands); a read that fails draws nothing and answers null.
PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="setpage" data-n="{n}" style="height:4000px">
<form class="setcard" id="a" data-section="teams"><input name="x" value="{x}"><span class="said">{n}</span></form>
<form class="setcard" id="b" data-section="you"><input name="y" value="drawn"><textarea name="z">t</textarea>
<details id="d"><summary>more</summary>in</details></form>
<div data-login="claude-2"><input name="note" value="n"></div>
<button id="go" type="button">go</button>
</div><script src="/static/app.js"></script>
<script>window.loaded = (window.loaded || 0) + 1; window.inits = 0;
AO.onDraw(function () { window.inits += 1;
  const n = document.getElementById("setpage").dataset.n;
  document.getElementById("go").onclick = () => { window.pressed = n; }; });</script>
</body></html>"""

DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
app, first, second = sys.argv[1], sys.argv[2], sys.argv[3]
served = {"page": first}
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 800, "height": 600})
    def route(r):
        if r.request.url.endswith("/static/app.js"):
            return r.fulfill(body=open(app, encoding="utf-8").read(), content_type="text/javascript")
        if served["page"] is None:
            return r.fulfill(status=503, body="down")
        r.fulfill(body=served["page"], content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/settings")
    pg.fill("#b [name=y]", "typed, not saved")
    pg.evaluate("document.getElementById('d').open = true")
    pg.fill("[data-login=claude-2] [name=note]", "a note")
    pg.focus("#b textarea")
    pg.evaluate("const t = document.querySelector('#b textarea'); t.value = 'abcdef'; t.setSelectionRange(2, 4)")
    pg.evaluate("window.scrollTo(0, 900)")
    served["page"] = second
    pg.evaluate("document.querySelector('#a [name=x]').value = 'sent'")
    got = pg.evaluate("async () => { const a = document.getElementById('a'); return !!(await AO.drawAgain(a, a)); }")
    out["redraw"] = got
    out["page"] = pg.evaluate('''() => { const t = document.querySelector("#b textarea"); return {
      loaded: window.loaded, inits: window.inits, n: document.getElementById("setpage").dataset.n,
      x: document.querySelector("#a [name=x]").value, said: document.querySelector("#a .said").textContent,
      y: document.querySelector("#b [name=y]").value, open: document.getElementById("d").open,
      note: document.querySelector("[data-login=claude-2] [name=note]").value,
      focus: document.activeElement === t, sel: [t.selectionStart, t.selectionEnd], z: t.value,
      scroll: window.scrollY }; }''')
    pg.click("#go")  # after the focus is read: the press takes it
    out["page"]["pressed"] = pg.evaluate("window.pressed")
    served["page"] = None
    out["down"] = pg.evaluate("async () => (await AO.drawAgain(document.getElementById('a'), null)) === null")
    out["after"] = pg.evaluate("document.getElementById('setpage').dataset.n")
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_save_is_drawn_in_place_keeping_what_the_person_holds(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(DRIVE, encoding="utf-8")
    first, second = (PAGE.replace("{n}", n).replace("{x}", x) for n, x in (("1", "was"), ("2", "saved")))
    run = subprocess.run(
        [browser_python, str(script), str(STATIC / "app.js"), first, second],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["redraw"] is True
    page = got["page"]
    assert page["loaded"] == 1  # never loaded again
    assert page["inits"] == 2 and page["pressed"] == "2" and page["n"] == "2"  # bound again, on the new region
    assert page["x"] == "saved" and page["said"] == "2"  # the card the save wrote, as the read draws it
    assert page["y"] == "typed, not saved" and page["z"] == "abcdef" and page["note"] == "a note"  # kept as typed
    assert page["open"] is True and page["focus"] is True and page["sel"] == [2, 4]
    assert page["scroll"] == 900
    assert got["down"] is True and got["after"] == "2"  # a failed read draws nothing
    assert got["errors"] == []


# What a redraw must not do (review of #6052): fire the old region's handlers, so that a focused, half-typed autosave
# field saves what is half typed; hand one field's typed value to another that shares its key (a weights row's price, a
# repo row's unnamed switches); or lose a card's rows added since it was drawn. A value kept in the focused field and
# never committed still saves when the person leaves it, once.
KEYS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="setpage" data-n="{n}">
<form class="setcard" id="w"><div class="row"><input name="price" value="10"></div>
<div class="row"><input name="price" value="20"></div></form>
<div data-repo="r1"><input type="checkbox" checked><input type="checkbox" checked><input type="checkbox"></div>
<form class="setcard" id="rows"><input name="m" value="a"></form>
<form id="auto"><input name="r" value="{r}"></form>
<button id="go" type="button">go</button>
</div><script src="/static/app.js"></script>
<script>window.saves = []; window.inits = 0;
AO.onDraw(function () { window.inits += 1;
  const r = document.querySelector("#auto [name=r]");
  r.addEventListener("change", () => window.saves.push(r.value)); });</script>
</body></html>"""

KEYS_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
app, page = sys.argv[1], sys.argv[2]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    def route(r):
        if r.request.url.endswith("/static/app.js"):
            return r.fulfill(body=open(app, encoding="utf-8").read(), content_type="text/javascript")
        r.fulfill(body=page, content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/settings")
    pg.evaluate("window.rowsForm = document.getElementById('rows')")
    pg.fill("#w .row:nth-child(2) [name=price]", "99")
    pg.uncheck("[data-repo=r1] input:nth-child(2)")
    pg.evaluate(
        "const i = document.createElement('input'); i.name = 'm2'; i.value = 'added';"
        " document.getElementById('rows').append(i)"
    )
    pg.focus("#auto [name=r]")
    pg.keyboard.type("1")
    draw = "async () => !!(await AO.drawAgain(document.getElementById('go'), document.getElementById('go')))"
    out["redraw"] = pg.evaluate(draw)
    read = '''() => { const r = document.querySelector("#auto [name=r]");
      const box = [...document.querySelectorAll("[data-repo=r1] input")];
      return { saves: [...window.saves], r: r.value, focus: document.activeElement === r, inits: window.inits,
        prices: [...document.querySelectorAll("#w [name=price]")].map((x) => x.value),
        boxes: box.map((x) => x.checked), rowsKept: window.rowsForm === document.getElementById("rows"),
        m2: !!document.querySelector("#rows [name=m2]") }; }'''
    out["swapped"] = pg.evaluate(read)
    pg.keyboard.press("Tab")
    pg.wait_for_timeout(100)
    out["left"] = pg.evaluate("[...window.saves]")
    pg.focus("#auto [name=r]")
    pg.keyboard.type("5")
    out["again"] = pg.evaluate(draw)
    pg.keyboard.type("0")
    pg.keyboard.press("Tab")
    pg.wait_for_timeout(100)
    out["typed_on"] = pg.evaluate("[...window.saves]")
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_redraw_fires_no_old_handler_and_keys_every_field(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(KEYS_DRIVE, encoding="utf-8")
    page = KEYS_PAGE.replace("{n}", "1").replace("{r}", "")
    run = subprocess.run(
        [browser_python, str(script), str(STATIC / "app.js"), page], capture_output=True, text=True, timeout=120
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    assert got["redraw"] is True and got["again"] is True
    sw = got["swapped"]
    assert sw["saves"] == []  # the swap fired no `change`: nothing half typed was saved
    assert sw["r"] == "1" and sw["focus"] is True and sw["inits"] == 2
    assert sw["prices"] == ["10", "99"]  # row 2's typed price stays in row 2
    assert sw["boxes"] == [True, False, False]  # the second switch is off, the first as drawn
    assert sw["rowsKept"] is True and sw["m2"] is True  # a row added since the draw is kept, its card whole
    assert got["left"] == ["1"]  # the kept value saves when the person leaves the field
    assert got["typed_on"] == ["1", "150"]  # typed on after a redraw: saved once, whole


# The team page's card under the settings' own handlers, against a home that refuses a reserve that is not a number:
# a row toggled while another is half typed saves only the toggle, and the half-typed field is kept as typed (and saved
# once whole); a refused value does not ride along on the next row's save.
TEAM_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="setpage">
<form class="card pad setcard" id="team-t" data-section="teams" data-team="t" data-autosave>
<label class="setrow"><span class="setlabel">Reserve priority</span>
<input class="input setin" name="reserve" data-was="{reserve}" value="{reserve}"></label>
<div class="setrow setbalance" data-was="{balance_was}"><span class="setpicks">
<label><input type="checkbox" name="balance_on"{checked}> no new entry over a line</label>
<label><input class="input setnum" name="balance_prs" value="{prs}"{off}></label>
<label><input class="input setnum" name="balance_oldest" value="{oldest}"{off}></label>
<input type="checkbox" name="balance_review" hidden></span></div>
<div class="note setsaid" role="status"></div>
</form></div>
<script src="/static/app.js"></script><script>AO.onDraw(AO.settings);</script>
</body></html>"""

TEAM_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
app, template = sys.argv[1], sys.argv[2]
state = {"reserve": "", "balance": None}
posts = []
def page():
    bal = state["balance"]
    return (template.replace("{reserve}", state["reserve"])
        .replace("{balance_was}", json.dumps(bal, separators=(",", ":")).replace('"', "&quot;"))
        .replace("{checked}", " checked" if bal is not None else "")
        .replace("{off}", "" if bal is not None else " disabled")
        .replace("{prs}", str((bal or {}).get("prs", ""))).replace("{oldest}", (bal or {}).get("oldest", "")))
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    def route(r):
        url = r.request.url
        if url.endswith("/static/app.js"):
            return r.fulfill(body=open(app, encoding="utf-8").read(), content_type="text/javascript")
        if url.endswith("/api/settings/teams"):
            body = json.loads(r.request.post_data)
            posts.append(body)
            if "reserve" in body and body["reserve"] and not body["reserve"].isdigit():
                said = json.dumps({"detail": "reserve: not a number"})
                return r.fulfill(status=400, body=said, content_type="application/json")
            for k in ("reserve", "balance"):
                if k in body: state[k] = body[k]
            return r.fulfill(body="{}", content_type="application/json")
        r.fulfill(body=page(), content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/teams/t")
    # the page's read held until the half-typed field is typed in
    pg.evaluate('''() => { const f = window.fetch; window.hold = new Promise((r) => { window.release = r; });
      window.drawn = 0; AO.onDraw(() => { window.drawn += 1; });  // 1 now, and 1 a redraw
      window.fetch = async (u, o) => { if (!o || !o.method) await window.hold; return f(u, o); }; }''')
    pg.check("[name=balance_on]")
    pg.focus("[name=reserve]")
    pg.keyboard.type("1")
    pg.evaluate("window.release()")
    pg.wait_for_function("window.drawn >= 2")
    out["after_toggle"] = {"posts": list(posts), "reserve": pg.input_value("[name=reserve]"),
        "focus": pg.evaluate("document.activeElement && document.activeElement.name")}
    pg.keyboard.type("5")
    pg.keyboard.press("Tab")
    pg.wait_for_function("window.drawn >= 3")
    out["after_reserve"] = {"posts": list(posts), "reserve": pg.input_value("[name=reserve]"), "state": dict(state)}
    # a refused value: said on the card, then left out of the next row's save
    pg.fill("[name=reserve]", "abc")
    pg.keyboard.press("Tab")
    pg.wait_for_function("document.querySelector('.setsaid').textContent.includes('not a number')")
    n = len(posts)
    pg.uncheck("[name=balance_on]")
    pg.wait_for_function("window.drawn >= 4")
    out["after_refused"] = {"posts": posts[n:], "reserve": pg.input_value("[name=reserve]"), "state": dict(state)}
    # a refusal while another row's read is out: the read's swap keeps its words on the card, with the value
    pg.evaluate("() => { window.hold = new Promise((r) => { window.release = r; }); }")  # returns no promise
    pg.check("[name=balance_on]")
    pg.fill("[name=reserve]", "xyz")
    pg.keyboard.press("Tab")
    pg.wait_for_function("document.querySelector('.setsaid').textContent.includes('not a number')")
    pg.evaluate("window.release()")
    pg.wait_for_function("window.drawn >= 5")
    pg.wait_for_timeout(50)
    out["refused_in_read"] = {"said": pg.text_content(".setsaid"), "reserve": pg.input_value("[name=reserve]"),
        "warn": pg.evaluate("document.querySelector('.setsaid').classList.contains('warn')")}
    # edited and saved: the words go with the refusal
    pg.fill("[name=reserve]", "20")
    pg.keyboard.press("Tab")
    pg.wait_for_function("window.drawn >= 6")
    pg.wait_for_timeout(50)
    out["cured"] = {"said": pg.text_content(".setsaid"), "state": dict(state)}
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_team_row_saves_alone_and_a_refusal_rides_on_no_other(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(TEAM_DRIVE, encoding="utf-8")
    run = subprocess.run(
        [browser_python, str(script), str(STATIC / "app.js"), TEAM_PAGE], capture_output=True, text=True, timeout=120
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    toggled = got["after_toggle"]
    assert [sorted(p) for p in toggled["posts"]] == [["balance", "team"]]  # the toggle alone; no half-typed reserve
    assert toggled["reserve"] == "1" and toggled["focus"] == "reserve"  # what was typed during the read is kept
    typed = got["after_reserve"]
    assert typed["posts"][-1] == {"team": "t", "reserve": "15"} and len(typed["posts"]) == 2
    assert typed["reserve"] == "15" and typed["state"]["reserve"] == "15"
    refused = got["after_refused"]
    assert refused["posts"] == [{"team": "t", "balance": None}]  # `abc` stays out of the toggle's save
    assert refused["state"] == {"reserve": "15", "balance": None}
    assert refused["reserve"] == "abc"  # still shown as typed, to be edited
    in_read = got["refused_in_read"]
    assert "not a number" in in_read["said"] and in_read["warn"] is True and in_read["reserve"] == "xyz"
    assert "not a number" not in got["cured"]["said"] and got["cured"]["state"]["reserve"] == "20"


# What a redraw must keep and not keep (review of #6052 at f7a8792): a select drawn with no option marked `selected`
# (a login's billing or pin while unset) is the person's only once another option is picked, so a redraw shows what the
# read says; a save whose read a later one overtakes is answered by that read, which draws both saves' fields as
# written, its form closed as drawn, never as the person's typing.
OVERTAKE_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="toolspage" data-n="{n}">
<form class="toolsettings" data-login="claude-2"><select name="billing" data-was="{billing}">
<option value="">not set</option>
<option{sub}>subscription</option><option{met}>metered</option></select>
<select name="pin"><option value="">none</option><option>fable</option></select></form>
<form class="toolsettings" data-login="claude-3"><select name="billing"><option value="">not set</option>
<option>subscription</option><option>metered</option></select></form>
<form id="add" hidden><input name="folder" value=""></form>
<button id="check" type="button">Check again</button>
</div><script src="/static/app.js"></script>
</body></html>"""

OVERTAKE_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
app, first, second = sys.argv[1], sys.argv[2], sys.argv[3]
served = {"page": first}
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    def route(r):
        if r.request.url.endswith("/static/app.js"):
            return r.fulfill(body=open(app, encoding="utf-8").read(), content_type="text/javascript")
        r.fulfill(body=served["page"], content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/tools")
    # billing set elsewhere (`ao login`): a press that saves nothing on the card draws it again
    pg.select_option("[data-login=claude-3] [name=billing]", "subscription")  # the person's pick, kept
    served["page"] = second
    pg.evaluate("async () => { const c = document.getElementById('check'); await AO.drawAgain(c, c); }")
    out["unset"] = pg.evaluate('''() => { const s = document.querySelector("[data-login=claude-2] [name=billing]");
      return { shown: s.value, was: s.dataset.was,
        pin: document.querySelector("[data-login=claude-2] [name=pin]").value,
        picked: document.querySelector("[data-login=claude-3] [name=billing]").value }; }''')
    # two saves inside one read: the first's read is overtaken, and both answer with the second's
    pg.evaluate('''() => { const f = window.fetch; window.reads = [];
      window.fetch = (u, o) => new Promise((ok) => window.reads.push(() => ok(f(u, o)))); }''')
    pg.evaluate('''() => { const a = document.getElementById("add"); a.hidden = false; a.elements.folder.value = "/x";
      window.one = AO.drawAgain(a, a);
      const c = document.getElementById("check"); window.two = AO.drawAgain(c, c); }''')
    pg.evaluate("window.reads[0](); window.reads[1]()")
    out["overtaken"] = pg.evaluate('''async () => { const [one, two] = [await window.one, await window.two];
      const a = document.getElementById("add");
      return { one: !!one, same: one === two, hidden: a.hidden, folder: a.elements.folder.value }; }''')
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_an_unset_select_shows_the_read_and_an_overtaken_read_answers_with_the_later(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(OVERTAKE_DRIVE, encoding="utf-8")
    first = OVERTAKE_PAGE.replace("{n}", "1").replace("{billing}", "").replace("{sub}", "").replace("{met}", "")
    second = OVERTAKE_PAGE.replace("{n}", "2").replace("{billing}", "metered").replace("{sub}", "")
    second = second.replace("{met}", " selected")
    run = subprocess.run(
        [browser_python, str(script), str(STATIC / "app.js"), first, second],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    # the select nobody touched shows what the read says, as its `data-was` does; the one picked is kept
    assert got["unset"] == {"shown": "metered", "was": "metered", "pin": "", "picked": "subscription"}
    # the first save's read was overtaken: it answers with the second's, which drew its form as the read says
    assert got["overtaken"] == {"one": True, "same": True, "hidden": True, "folder": ""}


# What a redraw puts back beyond the fields (review of #6052 at 603eaca): an *i* panel left open, the fade of the
# section chips, the **open in** template fields and **file link**'s wait drawn from the fields kept as typed; **+ New
# team** left open with its hosts, its warnings and its *Team =* line; a flow pick with its preview read again; and a
# refusal that lands after another save's swap said on the page as it stands, never in the detached copy.
HELD_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="setpage" data-n="{n}">
<div class="setchips" style="display:flex;overflow-x:auto;width:120px;white-space:nowrap">
<a data-sec="s1" href="#s1">first section</a><a data-sec="s2" href="#s2">second section</a>
<a data-sec="s3">third one</a></div>
<button class="helpmark" type="button" data-info="h1">i</button><div class="helppanel" id="h1" hidden>help</div>
<form class="setcard" id="setyou" data-section="you">
<select name="open_in" id="setopenin"><option value="none" selected>none</option>
<option value="template">template</option></select>
<div id="settemplate" class="hidden"><input name="template_url" value=""></div>
<input type="checkbox" name="folder_first" checked><input name="wait" value="3"></form>
<button class="btn sm ghost" type="button" id="teamnewopen">+ New team</button>
<form class="card pad setcard" id="teamnew" hidden data-hosts='{"r1": ["h1", "h2"]}' data-teams='{"r1": ["main"]}'
 data-declared='{}' data-unserved='{"r1": ["not cloned"]}'>
<input name="name" required><input name="label"><select name="repo" required><option value="r1">r1</option></select>
<select name="host" required></select><input name="flow" value="build">
<div id="teamnewsecond" hidden><code id="teamnewline"></code></div><div id="teamnewunserved" hidden></div>
<div id="teamnewsaid" hidden></div><button type="button" id="teamnewcancel">Cancel</button></form>
<select id="teamflow" data-flow="build"><option value="build" selected>build</option>
<option value="design">design</option></select>
<div id="teamswitch" hidden></div>
<div id="teamset" data-team="t" data-version="v{n}" data-order='["a", "b"]'>
<div data-login="a"><button type="button" data-move="1">down</button></div><div data-login="b"></div></div>
<div id="teamsaid" hidden></div>
</div>
<script src="/static/app.js"></script><script>AO.onDraw(AO.settings);</script><script src="/static/team.js"></script>
</body></html>"""

HELD_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
static, template = sys.argv[1], sys.argv[2]
reads = {"n": 0}
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 400, "height": 700})
    def route(r):
        url = r.request.url
        if "/static/" in url:
            name = url.rsplit("/", 1)[1]
            return r.fulfill(body=open(f"{static}/{name}", encoding="utf-8").read(), content_type="text/javascript")
        if "/switch-preview" in url:
            return r.fulfill(body=json.dumps({"records": []}), content_type="application/json")
        if url.endswith("/api/teams/t/set"):
            said = json.dumps({"detail": "stale: drawn at an older version"})
            return r.fulfill(status=409, body=said, content_type="application/json")
        reads["n"] += 1
        r.fulfill(body=template.replace("{n}", str(reads["n"])), content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/teams/t")
    pg.click(".helpmark")
    pg.select_option("#setopenin", "template")
    pg.uncheck("[name=folder_first]")
    pg.click("#teamnewopen")
    pg.fill("#teamnew [name=name]", "second")
    pg.select_option("#teamnew [name=host]", "h2")
    pg.select_option("#teamflow", "design")
    pg.wait_for_function("document.querySelector('#teamswitch button') !== null")
    redraw = "async () => { const s = document.getElementById('teamset'); return !!(await AO.drawAgain(s, s)); }"
    out["redraw"] = pg.evaluate(redraw)
    pg.wait_for_function("document.querySelector('#teamswitch button') !== null", timeout=5000)
    out["held"] = pg.evaluate('''() => { const f = document.getElementById("teamnew"), host = f.elements.host;
      return { n: document.getElementById("setpage").dataset.n,
        help: !document.getElementById("h1").hidden,
        fade: document.querySelector(".setchips").classList.contains("fade-r"),
        template: !document.getElementById("settemplate").classList.contains("hidden"),
        wait: document.querySelector("[name=wait]").disabled,
        newopen: !f.hidden, hosts: [...host.options].map((o) => o.value), host: host.value, valid: f.checkValidity(),
        line: document.getElementById("teamnewline").textContent,
        lack: !document.getElementById("teamnewunserved").hidden,
        pick: document.getElementById("teamflow").value,
        preview: !document.getElementById("teamswitch").hidden,
        buttons: [...document.querySelectorAll("#teamswitch button")].map((x) => x.textContent) }; }''')
    # a refusal that lands after another save's swap: said on the page as it stands
    pg.evaluate('''() => { const f = window.fetch; window.hold = new Promise((r) => { window.release = r; });
      window.fetch = async (u, o) => {
        if (!o || o.method !== "POST") return f(u, o);
        const r = await f(u, o); await window.hold; return r; }; }''')
    pg.click("[data-login=a] button")
    out["redraw2"] = pg.evaluate(redraw)
    pg.evaluate("window.release()")
    pg.wait_for_function("!document.getElementById('teamsaid').hidden", timeout=5000)
    out["said"] = pg.text_content("#teamsaid")
    # an element with no id of its own is found again by its place
    out["live"] = pg.evaluate('''() => { const old = document.querySelector("[data-login=a] button");
      return AO.drawAgain(old, null).then(() => !old.isConnected
        && AO.liveOf(old) === document.querySelector("[data-login=a] button")); }''')
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_redraw_keeps_panels_fades_shown_fields_open_forms_and_late_words(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(HELD_DRIVE, encoding="utf-8")
    run = subprocess.run(
        [browser_python, str(script), str(STATIC), HELD_PAGE], capture_output=True, text=True, timeout=120
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    assert got["redraw"] is True
    held = got["held"]
    assert held["n"] == "2"  # drawn again from the read
    assert held["help"] is True and held["fade"] is True  # the *i* panel open, the chips faded
    assert held["template"] is True and held["wait"] is True  # shown and disabled by the fields kept as typed
    assert held["newopen"] is True and held["hosts"] == ["h1", "h2"] and held["host"] == "h2" and held["valid"] is True
    assert held["line"] == "Team = main | second" and held["lack"] is True
    assert held["pick"] == "design" and held["preview"] is True and held["buttons"] == ["Switch now", "Keep build"]
    assert got["redraw2"] is True
    assert got["said"] == "stale: drawn at an older version"  # on the page drawn, not the detached one
    assert got["live"] is True


# What the save wrote is its fields alone (review of #6052 at 2ad5abf): a press that writes no field draws none of the
# page as read over the person's typing, and one that does draws only its own. A node's Check again beside a half-
# filled + Add login form in its part; a login's ⋯ label beside its open Settings form; a team's +1, label and Switch
# now beside a login typed in **Add a login**, whose own press draws it as read; a seat's model beside **Add a login**
# on a set.
PRESS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="toolspage" data-n="{n}">
<div id="toolssaid" hidden></div><button id="toolscheck" type="button">Check again</button>
<section class="toolsnode" data-node="n1"><button class="toolsnodecheck" type="button">Check again</button>
<div class="toolssaid" hidden></div>
<section><button class="tooladd" type="button">+ Add login</button>
<form class="tooladdform" data-tool="claude" hidden><input name="name" value=""><input name="path" value="">
<input name="account" value=""><select name="billing"><option value="">-</option><option value="metered">m</option>
</select><button type="submit">Add</button><button type="button" data-cancel>Cancel</button></form>
<div class="toollogin" data-login="claude:a" data-version="v{n}" data-label="L{n}">
<details class="more"><summary>⋯</summary><button type="button" data-tool-act="label">label</button>
<button type="button" data-tool-act="settings">Settings</button></details>
<form class="toolsettings" hidden><input name="note_x" value="" data-was=""><button type="submit">Save</button>
<button type="button" data-cancel>Cancel</button></form></div></section></section>
</div><script src="/static/app.js"></script><script>AO.onDraw(AO.tools);</script></body></html>"""

TEAM_PRESS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="teampage" data-n="{n}">
<select id="teamflow" data-flow="{flow}"><option value="build"{b}>build</option>
<option value="design"{d}>design</option></select><div id="teamswitch" hidden></div>
<div id="teamset" data-team="t" data-version="v{n}" data-order='["a"]'>
<button id="teamlabel" type="button" data-label="L">label</button>
<div class="teamnum" data-key="build"><button type="button" data-number="1">+</button>
<span class="mono">{n}</span></div>
<input id="teamaddtyped" value=""><button id="teamadd" type="button">Add a login</button></div>
<div id="teamsaid" hidden></div>
</div><script src="/static/app.js"></script><script src="/static/team.js"></script></body></html>"""

SET_PRESS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="bpage" data-n="{n}">
<div id="bset" data-set="s" data-version="v{n}" data-order='["a"]' data-models='{"review": "{m}"}'>
<select data-seat="review"><option value="sonnet"{s}>sonnet</option><option value="opus"{o}>opus</option></select>
<select id="baddpick"><option value="">none</option></select><input id="baddtyped" value="">
<button id="badd" type="button">Add a login</button></div>
<div id="bsaid" hidden></div><button id="bdelete" type="button">Delete s</button><div id="bdeletesaid" hidden></div>
</div><script src="/static/app.js"></script><script src="/static/builtins.js"></script></body></html>"""

# the Settings page's Push card: its switch writes the device subscription, none of the card's fields
PUSH_PRESS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="setpage" data-n="{n}">
<form class="setcard" data-section="push" id="setpush" data-key="BPAq" data-block="" data-https="">
<input type="checkbox" class="setpushme" disabled><span class="setpushwhy">checking this browser…</span>
<div class="setpushdevs">{devs}</div>
<input type="checkbox" name="push_on" checked>
<select name="push_tg"><option value="both" selected>both</option><option value="fallback">fallback</option></select>
<span class="setpushtgline"></span><input name="push_secrets" value="">
<span class="setpushsaid"></span><button class="setpushtest" type="button" hidden>Send a test</button>
</form></div><script src="/static/app.js"></script>
<script>AO.onDraw(function () { const f = document.getElementById("setpush");
  const post = (v, b) => fetch("/api/settings/" + v, { method: "POST", body: JSON.stringify(b) }).then((r) => r.json());
  AO.pushCard(f, post, () => false, () => {}); });</script></body></html>"""
PUSH_DEV = """<div class="setpushdev" data-id="{id}" data-label="Linux · Chrome" data-since="Dec 15">
<span class="setpushthis" hidden>this device</span><button class="setpushrm" type="button">Remove</button></div>"""
# this browser's push, stubbed: Chromium has no push service under test
PUSH_STUB = """(() => {
  let sub = null;
  const make = () => ({ endpoint: "https://push.test/mine", options: { applicationServerKey: null },
    toJSON: () => ({ endpoint: "https://push.test/mine", keys: { p256dh: "p", auth: "a" } }),
    unsubscribe: async () => { sub = null; return true; } });
  const reg = { pushManager: { getSubscription: async () => sub, subscribe: async () => (sub = make()) } };
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: {
    getRegistration: async () => reg, register: async () => reg, ready: Promise.resolve(reg) } });
  window.Notification = { permission: "default", requestPermission: async () => "granted" };
})();"""

PRESS_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
static, tools, team, bset = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3]), json.loads(sys.argv[4])
push, dev, stub = json.loads(sys.argv[5]), json.loads(sys.argv[6]), json.loads(sys.argv[7])
state = {"n": 1, "flow": "build", "model": "sonnet", "dev": None, "mine": "", "posts": []}
def page(url):
    n = str(state["n"])
    if "/settings" in url:
        return push.replace("{n}", n).replace("{devs}", dev.replace("{id}", state["dev"]) if state["dev"] else "")
    if "/tools" in url:
        return tools.replace("{n}", n)
    if "/teams/" in url:
        f = state["flow"]
        return team.replace("{n}", n).replace("{flow}", f).replace("{b}", " selected" if f == "build" else "").replace(
            "{d}", " selected" if f == "design" else "")
    m = state["model"]
    return bset.replace("{n}", n).replace("{m}", m).replace("{s}", " selected" if m == "sonnet" else "").replace(
        "{o}", " selected" if m == "opus" else "")
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 800, "height": 700})
    pg.on("dialog", lambda d: d.accept("new label"))
    def route(r):
        url = r.request.url
        if "/static/" in url:
            name = url.rsplit("/", 1)[1]
            return r.fulfill(body=open(f"{static}/{name}", encoding="utf-8").read(), content_type="text/javascript")
        if url.endswith("/api/timing"):
            return r.fulfill(body="{}", content_type="application/json")
        if r.request.method == "POST":
            state["n"] += 1
            body = json.loads(r.request.post_data or "{}")
            if "/api/settings/" in url:
                verb = url.rsplit("/", 1)[1]
                state["posts"].append(verb)
                state["dev"] = state["mine"] if verb == "push_subscribe" else None
                return r.fulfill(body=json.dumps({"id": state["mine"]}), content_type="application/json")
            if url.endswith("/switch"):
                state["flow"] = body["flow"]
                return r.fulfill(body=json.dumps({"ok": True}), content_type="application/json")
            if "models" in body:
                state["model"] = body["models"]["review"]
            return r.fulfill(body="{}", content_type="application/json")
        if "/switch-preview" in url:
            return r.fulfill(body=json.dumps({"records": []}), content_type="application/json")
        r.fulfill(body=page(url), content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    drawn = lambda n: pg.wait_for_function(f"document.querySelector('.page[id]').dataset.n === '{n}'", timeout=5000)

    pg.goto("http://home.test/tools")
    pg.click(".tooladd")
    pg.fill(".tooladdform [name=name]", "half typed")
    pg.click(".toolsnodecheck")
    drawn(2)
    out["check"] = pg.evaluate('''() => { const f = document.querySelector(".tooladdform");
      return { open: !f.hidden, name: f.elements.name.value }; }''')
    pg.click(".toollogin summary")
    pg.click("[data-tool-act=settings]")
    pg.fill(".toolsettings [name=note_x]", "typed setting")
    pg.click(".toollogin summary")
    pg.click("[data-tool-act=label]")
    drawn(3)
    out["label"] = pg.evaluate('''() => { const f = document.querySelector(".toolsettings");
      return { open: !f.hidden, x: f.elements.note_x.value, label: document.querySelector(".toollogin").dataset.label,
        add: document.querySelector(".tooladdform [name=name]").value }; }''')

    state["n"] = 1
    pg.goto("http://home.test/teams/t")
    pg.fill("#teamaddtyped", "claude:typed")
    pg.click("[data-number='1']")
    drawn(2)
    pg.click("#teamlabel")
    drawn(3)
    pg.select_option("#teamflow", "design")
    pg.wait_for_function("document.querySelector('#teamswitch button') !== null")
    pg.click("[data-number='1']")
    drawn(4)
    pg.wait_for_function("document.querySelector('#teamswitch button') !== null", timeout=5000)
    out["team"] = pg.evaluate('''() => ({ typed: document.getElementById("teamaddtyped").value,
      pick: document.getElementById("teamflow").value, preview: !document.getElementById("teamswitch").hidden,
      n: document.querySelector(".teamnum .mono").textContent })''')
    pg.click("#teamswitch button")  # Switch now: the pick drawn as the read says, the typed login kept
    drawn(5)
    out["switched"] = pg.evaluate('''() => ({ typed: document.getElementById("teamaddtyped").value,
      pick: document.getElementById("teamflow").value, flow: document.getElementById("teamflow").dataset.flow,
      preview: !document.getElementById("teamswitch").hidden })''')
    pg.click("#teamadd")  # its own press: the typed login was what it wrote, drawn as read
    drawn(6)
    out["added"] = pg.evaluate("document.getElementById('teamaddtyped').value")

    state["n"] = 1
    pg.goto("http://home.test/builtins/s")
    pg.fill("#baddtyped", "claude:typed")
    pg.select_option("[data-seat=review]", "opus")
    drawn(2)
    out["set"] = pg.evaluate('''() => ({ typed: document.getElementById("baddtyped").value,
      model: document.querySelector("[data-seat=review]").value,
      models: document.getElementById("bset").dataset.models })''')

    # the Push card's switch, on and then off, beside a secrets and a Telegram pick typed and not saved (https: a
    # secure context, as push wants)
    state["n"] = 1
    pg.add_init_script(stub)
    pg.goto("https://home.test/settings")
    state["mine"] = pg.evaluate("AO.push.deviceId('https://push.test/mine')")
    pg.wait_for_function("!document.querySelector('.setpushme').disabled", timeout=5000)
    pg.fill("[name=push_secrets]", "proj/typed")
    pg.select_option("[name=push_tg]", "fallback")
    card = '''() => { const f = document.getElementById("setpush"); return { secrets: f.elements.push_secrets.value,
      tg: f.elements.push_tg.value, said: f.querySelector(".setpushsaid").textContent,
      devices: f.querySelectorAll(".setpushdev").length, me: f.querySelector(".setpushme").checked }; }'''
    pg.check(".setpushme")
    drawn(2)
    pg.wait_for_function("document.querySelector('.setpushsaid').textContent === 'on'", timeout=5000)
    out["push_on"] = pg.evaluate(card)
    pg.uncheck(".setpushme")
    drawn(3)
    pg.wait_for_function("document.querySelector('.setpushsaid').textContent === 'off'", timeout=5000)
    out["push_off"] = pg.evaluate(card)
    out["push_posts"] = state["posts"]
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_press_draws_only_the_fields_it_wrote(tmp_path, browser_python):
    script = tmp_path / "drive.py"
    script.write_text(PRESS_DRIVE, encoding="utf-8")
    pages = [json.dumps(x) for x in (PRESS_PAGE, TEAM_PRESS_PAGE, SET_PRESS_PAGE, PUSH_PRESS_PAGE, PUSH_DEV, PUSH_STUB)]
    run = subprocess.run(
        [browser_python, str(script), str(STATIC), *pages], capture_output=True, text=True, timeout=120
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    # a node's Check again writes no field: the + Add login form half filled in its part stays open as typed
    assert got["check"] == {"open": True, "name": "half typed"}
    # a login's ⋯ label is asked in a prompt: its Settings form stays open as typed, the label drawn as read
    assert got["label"] == {"open": True, "x": "typed setting", "label": "L3", "add": "half typed"}
    # a +1 and a label keep the typed login and the flow pick with its preview, read again
    assert got["team"] == {"typed": "claude:typed", "pick": "design", "preview": True, "n": "4"}
    # Switch now wrote the flow pick: drawn as the read says; the typed login kept
    assert got["switched"] == {"typed": "claude:typed", "pick": "design", "flow": "design", "preview": False}
    assert got["added"] == ""  # Add a login wrote the typed login: drawn as read
    # a seat's model writes that select: drawn as read; the typed login kept
    assert got["set"] == {"typed": "claude:typed", "model": "opus", "models": '{"review": "opus"}'}
    # the Push card's switch writes the device subscription alone: the devices drawn as read, the card's typed
    # secrets and Telegram pick kept, on and off
    assert got["push_posts"] == ["push_subscribe", "push_unsubscribe"]
    assert got["push_on"] == {"secrets": "proj/typed", "tg": "fallback", "said": "on", "devices": 1, "me": True}
    assert got["push_off"] == {"secrets": "proj/typed", "tg": "fallback", "said": "off", "devices": 0, "me": False}


# The Briefs page (TD-3222): a brief's Save and Delete draw in place. A brief added or taken away above another moves
# that brief's fields, so each brief's fold carries an id of its name and its typing is found again by name, not place;
# the brief saved stays open as it was left.
BRIEFS_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="page" id="briefspage"><div id="briefssaid" hidden></div>
<button id="briefnew" type="button">+ New brief</button>
<div id="briefblank" hidden>{form}</div>
{own}
</div><script src="/static/app.js"></script><script>window.loaded = (window.loaded || 0) + 1;
AO.onDraw(AO.briefs);</script></body></html>"""
BRIEF_FORM = """<form class="briefform" data-version="{version}"><input name="name" value="{name}">
<select name="kind"><option{selected}>build</option><option>review</option></select>
<textarea name="text">{text}</textarea>{delete}<button type="submit">Save</button></form>"""

BRIEFS_DRIVE = r"""
import json, sys
from playwright.sync_api import sync_playwright
app, page, form = sys.argv[1], sys.argv[2], sys.argv[3]
# each brief's text and version; a save names the version it was typed against, as briefs.save checks it
briefs = {"house-b": ["b text", 1], "house-c": ["c text", 1], "house-d": ["d text", 1], "house-e": ["e text", 1]}
posts = []
# a read of the page held while `hold` is set, to be answered later: a brief typed in while the read is out
hold, held = [False], []
def draw():
    own = "".join(
        f'<details class="bitem" id="brief-{n}" data-brief="{n}"><summary>{n}</summary>'
        + form.replace("{version}", f"v{v}").replace("{name}", n).replace("{text}", t)
          .replace("{delete}", '<button type="button" data-brief-delete>Delete</button>')
          .replace("{selected}", " selected")
        + "</details>" for n, (t, v) in sorted(briefs.items()))
    blank = form.replace("{version}", "").replace("{name}", "").replace("{text}", "").replace("{delete}", "")
    blank = blank.replace("{selected}", "")
    return page.replace("{form}", blank).replace("{own}", own)
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    def route(r):
        url = r.request.url
        if url.endswith("/static/app.js"):
            return r.fulfill(body=open(app, encoding="utf-8").read(), content_type="text/javascript")
        if url.endswith("/api/briefs/save"):
            body = json.loads(r.request.post_data)
            posts.append([body["name"], body.get("version"), bool(body.get("delete"))])
            now = briefs.get(body["name"])
            if (f"v{now[1]}" if now else None) != (body.get("version") or None):
                return r.fulfill(status=409, body=json.dumps({"detail": "changed since you opened it"}),
                    content_type="application/json")
            if body.get("delete"): briefs.pop(body["name"])
            else: briefs[body["name"]] = [body["text"], now[1] + 1 if now else 1]
            return r.fulfill(body="{}", content_type="application/json")
        if hold[0]:
            hold[0] = False
            return held.append(r)
        r.fulfill(body=draw(), content_type="text/html")
    pg.route("**/*", route)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://home.test/briefs")
    text = lambda n: pg.input_value(f"#brief-{n} [name=text]")
    version = lambda n: pg.get_attribute(f"#brief-{n} form", "data-version")
    is_open = lambda n: pg.evaluate(f"document.getElementById('brief-{n}').open")
    blank = lambda: {"shown": not pg.is_hidden("#briefblank"), "name": pg.input_value("#briefblank [name=name]")}
    pg.evaluate("document.querySelectorAll('details[data-brief]').forEach((d) => { d.open = true; })")
    pg.fill("#brief-house-c [name=text]", "c typed on v1")
    # house-c changed elsewhere (another tab, or its file) while typed in here: the page's next read serves v2
    briefs["house-c"] = ["c changed elsewhere", 2]
    # house-d changed elsewhere and not typed in here: it takes the read's text and version
    briefs["house-d"] = ["d changed elsewhere", 2]
    # house-e changed elsewhere, and typed in here only once the read is out: it keeps its typing and v1 too
    briefs["house-e"] = ["e changed elsewhere", 2]
    # + New brief opened and typed in, not saved
    pg.click("#briefnew")
    pg.fill("#briefblank [name=name]", "aaa")
    pg.fill("#briefblank [name=text]", "a text")
    # house-b saved: drawn as written and still open; house-c keeps its typing and the version it was typed against;
    # + New brief's form stays open with its draft
    pg.fill("#brief-house-b [name=text]", "b saved")
    hold[0] = True
    pg.click("#brief-house-b [type=submit]")
    while not held:
        pg.wait_for_timeout(20)
    pg.fill("#brief-house-e [name=text]", "e typed while the read was out")
    held[0].fulfill(body=draw(), content_type="text/html")
    pg.wait_for_function("document.querySelector('#brief-house-b textarea').defaultValue === 'b saved'")
    out["saved"] = {"b": text("house-b"), "b_open": is_open("house-b"), "b_version": version("house-b"),
        "c": text("house-c"), "c_open": is_open("house-c"), "c_version": version("house-c"), "blank": blank(),
        "d": text("house-d"), "d_version": version("house-d"), "e": text("house-e"), "e_version": version("house-e")}
    # the new brief saved, drawn above house-b and house-c: its own form empty and shut again
    pg.click("#briefblank [type=submit]")
    pg.wait_for_selector("#brief-aaa")
    out["added"] = {"b": text("house-b"), "c": text("house-c"), "c_open": is_open("house-c"),
        "c_version": version("house-c"), "blank": blank()}
    # aaa deleted, above both
    pg.click("#brief-aaa summary")
    pg.click("#brief-aaa [data-brief-delete]")
    pg.wait_for_selector("#brief-aaa", state="detached")
    out["deleted"] = {"b": text("house-b"), "c": text("house-c"), "c_open": is_open("house-c"),
        "c_version": version("house-c")}
    # house-c's Save names v1 and is refused: the other writer's edit stands
    pg.click("#brief-house-c [type=submit]")
    pg.wait_for_selector("#briefssaid", state="visible")
    out["refused"] = {"said": pg.inner_text("#briefssaid"), "c": text("house-c")}
    # house-e's Save names v1 too and is refused
    with pg.expect_response("**/api/briefs/save") as e_saved:
        pg.click("#brief-house-e [type=submit]")
    out["e_refused"] = {"status": e_saved.value.status, "e": text("house-e")}
    out["loaded"] = pg.evaluate("window.loaded")
    out["briefs"] = briefs
    out["posts"] = posts
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_brief_saved_or_deleted_is_drawn_in_place(tmp_path, browser_python):
    assert 'id="brief-{{ b.name }}"' in (TEMPLATES / "briefs.html").read_text(encoding="utf-8")
    script = tmp_path / "drive.py"
    script.write_text(BRIEFS_DRIVE, encoding="utf-8")
    run = subprocess.run(
        [browser_python, str(script), str(STATIC / "app.js"), BRIEFS_PAGE, BRIEF_FORM],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got["errors"] == []
    assert got["loaded"] == 1  # never loaded again
    typed = {"blank": {"shown": True, "name": "aaa"}}  # + New brief's form left open stays open, its draft in it
    assert got["saved"] == {
        "b": "b saved",
        "b_open": True,
        "b_version": "v2",
        "c": "c typed on v1",
        "c_open": True,
        "c_version": "v1",  # the version its typing was made against, not the read's v2
        **typed,
        "d": "d changed elsewhere",  # not typed in: drawn as the read says
        "d_version": "v2",
        "e": "e typed while the read was out",  # typed in only once the read went out: kept, at v1 all the same
        "e_version": "v1",
    }
    shut = {"shown": False, "name": ""}  # its own save: empty and shut again
    assert got["added"] == {"b": "b saved", "c": "c typed on v1", "c_open": True, "c_version": "v1", "blank": shut}
    assert got["deleted"] == {"b": "b saved", "c": "c typed on v1", "c_open": True, "c_version": "v1"}
    assert got["refused"] == {"said": "changed since you opened it", "c": "c typed on v1"}
    assert got["e_refused"] == {"status": 409, "e": "e typed while the read was out"}
    assert got["briefs"] == {
        "house-b": ["b saved", 2],
        "house-c": ["c changed elsewhere", 2],
        "house-d": ["d changed elsewhere", 2],
        "house-e": ["e changed elsewhere", 2],
    }
    assert got["posts"] == [
        ["house-b", "v1", False],
        ["aaa", None, False],
        ["aaa", "v1", True],
        ["house-c", "v1", False],
        ["house-e", "v1", False],
    ]
