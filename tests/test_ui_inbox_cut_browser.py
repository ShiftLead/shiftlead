# ruff: noqa: E501 — the page's and the driver's statements read as one line each
"""The Inbox's page script over its cut lists and its boxes (design §4.5 *The Inbox's own time*, §4.5a **+n more**;
TD-4769), in a browser: a load asks for nothing; **+n more**, a find, a team pick, `?row=` and `#<id>` read the rest; a failed read
leaves the ten and unmakes the pick or the find; a box that did not move keeps its nodes, a row taken out without a press
landing comes back and a box held by an open menu is brought once it shuts; **Dismiss all** on a cut list dismisses the
ten on screen; and the *not shown* fold's rows join the server's numbers and stay over a re-read."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_board import item, reading, report
from test_ui_inbox_cut import _full_home, _promote
from test_ui_inbox_kept import _app

pytestmark = [pytest.mark.integration, pytest.mark.keeps_rows]


@pytest.fixture
def served(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    # one FYI row past the newest ten is another team's, for the team pick
    next(e for e in home.entries if e["id"] == "m-note-25")["team"] = "scrape"
    from shiftlead.ui import app as ui
    from shiftlead.ui import rows

    states = ui.Readings.person_states

    async def with_promote(self, *a, **k):
        return [*await states(self, *a, **k), _promote(48)]

    monkeypatch.setattr(ui.Readings, "person_states", with_promote)
    # twelve board lines not yet due: under `next:10` two of them are in the *not shown* fold
    days = [f"2027-01-{d:02}" for d in range(1, 13)]
    lines = [item(i, f"line {i}. Due: {day}.", day, "due later") for i, day in enumerate(days)]
    board, note = ui.board_reading(reading(report(home.root, *lines)))

    async def board_all(self):
        return [{**r, "due_now": False} for r in board], note

    monkeypatch.setattr(ui.Readings, "board_all", board_all)
    keepers: list = []
    made = rows.RowsKeeper.__init__

    def init(self, *a, **k):
        made(self, *a, **k)
        keepers.append(self)

    monkeypatch.setattr(rows.RowsKeeper, "__init__", init)
    app = _app(monkeypatch, tmp_path, home).create_app()

    @app.get("/_test/drop/{mid}")
    async def drop(mid: str):
        """The home's mail moved, and the rows built from it again."""
        home.entries = [e for e in home.entries if e["id"] != mid]
        home.rev += 1
        assert await keepers[-1].build_once()

    yield from _serve(app)


RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
base, name = sys.argv[1], sys.argv[2]
out, errs = {}, []
with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1400, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e)))
    reads, asks = [], []
    pg.on("request", lambda r: reads.append(r.url) if "/api/person/inbox" in r.url and "counts=1" not in r.url else None)
    def dialog(d):
        asks.append(d.message); d.dismiss()
    pg.on("dialog", dialog)
    # the first build of the rows is made before the page under test is drawn: its revision is one that stands
    pg.request.get(base + "/inbox"); pg.wait_for_timeout(1500)
    def go(path="/inbox"):
        pg.goto(base + path)
        pg.wait_for_function("() => window.AO && AO.refreshInboxPage")
        pg.wait_for_timeout(700)
    n = lambda box: pg.locator(f"#rows-{box} .mailrow").count()
    shown = lambda mid: pg.locator(f'.mailrow[data-msg="{mid}"]').is_visible()
    read = lambda: (pg.evaluate("() => AO.refreshInboxPage()"), pg.wait_for_timeout(200))
    if name == "load":
        pg.goto(base + "/settings"); pg.evaluate("() => localStorage.setItem('ao.inboxfyiseenat', '\"2000-01-01T00:00:00Z\"')")
        go()
        out["reads"] = len(reads)
        out["fyi"] = [pg.locator("#sec-fyi").get_attribute("open") is not None, pg.locator("#rows-fyi .mailrow.isnew").count() > 0]
        out["cut"] = [n("answered"), n("fyi"), pg.locator("#more-answered").inner_text(), pg.locator("#n-answered").inner_text()]
        pg.click("#dismissall"); out["ask"] = asks[-1].split("?")[0]
        pg.evaluate("() => { window.kept = document.querySelector('#rows-answered .mailrow'); }")
        read()
        out["kept_node"] = pg.evaluate("() => window.kept === document.querySelector('#rows-answered .mailrow')")
        out["still_cut"] = [n("answered"), n("fyi")]
        pg.click("#more-answered"); pg.wait_for_function("() => document.querySelector('#more-answered').hidden")
        out["whole"] = [n("answered"), n("fyi"), pg.evaluate("() => document.activeElement.dataset.msg")]
        read()
        out["stays"] = [n("answered"), n("fyi")]
        # a row a script took out, its press never landing, comes back
        pg.evaluate("() => document.querySelector('#rows-fyi .mailrow').remove()")
        read()
        out["back"] = n("fyi")
    elif name == "find":
        go()
        pg.fill("#ifilter", "note 25"); pg.wait_for_function("() => document.querySelector('#more-fyi').hidden")
        pg.wait_for_timeout(200)
        out["found"] = [shown("m-note-25"), n("fyi"), n("answered")]
    elif name == "team":
        go()
        out["cut"] = pg.locator('.mailrow[data-msg="m-note-25"]').count()
        pg.click('.rail .railline[data-group="team"][data-value="scrape"]')
        pg.wait_for_function("() => document.querySelector('#more-fyi').hidden"); pg.wait_for_timeout(200)
        out["found"] = [pg.locator("#rows-fyi .mailrow:not([hidden])").evaluate_all("rows => rows.map(r => r.dataset.msg)"), n("fyi")]
    elif name == "dismiss":
        pg.remove_listener("dialog", dialog)
        pg.on("dialog", lambda d: (asks.append(d.message), d.accept()))
        posts = []
        pg.on("request", lambda r: posts.append(r.post_data_json) if r.method == "POST" and r.url.endswith("/api/person/dismiss") else None)
        go()
        sent = pg.locator("#rows-answered .mailrow").evaluate_all("rows => rows.map(r => r.dataset.msg)")
        pg.click("#dismissanswered"); pg.wait_for_timeout(700)
        out["ask"] = asks[-1].split("?")[0]
        out["dismissed"] = [len(sent), [b["msg"] for b in posts] == [sent]]
    elif name == "menu":
        go()
        # no row of this page's mail has a menu since what needs the person moved to the Queue (§4.5d): the box's hold
        # is on any open `details` that is no fold, so one is put on the newest FYI row
        pg.evaluate("() => { document.querySelector('#sec-fyi').open = true;"
            " document.querySelector('#rows-fyi .mailrow[data-msg=m-note-00]')"
            ".insertAdjacentHTML('beforeend', '<details class=more><summary>menu</summary></details>'); }")
        gone = pg.locator('.mailrow[data-msg="m-note-00"]')
        menu = gone.locator("details.more").last
        menu.locator("summary").click()
        out["opened"] = menu.get_attribute("open") is not None
        pg.request.get(base + "/_test/drop/m-note-00")
        read()
        out["held"] = [gone.count(), menu.get_attribute("open") is not None]
        pg.evaluate("() => { document.querySelectorAll('#rows-fyi details:not(.fold)').forEach(d => d.open = false); document.activeElement.blur(); }")
        read()
        out["brought"] = gone.count()
    elif name in ("hash", "stored"):
        if name == "stored":
            pg.goto(base + "/settings"); pg.evaluate("() => localStorage.setItem('ao.inboxpicks', '\"?find=note+25\"')")
        go({"hash": "/inbox#m-note-25", "stored": "/inbox"}[name])
        row = pg.locator('.mailrow[data-msg="m-note-25"]')  # `#<id>` rings it where FYI stands open
        out["found"] = [row.count() == 1 and not row.evaluate("r => r.hidden"), len(reads)]
    elif name == "fails":
        go()
        pg.click("#sec-fyi > summary .h2")
        pg.route("**/api/person/inbox?*", lambda r: r.abort() if "counts=1" not in r.request.url else r.continue_())
        pg.click("#more-fyi"); pg.wait_for_timeout(500)
        out["left"] = [n("fyi"), pg.locator("#more-fyi").is_visible(), "could not be read" in pg.content()]
        pg.click('.rail .railline[data-group="sec"][data-value="fyi"]'); pg.wait_for_timeout(500)
        out["unmade"] = [pg.locator("#sec-needs").is_visible(), pg.locator('.rail .railline[data-value="fyi"]').get_attribute("aria-pressed")]
        pg.fill("#ifilter", "note 25"); pg.wait_for_timeout(800)
        out["find"] = [pg.input_value("#ifilter"), pg.url.split("/inbox")[1], pg.locator("#railclear").is_disabled(), n("fyi"), shown("m-note-00")]
    elif name == "promote":  # the promote is the Queue's line (§4.5d *The promote line*), and no row of this page
        go()
        out["here"] = pg.locator("#promote-samscrape").count()
        pg.goto(base + "/queue#promote-samscrape")
        pg.wait_for_selector("#promote-samscrape")
        out["promote"] = [pg.locator("#promote-samscrape").is_visible(), len(reads)]
    elif name == "fold":
        num = lambda: [pg.locator('.rail .railline[data-group="sec"][data-value="later"] .railn').inner_text(), pg.locator('.rail .railline[data-group="kind"][data-value="board"] .railn').inner_text(), pg.locator("#n-later").inner_text()]
        fold = lambda: (pg.click("#boardhorizon details.boardfold > summary"), pg.wait_for_timeout(200))
        go("/inbox?all=answered,fyi"); fold(); out["whole"] = num()
        go(); out["cut"] = [pg.locator("#more-fyi").get_attribute("hidden") is None, pg.locator("#rows-unshown .mailrow").count()]
        out["shut"] = num()
        fold(); out["open"] = num()
        read(); out["left_out"] = num()
        # the horizon's box put back whole: the fold is reopened and its numbers stand
        pg.evaluate("() => { window.box = document.querySelector('#rows-unshown'); delete document.querySelector('#boardhorizon').dataset.have; document.activeElement.blur(); }")
        read(); out["put_back"] = [pg.evaluate("() => window.box.isConnected"), num()]
        fold(); out["shut_again"] = num()
    elif name in ("moved", "loading", "down"):
        # the page as the server drew it, one thing changed before its own script runs (a routed body would cost the
        # page its stream: Chromium then holds the socket back)
        change = {"moved": "page.dataset.inboxRev = '9999'", "loading": "note.setAttribute('data-rows-loading', '')", "down": "down.classList.remove('hidden')"}[name]
        pg.add_init_script('''new MutationObserver((_, o) => { const page = document.querySelector('.inboxpage'), note = document.querySelector('#boardnote'), down = document.querySelector('#agentdown');
            if (document.querySelector('#rows-fyi') && page && note && down) { o.disconnect(); %s; } }).observe(document, { childList: true, subtree: true });''' % change)
        go()
        pg.wait_for_timeout(1000)
        out["read"] = len(reads) >= 1
    br.close()
