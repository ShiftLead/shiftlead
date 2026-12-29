# ruff: noqa: E501, F811 — the page's and the driver's statements read as one line each; `served` is a fixture
"""TD-4494, design §4.5 *Responsiveness* rule 4 *The load's own work after the first paint*: the Queue's served reading
is parsed and recorded in idle steps after the first paint, and each list a page carries as data is parsed once. In a
browser on `test_ui_reread_browser`'s seeded home at the live counts, the page's idle callbacks held in a queue that
the case runs, or never runs."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_part_304_browser import INIT_304
from test_ui_reread_browser import INIT, served  # noqa: F401 — the seeded home's UI on a port of its own

pytestmark = pytest.mark.integration

# the idle callbacks held; the parses of a whole part's markup (the served one, and each body a read brings) and the records taken counted from before the page's script runs,
# with each `JSON.parse` of a text
HOLD = r"""
(() => {
  window.qIdle = [];
  window.requestIdleCallback = (f) => window.qIdle.push(f);
  const B = window.qBoot = { parses: 0, compared: [], json: {} };
  const d = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML");
  Object.defineProperty(Element.prototype, "innerHTML", { ...d, set(v) {
    if (this instanceof HTMLTemplateElement && String(v).includes('id="qcounts"')) B.parses++;
    d.set.call(this, v);
  } });
  const parse = JSON.parse;
  JSON.parse = (t, ...a) => { B.json[t] = (B.json[t] || 0) + 1; return parse(t, ...a); };
  let ao;
  Object.defineProperty(window, "AO", { get: () => ao, set: (v) => {
    ao = v;
    let compared, queue;
    Object.defineProperty(v, "compared", { get: () => compared, set: (f) => {
      if (B.bare) { compared = f; return; }  // `INIT_304` counts over this one
      compared = (el) => { const r = f(el); B.compared.push(r); return r; }; B.bare = f; } });
    Object.defineProperty(v, "queue", { get: () => queue, set: (f) => {
      queue = () => {
        B.served = document.querySelector("#queuelists").innerHTML;
        f();
        B.atReturn = [B.parses, B.compared.length];
      };
    } });
  } });
})();
"""

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, name, INIT = sys.argv[1], sys.argv[2], sys.stdin.read()
CASES = {}
case = lambda f: CASES.setdefault(f.__name__, f)

def load(pg):
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_function("window.qIdle.length > 0")

def reads(pg):
    load(pg)
    pg.evaluate("(p) => T.ready(p)", "/queue?part=1&win=day")

parses = lambda pg: pg.evaluate("qBoot.parses")
STEPS = "() => { let n = 0; while (qIdle.length) { qIdle.shift()(); n++; } return n; }"

@case
def steps(pg):
    load(pg)
    out = {"at_return": pg.evaluate("qBoot.atReturn")}
    out["first"] = pg.evaluate("() => { qIdle.shift()(); return [qBoot.parses, qBoot.compared.length, qIdle.length]; }")
    pg.evaluate(STEPS)
    # what a whole draw of the served markup records: every drawn card, line and promote line, the first of each key
    out["same"] = pg.evaluate('''() => {
      const t = document.createElement("template"); t.innerHTML = qBoot.served;
      const all = (s) => [...t.content.querySelectorAll(s)], seen = new Set(), want = [];
      [["card:", ".qgroup .qcard[data-card]", (e) => e.dataset.card],
       ["line:", ".qdline[data-key], .qother[data-key]", (e) => (e.classList.contains("qother") ? "other:" : "done:") + e.dataset.key],
       ["promote:", ".qpromote[data-qid]", (e) => e.dataset.qid]].forEach(([kind, sel, key]) => all(sel).forEach((e) => {
        const k = kind + key(e); if (!seen.has(k)) { seen.add(k); want.push(qBoot.bare(e)); } }));
      const got = qBoot.compared;
      return { want: want.length, got: got.length, equal: want.every((w, i) => w === got[i]),
        cards: all(".qgroup .qcard[data-card]").length, lines: all(".qdline[data-key]").length };
    }''')
    return out

@case
def one_card(pg):
    reads(pg)
    out = {"before": parses(pg)}
    out["got"] = pg.evaluate('''async () => { const id = T.plain(); T.put((d) => { T.card(id, d).querySelector(".qtitle").textContent = "other words"; });
      await T.read(); const g = T.gone().filter((x) => x !== "qplace");
      return { one: g.length === 1 && g[0] === "whole " + id, says: T.card(id).querySelector(".qtitle").textContent }; }''')
    out["after"] = parses(pg)
    return out

@case
def not_modified(pg):
    reads(pg)
    out = {"before": parses(pg)}
    out["got"] = pg.evaluate('''async () => { T.html = null; T.log = []; T.left = []; T.hide(true); await T.settle(); await T.read();
      const e = T.log[T.log.length - 1]; const o = { status: e.status, inm: !!e.inm, drawn: T.wholes() > 0,
        cards: document.querySelectorAll("#qcards > .qcard[data-card]").length }; T.hide(false); return o; }''')
    out["after"] = parses(pg)
    return out

@case
def rank(pg):
    pg.route("**/api/rank/move", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
    load(pg)
    ORDER = "() => [...document.querySelectorAll('#qcards > .qcard[data-up]')].map((c) => c.dataset.card)"
    was, out = pg.evaluate(ORDER), {"before": parses(pg)}
    with pg.expect_response("**/api/rank/move"):
        pg.evaluate("() => [...document.querySelectorAll('#qcards > .qcard[data-up] [data-move=down]')].find((b) => !b.disabled).click()")
    out["moved"] = pg.evaluate(ORDER) != was
    out["after"] = parses(pg)
    # the reading moved with the page: the bar, recounted on a fold, counts no card moved
    pg.locator('.qgroup[data-group="waiting"] .qghead').first.click()
    out["bar"] = pg.inner_text("#qbar")
    return out

@case
def stub_status(pg):
    reads(pg)
    return pg.evaluate('''async () => {
      const q = () => document.querySelector("#qcards"), card = [...q().querySelectorAll(":scope > .qcard[data-card]")].find((c) => c.dataset.status !== "steer");
      const id = card.dataset.card, was = card.dataset.status || "";
      // the reading holds this drawn card only as a stub with another status
      T.put((d) => { const b = d.querySelector("#qcards"), c = T.card(id, d);
        b.dataset.past = JSON.stringify([{ id, status: "steer" }, ...JSON.parse(b.dataset.past || "[]")]); c.remove(); });
      await T.read();
      const written = T.card(id).dataset.status;
      while (qIdle.length) qIdle.shift()();  // no step left takes a record of the card as served, over what was written
      T.put(null); await T.read();
      return { was, written, back: T.card(id).dataset.status || "" };
    }''')

@case
def fold(pg):
    load(pg)
    out = {"before": parses(pg)}
    pg.locator('.qgroup[data-group="waiting"] .qghead').first.click()
    out["after"] = parses(pg)
    out["bar"] = pg.inner_text("#qbar")
    return out

@case
def wider(pg):
    load(pg)
    out = {"before": parses(pg)}
    pg.evaluate("() => document.querySelector('#qcompleted .qwin[data-win=week]').click()")
    pg.wait_for_function("() => document.querySelector('#qcompleted').dataset.loaded === 'week'", timeout=20000)
    out["after"] = parses(pg)
    return out

@case
def once(pg):
    load(pg)
    pg.evaluate(STEPS)
    pg.locator('.qgroup[data-group="waiting"] .qghead').first.click()  # a recount, which reads the reading's data
    return pg.evaluate('''() => {
      const texts = [["#qwaiting", "wpast"], ["#qcards", "past"], ["#qcompleted .qdone", "dpast"], ["#qcards", "upnext"],
        ["#qcards", "uprank"], ["#qwaiting", "waiting"]].map(([s, a]) => [a, (document.querySelector(s) || { dataset: {} }).dataset[a]])
        .filter(([, t]) => t && t.length > 2);
      return texts.map(([a, t]) => [a, qBoot.json[t] || 0]);
    }''')

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    ctx.add_init_script(INIT)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(f"{pg.url}: {e}"))
    got = CASES[name](pg)
    b.close()
print(json.dumps({"got": got, "errs": errs}))
"""


