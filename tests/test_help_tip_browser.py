"""§4.5 *Page loads*: *Each fixed text once a page* (TD-3294, built by TD-3298), in a browser on the seeded home of
`test_ui_page_bytes`: a control carrying `data-tip` shows its help sentence as its `title` once hovered or focused, on
a load and on a control a re-read drew; Settings' **Send a test** keeps *save first* while its card holds changes and
takes its sentence back once clean; the Flows page's **+ New flow**, **Copy**, **Delete** and **Save** and each control
of the Focus's ending banner carry theirs (TD-3321); on a card's page a header part whose control was hovered, and a
mail row hovered (its paths asked and linked, TD-3312), and a mail row's *context* fold opened (filled, TD-3341), are
left in place by an unchanged re-read, a minute turned on the page's clock among it (TD-3398); and the team page's
head, its **Start** hovered, is left in place by its own unchanged re-read."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import _app
from test_ui_teams import world  # noqa: F401 — the fixture, a team defined in org.yml

pytestmark = pytest.mark.integration

EXITED = {
    "id": "ended-1",
    "name": "ended-1",
    "state": "exited",
    "kind": "agent",
    "agent": True,
    "adapter": "claude-code",
    "adapter_id": "0b7c-resume-me",
    "unattended": False,
    "supervised": True,  # restartable, so the banner draws Restart
    "ending_text": "exited by itself",
    "created": "2026-12-15T09:00:00Z",
    "tail": [],
    "capabilities": [],
    "controllers": [],
}

# a flow of the person's, which the Flows page opens editable: Copy, Delete and Save in its head
OWN_FLOW = {
    "name": "mine",
    "place": "own",
    "version": "v1",
    "text": "",
    "problems": [],
    "info": [],
    "doc": {
        "format": 3,
        "name": "mine",
        "stages": [{"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "merge"}],
    },
}


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home's UI on a free port, its fake host agent answering `get` with an ended Claude Code record."""
    app = _app(tmp_path, monkeypatch)
    from shiftlead.ui import app as ui

    seeded = ui.LocalClient

    class Fake(seeded):
        async def call(self, method, **kw):
            if method == "get":
                return {**EXITED, "dir": str(tmp_path / "samscrape"), "repo": str(tmp_path / "samscrape")}
            if method == "flows":
                return {"flows": [OWN_FLOW], "models": ["opus"], "briefs": {}, "max_moves": 25}
            return await super().call(method, **kw)

    monkeypatch.setattr(ui, "LocalClient", Fake)
    yield from _serve(app)


