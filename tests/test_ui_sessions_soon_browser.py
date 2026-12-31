# ruff: noqa: E501, F811 — the page's and the driver's statements read as one line each; `world` is a fixture
"""TD-4745, design §4.5 *The Sessions page's own time* item 2: a draw of the Sessions page writes only what differs, and
a load that starts at the top lays out what is out of the window after the first paint, by the Queue's mechanism (rule 4,
TD-4495). In a browser on a home with more teams than the window holds, the page's idle callbacks held in a queue that
the case runs, or never runs, and its stream stubbed."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_teams import badged, world  # noqa: F401 — `world` is a fixture

from shiftlead.ui import app as uiapp

pytestmark = pytest.mark.integration

HOLD = r"""
window.WebSocket = class { constructor() { this.readyState = 0; } send() {} close() {} };
window.qIdle = []; window.requestIdleCallback = (f) => window.qIdle.push(f);
window.qMarked = false;  // whether the root ever carried `data-soon`, however soon it was taken off
new MutationObserver(() => { window.qMarked = true; }).observe(document, { subtree: true, attributes: true, attributeFilter: ["data-soon"] });
"""

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, name, HOLD = sys.argv[1], sys.argv[2], sys.stdin.read()
CASES = {}
case = lambda f: CASES.setdefault(f.__name__, f)

SOON = "() => document.documentElement.dataset.soon !== undefined"
EVER = "() => window.qMarked"
UNITS = "#groups > .tgroup, #groups > .phead, #groups > .rline"
MARKS = f"() => [document.documentElement.dataset.soon !== undefined, document.querySelectorAll('#groups [data-laid]').length, document.querySelectorAll('{UNITS}').length]"
STEPS = "() => { let n = 0; while (qIdle.length) { qIdle.shift()(); n++; } return n; }"
DRAWN = "(i) => { const s = document.querySelectorAll('#groups > .tgroup'); const t = s[i < 0 ? s.length + i : i]; return t.querySelector('.ghead').checkVisibility({ contentVisibilityAuto: true }); }"
# the topmost item in the window and where it is
TOP = f"() => {{ const e = document.querySelector('.topbar').getBoundingClientRect().bottom; const u = [...document.querySelectorAll('{UNITS}')].find((x) => x.getBoundingClientRect().bottom > e); return [u.dataset.key, Math.round(u.getBoundingClientRect().top)]; }}"
AT = "(k) => Math.round(document.querySelector(`#groups > [data-key='${k}']`).getBoundingClientRect().top)"
# what a draw writes: every change the page takes while `act` runs
WRITES = '''(act) => { const o = new MutationObserver(() => {}); o.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  (0, eval)(act)(); const got = o.takeRecords().map((r) => `${r.type} ${r.attributeName || ""} ${(r.target.nodeType === 1 ? r.target : r.target.parentElement).outerHTML.slice(0, 120)}`); o.disconnect(); return got; }'''

def load(pg, path="/", steps=False):
    pg.goto(url + path, wait_until="load")
    pg.wait_for_function("!!(window.AO && AO.orgLayout)")
    if steps:
        pg.wait_for_function("window.qIdle.length > 0")
        pg.evaluate(STEPS)

def frames(pg):
    pg.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")

@case
def twice(pg):
    pg.add_init_script("localStorage.setItem('ao.fold:t1', 'true'); localStorage.setItem('ao.fold:t2', 'false');")
    pg.on("dialog", lambda d: d.accept())
    pg.route("**/api/teams/ao-grind/stop", lambda r: None)  # a press under way: never answered
    load(pg, "/", steps=True)
    again = "AO.orgLayout"
    out = {"folded": pg.evaluate("document.querySelectorAll('#groups > .tgroup.folded').length"),
           "open": pg.evaluate("document.querySelectorAll('#groups > .tgroup:not(.folded)').length")}
    out["rest"] = pg.evaluate(WRITES, again)
    pg.click('#groups .ghead [data-team="ao-grind"][data-team-act="stop"]')
    pg.wait_for_function("document.querySelector('#groups .ghead [data-team=\"ao-grind\"][data-team-act=\"stop\"]').disabled")
    pg.evaluate(again + "()")
    out["pressed"] = pg.evaluate(WRITES, again)
    pg.locator('.tsum .seg[data-pick] button[aria-pressed="false"]:visible').first.click()
    out["faces"] = pg.evaluate("document.querySelectorAll('.tsum .seg[data-pick] button').length")
    pg.evaluate(again + "()")
    out["picked"] = pg.evaluate(WRITES, again)
    pg.fill("#filter", "team:t1")
    pg.evaluate(again + "()")
    out["filtered"] = pg.evaluate(WRITES, again)
    out["hidden"] = pg.evaluate("document.querySelectorAll('#groups > .tgroup[hidden]').length")
    pg.fill("#filter", "")
    pg.evaluate(again + "()")
    out["cleared"] = pg.evaluate(WRITES, again)
    return out

@case
def marked(pg):
    pg.goto(url + "/", wait_until="load")
    pg.wait_for_function("window.qIdle.length > 0")
    out = {"soon": pg.evaluate(SOON), "first": pg.evaluate(DRAWN, 0), "far": pg.evaluate(DRAWN, -1)}
    seen = []
    while pg.evaluate("qIdle.length"):
        pg.evaluate("() => { qIdle.shift()(); }")
        seen.append(pg.evaluate(MARKS))
    out["seen"] = seen
    for path in ("/#team=t9", "/?team=t9"):
        pg.goto(url + "/static/manifest.webmanifest")
        load(pg, path)
        out[path] = pg.evaluate(EVER)
    return out

@case
def back(pg):
    load(pg, steps=True)
    pg.evaluate("window.scrollTo(0, 900)")
    frames(pg)
    pg.goto(url + "/static/manifest.webmanifest")
    pg.go_back(wait_until="load")
    pg.wait_for_function("!!(window.AO && AO.orgLayout)")
    return {"ever": pg.evaluate(EVER)}

@case
def swapped(pg):
    load(pg)
    pg.wait_for_function("window.qIdle.length > 0")
    # a heading and a repo's line among the teams, as the server's page order draws them
    pg.evaluate('''() => { const g = document.querySelector('#groups'), s = g.querySelectorAll(':scope > .tgroup');
      const el = (h) => { const t = document.createElement('template'); t.innerHTML = h; return t.content.firstElementChild; };
      g.insertBefore(el('<div class="phead" data-key="project:p" data-project="p"><span class="h1">P</span></div>'), s[0]);
      g.insertBefore(el('<div class="rline" data-key="repo:r" data-project="p" data-repo="r">r</div>'), s[1]); }''')
    for _ in range(4):
        pg.evaluate("() => { qIdle.shift()(); }")
    state = f"() => [...document.querySelectorAll('{UNITS}')].map((u) => [u.dataset.key, u.dataset.laid !== undefined])"
    before = pg.evaluate(state)
    pg.evaluate('''() => { const items = [...document.querySelectorAll('#groups > .tgroup, #groups > .phead, #groups > .rline')].map((u) => u.matches('.tgroup')
        ? { key: u.dataset.key, team: u.dataset.team, manager: u.dataset.manager, live: u.dataset.live, ids: [...u.querySelectorAll('.sc:not(.plus)')].map((c) => c.dataset.id), html: u.querySelector('.ghead').innerHTML, summary: (u.querySelector('.tsum') || {}).outerHTML, plus: (u.querySelector('.sc.plus') || {}).outerHTML }
        : { key: u.dataset.key, kind: u.matches('.phead') ? 'heading' : 'repo', html: u.outerHTML.replace(' data-laid=""', '') });
      window.wasHead = document.querySelector('#groups > .phead'); AO.orgGroupsEvent({ event: 'groups', groups: items }, ''); }''')
    return {"before": before, "after": pg.evaluate(state), "new_head": pg.evaluate("document.querySelector('#groups > .phead') !== window.wasHead"), "soon": pg.evaluate(SOON)}

def rest(pg, act):
    load(pg)
    pg.wait_for_function("window.qIdle.length > 0")
    before = pg.evaluate(SOON)
    pg.evaluate(act) if isinstance(act, str) else act(pg)
    frames(pg)
    return {"before": before, "marks": pg.evaluate(MARKS)}

@case
def rollup_landing(pg):
    out = rest(pg, lambda p: p.evaluate("() => [...document.querySelectorAll('#rollup tr[data-row]')].at(-1).click()"))
    pg.wait_for_timeout(200)
    out["under"] = pg.evaluate('''() => { const row = [...document.querySelectorAll('#rollup tr[data-row]')].at(-1).dataset.row;
      const head = document.querySelector(`#groups > [data-key="${row}"] .ghead`).getBoundingClientRect(), bar = document.querySelector('.topbar').getBoundingClientRect();
      return { gap: Math.round(head.top - bar.bottom), end: Math.round(document.documentElement.scrollHeight - innerHeight - scrollY), in: head.bottom <= innerHeight && head.top >= bar.bottom - 1 }; }''')
    return out

@case
def menu(pg):
    def act(p):
        p.evaluate("() => { const c = [...document.querySelectorAll('#groups > .tgroup')].at(-1).querySelector('.sc:not(.plus)'); c.scrollIntoView(); }")
        frames(p)
        p.evaluate("window.scrollBy(0, -100)")
        p.locator("#groups > .tgroup").last.locator(".sc:not(.plus) details.more > summary").first.click()
    out = rest(pg, act)
    out["whole"] = pg.evaluate('''() => { const m = document.querySelector('#groups details.more[open] .menu'), r = m.getBoundingClientRect();
      return r.height > 20 && [[r.left + 3, r.top + 3], [r.right - 3, r.bottom - 3]].every(([x, y]) => m.contains(document.elementFromPoint(x, y))); }''')
    return out

@case
def fold(pg):
    return rest(pg, "() => document.querySelector('#groups .ghead [data-fold]').click()")

@case
def filter_word(pg):
    return rest(pg, lambda p: p.fill("#filter", "s1"))

@case
def ring(pg):
    return rest(pg, lambda p: p.keyboard.press("j"))

@case
def moved(pg):
    return rest(pg, '''() => { const u = [...document.querySelectorAll('#groups > .tgroup')];
      const items = [u.at(-1), ...u.slice(0, -1)].map((s) => ({ key: s.dataset.key, team: s.dataset.team, manager: s.dataset.manager, live: s.dataset.live, ids: [...s.querySelectorAll('.sc:not(.plus)')].map((c) => c.dataset.id), html: s.querySelector('.ghead').innerHTML }));
      AO.orgGroupsEvent({ event: 'groups', groups: items }, ''); }''')

@case
def leaving(pg):
    out = rest(pg, "() => window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    out["oy"] = pg.evaluate("history.state.oy")
    return out

@case
def scrolled(pg):
    # the person scrolls before the steps end: what they are looking at stays while what is above is laid out
    load(pg)
    pg.wait_for_function("window.qIdle.length > 0")
    pg.add_style_tag(content="* { overflow-anchor: none !important; }")
    pg.evaluate("() => document.querySelectorAll('#groups > .tgroup')[5].scrollIntoView()")
    frames(pg)
    key, top = pg.evaluate(TOP)
    moved = []
    while pg.evaluate("qIdle.length"):
        pg.evaluate("() => { qIdle.shift()(); }")
        frames(pg)
        moved.append(abs(pg.evaluate(AT, key) - top))
    return {"soon": pg.evaluate(SOON), "moved": max(moved), "steps": len(moved)}

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 600}, java_script_enabled=name != "no_script", reduced_motion="reduce")
    ctx.add_init_script(HOLD)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(f"{pg.url}: {e}"))
    if name == "no_script":
        pg.goto(url + "/", wait_until="load")
        got = {"soon": pg.evaluate(SOON), "drawn": [pg.evaluate(DRAWN, 0), pg.evaluate(DRAWN, -1)]}
    else:
        got = CASES[name](pg)
    b.close()
print(json.dumps({"got": got, "errs": errs}))
"""


