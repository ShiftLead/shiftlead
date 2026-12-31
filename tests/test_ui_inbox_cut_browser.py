# ruff: noqa: E501 — the page's and the driver's statements read as one line each
"""The Inbox's page script over its cut lists and its boxes (design §4.5 *The Inbox's own time*, §4.5a **+n more**;
TD-4769), in a browser: a load asks for nothing; **+n more**, a find, `?row=` and `#<id>` read the rest; a failed read
leaves the ten; a box that did not move keeps its nodes and a row taken out without a press landing comes back; and the
*not shown* fold's rows join the server's numbers."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_inbox_cut import _full_home, _promote
from test_ui_inbox_kept import _app

pytestmark = [pytest.mark.integration, pytest.mark.keeps_rows]


@pytest.fixture
def served(tmp_path, monkeypatch):
    home = _full_home(tmp_path)
    from shiftlead.ui import app as ui

    states = ui.Readings.person_states

    async def with_promote(self, *a, **k):
        return [*await states(self, *a, **k), _promote(48)]

    monkeypatch.setattr(ui.Readings, "person_states", with_promote)
    yield from _serve(_app(monkeypatch, tmp_path, home).create_app())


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
        pg.evaluate("() => { window.kept = document.querySelector('#rows-needs .mailrow'); }")
        read()
        out["kept_node"] = pg.evaluate("() => window.kept === document.querySelector('#rows-needs .mailrow')")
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
    elif name in ("row", "hash", "stored"):
        if name == "stored":
            pg.goto(base + "/settings"); pg.evaluate("() => localStorage.setItem('ao.inboxpicks', '\"?find=note+25\"')")
        go({"row": "/inbox?row=m-note-25", "hash": "/inbox#m-note-25", "stored": "/inbox"}[name])
        row = pg.locator('.mailrow[data-msg="m-note-25"]')  # `#<id>` rings it where FYI stands open; `?row=` opens it
        out["found"] = [row.count() == 1 and not row.evaluate("r => r.hidden"), pg.locator("#landgone").is_visible(), len(reads)]
    elif name == "fails":
        go()
        pg.click("#sec-fyi > summary .h2")
        pg.route("**/api/person/inbox?*", lambda r: r.abort() if "counts=1" not in r.request.url else r.continue_())
        pg.click("#more-fyi"); pg.wait_for_timeout(500)
        out["left"] = [n("fyi"), pg.locator("#more-fyi").is_visible(), "could not be read" in pg.content()]
        pg.click('.rail .railline[data-group="sec"][data-value="fyi"]'); pg.wait_for_timeout(500)
        out["unmade"] = [pg.locator("#sec-needs").is_visible(), pg.locator('.rail .railline[data-value="fyi"]').get_attribute("aria-pressed")]
    elif name == "promote":
        go("/inbox#promote-samscrape")
        pg.evaluate("() => { location.hash = ''; location.hash = 'promote-samscrape'; }"); pg.wait_for_timeout(500)
        out["promote"] = [pg.locator("#promote-samscrape").is_visible(), len(reads), n("fyi")]
    elif name == "fold":
        go()
        num = lambda: [pg.locator('.rail .railline[data-group="sec"][data-value="later"] .railn').inner_text(), pg.locator('.rail .railline[data-group="kind"][data-value="board"] .railn').inner_text(), pg.locator("#n-fyi").inner_text()]
        fold = "(open) => { const d = document.querySelector('#boardhorizon details.boardfold'); d.open = open; d.dispatchEvent(new Event('toggle')); }"
        pg.evaluate("() => document.querySelector('#boardhorizon').insertAdjacentHTML('beforeend', '<details class=\"fold boardfold\"><div id=\"rows-unshown\"><div class=\"mailrow\" data-section=\"unshown\" data-rkind=\"board\" data-teams=\"\" data-find=\"\"></div></div></details>')")
        out["shut"] = num()
        pg.evaluate(fold, True); pg.wait_for_timeout(100); out["open"] = num()
        pg.evaluate(fold, False); pg.wait_for_timeout(100); out["shut_again"] = num()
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
        "cut": [10, 11, "+20 more", "30"],
        "ask": "Dismiss 11 FYI entries",
        "kept_node": True,
        "still_cut": [10, 11],
        "whole": [30, 11, "m-ans-10"],
        "stays": [30, 11],
        "back": 11,
    },
    "find": {"found": [True, 31, 30]},
    "row": {"found": [True, False, 1]},
    "hash": {"found": [True, False, 1]},
    "stored": {"found": [True, False, 1]},
    "fails": {"left": [11, True, True], "unmade": [True, "false"]},
    "promote": {"promote": [True, 0, 11]},
    "moved": {"read": True},
    "loading": {"read": True},
    "down": {"read": True},
}


@pytest.mark.parametrize("name", [*EXPECTED, "fold"])
def test_the_page(served, browser_python, name):
    p = subprocess.run([browser_python, "-c", RUN, served, name], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    got = out["got"]
    if name != "fold":
        assert got == EXPECTED[name]
        return
    later, board, fyi = got["shut"]
    assert got["open"] == [str(int(later or 0) + 1), str(int(board) + 1), fyi]
    assert got["shut_again"] == got["shut"]
