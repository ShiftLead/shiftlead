# ruff: noqa: E501, F811 — the page's and the driver's statements read as one line each; `served` is a fixture
"""TD-4495, design §4.5 *Responsiveness* rule 4 *What is out of the window is laid out after the paint*: a load of the
Queue that starts at the top skips the cards and lines out of the window, the idle steps lay them out, and whatever reads
a place lays out the rest first. In a browser on `test_ui_reread_browser`'s seeded home at the live counts, the page's
idle callbacks held in a queue that the case runs, or never runs."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_reread_browser import INIT, served  # noqa: F401 — the seeded home's UI on a port of its own

pytestmark = pytest.mark.integration

HOLD = r"""
(() => {
  window.qIdle = []; window.requestIdleCallback = (f) => window.qIdle.push(f);
  window.qCompared = [];
  window.qMarked = false;  // whether the root ever carried `data-soon`, however soon it was taken off
  new MutationObserver(() => { window.qMarked = true; }).observe(document, { subtree: true, attributes: true, attributeFilter: ["data-soon"] });
  let ao;
  Object.defineProperty(window, "AO", { get: () => ao, set: (v) => {
    ao = v;
    let compared;
    Object.defineProperty(v, "compared", { get: () => compared, set: (f) => {
      compared = (el) => { const r = f(el); window.qCompared.push(r); return r; }; } });
  } });
})();
"""

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, name, INIT = sys.argv[1], sys.argv[2], sys.stdin.read()
CASES = {}
case = lambda f: CASES.setdefault(f.__name__, f)

SOON = "() => document.documentElement.dataset.soon !== undefined"
EVER = "() => window.qMarked"
# each card's and line's place on the page, and the page's height
PLACES = "() => ({ h: document.documentElement.scrollHeight, at: [...document.querySelectorAll('#queuelists .qcard[data-card], #queuelists .qdline:not([hidden])')].map((c) => [c.dataset.card || c.dataset.key, Math.round(c.getBoundingClientRect().top + scrollY)]) })"
# whether a card's contents are drawn (a skipped card's are not)
DRAWN = "([sel, i]) => { const cs = document.querySelectorAll(sel); const c = cs[i < 0 ? cs.length + i : i]; return c.querySelector('.qhead').checkVisibility({ contentVisibilityAuto: true }); }"
MARKS = "() => [document.documentElement.dataset.soon !== undefined, document.querySelectorAll('#queuelists [data-laid]').length]"
STEPS = "() => { let n = 0; while (qIdle.length) { qIdle.shift()(); n++; } return n; }"
# the cards that are boxed on the page and not drawn
SKIPPED = "() => [...document.querySelectorAll('#queuelists .qcard[data-card]')].filter((c) => c.getClientRects().length && !c.querySelector('.qhead').checkVisibility({ contentVisibilityAuto: true })).map((c) => c.dataset.card)"
# the id of the card far down Up next
FAR = "() => [...document.querySelectorAll('#qupnext .qcard[data-card]')].at(-1).dataset.card"
# the topmost card in the window, and where it is
TOP = "() => { const c = [...document.querySelectorAll('#queuelists .qcard[data-card]')].find((c) => c.getBoundingClientRect().bottom > 0 && c.getBoundingClientRect().height > 0); return [c.dataset.card, Math.round(c.getBoundingClientRect().top)]; }"
AT = "(id) => { const r = document.querySelector(`#queuelists .qcard[data-card='${id}']`).getBoundingClientRect(); return [Math.round(r.top), Math.round(r.bottom)]; }"

CARDS, UPNEXT = "#queuelists .qcard[data-card]", "#qupnext .qcard[data-card]"

def load(pg, path="/queue"):
    pg.goto(url + path, wait_until="load")
    pg.wait_for_function("window.qIdle.length > 0")

def frames(pg):
    pg.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")

def scroll_to(pg, i):
    # the card a third down Up next, put near the window's top by the browser's own scroll
    pg.evaluate("(i) => { const cs = document.querySelectorAll('#qupnext .qcard[data-card]'); cs[i].scrollIntoView(); }", i)
    frames(pg)
    pg.evaluate("window.scrollBy(0, -100)")
    frames(pg)

@case
def skipped(pg):
    load(pg)
    out = {"soon": pg.evaluate(SOON), "first": pg.evaluate(DRAWN, [CARDS, 0]), "far": pg.evaluate(DRAWN, [UPNEXT, -1])}
    out["steps"] = pg.evaluate(STEPS)
    out["marks"] = pg.evaluate(MARKS)
    out["skipped"] = pg.evaluate(SKIPPED)
    out["places"] = pg.evaluate(PLACES)
    # the page loaded whole: a stored card to return to
    pg.evaluate("sessionStorage.setItem('qcardfrom', JSON.stringify({ card: 'x' }))")
    load(pg)
    out["whole"] = {"soon": pg.evaluate(SOON), "far": pg.evaluate(DRAWN, [UPNEXT, -1]), "skipped": pg.evaluate(SKIPPED), "places": pg.evaluate(PLACES)}
    return out

@case
def scrolled(pg, anchor=True):
    # the person scrolls before the steps end: what they are looking at stays while the cards above are laid out
    load(pg)
    if not anchor:  # a browser that does not anchor its scroll: the steps hold the place themselves
        pg.add_style_tag(content="* { overflow-anchor: none !important; }")
    scroll_to(pg, 12)
    was = pg.evaluate(TOP)
    moved = []
    while pg.evaluate("qIdle.length"):
        pg.evaluate("() => { qIdle.shift()(); }")
        frames(pg)
        moved.append(pg.evaluate(AT, was[0])[0] - was[1])
    return {"soon": pg.evaluate(SOON), "moved": max(map(abs, moved)), "steps": len(moved)}

@case
def unanchored(pg):
    return scrolled(pg, False)

@case
def part_run(pg):
    # a few cards a step, in the page's order, none of them in a reading
    load(pg)
    pg.evaluate("p => T.ready(p)", "/queue?part=1&win=day")
    pg.evaluate("() => { qIdle.shift()(); }")  # the parse
    while pg.evaluate("document.querySelectorAll('#queuelists .qcard[data-laid]').length") == 0:
        pg.evaluate("() => { qIdle.shift()(); }")
    out = {"step_cards": pg.evaluate("document.querySelectorAll('#queuelists .qcard[data-laid]').length"),
           "soon": pg.evaluate(SOON), "in_reading": "data-laid" in pg.evaluate("T.base")}
    pg.evaluate(STEPS)
    pg.evaluate("() => T.read()")
    out["recorded"] = pg.evaluate("qCompared.length")
    out["marked"] = pg.evaluate("qCompared.filter((c) => c.includes('data-laid')).length")
    out["left"] = pg.evaluate("T.left.length")
    return out

@case
def hash_load(pg):
    load(pg)
    pg.evaluate(STEPS)
    far = pg.evaluate(FAR)
    pg.goto(url + "/static/manifest.webmanifest")
    load(pg, "/queue#" + far.split("#")[-1])
    return {"soon": pg.evaluate(EVER), "at": pg.evaluate(AT, far), "ring": pg.evaluate("!!document.querySelector('.qring')")}

@case
def back_offset(pg):
    load(pg)
    scroll_to(pg, 12)
    was = pg.evaluate(TOP)
    out = {"held_soon": pg.evaluate(SOON)}
    pg.goto(url + "/static/manifest.webmanifest")
    pg.go_back(wait_until="load")
    pg.wait_for_function("window.qIdle.length > 0")
    frames(pg)
    out.update({"soon": pg.evaluate(EVER), "was": was, "now": pg.evaluate(TOP)})
    return out

@case
def card_return(pg):
    load(pg)
    scroll_to(pg, 12)
    link = "#qupnext .qcard[data-card] >> nth=13"
    cid = pg.locator(link).get_attribute("data-card")
    was = pg.evaluate(AT, cid)
    pg.locator(link).locator("a[data-cardhref]").first.click()
    pg.wait_for_url("**/card/**")
    pg.go_back(wait_until="load")
    pg.wait_for_function("window.qIdle.length > 0")
    frames(pg)
    pg.wait_for_timeout(500)
    return {"soon": pg.evaluate(EVER), "was": was, "now": pg.evaluate(AT, cid)}

def menu(pg, press):
    load(pg)
    scroll_to(pg, 12)
    soon = pg.evaluate(SOON)
    card = pg.locator("#qupnext .qcard[data-card]").nth(14)
    summary = card.locator(".qhead details.qdots > summary")
    if press == "press":
        summary.click()
    else:
        summary.focus()
        pg.keyboard.press("Enter")
    frames(pg)
    # every corner of the open menu is the menu's own: nothing cuts it off
    return {"soon_before": soon, **card.evaluate('''(c) => { const m = c.querySelector(".qhead details.qdots .menu"), r = m.getBoundingClientRect();
      return { laid: c.dataset.laid !== undefined || document.documentElement.dataset.soon === undefined, whole: r.height > 40 && [[r.left + 3, r.top + 3], [r.right - 3, r.top + 3], [r.left + 3, r.bottom - 3], [r.right - 3, r.bottom - 3]]
        .every(([x, y]) => m.contains(document.elementFromPoint(x, y))) }; }''')}

@case
def menu_press(pg):
    return menu(pg, "press")

@case
def menu_key(pg):
    return menu(pg, "key")

def held(pg, act, whole):
    load(pg)
    if whole:
        pg.evaluate(STEPS)
    pg.evaluate("p => T.ready(p)", "/queue?part=1&win=day")
    scroll_to(pg, 12)
    was = pg.evaluate(TOP)
    soon = pg.evaluate(SOON)
    pg.evaluate(act)
    frames(pg)
    pg.wait_for_timeout(300)
    return {"soon_before": soon, "marks": pg.evaluate(MARKS), "was": was, "now": pg.evaluate(AT, was[0])[0]}

@case
def reread(pg, whole=False):
    return held(pg, "async () => { await T.read(); }", whole)

@case
def lay_rest(pg, whole=False):
    return held(pg, "() => AO.qLayRest()", whole)

@case
def drag(pg, whole=False):
    return held(pg, "() => document.querySelectorAll('#qupnext .qcard .qgrip[draggable]')[13].dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: new DataTransfer() }))", whole)

def move(pg, how, status, whole):
    pg.route("**/api/rank/move", lambda r: r.fulfill(status=status, content_type="application/json", body='{"detail": "no"}'))
    load(pg)
    if whole:
        pg.evaluate(STEPS)
    scroll_to(pg, 12)
    card = pg.locator("#qupnext .qcard[data-card]").nth(14)
    cid = card.get_attribute("data-card")
    was, soon = pg.evaluate(AT, cid)[0], pg.evaluate(SOON)
    pg.evaluate('''([id, how]) => { const c = document.querySelector(`#qupnext .qcard[data-card='${id}']`);
      const b = how === "menu" ? (c.querySelector("details.qdots").open = true, c.querySelector("details.qdots .qmove[data-move=down]")) : c.querySelector(".qmove[data-move=down]");
      b.click(); }''', [cid, how])
    pg.wait_for_timeout(600)
    if status != 200:  # a busy machine answers late: the refusal's line, then the end of the slide back
        pg.wait_for_function("() => document.querySelector('#qwhy')?.hidden === false")
        pg.wait_for_function("() => [...document.querySelectorAll('#qupnext .qcard[data-card]')].every((c) => !c.getAnimations().length)")
    frames(pg)
    return {"soon_before": soon, "marks": pg.evaluate(MARKS), "was": was, "now": pg.evaluate(AT, cid)[0]}

@case
def move_arrow(pg, whole=False):
    return move(pg, "arrow", 200, whole)

@case
def move_menu(pg, whole=False):
    return move(pg, "menu", 200, whole)

@case
def move_refused(pg, whole=False):
    return move(pg, "arrow", 409, whole)

@case
def find_landing(pg):
    load(pg)
    far, soon = pg.evaluate(FAR), pg.evaluate(SOON)
    pg.evaluate("(q) => { const b = document.querySelector('#qfindbox'); b.value = q; b.form.requestSubmit(); }", far.split("#")[-1])
    pg.evaluate("(id) => history.pushState(null, '', '/queue' + location.search + '#' + id)", far.split("#")[-1])
    pg.evaluate("() => window.dispatchEvent(new HashChangeEvent('hashchange'))")
    frames(pg)
    return {"soon_before": soon, "marks": pg.evaluate(MARKS), "at": pg.evaluate(AT, far)}

@case
def leave(pg):
    load(pg)
    scroll_to(pg, 12)
    was, soon = pg.evaluate(TOP), pg.evaluate(SOON)
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    return {"soon_before": soon, "marks": pg.evaluate(MARKS), "was": was, "now": pg.evaluate(AT, was[0])[0], "qy": pg.evaluate("history.state.qy - scrollY")}

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900}, java_script_enabled=name != "no_script")
    ctx.add_init_script(INIT)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(f"{pg.url}: {e}"))
    if name == "no_script":
        pg.goto(url + "/queue", wait_until="load")
        n = pg.evaluate("document.querySelectorAll('#qupnext .qcard[data-card]').length")
        got = {"soon": pg.evaluate(SOON), "cards": n, "drawn": sum(pg.evaluate(DRAWN, [UPNEXT, i]) for i in range(n))}
    elif name.endswith("_whole"):  # the same act on the page laid out whole: what it does today
        got = CASES[name[:-6]](pg, True)
    else:
        got = CASES[name](pg)
    b.close()
print(json.dumps({"got": got, "errs": errs}))
"""