@pytest.fixture
def served(world):  # noqa: F811
    fleet = world[1]
    fleet.sessions = [badged("orc-ao", "ao-grind"), badged("grind-1", "ao-grind")] + [
        badged(f"s{t}-{n}", f"t{t}") for t in range(1, 10) for n in range(3)
    ]
    yield from _serve(uiapp.create_app())


def _run(browser_python, url, name):
    p = subprocess.run(
        [browser_python, "-c", RUN, url, name], input=HOLD, capture_output=True, text=True, timeout=240
    )
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout)
    assert out["errs"] == []
    return out["got"]


def test_a_second_draw_changes_nothing(served, browser_python):
    got = _run(browser_python, served, "twice")
    assert got["folded"] and got["open"] and got["faces"] and got["hidden"]
    for state in ("rest", "pressed", "picked", "filtered", "cleared"):
        assert got[state] == [], state


def test_a_load_at_the_top_is_marked_until_the_last_item_is_laid_out(served, browser_python):
    got = _run(browser_python, served, "marked")
    assert (got["soon"], got["first"], got["far"]) == (True, True, False)
    *steps, last = got["seen"]
    units = steps[0][2]
    assert [m[:2] for m in steps] == [[True, n] for n in range(1, len(steps) + 1)], "one item a step"
    assert len(got["seen"]) >= units and last[:2] == [False, 0]
    assert got["/#team=t9"] is False and got["/?team=t9"] is False


