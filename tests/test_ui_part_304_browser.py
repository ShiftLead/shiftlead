"""TD-3481, design §4.5 *Responsiveness* rule 4 *A re-read that would bring the same part brings no body* and *What the
bar leaves out*: the Queue's and a card's page's side of it, in a browser on `test_ui_reread_browser`'s seeded home.
Each case loads a page and answers its `part=1` reads as the server does (`ETag`, and `304` where `If-None-Match` is
it) over the reading the case edits. The server's side is `test_ui_part_etag`'s."""

# ruff: noqa: E501, F811 — the page's and the driver's statements read as one line each; `served` is a fixture
from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_reread_browser import INIT, served  # noqa: F401 — the seeded home's UI on a port of its own

pytestmark = pytest.mark.integration

# over `test_ui_reread_browser`'s: the reads logged with the validator each sent and the status it got, a body's parse
# (`text()`) and the compared forms counted
INIT_304 = r"""
(() => {
  const T = window.T;
  const hash = (s) => { let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return (h >>> 0).toString(16) + "-" + s.length; };
  T.tag = (html) => `W/"${hash(html)}"`;
  T.log = []; T.texts = 0; T.compared = 0;
  window.fetch = async (u, o) => {
    const s = String((u && u.url) || u);
    if (!/^\/(queue|card)/.test(s) || !s.includes("part=1")) return T.real(u, o);
    const inm = (o && o.headers && o.headers["If-None-Match"]) || "";
    const entry = { url: s, inm, status: 0 }; T.log.push(entry);
    let r;
    if (T.html === null) r = await T.real(u, o);
    else {
      const html = s.includes("open=up_next") && T.rest ? T.rest : T.html, tag = T.tag(html), g = T.gate;
      r = inm === tag ? new Response(null, { status: 304, headers: { ETag: tag } })
        : new Response(html, { status: 200, headers: { "Content-Type": "text/html", ETag: tag } });
      if (g) await g.p;
    }
    entry.status = r.status;
    const text = r.text.bind(r); r.text = () => { T.texts++; return text(); };
    return r;
  };
  addEventListener("DOMContentLoaded", () => { const c = AO.compared; AO.compared = (el) => { T.compared++; return c(el); }; });
  const last = () => T.log[T.log.length - 1];
  // one read, and what it did: the validator sent (whether one was), its status, the parse, compares and nodes gone
  T.r = async () => {
    T.texts = 0; T.compared = 0; T.left = []; const n = T.log.length;
    await T.read();
    const e = last();
    return { sent: T.log.length - n, inm: !!e.inm, status: e.status, texts: T.texts, compared: T.compared, gone: T.left.length };
  };
  T.titles = (d, id, words) => { T.card(id, d).querySelector(".qtitle").textContent = words; };
})();
"""

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, name, INIT = sys.argv[1], sys.argv[2], sys.stdin.read()
TWO, THREE, ONE = (f"samscrape#TD-{n}" for n in (20200, 20400, 20800))
CASES = {}
case = lambda f: CASES.setdefault(f.__name__, f)
card_path = lambda c: "/card/" + c.replace("#", "%23")

def load(pg, path="/queue", part=None):
    pg.goto(url + path, wait_until="load")
    pg.evaluate("(p) => T.ready(p)", part or path + ("&" if "?" in path else "?") + "part=1" + ("&win=day" if "/queue" in path else ""))

def whole(pg):
    # the page drawing Up next whole, its reading the rest's
    load(pg)
    pg.evaluate("async () => { T.rest = await (await T.real('/queue?part=1&win=day&open=up_next')).text(); }")
    pg.click("#qmore")
    pg.wait_for_function("() => !document.querySelector('#qcards').hasAttribute('data-past')")
    pg.evaluate("async () => { T.base = T.rest; T.put(null); await T.settle(); }")

