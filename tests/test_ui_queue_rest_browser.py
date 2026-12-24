"""TD-3246, design §4.5 screen 12 *Up next*: *Only what is shown* (TD-3223): on the seeded home of
`test_ui_page_bytes` (224 Up next cards), the Queue draws the first thirty and a stub for each of the rest, and the
page reads the rest once, by `part=1&open=up_next`, on its *+n more up next* line and on what needs it: a message
page's **‹ Back** to an item on a card past the thirty, an arrow past a stub, a Back load of an entry
that had read it. A message page's `j` / `k` walk the whole list as filtered, a remembered pick costs one bounded
read, and a failed read keeps the page stubbed, its counts whole. Run in a browser, served on a port of its own;
what needs two team chips (TD-3276) runs on a home of its own, the seeded home and a second repo."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from test_ui_doing_pick_browser import served  # noqa: F401 — the seeded home's UI on a port of its own
from test_ui_page_bytes import WAITING, _app, _home

pytestmark = pytest.mark.integration

# Every script's browser context holds the page's events stream open and silent (TD-3342): the seeded home's fake host
# agent has no `subscribe`, so each stream the UI opens fails and closes, and a stream that comes back with anything but
# its `error` (a counts push landing in the moment it is open, likelier under the suite's load) reloads the page, which
# then reads stubbed under a script that had read it whole. The pages poll as a page with no stream does.
HOLD = '    ctx.route_web_socket("**/events*", lambda ws: None)\n'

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
WHOLE = ("() => { const q = document.querySelector('#qcards'), w = document.querySelector('#qwaiting');"
         " return !!q && !q.hasAttribute('data-past') && !!w && !w.hasAttribute('data-wpast'); }")
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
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
    on = next(s for s in past if s["status"] == "needs you" and s["msgs"] and s.get("notes"))
    out["back_to"] = {}
    for mid in [*on["msgs"], *on["notes"]]:
        pg.goto(url + "/queue?filter=needs-you#" + mid, wait_until="load")
        pg.wait_for_function(WHOLE, timeout=20000)
        # a note is drawn on no Queue card: the card holding it is ringed
        ring = f'.mailrow.qring[data-msg="{mid}"]' if mid in on["msgs"] else f'.qcard.qring[data-notes~="{mid}"]'
        pg.wait_for_selector(ring, timeout=20000)
        out["back_to"][mid] = pg.evaluate(
            f"() => {{ const r = document.querySelector('{ring}'); "
            "return !!r && r.getBoundingClientRect().height > 0; }")

    # ↓ whose mate is a stub reads the rest first, then moves (the switch's pick, remembered above, forgotten)
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    pg.click("#qcards > .qcard[data-card]:nth-child(30) .qhead .qright summary")  # the moves are in the card's ⋯
    pg.click("#qcards > .qcard[data-card]:nth-child(30) .qdots .qmove[data-move='down']")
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
""".replace("    # HOLD\n", HOLD)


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


# Each whole read a page sends, marked by whether Up next or Waiting was still stubbed when it left (TD-3335): one sent
# stubbed reads the rest; one sent once the page is whole is its ordinary re-read, which carries `open=up_next` from
# then on (the 30-second poll, an events nudge) and under load can land before a road is counted. Put into a script
# at its `# SENT` line: `SENT` is the page's init script, `RESTS` reads how many reads of the rest it sent.
SENT = r"""
SENT = '''(() => { window.qWholeSent = []; const f = window.fetch;
  window.fetch = function (u, ...more) {
    const s = String((u && u.url) || u);
    if (s.includes("/queue?") && s.includes("part=1") && s.includes("open=up_next")) {
      const q = document.querySelector("#qcards"), w = document.querySelector("#qwaiting");
      window.qWholeSent.push(!!(q && q.hasAttribute("data-past")) || !!(w && w.hasAttribute("data-wpast")));
    }
    return f.call(this, u, ...more);
  }; })();'''
RESTS = "() => window.qWholeSent.filter(Boolean).length"
"""