def test_a_load_with_a_scroll_to_go_back_to_is_laid_out_whole(served, browser_python):
    assert _run(browser_python, served, "back")["ever"] is False


def test_a_groups_message_leaves_what_was_laid_out_laid_out(served, browser_python):
    got = _run(browser_python, served, "swapped")
    assert got["new_head"] and got["soon"] and sum(laid for _, laid in got["before"]) == 4
    assert got["after"] == got["before"]


@pytest.mark.parametrize("name", ["rollup_landing", "menu", "fold", "filter_word", "ring", "moved", "leaving"])
def test_what_reads_a_place_lays_the_rest_out_first(served, browser_python, name):
    got = _run(browser_python, served, name)
    assert got["before"] and got["marks"][:2] == [False, 0], got
    if name == "rollup_landing":
        under = got["under"]
        assert under["in"] and (under["gap"] <= 24 or under["end"] <= 1), under
    if name == "menu":
        assert got["whole"]
    if name == "leaving":
        assert got["oy"] == 0


def test_what_a_person_scrolled_to_stays_where_it_is_while_the_steps_run(served, browser_python):
    got = _run(browser_python, served, "scrolled")
    assert not got["soon"] and got["steps"] > 3 and got["moved"] <= 1, got


def test_with_no_script_the_page_is_laid_out_whole(served, browser_python):
    assert _run(browser_python, served, "no_script") == {"soon": False, "drawn": [True, True]}