ev = lambda pg, js, *a: pg.evaluate(js, *a)
read = lambda pg: pg.evaluate("T.r()")
bar = lambda pg: [pg.evaluate("T.bar()"), pg.evaluate("T.refresh()")]
hover = lambda pg, sel: (pg.locator(sel).first.scroll_into_view_if_needed(), pg.locator(sel).first.hover())
off = lambda pg: pg.mouse.move(2, 2)
head = lambda pg, g: pg.locator(f'.qgroup[data-group="{g}"] .qghead').first.click()
kb_focus = lambda pg, sel: (pg.keyboard.press("Tab"), pg.evaluate("(s) => { const e = document.querySelector(s); e.tabIndex = 0; e.focus(); }", sel))

@case
def quiet(pg):
    out = {}
    load(pg)
    out["first"] = read(pg)["status"]
    out["again"] = read(pg)
    # asked whole (a return to the tab): the held reading drawn whole, no body
    out["returned"] = ev(pg, "async () => { T.log = []; T.left = []; T.hide(true); T.hide(false); await T.settle(); return [T.log.map((e) => e.status), T.wholes() > 0]; }")
    out["hidden"] = ev(pg, "async () => { T.hide(true); T.left = []; await T.read(); const o = [T.log[T.log.length - 1].status, T.wholes() > 0]; T.hide(false); return o; }")
    return out

@case
def after_a_failure(pg):
    out = {}
    for key, path in (("queue", "/queue"), ("card", card_path(TWO))):
        load(pg, path)
        read(pg)
        if key == "queue":
            ev(pg, "async () => { T.put((d) => T.move(d, 9, 2)); await T.read(); }")
        else:
            ev(pg, "async (id) => { T.put((d) => T.decides(T.card(id, d), [...T.msgs(T.card(id, d)), 'm-new'])); await T.read(); }", TWO)
        was = bar(pg)
        ev(pg, "async () => { T.kept = T.html; T.html = '<div></div>'; await T.read(); }")
        dead = ev(pg, "T.bar()").startswith("not live")
        ev(pg, "() => { T.html = T.kept; }")
        got = read(pg)
        out[key] = {"dead": dead, "status": got["status"], "texts": got["texts"], "same": bar(pg) == was, "refresh": was[1]}
    return out

@case
def not_sent(pg):
    out = {}
    load(pg)
    read(pg)
    out["held"] = read(pg)["inm"]
    ev(pg, "() => { document.querySelector('.qgroup .qcard[data-card]').dataset.pressdrawn = '1'; }")
    out["pressdrawn"] = read(pg)["inm"]
    load(pg)
    read(pg)
    out["wider"] = ev(pg, "async () => { T.log = []; document.querySelector('#qcompleted .qwin[data-win=week]').click(); await T.settle(); return T.log.map((e) => [e.url.includes('win=week'), !!e.inm]); }")
    return out

@case
def rest(pg):
    load(pg)
    read(pg)
    ev(pg, "async () => { T.rest = await (await T.real('/queue?part=1&win=day&open=up_next')).text(); }")
    ev(pg, "() => { T.log = []; }")
    pg.click("#qmore")
    pg.wait_for_function("() => !document.querySelector('#qcards').hasAttribute('data-past')")
    asked = ev(pg, "T.log.filter((e) => e.url.includes('open=up_next')).map((e) => [e.inm, e.status])")
    got = ev(pg, "async () => { await T.settle(); await T.read(); const e = T.log[T.log.length - 1]; return [e.inm === T.tag(T.rest), e.status]; }")
    # a stubbed reading on the whole page is dropped, and the validator stands
    ev(pg, "async () => { T.kept = T.rest; T.rest = T.base; await T.read(); T.rest = T.kept; }")
    after = ev(pg, "async () => { await T.read(); const e = T.log[T.log.length - 1]; return [e.inm === T.tag(T.rest), e.status]; }")
    return {"asked": asked, "rest_tag": got, "after_dropped": after}

@case
def rank(pg):
    out = {}
    for key, status in (("landed", 200), ("refused", 409)):
        answer = lambda s: lambda r: r.fulfill(status=s, content_type="application/json", body="{}" if s == 200 else '{"detail": "no"}')
        pg.route("**/api/rank/move", answer(status))
        whole(pg)
        read(pg)
        ev(pg, "() => { T.shut(); AO.refreshInboxPage(); }")
        ev(pg, "async () => { await T.settle(); T.log = []; }")
        with pg.expect_response("**/api/rank/move"):
            ev(pg, "() => { document.querySelector('#qcards > .qcard[data-up] [data-move=down]').click(); }")
        ev(pg, "async () => { await T.settle(); }")
        ev(pg, "async () => { T.left = []; T.open(); await T.settle(); }")
        stale = ev(pg, "T.left.length")
        nxt = read(pg)
        then = read(pg)
        out[key] = {"stale_drawn": stale, "inm": nxt["inm"], "status": nxt["status"], "then": then["inm"]}
        pg.unroute("**/api/rank/move")
    return out