# What reads the rest and what does not (review of #6101 at 34edf2aa): an in-page `#id` press on a drawn card or an
# id no card holds reads nothing whole; a remembered pick hiding a bare `/queue#<id>`'s drawn target is a drop that
# reads the rest; a stubbed re-read that lands after the rest is dropped; a Back load with both `qrest` and a stored
# ‹ Queue place lands on the place, whole.
ROADS = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
# SENT
WHOLE = ("() => { const q = document.querySelector('#qcards'), w = document.querySelector('#qwaiting');"
         " return !!q && !q.hasAttribute('data-past') && !!w && !w.hasAttribute('data-wpast'); }")
CARDS = "() => document.querySelectorAll('#qcards .qcard[data-card]').length"
# the card ringed, or the row in it an anchor names (its header, `id` the bare `TD-n`)
RING = "(id) => !!document.querySelector(`.qcard[data-card='${id}'].qring, .qcard[data-card='${id}'] .qring`)"
PRESS = '''(href) => { const a = document.createElement("a"); a.href = href; a.textContent = "to";
  document.body.appendChild(a); a.click(); a.remove(); }'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
    ctx.add_init_script(SENT)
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

    # a bare /queue#<a card the switch hides (a Waiting one past the ten, a stub, TD-3330)>, the switch remembered:
    # the rest is read, never the restore's bounded read drawn, and the page lands on the card with the picks gone
    calm = pg.evaluate(
        "JSON.parse(document.querySelector('#qwaiting').dataset.wpast).find((s) => s.status !== 'needs you').id")
    pg.evaluate("localStorage.setItem('ao.qpicks', JSON.stringify('?filter=needs-you'))")
    pg.goto("about:blank")  # from /queue the address below would be a fragment's move, no load
    reads.clear()
    pg.goto(url + "/queue#" + calm, wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    pg.wait_for_selector(f'.qcard[data-card="{calm}"] .qring, .qcard.qring[data-card="{calm}"]', timeout=20000)
    pg.wait_for_function("() => document.documentElement.dataset.qpend === undefined", timeout=20000)
    out["dropped"] = {"rest": pg.evaluate(RESTS), "whole": whole(), "cards": pg.evaluate(CARDS),
                      "search": pg.evaluate("location.search"),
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
    # the card's page as a still stand-in: only the Queue's return is read here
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
    pg.wait_for_selector(f'.qcard[data-card="{card}"]', timeout=20000)  # drawn before its place is read
    now = f"document.querySelector('.qcard[data-card=\"{card}\"]').getBoundingClientRect().top"
    out["place"] = {"whole": whole(), "cards": pg.evaluate(CARDS), "top": top, "now": pg.evaluate(now)}
    b.close()
print(json.dumps(out))
""".replace("# SENT\n", SENT).replace("    # HOLD\n", HOLD)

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
    # the drop's one read of the rest; a re-read the page sends once it is whole reads no rest (TD-3335)
    d = roads["dropped"]
    assert d["rest"] == 1 and d["whole"] >= 1 and d["cards"] == 224 and d["search"] == "" and d["shown"], d


def test_a_stubbed_reread_landing_after_the_rest_is_dropped(roads):
    s = roads["stale"]
    assert s["held"] >= 1 and s["cards"] == 224 and s["whole"], s


def test_a_back_load_with_qrest_and_a_stored_place_lands_on_the_place_whole(roads):
    pl = roads["place"]
    assert roads["left_to"] != "/queue", roads["left_to"]
    assert pl["whole"] >= 1 and pl["cards"] == 224 and abs(pl["now"] - pl["top"]) < 4, pl


# TD-3276 (review of #6101): what reads Up next's rest where its picks span two team chips. A home of these tests'
# own: the seeded home and a second repo, `contractmatch` (a chip of its own, no team serving it), whose four open
# entries all rank past Up next's first thirty in key order and are in no other group; the repos taking turns (TD-3669),
# each is among the first thirty drawn, as every repo's 1 to 4 are.
# (`test_ui_page_bytes`' seed stays as its size test measures it.)
SECOND = "contractmatch"


def _two_repos(root: str) -> tuple[dict, list, dict]:
    repos, fleet, doing = _home(root)
    (reading,) = repos.values()
    other = str(Path(root).parent / SECOND)
    entries = [
        {"id": f"TD-{n}", "title": f"an open entry of the second repo, number {n}", "for_page": "pickable",
         "priority": "low", "owner": "grinder"}
        for n in range(5000, 5004)
    ]  # fmt: skip
    repos[other] = {
        **reading,
        "name": SECOND,
        "root": other,
        "remote": f"git@github.com:eye/{SECOND}.git",
        "ledger": {**reading["ledger"], "entries": entries, "by_priority": {"low": 4}, "by_kind": {"pickable": 4}},
        "boards": {"today": reading["boards"]["today"], "boards": []},
    }
    return repos, fleet, doing


@pytest.fixture
def served_two(tmp_path, monkeypatch):
    """The two-repo home's UI on a free port of its own, for the length of the test."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, home=_two_repos)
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


CHIPS = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, chip = sys.argv[1], sys.argv[2]
# SENT
WHOLE = ("() => { const q = document.querySelector('#qcards'), w = document.querySelector('#qwaiting');"
         " return !!q && !q.hasAttribute('data-past') && !!w && !w.hasAttribute('data-wpast'); }")
CARDS = "() => document.querySelectorAll('#qcards .qcard[data-card]').length"
SEEN = '''() => { const n = document.querySelector("#qnone"), m = document.querySelector("#qmore");
  return { none: n ? !n.hidden : null, line: m && !m.classList.contains("qoff") ? m.textContent : "",
    stubbed: document.querySelector("#qcards").hasAttribute("data-past"), search: location.search,
    shown: document.querySelectorAll(".qgroup .qcard:not(.qoff)").length }; }'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
    ctx.add_init_script(SENT)
    pg = ctx.new_page()
    reads = []
    part = lambda r: "/queue?" in r.url and "part=1" in r.url
    pg.on("request", lambda r: reads.append(r.url.split("?", 1)[1]) if part(r) else None)
    whole = lambda: sum("open=up_next" in u for u in reads)

    # a load with the second repo's chip, its target a Waiting card of the first repo, which the chip hides: the drop
    # reads the rest once, then drops the picks and rings the card
    pg.goto(url + "/queue", wait_until="load")
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    out["chips"] = pg.evaluate(
        "[...document.querySelectorAll('#qfilters a.qf[data-k=\"team\"]')].map((a) => a.dataset.v)")
    target = pg.evaluate(
        "[...document.querySelectorAll('.qgroup[data-group=\"waiting\"] .qcard[data-card]')]"
        ".find((c) => !(c.dataset.repos || '').split(' ').includes('" + chip + "')).dataset.card")
    pg.goto("about:blank")
    reads.clear()
    pg.goto(url + "/queue?team=" + chip + "#" + target, wait_until="load")
    try:  # a drop that never reads the rest leaves the page stubbed: what it holds is read below, for the assertion
        pg.wait_for_function(WHOLE, timeout=10000)
        pg.wait_for_selector(f'.qcard[data-card="{target}"] .qring, .qcard.qring[data-card="{target}"]', timeout=10000)
    except Exception:
        pass
    pg.wait_for_function("() => document.documentElement.dataset.qpend === undefined", timeout=20000)
    on = f'.qcard[data-card="{target}"]'
    out["dropped"] = {"rest": pg.evaluate(RESTS), "whole": whole(), "cards": pg.evaluate(CARDS),
                      "search": pg.evaluate("location.search"),
                      "shown": pg.eval_on_selector(on, "(c) => !c.closest('.qoff')"),
                      "ring": pg.eval_on_selector(on, "(c) => c.matches('.qring') || !!c.querySelector('.qring')")}

    # on a stubbed page with no pick, the second repo's chip pressed: its four cards are drawn in the first turns, and
    # the note no open card fits stays hidden while the rest is out and after it has failed
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qmore")
    out["before"] = pg.evaluate(SEEN)
    held = []
    pg.route("**/queue?*open=up_next*", lambda r: held.append(r))
    pg.click(f'#qfilters a.qf[data-k="team"][data-v="{chip}"]')
    for _ in range(200):
        if held:
            break
        pg.wait_for_timeout(50)
    pg.wait_for_timeout(300)
    out["out"] = {**pg.evaluate(SEEN), "held": len(held)}
    for r in held:
        r.abort()
    pg.wait_for_function("() => document.querySelector('#qmore').textContent.startsWith('could not read')",
                         timeout=20000)
    out["failed"] = pg.evaluate(SEEN)
    b.close()