def _serve(app):
    """`app` on a free port, in a thread, for as long as the test runs."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(10)


READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
TIP = "(el) => ({ key: el.dataset.tip, title: el.getAttribute('title'), help: AO.help(el.dataset.tip) })"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(f"{pg.url}: {e}"))
    pg.on("console", lambda m: errs.append(f"{pg.url}: {m.text}") if m.type == "error" else None)

    # the Queue: no title in the HTML; a hover sets one, a focus sets another's; and on a card the re-read drew
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    out["sent_titles"] = pg.evaluate("document.querySelectorAll('[data-tip][title]').length")
    hov = pg.locator("#qcards [data-tip]:visible").first
    out["before"] = hov.evaluate(TIP)
    hov.hover()
    out["hovered"] = hov.evaluate(TIP)
    # keyboard focus: Tab until a control carrying a key has it, one no hover reached
    hov.evaluate("(el) => { el.dataset.hovered = '1'; }")
    for _ in range(200):
        pg.keyboard.press("Tab")
        if pg.evaluate("!!(document.activeElement.dataset.tip && !document.activeElement.dataset.hovered)"):
            break
    out["focused"] = pg.evaluate("(" + TIP + ")(document.activeElement)")
    pg.click("#qmore")
    pg.wait_for_function("() => !document.querySelector('#qcards').hasAttribute('data-past')", timeout=20000)
    late = pg.locator("#qcards .qcard[data-card]").nth(34).locator("[data-tip]:visible").first
    late.scroll_into_view_if_needed()
    out["reread_before"] = late.evaluate(TIP)
    late.hover()
    out["reread"] = late.evaluate(TIP)

    # Settings' Send a test: its card made dirty before any hover keeps *save first* through a hover and a focus,
    # and shows its sentence once the card is clean again
    pg.goto(url + "/settings", wait_until="load")
    test = pg.locator(".settgtest")
    link = test.locator("xpath=ancestor::form").locator("[name=tg_link]")
    was = link.input_value()
    link.fill(was + "x")
    for ev in ("pointerover", "focusin"):
        test.dispatch_event(ev)
    out["dirty"] = test.evaluate(TIP)
    link.fill(was)
    test.dispatch_event("pointerover")
    out["clean"] = test.evaluate(TIP)

    # the Flows page's + New flow and an editable flow's Copy, Delete and Save, drawn by flows.js
    pg.goto(url + "/flows", wait_until="load")
    pg.wait_for_selector('[data-fl="new"]', state="attached")  # one in the phone's pick, hidden here
    SET = "([sel, key]) => [document.querySelector(sel)?.title, AO.help(key)]"
    for name, act in (("flows_new", "new"), ("flows_copy", "copy"), ("flows_delete", "del"), ("flows_save", "save")):
        out[name] = pg.evaluate(SET, [f'[data-fl="{act}"]', name.replace("_", "-")])

    # the Focus's ending banner: each control's sentence by key
    pg.goto(url + "/focus/ended-1", wait_until="load")
    try:
        pg.wait_for_selector('#fexited [data-act="resume"]', state="attached", timeout=10000)
    except Exception:
        c = pg.content(); sys.exit("\n".join(errs[-8:]) + "\n" + c[c.find("fexited") - 300:][:1500])
    for key in ("resume", "resume-form", "restart"):
        out[key] = pg.evaluate(SET, [f'#fexited [data-act="{key}"]', key])
    out["new-here"] = pg.evaluate(SET, ['#fexited a[href^="/new?"]', "new-here"])
    out["forget"] = pg.evaluate(SET, ['#fexited [data-act="remove"]', "forget"])

    # a card's page: a control hovered (its title set), the pointer moved off, a text selection in its part;
    # an unchanged re-read leaves the part in place, the same element, the selection kept
    pg.goto(url + "/card/samscrape%23TD-1010", wait_until="networkidle")  # the load's own re-read is done
    # the header's right part, which the re-read compares as it does a unit (a mail row hovered: the test below)
    unit = pg.locator(".qhead .qright:has([data-tip]:visible)").first
    ctl = unit.locator("[data-tip]:visible").first
    ctl.hover()
    out["card_tip"] = ctl.evaluate(TIP)
    uh = unit.element_handle()  # this element, tagged while the pointer holds it; leaving it lets the page patch
    uh.evaluate("(u) => { u.__kept = 1; }")
    pg.hover("#cardback")
    pg.wait_for_timeout(100)
    uh.evaluate('''(u) => { const r = document.createRange(); r.selectNodeContents(u);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r); }''')
    out["selected"] = pg.evaluate("getSelection().toString().length")
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
        pg.evaluate("AO.refreshInboxPage()")
    pg.wait_for_timeout(300)
    out["card_after"] = uh.evaluate("(u) => ({ kept: u.__kept === 1, connected: u.isConnected })")
    out["selected_after"] = pg.evaluate("getSelection().toString().length")
    b.close()
print(json.dumps(out))
"""