@case
def keep_lapses(pg):
    load(pg)
    read(pg)
    msg = ev(pg, '''() => { const r = [...document.querySelectorAll(".qgroup .qsec-read .mailrow[data-msg], .qgroup details.qread .mailrow[data-msg]")][0];
      const id = r.dataset.msg; AO.inflight[id] = { leaves: true, verb: 'done…', kind: 'left', until: Date.now() + 60000 }; r.remove(); return id; }''')
    live = read(pg)
    again = read(pg)
    ev(pg, "(m) => T.lapse(m)", msg)
    first = read(pg)
    counted = bar(pg)
    second = read(pg)
    return {"live": [live["inm"], again["inm"]], "first": [first["inm"], first["status"]], "counted": counted[1], "second": second["inm"]}

@case
def card_pressdrawn(pg):
    load(pg, card_path(TWO))
    read(pg)
    out = {"held": read(pg)["inm"]}
    ev(pg, "async (id) => { document.querySelector('.qgroup .qcard').dataset.pressdrawn = '1'; T.put((d) => T.titles(d, id, 'other words')); }", TWO)
    out["marked"] = read(pg)["inm"]
    out["mark"] = ev(pg, "document.querySelector('.qgroup .qcard').dataset.pressdrawn || ''")
    out["after"] = read(pg)["inm"]
    return out

@case
def passed_card(pg):
    load(pg)
    read(pg)
    card = ev(pg, "T.plain()")
    kb_focus(pg, f'.qgroup .qcard[data-card="{card}"] .qhead')
    ev(pg, "(id) => T.put((d) => T.titles(d, id, 'passed words'))", card)
    read(pg)
    waits = ev(pg, "(id) => T.card(id).dataset.waits || ''", card)
    held = read(pg)["inm"]
    ev(pg, "async () => { T.log = []; document.activeElement.blur(); await T.settle(); }")
    title = ev(pg, "(id) => T.card(id).querySelector('.qtitle').textContent", card)
    return {"waits": waits, "held_inm": held, "drawn": title, "reads": ev(pg, "T.log.length")}

@case
def passed_lines(pg):
    out = {}
    load(pg)
    promote = ("(w) => T.put((d) => { let p = d.querySelector('.qpromote'); if (!p) { p = d.createElement('div'); p.className = 'qpromote'; p.dataset.qid = 'promote-x';"
               " p.dataset.sha = 'abc'; d.querySelector('#qcompleted').prepend(p); } p.textContent = w; })")
    ev(pg, promote, "first words")
    read(pg)
    pg.click("#qrefresh")
    hover(pg, ".qpromote")
    ev(pg, "async () => { await T.settle(); }")
    ev(pg, promote, "later words")
    read(pg)
    held = read(pg)["inm"]
    ev(pg, "() => { T.log = []; }")
    off(pg)
    ev(pg, "async () => { await T.settle(); }")
    out["promote"] = [held, ev(pg, "document.querySelector('.qpromote').textContent"), ev(pg, "T.log.length")]
    load(pg)
    read(pg)
    key = ev(pg, "document.querySelector('.qdline[data-key]').dataset.key")
    sel = f'.qdline[data-key="{key}"]'
    kb_focus(pg, sel + " .qdhead")
    ev(pg, "(s) => T.put((d) => { d.querySelector(s + ' .qtitle').textContent = 'line words'; })", sel)
    read(pg)
    held = read(pg)["inm"]
    ev(pg, "async () => { T.log = []; document.activeElement.blur(); await T.settle(); }")
    out["line"] = [held, ev(pg, "(s) => document.querySelector(s + ' .qtitle').textContent", sel), ev(pg, "T.log.length")]
    return out

