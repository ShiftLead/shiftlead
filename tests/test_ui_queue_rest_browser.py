"""TD-3246, design §4.5 screen 12 *Up next*: *Only what is shown* (TD-3223): on the seeded home of
`test_ui_page_bytes` (224 Up next cards), the Queue draws the first thirty and a stub for each of the rest, and the
page reads the rest once, by `part=1&open=up_next`, on its *+n more up next* line and on what needs it: a message
page's **‹ Back** to an item on a card past the thirty, a move past the last drawn card, a Back load of an entry
that had read it. A message page's `j` / `k` walk the whole list as filtered, a remembered pick costs one bounded
read, and a failed read keeps the page stubbed, its counts whole. Run in a browser, served on a port of its own."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_doing_pick_browser import served  # noqa: F401 — the seeded home's UI on a port of its own

pytestmark = pytest.mark.integration

READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
STATE = '''() => {
  const q = document.querySelector("#qcards"), m = document.querySelector("#qmore");
  return { cards: q.querySelectorAll(".qcard[data-card]").length, stubbed: q.dataset.past !== undefined,
    line: m && !m.classList.contains("qoff") ? m.textContent : "",
    heading: document.querySelector("#qupnext .qghead .qshare").textContent,
    bar: (document.querySelector("#qbar .qbarw") || {}).textContent || "", qrest: !!(history.state || {}).qrest,
    pend: document.documentElement.dataset.qpend !== undefined };
}'''
WHOLE = "() => !document.querySelector('#qcards').hasAttribute('data-past')"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    reads = []
    pg.on("request", lambda r: reads.append(r.url) if "/queue?" in r.url and "part=1" in r.url else None)

    # the line's press reads the rest once and draws it at Up next's foot; the page is then up to date
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    out["load"] = pg.evaluate(STATE)
    pg.click("#qmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["rest"] = pg.evaluate(STATE)
    out["rest_reads"] = sum("open=up_next" in u for u in reads)

    # a Back load of that entry (no back-forward cache) reads the rest again, at once
    pg.goto(url + "/", wait_until="load")
    reads.clear()
    pg.go_back(wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["back"] = pg.evaluate(STATE)
    out["back_reads"] = sum("open=up_next" in u for u in reads)

    # j / k: on a stubbed page under the switch, the message page's list is the whole list as filtered
    pg.goto(url + "/queue?filter=needs-you", wait_until="load")
    pg.wait_for_selector("#qmore")
    out["order_stubbed"] = pg.evaluate("AO.qEntryOrder()")
    past = pg.evaluate("JSON.parse(document.querySelector('#qcards').dataset.past)")
    pg.click("#qmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["order_whole"] = pg.evaluate("AO.qEntryOrder()")

    # the message page's ‹ Back to an item on a card past the thirty: the rest read, the row ringed — a Decide item
    # and a Read item
    on = next(s for s in past if s["status"] == "needs you" and len(s["msgs"]) > 1)
    out["back_to"] = {}
    for mid in on["msgs"]:
        pg.goto(url + "/queue?filter=needs-you#" + mid, wait_until="load")
        pg.wait_for_function(WHOLE, timeout=20000)
        pg.wait_for_selector(f'.mailrow.qring[data-msg="{mid}"]', timeout=20000)
        ring = f'.mailrow.qring[data-msg="{mid}"]'
        out["back_to"][mid] = pg.evaluate(
            f"() => {{ const r = document.querySelector('{ring}'); "
            "return !!r && r.getBoundingClientRect().height > 0; }")

    # ↓ on the last drawn card reads the rest first, then moves (the switch's pick, remembered above, forgotten)
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    pg.click("#qcards > .qcard[data-card]:nth-child(30) .qmove[data-move='down']")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["move"] = pg.evaluate(STATE)

    # a failed read keeps the page stubbed and its counts whole; the line says why, and its press reads again
    pg.route("**/queue?*open=up_next*", lambda r: r.abort())
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    pg.click("#qmore")
    said = "() => document.querySelector('#qmore').textContent.startsWith('could not read')"
    pg.wait_for_function(said, timeout=20000)
    out["failed"] = pg.evaluate(STATE)
    pg.unroute("**/queue?*open=up_next*")
    pg.click("#qmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["failed_again"] = pg.evaluate(STATE)

    # a remembered pick on a bare /queue: one bounded read drawn under the hide, never the rest
    pg.evaluate("localStorage.setItem('ao.qpicks', JSON.stringify('?filter=needs-you'))")
    reads.clear()
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_function("() => document.documentElement.dataset.qpend === undefined", timeout=20000)
    pg.wait_for_timeout(500)
    out["restored"] = pg.evaluate(STATE)
    out["restored_reads"] = [u.split("?", 1)[1] for u in reads]
    out["restored_cards"] = pg.evaluate(
        "[...document.querySelectorAll('#qcards > .qcard[data-card]')].map((c) => c.dataset.status)")
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def got(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", READ, served], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_the_rest_on_the_line_on_a_back_load_on_back_to_an_item_on_a_move_and_after_a_failure(got):
    load = got["load"]
    assert load["cards"] == 30 and load["stubbed"] and load["line"] == "+194 more up next"
    assert load["heading"] == "(224)" and not load["qrest"]
    rest = got["rest"]
    assert rest["cards"] == 224 and not rest["stubbed"] and rest["line"] == "" and rest["heading"] == "(224)"
    assert rest["qrest"] and "up to date" in rest["bar"] and got["rest_reads"] == 1
    assert got["back"]["cards"] == 224 and got["back_reads"] >= 1 and not got["back"]["pend"]
    # j / k: the stubbed page's list is the whole one, each stub's items at its place
    assert len(got["order_stubbed"]) > 0 and got["order_stubbed"] == got["order_whole"]
    assert got["back_to"] and all(got["back_to"].values()), got["back_to"]
    assert got["move"]["cards"] == 224
    failed = got["failed"]
    assert failed["stubbed"] and failed["cards"] == 30 and failed["heading"] == "(224)"
    assert failed["line"] == "could not read — press again" and not failed["pend"]
    assert got["failed_again"]["cards"] == 224


def test_a_remembered_pick_costs_one_bounded_read(got):
    assert [r for r in got["restored_reads"] if "open=up_next" in r] == []
    assert len(got["restored_reads"]) == 1 and "filter=needs-you" in got["restored_reads"][0]
    r = got["restored"]
    assert r["stubbed"] and r["cards"] == 30 and not r["pend"]
    assert set(got["restored_cards"]) == {"needs you"}  # the first thirty the switch passes, drawn whole