def _run(browser_python, url, name):
    p = subprocess.run(
        [browser_python, "-c", RUN, url, name],
        input=INIT + HOLD,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    return out["got"]


def test_a_card_past_the_window_is_skipped_until_the_steps_lay_the_page_out_as_a_whole_load_does(
    served, browser_python
):
    got = _run(browser_python, served, "skipped")
    assert (got["soon"], got["first"], got["far"]) == (True, True, False)
    assert got["steps"] > 3 and got["marks"] == [False, 0]
    # (a card under a shut *n more* fold is drawn on neither)
    assert got["skipped"] == got["whole"]["skipped"]
    assert (got["whole"]["soon"], got["whole"]["far"]) == (False, True)
    assert got["places"] == got["whole"]["places"]


@pytest.mark.parametrize("name", ["scrolled", "unanchored"])
def test_what_a_person_scrolled_to_stays_where_it_is_while_the_steps_run(served, browser_python, name):
    got = _run(browser_python, served, name)
    assert not got["soon"] and got["steps"] > 3 and got["moved"] <= 1, got


def test_a_step_lays_a_few_cards_and_no_reading_holds_a_mark(served, browser_python):
    got = _run(browser_python, served, "part_run")
    assert 0 < got["step_cards"] <= 4 and got["soon"]
    assert not got["in_reading"] and got["recorded"] > 30 and got["marked"] == 0
    assert got["left"] == 0, "a re-read of the same body swaps nothing"


def test_a_load_at_an_address_is_laid_out_whole_and_lands(served, browser_python):
    got = _run(browser_python, served, "hash_load")
    top, bottom = got["at"]
    assert not got["soon"] and got["ring"] and bottom > 0 and top < 900


@pytest.mark.parametrize("name", ["back_offset", "card_return"])
def test_a_return_is_laid_out_whole_and_shows_the_card_it_left(served, browser_python, name):
    got = _run(browser_python, served, name)
    assert not got["soon"]
    assert got["was"] == got["now"], got


@pytest.mark.parametrize("name", ["menu_press", "menu_key"])
def test_a_menu_on_a_card_just_scrolled_to_is_drawn_whole(served, browser_python, name):
    assert _run(browser_python, served, name) == {"soon_before": True, "laid": True, "whole": True}


@pytest.mark.parametrize("name", ["reread", "lay_rest", "drag", "move_arrow", "move_menu", "move_refused"])
def test_an_act_lays_out_the_rest_and_keeps_the_persons_place(served, browser_python, name):
    got, whole = (_run(browser_python, served, n) for n in (name, name + "_whole"))
    assert got["soon_before"] and got["marks"] == [False, 0] and not whole["soon_before"]
    was, then = (g["was"][1] if isinstance(g["was"], list) else g["was"] for g in (got, whole))
    assert abs((got["now"] - was) - (whole["now"] - then)) <= 1, (got, whole)


def test_a_find_lands_on_its_card(served, browser_python):
    got = _run(browser_python, served, "find_landing")
    top, bottom = got["at"]
    assert got["soon_before"] and got["marks"] == [False, 0] and bottom > 0 and top < 900


def test_leaving_the_page_lays_out_the_rest_and_keeps_the_whole_pages_offset(served, browser_python):
    got = _run(browser_python, served, "leave")
    assert got["soon_before"] and got["marks"] == [False, 0] and got["qy"] == 0
    assert abs(got["now"] - got["was"][1]) <= 1, got


def test_with_no_script_every_card_is_drawn(served, browser_python):
    got = _run(browser_python, served, "no_script")
    assert not got["soon"] and got["cards"] == got["drawn"] >= 30