@case
def hidden_keeps_a_menu(pg):
    load(pg)
    read(pg)
    card = ev(pg, "() => { const c = [...document.querySelectorAll('#qcards > .qcard[data-card]')].find((c) => c.querySelector('details.qdots, details.more')); const d = c.querySelector('details.qdots, details.more'); d.open = true; return c.dataset.card; }")
    ev(pg, "(id) => T.put((d) => T.titles(d, id, 'menu words'))", card)
    ev(pg, "async () => { T.hide(true); await T.read(); }")
    old = ev(pg, "(id) => T.card(id).querySelector('.qtitle').textContent", card)
    held = read(pg)["inm"]
    ev(pg, "async (id) => { T.log = []; T.card(id).querySelector('details[open]').open = false; await T.settle(); }", card)
    # the page stays hidden, so no read is asked: the menu's closing draws the card from the held reading
    return {"kept": old != "menu words", "held_inm": held, "drawn": ev(pg, "(id) => T.card(id).querySelector('.qtitle').textContent", card), "reads": ev(pg, "T.log.length")}

@case
def count_follows_folds(pg):
    out = {}
    load(pg)
    read(pg)
    head(pg, "up_next")
    ev(pg, "async (from) => { const id = T.plain(); T.put((d) => T.firstDecide(d, id, from, 'm-new')); await T.read(); }", ONE)
    out["folded"] = bar(pg)
    ev(pg, "() => { T.log = []; T.compared = 0; }")
    head(pg, "up_next")
    out["opened"] = bar(pg) + [ev(pg, "T.log.length"), ev(pg, "T.compared")]
    got = read(pg)
    out["after_304"] = [got["status"], bar(pg)]
    head(pg, "up_next")
    out["folded_again"] = bar(pg)
    # a fold while the bar reads not live leaves its words; the 304 that ends it counts by the fold as it stands
    ev(pg, "async () => { T.kept = T.html; T.html = '<div></div>'; await T.read(); T.html = T.kept; }")
    head(pg, "up_next")
    out["dead"] = ev(pg, "T.bar()").startswith("not live")
    read(pg)
    out["back"] = bar(pg)
    # a whole draw's bar counts nothing, whatever is folded
    head(pg, "up_next")
    pg.evaluate("() => { const b = document.querySelector('#qbar button'); b.hidden = false; b.click(); }")
    out["whole"] = bar(pg)
    return out

@case
def count_follows_completed_and_a_jump(pg):
    out = {}
    load(pg)
    read(pg)
    # (a kept card holds its group open whatever the fold remembers: the seeded ones give up the mark here)
    ev(pg, "() => document.querySelectorAll('#qcompleted .qcard.g-kept').forEach((c) => c.classList.remove('g-kept'))")
    head(pg, "completed")
    ev(pg, "async () => { T.put((d) => { const p = d.createElement('div'); p.className = 'qpromote'; p.dataset.qid = 'promote-x'; p.dataset.sha = 'abc'; p.textContent = 'green'; d.querySelector('#qcompleted').prepend(p); }); await T.read(); }")
    out["folded"] = bar(pg)
    head(pg, "completed")
    out["opened"] = bar(pg)
    load(pg)
    read(pg)
    head(pg, "up_next")
    ev(pg, "async (from) => { const id = T.id = T.plain(); T.put((d) => T.firstDecide(d, id, from, 'm-new')); await T.read(); }", ONE)
    was = bar(pg)
    ev(pg, "async () => { location.hash = '#' + encodeURIComponent(T.id); await T.settle(); }")
    out["jump"] = [was[1], bar(pg)]
    return out

@case
def count_follows_a_pick(pg):
    whole(pg)
    read(pg)
    ev(pg, "async (from) => { const id = T.id = T.plain(); T.put((d) => T.firstDecide(d, id, from, 'm-new')); T.rest = null; await T.read(); }", ONE)
    counted = bar(pg)
    pg.fill("#qfindbox", "zzzz-nothing")
    pg.wait_for_timeout(500)
    hidden = bar(pg)
    pg.fill("#qfindbox", "")
    pg.wait_for_timeout(500)
    return {"counted": counted, "hidden": hidden, "dropped": bar(pg)}