def _run(browser_python, url, name):
    p = subprocess.run(
        [browser_python, "-c", RUN, url, name],
        input=INIT + INIT_304 + HOLD,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    return out["got"]


def test_the_boot_parses_and_records_nothing_and_the_steps_record_every_drawn_node(served, browser_python):
    got = _run(browser_python, served, "steps")
    assert got["at_return"] == [0, 0]
    assert got["first"] == [1, 0, 1], "the parse is a task of its own"
    same = got["same"]
    assert same["cards"] >= 30 and same["lines"] > 0
    assert same["got"] == same["want"] and same["equal"], same


def test_each_list_a_page_carries_as_data_is_parsed_once(served, browser_python):
    got = _run(browser_python, served, "once")
    assert {a for a, _ in got} >= {"past", "upnext", "uprank", "wpast"}, got
    assert [n for _, n in got] == [1] * len(got), got


def test_a_re_read_before_any_step_swaps_the_one_card_that_changed(served, browser_python):
    got = _run(browser_python, served, "one_card")
    # two parses: the served reading, on demand, and the body the read brought
    assert got == {"before": 0, "got": {"one": True, "says": "other words"}, "after": 2}


def test_a_304_before_any_step_draws_as_after_them(served, browser_python):
    got = _run(browser_python, served, "not_modified")
    assert got["got"]["status"] == 304 and got["got"]["inm"] and got["got"]["drawn"]
    # two parses: the served reading, on demand, and the whole draw's own copy of it
    assert got["got"]["cards"] == 30 and (got["before"], got["after"]) == (0, 2)


def test_a_rank_move_before_any_step_moves_the_page_and_the_reading(served, browser_python):
    got = _run(browser_python, served, "rank")
    assert got["moved"] and (got["before"], got["after"]) == (0, 1)
    assert "up to date" in got["bar"], got["bar"]


def test_a_stubs_status_written_into_a_card_is_not_undone_by_a_later_record(served, browser_python):
    got = _run(browser_python, served, "stub_status")
    assert got["written"] == "steer" != got["was"]
    assert got["back"] == got["was"], "the card written in place is swapped back to what the reading draws"


def test_a_group_folded_before_any_step_recounts_the_bar(served, browser_python):
    got = _run(browser_python, served, "fold")
    assert (got["before"], got["after"]) == (0, 1) and "up to date" in got["bar"]


def test_a_wider_window_before_any_step_draws(served, browser_python):
    assert _run(browser_python, served, "wider") == {"before": 0, "after": 2}  # the served reading, and the body