def test_a_tip_becomes_its_title_and_a_title_the_script_set_wins(served, browser_python):
    p = subprocess.run([browser_python, "-c", READ, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["sent_titles"] == 0
    for k in ("before", "reread_before"):
        assert got[k]["title"] is None and got[k]["help"], (k, got[k])
    for k in ("hovered", "focused", "reread", "card_tip"):
        assert got[k]["title"] == got[k]["help"] and got[k]["help"], (k, got[k])
    assert got["dirty"]["title"] == "save first: a test sends the saved values", got["dirty"]
    assert got["clean"]["title"] == got["clean"]["help"] and got["clean"]["key"] == "telegram-test", got["clean"]
    flows = ("flows_new", "flows_copy", "flows_delete", "flows_save")
    for k in (*flows, "resume", "resume-form", "restart", "new-here"):
        assert got[k][0] == got[k][1] and got[k][1], (k, got[k])
    assert got["forget"][0].startswith(got["forget"][1]) and got["forget"][1], got["forget"]
    assert got["selected"] > 0 and got["card_after"] == {"kept": True, "connected": True}, got
    assert got["selected_after"] == got["selected"], got


HEAD = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    pg.goto(url + "/teams/ao-grind", wait_until="networkidle")
    start = pg.locator('#teamhead [data-team-act="start"]')
    start.hover()
    out["title"] = start.evaluate("(el) => [el.getAttribute('title'), AO.help(el.dataset.tip)]")
    sh = start.element_handle()
    sh.evaluate("(el) => { el.__kept = 1; }")
    with pg.expect_response(lambda r: r.url.endswith("/teams/ao-grind"), timeout=20000):
        pg.evaluate("AO.teamHeadMoved()")
    pg.wait_for_timeout(300)
    out["after"] = sh.evaluate("(el) => ({ kept: el.__kept === 1, connected: el.isConnected })")
    b.close()
print(json.dumps(out))
"""


def test_the_team_heads_reread_leaves_a_hovered_start_in_place(world, browser_python):  # noqa: F811
    """`AO.settings`' re-read of `#teamhead` compares it as drawn: the `title` helps.js set on a hovered **Start** is
    not a change, so an unchanged read leaves the head's elements as they are (focus on a head button is kept)."""
    from shiftlead.ui import app as ui

    gen = _serve(ui.create_app())
    url = next(gen)
    try:
        p = subprocess.run([browser_python, "-c", HEAD, url], capture_output=True, text=True, timeout=120)
    finally:
        next(gen, None)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["title"][0] == got["title"][1] and got["title"][1], got
    assert got["after"] == {"kept": True, "connected": True}, got


# ---- a card's page: a mail row hovered (its paths asked and linked), then left, is left in place by an unchanged
# re-read (TD-3312): `AO.asDrawn` leaves out the row's `data-paths-asked` and the links its hover drew ----

PATH_RUN = "src/shiftlead/ui/static/app.js"


@pytest.fixture
def served_paths(tmp_path, monkeypatch):
    """The seeded home's UI, each of its mail texts one sentence naming a path, which a card draws in its row (no fold)
    and the row links on its first hover."""
    app = _app(tmp_path, monkeypatch)
    from shiftlead.ui import app as ui

    seeded = ui.LocalClient

    class Fake(seeded):
        async def call(self, method, **kw):
            got = await super().call(method, **kw)
            if method == "inbox":
                one = [{**e, "text": f"Should {e['about']} read {PATH_RUN} first?"} for e in got["entries"]]
                return {**got, "entries": one}
            return got

    monkeypatch.setattr(ui, "LocalClient", Fake)
    yield from _serve(app)


MAILROW = r"""
import json, sys
LINKS = "r.querySelectorAll('a.editor.tpath').length"
from playwright.sync_api import sync_playwright
url, run = sys.argv[1], sys.argv[2]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    # the path asked is answered as the home answers one it found, with no host agent behind it
    pg.route("**/api/paths", lambda r: r.fulfill(json={"label": "VS Code", "file": "vscode://file{path}", "wait": 2,
        "paths": {run: {"path": "/r/" + run, "folder": None}}}))
    pg.clock.install()
    pg.goto(url + "/card/samscrape%23TD-1010", wait_until="networkidle")  # the load's own re-read is done
    row = pg.locator(".qcard .mailrow[data-paths-ctx]").first
    out["rows"] = pg.locator(".qcard .mailrow[data-paths-ctx]").count()
    with pg.expect_response(lambda r: r.url.endswith("/api/paths"), timeout=20000):
        row.hover()
    pg.wait_for_function("(r) => !!r.querySelector('a.editor.tpath')", arg=row.element_handle(), timeout=10000)
    rh = row.element_handle()
    out["asked"] = rh.evaluate("(r) => ({ asked: r.dataset.pathsAsked, links: " + LINKS + " })")
    rh.evaluate("(r) => { r.__kept = 1; }")
    # a minute turns on the page's clock while the reading held is the old one, and the poll's re-read answers with the
    # old minute too: both are in hand when the pointer leaves, just before the selection is made (TD-3398)
    age = "(e) => e.closest('.mailrow').querySelector('.age[data-since]').textContent"
    was = rh.evaluate(age)
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
        pg.clock.fast_forward(61000)
    out["ticked"] = rh.evaluate(age) != was
    pg.hover("#cardback")  # the pointer off the row lets the page patch it
    pg.wait_for_timeout(100)
    rh.evaluate('''(r) => { const n = r.querySelector('.body') || r; const g = document.createRange();
      g.selectNodeContents(n); const s = getSelection(); s.removeAllRanges(); s.addRange(g); }''')
    out["selected"] = pg.evaluate("getSelection().toString().length")
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
        pg.evaluate("AO.refreshInboxPage()")
    pg.wait_for_timeout(300)
    out["after"] = rh.evaluate("(r) => ({ kept: r.__kept === 1, connected: r.isConnected, links: " + LINKS + " })")
    out["selected_after"] = pg.evaluate("getSelection().toString().length")
    b.close()
print(json.dumps(out))
"""


def test_a_hovered_mail_row_on_a_card_page_is_left_in_place_by_an_unchanged_reread(served_paths, browser_python):
    args = [browser_python, "-c", MAILROW, served_paths, PATH_RUN]
    p = subprocess.run(args, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["rows"] > 0, got
    assert got["asked"] == {"asked": "1", "links": 1}, got
    assert got["ticked"], got
    assert got["selected"] > 0 and got["after"] == {"kept": True, "connected": True, "links": 1}, got
    assert got["selected_after"] == got["selected"], got


# ---- a card's page: a mail row's lazy *context* fold opened (filled), then left, is left in place by an unchanged
# re-read (TD-3341): `AO.asDrawn` reads a filled lazy fold as the server drew it, closed and its summary alone ----


@pytest.fixture
def served_folds(tmp_path, monkeypatch):
    """The seeded home's UI, each of its mail texts two sentences, the second of which a card draws under a lazy
    *context* fold that its first open fills."""
    app = _app(tmp_path, monkeypatch)
    from shiftlead.ui import app as ui

    seeded = ui.LocalClient

    class Fake(seeded):
        async def call(self, method, **kw):
            got = await super().call(method, **kw)
            if method == "inbox":
                two = [
                    {**e, "text": f"Should {e['about']} wait for the reader? The reader is away until the morning."}
                    for e in got["entries"]
                ]
                return {**got, "entries": two}
            return got

    monkeypatch.setattr(ui, "LocalClient", Fake)
    yield from _serve(app)


FOLD = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    folds = []
    pg.on("request", lambda r: folds.append(r.url) if "/api/fold" in r.url else None)
    pg.clock.install()
    pg.goto(url + "/card/samscrape%23TD-1010", wait_until="networkidle")  # the load's own re-read is done
    fold = pg.locator(".qcard .mailrow details.fold[data-lazy]").first
    out["folds"] = pg.locator(".qcard .mailrow details.fold[data-lazy]").count()
    with pg.expect_response(lambda r: "/api/fold" in r.url, timeout=20000):
        fold.locator("summary").click()
    pg.wait_for_function("(d) => !!d.querySelector('.body')", arg=fold.element_handle(), timeout=10000)
    fh = fold.element_handle()
    out["filled"] = fh.evaluate('''(d) => ({ open: d.open, filled: d.dataset.filled,
      body: d.querySelector('.body').textContent.trim() })''')
    fh.evaluate("(d) => { d.__kept = 1; d.closest('.mailrow').__kept = 1; }")
    # a minute turns on the page's clock while the reading held is the old one, and the poll's re-read answers with the
    # old minute too: both are in hand when the pointer leaves, just before the selection is made (TD-3398)
    age = "(e) => e.closest('.mailrow').querySelector('.age[data-since]').textContent"
    was = fh.evaluate(age)
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
        pg.clock.fast_forward(61000)
    out["ticked"] = fh.evaluate(age) != was
    pg.hover("#cardback")  # the pointer off the row lets the page patch it
    pg.wait_for_timeout(100)
    fh.evaluate('''(d) => { const g = document.createRange(); g.selectNodeContents(d.querySelector('.body'));
      const s = getSelection(); s.removeAllRanges(); s.addRange(g); }''')
    out["selected"] = pg.evaluate("getSelection().toString().length")
    asked = len(folds)
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
        pg.evaluate("AO.refreshInboxPage()")
    pg.wait_for_timeout(300)
    out["after"] = fh.evaluate('''(d) => ({ kept: d.__kept === 1, connected: d.isConnected, open: d.open,
      row: d.closest('.mailrow').__kept === 1 })''')
    out["selected_after"] = pg.evaluate("getSelection().toString().length")
    out["asked_again"] = len(folds) - asked
    b.close()
print(json.dumps(out))
"""


def test_an_opened_context_fold_on_a_card_page_is_left_in_place_by_an_unchanged_reread(served_folds, browser_python):
    p = subprocess.run([browser_python, "-c", FOLD, served_folds], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["folds"] > 0, got
    assert got["filled"]["open"] and got["filled"]["filled"] == "1", got
    assert "away until the morning" in got["filled"]["body"], got
    assert got["ticked"], got
    assert got["selected"] > 0, got
    assert got["after"] == {"kept": True, "connected": True, "open": True, "row": True}, got
    assert got["selected_after"] == got["selected"], got
    assert got["asked_again"] == 0, got


# ---- what the page's clock writes is not a change (TD-3398): `AO.sameDrawn` leaves an age's, a time left's and a local
# time's words out of both sides, and the instant each is written from in ----

CLOCK = r"""
import json, sys
from playwright.sync_api import sync_playwright
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.goto(sys.argv[1] + "/card/samscrape%23TD-1010", wait_until="networkidle")
    out = pg.evaluate('''async () => {
      const ahead = (h) => new Date(Date.now() + h * 3600e3).toISOString();
      const made = {
        age: ["st age", "data-since", ahead(-2)], timeleft: ["st timeleft", "data-deadline", ahead(2)],
        countdown: ["countdown", "data-deadline", ahead(2)], localtime: ["localtime", "data-at", ahead(1)],
      };
      const copy = ([cls, attr, at], say) => {
        const d = document.createElement("div");
        d.innerHTML = `<b>${say}</b><span class="${cls}" ${attr}="${at}">as served</span>`;
        return d;
      };
      const drawn = {};
      for (const k in made) { drawn[k] = copy(made[k], "one"); document.body.appendChild(drawn[k]); }
      await new Promise((r) => setTimeout(r, 1500));  // the page's one-second tick has written each
      const got = {};
      for (const k in made) {
        const [cls, attr] = made[k];
        got[k] = { wrote: drawn[k].querySelector("span").textContent !== "as served",
          same: AO.sameDrawn(drawn[k], copy(made[k], "one")), word: AO.sameDrawn(drawn[k], copy(made[k], "two")),
          instant: AO.sameDrawn(drawn[k], copy([cls, attr, ahead(5)], "one")) };
      }
      return got;
    }''')
    b.close()
print(json.dumps(out))
"""


def test_what_the_pages_clock_writes_is_no_change_and_a_new_word_or_instant_is(served, browser_python):
    p = subprocess.run([browser_python, "-c", CLOCK, served], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert set(got) == {"age", "timeleft", "countdown", "localtime"}, got
    for k, v in got.items():
        assert v == {"wrote": True, "same": True, "word": False, "instant": False}, (k, got)