@case
def card_304(pg):
    load(pg, card_path(TWO))
    read(pg)
    ev(pg, "async (id) => { T.put((d) => T.decides(T.card(id, d), [...T.msgs(T.card(id, d)), 'm-new'])); await T.read(); }", TWO)
    was = bar(pg)
    kb_focus(pg, ".qgroup .qcard .qhead")
    out = {"counted": was[1]}
    out["hidden"] = ev(pg, "async () => { T.hide(true); T.left = []; T.log = []; await T.read(); return [T.log[0].status, T.left.length]; }")
    out["hidden_bar"] = bar(pg) == was
    out["hidden_focus"] = ev(pg, "document.activeElement.classList.contains('qhead')")
    ev(pg, "async () => { T.hide(false); await T.settle(); }")
    # a box open: a read asked whole draws nothing
    ev(pg, "() => { const d = document.createElement('dialog'); d.id = 'mine'; document.body.appendChild(d); d.showModal(); }")
    out["box"] = ev(pg, "async () => { T.left = []; T.log = []; T.show(); await T.settle(); return [T.log[0].status, T.left.length]; }")
    ev(pg, "async () => { document.querySelector('#mine').remove(); await T.settle(); }")
    out["asked_whole"] = ev(pg, "async () => { T.left = []; T.show(); await T.settle(); return T.left.length > 0; }")
    out["after"] = bar(pg)[1]
    # an id that left: marked gone, the page never navigating
    ev(pg, "async () => { T.put((d) => { d.querySelector('#cardfound').dataset.found = ''; d.querySelector('.qgroup').remove(); }); await T.read(); }")
    path = ev(pg, "location.pathname")
    out["left_hidden"] = ev(pg, "async (p) => { T.hide(true); T.left = []; T.log = []; await T.read(); return [T.log[0].status, T.left.length, location.pathname === p]; }", path)
    out["left"] = ev(pg, "async (p) => { T.log = []; T.show(); await T.settle(); return [T.log[0].status, location.pathname === p, !!document.querySelector('.qgonew')]; }", path)
    return out

@case
def card_hidden_draws_what_waited(pg):
    load(pg, card_path(TWO))
    read(pg)
    unit = ".qgroup .qcard .mailrow[data-msg]"
    msg = ev(pg, "(s) => document.querySelector(s).dataset.msg", unit)
    hover(pg, unit)
    ev(pg, "(m) => T.put((d) => { d.querySelector(`.mailrow[data-msg='${m}']`).append(' waited words'); })", msg)
    read(pg)
    held = ev(pg, "(s) => document.querySelector(s).textContent.includes('waited words')", unit)
    ev(pg, "async () => { T.log = []; T.hide(true); await T.settle(); }")
    return {"held": held, "drawn": ev(pg, "(s) => document.querySelector(s).textContent.includes('waited words')", unit), "reads": ev(pg, "T.log.length")}

@case
def card_with_no_card(pg):
    sent = []
    pg.on("request", lambda r: sent.append(r.headers.get("if-none-match", "")) if "/card/" in r.url and "part=1" in r.url else None)
    pg.goto(url + "/card/samscrape%23TD-999999", wait_until="load")
    pg.wait_for_url("**/queue#*", timeout=20000)
    return {"sent": sent, "at": pg.url.partition("/queue")[2].startswith("#")}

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

ONE_304 = {"sent": 1, "inm": True, "status": 304, "texts": 0, "compared": 0, "gone": 0}


def _run(browser_python, url, name):
    p = subprocess.run(
        [browser_python, "-c", RUN, url, name], input=INIT + INIT_304, capture_output=True, text=True, timeout=240
    )
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    return out["got"]


def test_a_304_parses_and_draws_nothing_unless_asked_whole_or_hidden(served, browser_python):
    got = _run(browser_python, served, "quiet")
    assert got["first"] == 200 and got["again"] == ONE_304
    assert got["returned"] == [[304], True] and got["hidden"] == [304, True]