print(json.dumps(out))
""".replace("# SENT\n", SENT).replace("    # HOLD\n", HOLD)

_CHIPS: dict = {}


@pytest.fixture
def chips(served_two, browser_python):
    """The script's one run, shared by the two tests below."""
    if "out" not in _CHIPS:
        p = subprocess.run(
            [browser_python, "-c", CHIPS, served_two, SECOND], capture_output=True, text=True, timeout=300
        )
        _CHIPS["out"] = (p.returncode, p.stdout, p.stderr)
    code, stdout, stderr = _CHIPS["out"]
    assert code == 0, stderr
    return json.loads(stdout)


def test_a_chip_hiding_a_loads_drawn_target_reads_the_rest_then_drops_and_rings(chips):
    assert SECOND in chips["chips"], chips["chips"]
    d = chips["dropped"]
    assert d["whole"] >= 1, d  # a re-read the page sends once it is whole reads no rest (TD-3335)
    assert {**d, "whole": 1} == {"rest": 1, "whole": 1, "cards": 228, "search": "", "shown": True, "ring": True}, d


def test_a_chips_cards_are_drawn_in_the_first_turns_while_the_rest_is_out_and_after_it_fails(chips):
    before = chips["before"]
    assert before["stubbed"] and before["line"] == "+198 more up next" and before["none"] is False, before
    held = chips["out"]
    assert held["held"] >= 1 and held["search"] == f"?team={SECOND}", held
    assert held["stubbed"] and held["shown"] == 4 and held["none"] is False, held  # the second repo's 1 to 4
    assert held["line"] == "", held  # no stub passes the chip, so its line is not shown
    failed = chips["failed"]
    assert failed["stubbed"] and failed["shown"] == 4 and failed["none"] is False, failed
    assert failed["line"] == "", failed


