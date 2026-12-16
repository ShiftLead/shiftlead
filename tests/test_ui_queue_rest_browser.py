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


# What reads the rest and what does not (review of #6101 at 34edf2aa): an in-page `#id` press on a drawn card or an
# id no card holds reads nothing whole; a remembered pick hiding a bare `/queue#<id>`'s drawn target is a drop that
# reads the rest; a stubbed re-read that lands after the rest is dropped; a Back load with both `qrest` and a stored
# ‹ Queue place lands on the place, whole.
ROADS = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
WHOLE = "() => { const q = document.querySelector('#qcards'); return !!q && !q.hasAttribute('data-past'); }"
CARDS = "() => document.querySelectorAll('#qcards .qcard[data-card]').length"
# the card ringed, or the row in it an anchor names (its header, `id` the bare `TD-n`)
RING = "(id) => !!document.querySelector(`.qcard[data-card='${id}'].qring, .qcard[data-card='${id}'] .qring`)"
PRESS = '''(href) => { const a = document.createElement("a"); a.href = href; a.textContent = "to";
  document.body.appendChild(a); a.click(); a.remove(); }'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    reads = []
    part = lambda r: "/queue?" in r.url and "part=1" in r.url
    pg.on("request", lambda r: reads.append(r.url.split("?", 1)[1]) if part(r) else None)
    whole = lambda: sum("open=up_next" in u for u in reads)

    # an in-page `#id` press on a drawn card (the sixth), then on an id no card holds, then Back over both
    pg.goto(url + "/queue", wait_until="load")
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    sixth = pg.evaluate("document.querySelectorAll('#qcards > .qcard[data-card]')[5].dataset.card")
    reads.clear()
    pg.evaluate(PRESS, "#" + sixth)
    pg.wait_for_timeout(800)
    out["drawn"] = {"whole": whole(), "cards": pg.evaluate(CARDS),
                    "ring": pg.evaluate(RING, sixth)}
    reads.clear()
    pg.evaluate(PRESS, "#TD-999")
    pg.wait_for_timeout(1500)
    out["archive"] = {"whole": whole(), "finds": [u for u in reads if "find=TD-999" in u], "cards": pg.evaluate(CARDS)}
    reads.clear()
    pg.go_back(); pg.wait_for_timeout(500); pg.go_back(); pg.wait_for_timeout(800)
    out["back_hash"] = {"whole": whole(), "cards": pg.evaluate(CARDS), "hash": pg.evaluate("location.hash")}

    # a bare /queue#<drawn card the switch hides (a Waiting one)>, the switch remembered: the drop reads the rest,
    # never draws the restore's bounded read, and lands on the card with the picks gone
    calm = pg.evaluate(
        "[...document.querySelectorAll('.qgroup .qcard[data-card]')].find((c) => c.dataset.status !== 'needs you')"
        ".dataset.card")
    pg.evaluate("localStorage.setItem('ao.qpicks', JSON.stringify('?filter=needs-you'))")
    pg.goto("about:blank")  # from /queue the address below would be a fragment's move, no load
    reads.clear()
    pg.goto(url + "/queue#" + calm, wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    pg.wait_for_selector(f'.qcard[data-card="{calm}"] .qring, .qcard.qring[data-card="{calm}"]', timeout=20000)
    pg.wait_for_function("() => document.documentElement.dataset.qpend === undefined", timeout=20000)
    out["dropped"] = {"whole": whole(), "cards": pg.evaluate(CARDS), "search": pg.evaluate("location.search"),
                      "shown": pg.evaluate(f"!document.querySelector('.qcard[data-card=\"{calm}\"]').closest('.qoff')")}
    pg.evaluate("localStorage.removeItem('ao.qpicks')")

    # a stubbed re-read (a wider window's) held until the rest has landed: it is dropped, Up next stays whole
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    held = []
    stub = lambda u: "part=1" in u and "open=up_next" not in u
    pg.route(lambda u: "/queue?" in u and stub(u), lambda r: held.append(r))
    pg.click(".qwin[data-win='week']")
    pg.wait_for_function("() => true")
    for _ in range(100):
        if held:
            break
        pg.wait_for_timeout(50)
    pg.click("#qmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    for r in held:
        r.fulfill(response=r.fetch())
    pg.unroute(lambda u: "/queue?" in u and stub(u))
    pg.wait_for_timeout(1500)
    out["stale"] = {"held": len(held), "cards": pg.evaluate(CARDS), "whole": pg.evaluate(WHOLE)}

    # a Back load with both `qrest` and a stored ‹ Queue place: the rest read at once, then the card at its place
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    pg.click("#qmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    far = "#qcards > .qcard[data-card]:nth-child(100)"
    pg.eval_on_selector(far, "(c) => c.scrollIntoView({ block: 'center' })")
    card = pg.eval_on_selector(far, "(c) => c.dataset.card")
    top = pg.eval_on_selector(far, "(c) => c.getBoundingClientRect().top")
    # the card's page as a still stand-in: the seeded home's fake host agent has no events stream, and the real page
    # reloads itself under load, racing the Back below; only the Queue's return is read here
    pg.route("**/card/**", lambda r: r.fulfill(status=200, content_type="text/html", body="<p>a card's page</p>"))
    with pg.expect_navigation(wait_until="load"):
        pg.click(far + " a[data-cardhref]")
    out["left_to"] = pg.evaluate("location.pathname")
    reads.clear()
    pg.go_back(wait_until="load")
    try:
        pg.wait_for_function(WHOLE, timeout=30000)
    except Exception:  # what the page holds, for the assertion to say
        out["place_stuck"] = pg.evaluate(
            "({ at: location.href, state: history.state, line: (document.querySelector('#qmore') || {}).textContent,"
            " nav: (performance.getEntriesByType('navigation')[0] || {}).type })")
        out["place_stuck"]["reads"] = list(reads)
        print(json.dumps(out), file=sys.stderr)
        raise
    pg.wait_for_function("() => document.documentElement.dataset.qpend === undefined", timeout=20000)
    pg.wait_for_timeout(500)
    now = f"document.querySelector('.qcard[data-card=\"{card}\"]').getBoundingClientRect().top"
    out["place"] = {"whole": whole(), "cards": pg.evaluate(CARDS), "top": top, "now": pg.evaluate(now)}
    b.close()
print(json.dumps(out))
"""


_ROADS: dict = {}


@pytest.fixture
def roads(served, browser_python):  # noqa: F811
    """The script's one run, shared by the tests below (a browser each would only add load)."""
    if "out" not in _ROADS:
        p = subprocess.run([browser_python, "-c", ROADS, served], capture_output=True, text=True, timeout=300)
        _ROADS["out"] = (p.returncode, p.stdout, p.stderr)
    code, stdout, stderr = _ROADS["out"]
    assert code == 0, stderr
    return json.loads(stdout)


def test_a_hash_press_on_a_drawn_card_or_an_archive_id_reads_nothing_whole(roads):
    assert roads["drawn"] == {"whole": 0, "cards": 30, "ring": True}, roads["drawn"]
    a = roads["archive"]
    assert a["whole"] == 0 and a["cards"] == 30 and len(a["finds"]) == 1, a  # the archive read alone, stubbed
    assert roads["back_hash"]["whole"] == 0 and roads["back_hash"]["cards"] == 30, roads["back_hash"]


def test_a_remembered_pick_hiding_a_bare_anchors_drawn_target_reads_the_rest_and_drops(roads):
    d = roads["dropped"]
    assert d["whole"] == 1 and d["cards"] == 224 and d["search"] == "" and d["shown"], d


def test_a_stubbed_reread_landing_after_the_rest_is_dropped(roads):
    s = roads["stale"]
    assert s["held"] >= 1 and s["cards"] == 224 and s["whole"], s


def test_a_back_load_with_qrest_and_a_stored_place_lands_on_the_place_whole(roads):
    pl = roads["place"]
    assert roads["left_to"] != "/queue", roads["left_to"]
    assert pl["whole"] >= 1 and pl["cards"] == 224 and abs(pl["now"] - pl["top"]) < 4, pl