def test_a_304_after_a_failed_read_brings_the_bar_back_with_what_waited(served, browser_python):
    got = _run(browser_python, served, "after_a_failure")
    for page in got.values():
        assert page == {"dead": True, "status": 304, "texts": 0, "same": True, "refresh": True}


def test_no_validator_over_a_press_drawn_card_or_for_a_wider_window(served, browser_python):
    got = _run(browser_python, served, "not_sent")
    assert got == {"held": True, "pressdrawn": False, "wider": [[True, False]]}


def test_up_nexts_rest_gives_the_validator_and_a_dropped_answer_leaves_it(served, browser_python):
    assert _run(browser_python, served, "rest") == {
        "asked": [["", 200]],
        "rest_tag": [True, 304],
        "after_dropped": [True, 304],
    }


def test_a_rank_move_drops_the_validator_until_a_body_is_taken(served, browser_python):
    got = _run(browser_python, served, "rank")
    for way in got.values():
        assert way == {"stale_drawn": 0, "inm": False, "status": 200, "then": True}


def test_a_presss_keep_owes_a_body_after_it_ends(served, browser_python):
    assert _run(browser_python, served, "keep_lapses") == {
        "live": [False, False],
        "first": [False, 200],
        "counted": True,
        "second": True,
    }


def test_a_cards_patch_takes_the_press_mark_off(served, browser_python):
    assert _run(browser_python, served, "card_pressdrawn") == {"held": True, "marked": False, "mark": "", "after": True}


def test_a_passed_over_card_is_drawn_at_the_focuss_leaving_with_no_read(served, browser_python):
    assert _run(browser_python, served, "passed_card") == {
        "waits": "1",
        "held_inm": False,
        "drawn": "passed words",
        "reads": 0,
    }


def test_a_passed_over_line_is_drawn_when_the_pointer_or_focus_leaves(served, browser_python):
    assert _run(browser_python, served, "passed_lines") == {
        "promote": [False, "later words", 0],
        "line": [False, "line words", 0],
    }


def test_a_hidden_draw_that_keeps_a_menu_card_owes_it(served, browser_python):
    assert _run(browser_python, served, "hidden_keeps_a_menu") == {
        "kept": True,
        "held_inm": False,
        "drawn": "menu words",
        "reads": 0,
    }


def test_the_bar_counts_by_the_folds_as_they_stand_with_no_read(served, browser_python):
    got = _run(browser_python, served, "count_follows_folds")
    up_to_date = ["● live · up to dateRefresh", False]  # the hidden button's word is in the text
    assert got["folded"] == up_to_date
    assert "new ask" in got["opened"][0] and got["opened"][1:] == [True, 0, 0]
    assert got["after_304"] == [304, got["opened"][:2]]
    assert got["folded_again"] == up_to_date
    assert got["dead"] and got["back"] == got["opened"][:2]
    assert got["whole"] == up_to_date


def test_the_promote_lines_count_and_a_jumps_opening(served, browser_python):
    got = _run(browser_python, served, "count_follows_completed_and_a_jump")
    assert got["folded"][1] is False and "1 new" in got["opened"][0]
    assert got["jump"][0] is False and "new ask" in got["jump"][1][0]


def test_a_pick_that_hides_a_counted_card_and_is_dropped(served, browser_python):
    got = _run(browser_python, served, "count_follows_a_pick")
    assert "new ask" in got["counted"][0] and got["hidden"][1] is False and got["dropped"] == got["counted"]


def test_a_cards_page_304_draws_only_where_asked_whole_with_no_box(served, browser_python):
    assert _run(browser_python, served, "card_304") == {
        "counted": True,
        "hidden": [304, 0],
        "hidden_bar": True,
        "hidden_focus": True,
        "box": [304, 0],
        "asked_whole": True,
        "after": False,
        "left_hidden": [304, 0, True],
        "left": [304, True, True],
    }


def test_a_cards_page_draws_what_waited_under_the_pointer_at_its_hiding(served, browser_python):
    assert _run(browser_python, served, "card_hidden_draws_what_waited") == {"held": False, "drawn": True, "reads": 0}


def test_a_card_page_with_no_card_sends_no_validator_and_goes_on(served, browser_python):
    assert _run(browser_python, served, "card_with_no_card") == {"sent": [""], "at": True}