# TD-3330 (design TD-3324): Waiting is cut as Up next is, on the seeded home with the live Queue's groups and 45
# Waiting cards (`test_ui_page_bytes`' `waiting=`, every third with a Decide item): its first ten drawn and a stub
# for each of the rest on `#qwaiting`. *+n more waiting* reads the page's one rest and draws Waiting
# and Up next whole; an anchor to a card past the ten, a message page's ‹ Back to an item on one, and a pick each read
# the rest first and land; the message page's walk puts a Waiting stub's items at its place in `data-waiting`.
WAITS = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
WHOLE = ("() => { const q = document.querySelector('#qcards'), w = document.querySelector('#qwaiting');"
         " return !!q && !q.hasAttribute('data-past') && !!w && !w.hasAttribute('data-wpast'); }")
STATE = '''() => {
  const w = document.querySelector("#qwaiting"), m = document.querySelector("#qwmore");
  return { waiting: w.querySelectorAll(".qcard[data-card]").length,
    up: document.querySelectorAll("#qcards .qcard[data-card]").length,
    wstubbed: w.dataset.wpast !== undefined, stubbed: document.querySelector("#qcards").dataset.past !== undefined,
    line: m && !m.classList.contains("qoff") ? m.textContent : "", order: JSON.parse(w.dataset.waiting).length,
    uporder: JSON.parse(document.querySelector("#qcards").dataset.upnext).length,
    heading: w.querySelector(".qghead .qshare").textContent, qrest: !!(history.state || {}).qrest };
}'''
RING = "(id) => !!document.querySelector(`.qcard[data-card='${id}'].qring, .qcard[data-card='${id}'] .qring`)"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
    pg = ctx.new_page()
    reads = []
    pg.on("request", lambda r: reads.append(r.url) if "/queue?" in r.url and "part=1" in r.url else None)
    rest = lambda: sum("open=up_next" in u for u in reads)

    # the load: Waiting's ten and its stubs, its line; the walk's order with a Waiting stub's items at its place
    pg.goto(url + "/queue", wait_until="load")
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qwmore")
    out["load"] = pg.evaluate(STATE)
    wpast = pg.evaluate("JSON.parse(document.querySelector('#qwaiting').dataset.wpast)")
    out["order_stubbed"] = pg.evaluate("AO.qEntryOrder()")
    out["wmsgs"] = [m for s in wpast for m in s["msgs"]]
    out["upmsgs"] = pg.evaluate(
        "[...document.querySelectorAll('#qcards .mailrow[data-page]')].map((r) => r.dataset.msg)")

    # *+n more waiting*: the one rest read, Waiting and Up next whole
    reads.clear()
    pg.click("#qwmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["rest"] = {**pg.evaluate(STATE), "reads": rest()}
    out["order_whole"] = pg.evaluate("AO.qEntryOrder()")

    # an anchor to a card past the ten: the rest first, then the card, ringed
    far = wpast[-1]["id"]
    pg.goto("about:blank")
    reads.clear()
    pg.goto(url + "/queue#" + far, wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    pg.wait_for_function(RING, arg=far, timeout=20000)
    out["anchor"] = {**pg.evaluate(STATE), "reads": rest()}

    # a message page's ‹ Back to an item on a card past the ten: the rest first, then the row, ringed
    on = next(s for s in wpast if s["msgs"])
    mid = on["msgs"][0]
    pg.goto("about:blank")
    pg.goto(url + "/queue#" + mid, wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    pg.wait_for_selector(f'.mailrow.qring[data-msg="{mid}"]', timeout=20000)
    out["back_to"] = pg.evaluate(
        f"() => {{ const r = document.querySelector('.mailrow.qring[data-msg=\"{mid}\"]');"
        " return !!r && !!r.closest('#qwaiting') && r.getBoundingClientRect().height > 0; }")

    # a pick on a stubbed page: the switch reads the rest, and Waiting's share counts every card it passes
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qwmore")
    passing = sum(1 for s in wpast if s["status"] == "needs you") + pg.evaluate(
        "document.querySelectorAll('#qwaiting .qcard[data-status=\"needs you\"]').length")
    out["pick_before"] = pg.evaluate("document.querySelector('#qwaiting .qghead .qshare').textContent")
    reads.clear()
    pg.click('#qfilters a.qf[data-k="filter"]')
    pg.wait_for_function(WHOLE, timeout=20000)
    out["pick"] = {**pg.evaluate(STATE), "reads": rest(), "passing": passing,
                   "shown": pg.evaluate("document.querySelectorAll('#qwaiting .qcard:not(.qoff)').length")}
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    b.close()
print(json.dumps(out))
""".replace("    # HOLD\n", HOLD)


_WAITS: dict = {}


@pytest.fixture
def served_waits(tmp_path, monkeypatch):
    """The seeded home with 45 Waiting cards, its UI on a free port of its own, for the length of the test."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, waiting=WAITING)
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


@pytest.fixture
def waits(served_waits, browser_python):
    """The script's one run, shared by the tests below."""
    if "out" not in _WAITS:
        p = subprocess.run([browser_python, "-c", WAITS, served_waits], capture_output=True, text=True, timeout=300)
        _WAITS["out"] = (p.returncode, p.stdout, p.stderr)
    code, stdout, stderr = _WAITS["out"]
    assert code == 0, stderr
    return json.loads(stdout)


def test_waiting_draws_ten_and_its_line_reads_the_rest_drawing_every_group_whole(waits):
    load = waits["load"]
    assert load["waiting"] == 10 and load["wstubbed"] and load["stubbed"] and load["order"] == WAITING, load
    assert load["line"] == f"+{WAITING - 10} more waiting" and load["heading"] == f"({WAITING})", load
    assert load["up"] == 30 and not load["qrest"], load
    rest = waits["rest"]
    assert rest["waiting"] == WAITING and rest["up"] == load["uporder"] and rest["reads"] == 1, rest
    assert not rest["wstubbed"] and not rest["stubbed"] and rest["line"] == "" and rest["qrest"], rest


def test_the_walk_puts_a_waiting_stubs_items_at_its_place(waits):
    order, wm = waits["order_stubbed"], waits["wmsgs"]
    assert wm and set(wm) <= set(order)
    # Waiting's stubs' items before Up next's drawn items, as the page draws the groups
    ups = [m for m in waits["upmsgs"] if m in order]
    assert ups and max(order.index(m) for m in wm) < min(order.index(m) for m in ups)
    assert order == waits["order_whole"]


def test_an_anchor_and_a_back_to_an_item_past_the_ten_read_the_rest_and_land(waits):
    a = waits["anchor"]
    assert a["waiting"] == WAITING and a["reads"] >= 1 and not a["wstubbed"], a
    assert waits["back_to"] is True


def test_a_pick_on_a_stubbed_page_reads_the_rest_and_counts_waiting_whole(waits):
    assert waits["pick_before"] == f"({WAITING})"
    pk = waits["pick"]
    assert pk["reads"] >= 1 and pk["waiting"] == WAITING and not pk["wstubbed"], pk
    assert pk["shown"] == pk["passing"] and pk["heading"] == f"({pk['passing']} of {WAITING})", pk


# TD-3331 (design TD-3324): Recently completed's day window is cut as Up next is, on the seeded home with the live
# Queue's groups and the 98 day lines of 2026-12-16: its newest thirty lines drawn and a stub for each of the rest on
# the group's list (`data-dpast`). *+n more completed* reads the page's one rest and draws every line; an anchor to an
# entry of a line past the thirty reads the rest first, then rings the line; under the switch no line is drawn, nor
# the line under them, and a pick of the switch on a stubbed page draws whole.
DAY = 98
LINES = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
WHOLE = ("() => { const d = document.querySelector('#qcompleted .qdone');"
         " return !!d && !d.hasAttribute('data-dpast')"
         " && !document.querySelector('#qcards').hasAttribute('data-past'); }")
STATE = '''() => {
  const d = document.querySelector("#qcompleted .qdone"), m = document.querySelector("#qdmore");
  const vis = (el) => el.getBoundingClientRect().height > 0;
  return { lines: d.querySelectorAll(".qdline").length, shown: [...d.querySelectorAll(".qdline")].filter(vis).length,
    stubbed: d.dataset.dpast !== undefined, stubs: d.dataset.dpast ? JSON.parse(d.dataset.dpast).length : 0,
    line: m && vis(m) ? m.textContent : "",
    heading: document.querySelector('#qcompleted .qghead .qwinword[data-wv="day"] .qshare').textContent,
    none: !document.querySelector("#qcompleted .qdnone").hidden };
}'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-features=BackForwardCache"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
    pg = ctx.new_page()
    reads = []
    pg.on("request", lambda r: reads.append(r.url) if "/queue?" in r.url and "part=1" in r.url else None)
    rest = lambda: sum("open=up_next" in u for u in reads)

    pg.goto(url + "/queue", wait_until="load")
    pg.evaluate("localStorage.removeItem('ao.qpicks'); localStorage.removeItem('ao.qwin')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qdmore")
    out["load"] = pg.evaluate(STATE)
    dpast = pg.evaluate("JSON.parse(document.querySelector('#qcompleted .qdone').dataset.dpast)")
    out["entries"] = pg.evaluate(
        "[...document.querySelectorAll('#qcompleted .qdline')].reduce((n, l) => n + Number(l.dataset.n), 0)"
    ) + sum(s["n"] for s in dpast)

    # *+n more completed*: the one rest read, every line drawn
    reads.clear()
    pg.click("#qdmore")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["rest"] = {**pg.evaluate(STATE), "reads": rest()}

    # an anchor to an entry of a line past the thirty: the rest first, then the line, opened and ringed
    far = dpast[-1]["ids"][0].rpartition("#")[2]
    pg.goto("about:blank")
    reads.clear()
    pg.goto(url + "/queue#" + far, wait_until="load")
    pg.wait_for_function(WHOLE, timeout=20000)
    ring = ("() => { const l = document.querySelector('.qdline.qring'); return !!l"
            f" && l.dataset.ids.split(' ').some((x) => x.endsWith('#{far}'))"
            " && l.getBoundingClientRect().height > 0; }")
    pg.wait_for_function(ring, timeout=20000)
    out["anchor"] = {**pg.evaluate(STATE), "reads": rest()}

    # the switch in the address: every line a stub, none drawn, no line under them
    pg.goto(url + "/queue?filter=needs-you", wait_until="load")
    pg.wait_for_selector("#qcompleted .qdone[data-dpast]", state="attached")
    out["switch"] = pg.evaluate(STATE)
    # the switch pressed on a stubbed page: the rest read, the page whole, the lines hidden
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qdmore")
    reads.clear()
    pg.click('#qfilters a.qf[data-k="filter"]')
    pg.wait_for_function(WHOLE, timeout=20000)
    out["pick"] = {**pg.evaluate(STATE), "reads": rest()}
    pg.evaluate("localStorage.removeItem('ao.qpicks')")
    b.close()
print(json.dumps(out))
""".replace("    # HOLD\n", HOLD)


_LINES: dict = {}


@pytest.fixture
def served_lines(tmp_path, monkeypatch):
    """The seeded home with 45 Waiting cards and 98 day lines, its UI on a free port of its own."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, waiting=WAITING, day=DAY)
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


@pytest.fixture
def lines(served_lines, browser_python):
    """The script's one run, shared by the tests below."""
    if "out" not in _LINES:
        p = subprocess.run([browser_python, "-c", LINES, served_lines], capture_output=True, text=True, timeout=300)
        _LINES["out"] = (p.returncode, p.stdout, p.stderr)
    code, stdout, stderr = _LINES["out"]
    assert code == 0, stderr
    return json.loads(stdout)


def test_the_day_window_draws_thirty_lines_and_its_line_reads_the_rest(lines):
    load = lines["load"]
    assert load["lines"] == 30 and load["shown"] == 30 and load["stubbed"] and load["stubs"] == DAY - 30, load
    assert load["line"] == f"+{DAY - 30} more completed" and load["heading"] == f"({lines['entries']})", load
    assert not load["none"], load
    rest = lines["rest"]
    assert rest["lines"] == DAY and rest["shown"] == DAY and not rest["stubbed"] and rest["line"] == "", rest
    assert rest["reads"] == 1 and rest["heading"] == load["heading"], rest


def test_an_anchor_to_a_line_past_the_thirty_reads_the_rest_and_rings_it(lines):
    a = lines["anchor"]
    assert a["reads"] >= 1 and a["lines"] == DAY and not a["stubbed"], a


def test_the_switch_draws_no_line_and_its_pick_reads_the_page_whole(lines):
    sw = lines["switch"]
    assert sw["lines"] == 0 and sw["stubs"] == DAY and sw["line"] == "" and not sw["none"], sw
    pk = lines["pick"]
    assert pk["reads"] >= 1 and pk["lines"] == DAY and pk["shown"] == 0 and pk["line"] == "", pk


# TD-2428, §4.10 *A reference is drawn as a link*: a plain press on an entry link on the Queue, for an entry a ticket
# card holds as data (it draws no row for it), for one a stub names, and for another repo's same number held by no card.
# A home of this test's own: the seeded home, one entry of which is part of another, so that one card holds both.
def _parts(root: str) -> tuple[dict, list, dict]:
    repos, fleet, doing = _home(root)
    (reading,) = repos.values()
    member = next(e for e in reading["ledger"]["entries"] if e["id"] == "TD-1002")
    member["part_of"] = "TD-1001"
    return repos, fleet, doing


@pytest.fixture
def served_parts(tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, home=_parts)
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


REFS = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
WHOLE = ("() => { const q = document.querySelector('#qcards'), w = document.querySelector('#qwaiting');"
         " return !!q && !q.hasAttribute('data-past') && !!w && !w.hasAttribute('data-wpast'); }")
# a link as the renderer draws one, pressed inside the page's box, where the Queue's handler listens
PRESS = '''(qid) => { const a = document.createElement("a"); a.className = "reflink"; a.target = "_blank";
  a.href = "/queue#" + encodeURIComponent(qid); a.textContent = qid;
  document.querySelector("#queuepage").appendChild(a); a.click(); a.remove(); }'''
RINGED = "() => [...document.querySelectorAll('.qring')].map((e) => (e.closest('.qcard[data-card]') || e).dataset.card)"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    # HOLD
    pg = ctx.new_page()

    def load():
        pg.goto("about:blank")
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector("#qmore")
        pg.evaluate("window.qSame = 1")

    def landed(card):
        pg.wait_for_function(f"(c) => ({RINGED})().includes(c)", arg=card, timeout=20000)
        return {"same_document": pg.evaluate("window.qSame === 1"), "tabs": len(ctx.pages),
                "hash": pg.evaluate("decodeURIComponent(location.hash.slice(1))")}

    load()
    held = pg.evaluate('''() => { for (const c of document.querySelectorAll('#qcards > .qcard.tkt[data-entries]')) {
        const e = JSON.parse(c.dataset.entries).find((x) => !document.getElementById(x.q.split("#").pop()));
        if (e) return { q: e.q, card: c.dataset.card }; } return null; }''')
    out["held"] = held
    pg.evaluate(PRESS, held["q"])
    out["data"] = landed(held["card"])

    load()
    stub = pg.evaluate("JSON.parse(document.querySelector('#qcards').dataset.past)[50]")
    named = next(x for x in [*stub.get("ids", []), stub["id"]] if "#" in x)
    out["stubbed_before"] = pg.evaluate("(c) => !document.querySelector(`.qcard[data-card='${c}']`)", stub["id"])
    pg.evaluate(PRESS, named)
    pg.wait_for_function(WHOLE, timeout=20000)
    out["named"] = named
    out["stub"] = landed(stub["id"])

    load()
    other = "elsewhere#" + held["card"].split("#").pop()  # a row is drawn under this bare id
    pg.evaluate(PRESS, other)
    pg.wait_for_selector("#qhashmiss", timeout=20000)
    out["other"] = {"ringed": pg.evaluate(RINGED), "same_document": pg.evaluate("window.qSame === 1")}
    b.close()
print(json.dumps(out))
""".replace("    # HOLD\n", HOLD)


def test_a_reference_press_opens_the_entry_a_ticket_card_holds_or_a_stub_names(served_parts, browser_python):
    p = subprocess.run([browser_python, "-c", REFS, served_parts], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["data"] == {"same_document": True, "tabs": 1, "hash": got["held"]["q"]}, got
    assert got["stubbed_before"] and got["stub"] == {"same_document": True, "tabs": 1, "hash": got["named"]}, got
    # another repo's same number: no card of this repo's is taken for it, and the page says it is on none
    assert got["other"]["same_document"] and got["held"]["card"] not in got["other"]["ringed"], got
