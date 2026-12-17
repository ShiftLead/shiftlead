"""TD-3402, design §4.5 *Page loads*: *What the browser adds is not a change* (the words a clock writes), on the Queue:
a re-read whose only difference is that a minute turned swaps no row, so a text selection in one is kept — on the
first re-read after a load, on a later one and on the first after a **Refresh** — and a row whose words changed is
drawn new. Run in a browser on the seeded home of `test_ui_page_bytes`, whose served clock the test moves."""

from __future__ import annotations

import importlib
import json
import pkgutil
import subprocess
from datetime import timedelta

import pytest
from test_help_tip_browser import _serve
from test_ui_page_bytes import _app

pytestmark = pytest.mark.integration

SELECT = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    # the page's own polls off: the only re-reads are the test's, each sent after the served clock moved
    pg.add_init_script("const si = setInterval; window.setInterval = (f, ms, ...a) => ms < 1e4 && si(f, ms, ...a)")

    def served(**q):
        pg.request.get(url + "/__served?" + "&".join(f"{k}={v}" for k, v in q.items()))

    def reread():  # the poll's own read, its answer drawn: the bar's reading is this one
        with pg.expect_response(lambda r: "/queue?" in r.url and "part=1" in r.url, timeout=20000) as got:
            pg.evaluate("AO.refreshInboxPage()")  # its promise: the answer is drawn once it settles
        return got.value.text()

    def case(name, **q):
        row = pg.locator(".qcard .mailrow:has(.age[data-since])").first.element_handle()
        row.evaluate('''(r) => { const g = document.createRange(); g.selectNodeContents(r.querySelector('.subj'));
          const s = getSelection(); s.removeAllRanges(); s.addRange(g); }''')
        selected = pg.evaluate("getSelection().toString()")
        mid = row.get_attribute("data-msg")
        age = '''([html, mid]) => { const d = new DOMParser().parseFromString(html, "text/html");
          return d.querySelector(`.mailrow[data-msg="${mid}"] .age[data-since]`).textContent; }'''
        before = pg.evaluate(age, [last["html"], mid])
        served(**q)
        last["html"] = reread()
        out[name] = {"selected": len(selected), "kept": pg.evaluate("getSelection().toString()") == selected,
            "connected": row.evaluate("(r) => r.isConnected"), "moved": pg.evaluate(age, [last["html"], mid]) != before,
            "text": pg.locator(f'.mailrow[data-msg="{mid}"]').first.inner_text()}

    last = {"html": pg.request.get(url + "/queue").text()}
    pg.goto(url + "/queue", wait_until="networkidle")
    pg.mouse.move(2, 2)  # the pointer off every card, so none holds
    case("first", ahead=60)
    case("later", ahead=120)
    pg.evaluate("document.querySelector('#qrefresh').click()")
    case("refreshed", ahead=180)
    case("changed", ahead=180, say="another")
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home's UI, whose ages are worded `ahead` seconds on and whose mail says `say`, as `/__served` sets."""
    app = _app(tmp_path, monkeypatch)
    import shiftlead.ui as pkg
    from shiftlead.ui import app as ui
    from shiftlead.ui import common

    now = {"ahead": 0, "say": ""}
    real, seeded = common._age, ui.LocalClient
    for m in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"shiftlead.ui.{m.name}")
        if getattr(mod, "_age", None) is real:
            monkeypatch.setattr(mod, "_age", lambda iso, at: real(iso, at + timedelta(seconds=now["ahead"])))

    class Fake(seeded):
        async def call(self, method, **kw):
            got = await super().call(method, **kw)
            if method == "inbox" and now["say"]:
                return {**got, "entries": [{**e, "text": f"Now {now['say']} question."} for e in got["entries"]]}
            return got

    monkeypatch.setattr(ui, "LocalClient", Fake)

    @app.get("/__served")
    def set_served(ahead: int, say: str = ""):
        now.update(ahead=ahead, say=say)
        return {}

    app.router.routes.insert(0, app.router.routes.pop())
    yield from _serve(app)


def test_a_selection_in_a_queue_row_outlives_a_reread_that_only_turned_a_minute(served, browser_python):
    p = subprocess.run([browser_python, "-c", SELECT, served], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["errors"] == [], got
    for name in ("first", "later", "refreshed"):
        c = got[name]
        assert c["moved"], (name, got)  # the served words of its age did move
        assert c["selected"] > 0 and c["kept"] and c["connected"], (name, got)
    # what did change is still drawn
    assert not got["changed"]["connected"] and "Now another question." in got["changed"]["text"], got