print(json.dumps({"got": out, "errs": errs}))
"""

EXPECTED = {
    "load": {
        "reads": 0,
        "fyi": [True, True],
        "cut": [10, 10, "+20 more", "30"],
        "ask": "Dismiss 10 FYI entries",
        "kept_node": True,
        "still_cut": [10, 10],
        "whole": [30, 10, "m-ans-10"],
        "stays": [30, 10],
        "back": 10,
    },
    "find": {"found": [True, 30, 30]},
    "hash": {"found": [True, 1]},
    "stored": {"found": [True, 1]},
    "fails": {"left": [10, True, True], "unmade": [True, "false"], "find": ["", "", True, 10, True]},
    "team": {"cut": 0, "found": [["m-note-25"], 30]},
    "dismiss": {"ask": "Dismiss the 10 answers on screen", "dismissed": [10, True]},
    "menu": {"opened": True, "held": [1, True], "brought": 0},
    "fold": {"cut": [True, 2]},  # its numbers are held to one another below
    "promote": {"here": 0, "promote": [True, 0]},
    "moved": {"read": True},
    "loading": {"read": True},
    "down": {"read": True},
}


@pytest.mark.parametrize("name", EXPECTED)
def test_the_page(served, browser_python, name):
    p = subprocess.run([browser_python, "-c", RUN, served, name], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    got = out["got"]
    if name != "fold":
        assert got == EXPECTED[name]
        return
    assert got["cut"] == EXPECTED["fold"]["cut"]
    later, board, head = got["shut"]
    opened = [str(int(later) + 2), str(int(board) + 2), str(int(head) + 2)]
    assert got["open"] == got["whole"] == opened  # the numbers the page sent whole reads with the fold open
    assert got["left_out"] == opened and got["put_back"] == [False, opened]
    assert got["shut_again"] == got["shut"]
