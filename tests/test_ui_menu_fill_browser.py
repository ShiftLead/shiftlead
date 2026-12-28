"""TD-3299, design §4.5 *Page loads*: *Each fixed text once a page* (TD-3294), §4.5a *Queue card: ⋯*: a header's or a
row's ⋯ is sent as its mark alone (`data-menu`, `data-repo`, `data-ref`, `data-quote`) unless it holds **Lift the
hold** or **Go now**, and the page fills it from its one `<template>` on every road to an open menu — a press,
`Enter`, the arrows, a reopen after a whole redraw — placed at its filled size, each listener alone filling an
unfilled mark. The Queue's card draws no rows (TD-3494), so a row's mark is probed on a card's page; a ticket card's
⋯ keeps its moves and its one question's proxies beside the mark. Each listener alone filling an
unfilled mark and a mark turned off filling its items turned off (TD-3322); a filled menu acts on what its mark
says now, and a card's page reads a menu opened and closed as no change. Run in a browser on the seeded home of
`test_ui_page_bytes`, served on a port of its own."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import _app, _home

pytestmark = pytest.mark.integration

READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
# a closed ⋯ sent as its mark alone carries no item; one sent whole (a Lift, a Go now, an item's) keeps its own
LOADED = '''() => {
  const marks = [...document.querySelectorAll("details.qdots > summary[data-menu]")];
  const items = (s) => [...s.parentElement.querySelectorAll('[role="menuitem"]:not(.qproxy):not(.qmove)')];
  const kind = (s) => s.closest(".mailrow, .qask") || s.parentElement.querySelector(".qproxy, .qmove") ? "item"
    : !s.closest(".qhead, .qrow") ? "none"
    : items(s).some((x) => x.dataset.lift) ? "lift" : "other";
  return { marks: marks.length, items: marks.reduce((n, s) => n + items(s).length, 0),
    tpl: document.querySelectorAll("template#qmenutpl").length,
    whole: [...document.querySelectorAll("details.qdots > summary:not([data-menu])")].map(kind) };
}'''
# what an open ⋯ shows: its items' words and what they act on, focus, and its place in the window
OPEN = '''(sel) => {
  const s = document.querySelector(sel), d = s.parentElement, m = d.querySelector(".menu");
  const r = m.getBoundingClientRect();
  const all = [...m.querySelectorAll('[role="menuitem"]')], items = all.filter((x) => !x.matches(".qmove"));
  return { moves: all.length - items.length, first: all.findIndex((x) => !x.disabled),
    open: d.open, want: s.dataset.menu, words: items.map((x) => x.textContent),
    refs: items.map((x) => x.dataset.ref || x.getAttribute("href")), quotes: items.map((x) => x.dataset.quote || ""),
    names: items.map((x) => x.dataset.name || ""),
    acts: items.map((x) => (x.dataset.act || "") + ":" + (x.dataset.road || "")),
    focus: all.indexOf(document.activeElement), onMark: document.activeElement === s,
    inside: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
    h: Math.round(r.height), w: Math.round(r.width), fitted: m.style.top !== "" };
}'''
RESET = '''(sel) => { const s = document.querySelector(sel), m = s.parentElement.querySelector(".menu");
  s.removeAttribute("data-filled"); m.querySelectorAll("[data-lazyitem]").forEach((x) => x.remove());
  m.removeAttribute("style"); }'''
# each road alone on an unfilled mark: focus elsewhere and the menu closed, then one listener's own event and no other
# (TD-3322: a click fires several at once, so any one of them could go and the menu still fill)
ALONE = '''async ([sel, road]) => {
  const s = document.querySelector(sel), d = s.parentElement, m = d.querySelector(".menu");
  if (document.activeElement) document.activeElement.blur();
  d.open = false;
  await new Promise((r) => setTimeout(r, 50));  // the close's own `toggle` is past
  const unfill = () => m.querySelectorAll("[data-lazyitem]").forEach((x) => x.remove());
  s.removeAttribute("data-filled"); unfill(); m.removeAttribute("style");
  if (road === "off") s.setAttribute("aria-disabled", "true");
  const seen = [], note = (e) => seen.push(e.type), kinds = ["pointerdown", "focusin", "keydown", "toggle"];
  kinds.forEach((k) => document.addEventListener(k, note, true));
  if (road === "script") {
    const toggled = new Promise((r) => d.addEventListener("toggle", r, { once: true }));
    d.open = true;
    await toggled;
  } else if (road === "pointerdown") {
    s.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  } else s.focus();
  kinds.forEach((k) => document.removeEventListener(k, note, true));
  const items = [...m.querySelectorAll('[role="menuitem"]:not(.qmove)')];
  const got = { seen, open: d.open, words: items.map((x) => x.textContent), fitted: m.style.top !== "",
    h: Math.round(m.getBoundingClientRect().height), aria: items.map((x) => x.getAttribute("aria-disabled")),
    disabled: items.map((x) => x.tagName === "BUTTON" ? x.disabled : null) };
  s.removeAttribute("aria-disabled"); s.removeAttribute("data-filled"); unfill(); s.blur(); d.open = false;
  return got;
}'''
CLOSE = "() => document.querySelectorAll('details.more[open]').forEach((d) => { d.open = false; })"


def roads(pg, sel, out):
    pg.evaluate(CLOSE)
    pg.mouse.move(1, 1)
    pg.click(sel)
    # open, and placed: `toggle`, which places it, is a task after `open` is set
    pg.wait_for_function(f"() => {{ const d = document.querySelector({json.dumps(sel)}).parentElement;"
                         " return d.open && d.querySelector('.menu').style.top !== ''; }")
    out["press"] = pg.evaluate(OPEN, sel)
    for key in ("Enter", "ArrowDown", "ArrowUp"):
        pg.evaluate(CLOSE)
        pg.focus(sel)
        pg.evaluate(RESET, sel)  # focused, then unfilled: the key's own road fills it
        pg.keyboard.press(key)
        pg.wait_for_function(f"() => document.querySelector({json.dumps(sel)}).parentElement.open")
        pg.wait_for_timeout(100)
        out[key] = pg.evaluate(OPEN, sel)
    pg.evaluate(CLOSE)


out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    out["console"] = []
    pg.on("console", lambda m: out["console"].append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: out["console"].append(str(e)))
    pg.route_web_socket("**/events*", lambda ws: None)
    # this file reads the menu, not the undo wait (TD-3496): each press is sent at once, none left from the last page
    pg.add_init_script("addEventListener('DOMContentLoaded', () => {"
                       " document.body.dataset.undo = '0'; localStorage.clear(); })")
    posts = []

    def ledger(route):
        posts.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"decided": "done", "told": []}))
    pg.route("**/api/person/ledger", ledger)

    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("details.qdots > summary[data-menu]")
    out["queue"] = pg.evaluate(LOADED)
    head = pg.evaluate('''() => { const s = [...document.querySelectorAll(".qhead details.qdots > summary[data-menu]")]
      .find((x) => x.dataset.menu.includes("design") && x.dataset.menu.includes("done")
        && x.getBoundingClientRect().height > 0 && !x.closest(".qcard").querySelector(".qask:not(.boxed) [data-px]"));
      s.id = "probehead"; return s.dataset.ref; }''')
    # a card of several entries, whose page draws them as rows
    paged = pg.evaluate('''() => [...document.querySelectorAll(".qcard.tkt")]
      .find((c) => JSON.parse(c.dataset.entries).length > 1).querySelector("a[data-cardhref]").getAttribute("href")''')
    ROW = '''() => { const s = [...document.querySelectorAll(".qrow details.qdots > summary[data-menu]")]
      .find((x) => x.dataset.menu.includes("done")); const c = s.closest(".qcard");
      if (c.classList.contains("folded")) c.querySelector(".qhead").click();
      s.id = "proberow"; s.scrollIntoView({ block: "center" }); return s.dataset.ref; }'''

    def rows_page():
        pg.goto(url + paged, wait_until="load")
        pg.wait_for_selector(".qrow details.qdots > summary[data-menu]", state="attached")
        return pg.evaluate(ROW)
    out["head_ref"] = head
    for name in ("probehead", "proberow"):
        out[name] = {}
        if name == "proberow":
            out["row_ref"] = rows_page()
        pg.evaluate(f"document.getElementById('{name}').scrollIntoView({{ block: 'center' }})")
        roads(pg, "#" + name, out[name])
        each = ("script", "pointerdown", "focusin", "off")
        out[name]["alone"] = {r: pg.evaluate(ALONE, ["#" + name, r]) for r in each}

    HEADMARK = '''() => { const s = [...document.querySelectorAll(".qhead details.qdots > summary[data-menu]")]
      .find((x) => x.dataset.menu.includes("done") && x.getBoundingClientRect().height > 0
        && !x.closest(".qcard").querySelector(".qask:not(.boxed) [data-px]"));
      s.id = "probehead"; s.scrollIntoView({ block: "center" }); }'''
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("details.qdots > summary[data-menu]")
    pg.evaluate(HEADMARK)
    # a changed `data-menu` refills: the header's mark says Open alone now
    pg.evaluate("document.getElementById('probehead').dataset.menu = 'open'")
    pg.click("#probehead")
    out["refill"] = pg.evaluate(OPEN, "#probehead")
    pg.evaluate(CLOSE)
    pg.evaluate("document.getElementById('probehead').dataset.menu = 'design,done,open'")

    # Done… and Back to design… press as before: the box quotes the entry, the road sends it
    def press(sel, word, words):
        pg.evaluate(CLOSE)
        pg.click(sel)
        pg.click(f"{sel} + .menu >> text={word}")
        pg.wait_for_selector("#mailbox[open]")
        quote = pg.evaluate("document.getElementById('mailquote').textContent")
        pg.fill("#mailtext", words)
        pg.click("#mailsend")
        pg.wait_for_function("() => !document.querySelector('#mailbox[open]')")
        pg.wait_for_timeout(300)
        return {"quote": quote, "post": posts[-1] if posts else None}
    out["done"] = press("#probehead", "Done…", "it was done")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("details.qdots > summary[data-menu]")
    pg.evaluate('''() => { const s = [...document.querySelectorAll(".qhead details.qdots > summary[data-menu]")]
      .find((x) => x.dataset.menu.includes("design") && x.getBoundingClientRect().height > 0
        && !x.closest(".qcard").querySelector(".qask:not(.boxed) [data-px]")); s.id = "probehead"; }''')
    out["design"] = press("#probehead", "Back to design…", "needs a design")

    # a re-read patches the mark to another entry, the items left: the next open refills, Done… acts on the new one
    for name in ("probehead", "proberow"):
        if name == "proberow":
            rows_page()
        else:
            pg.goto(url + "/queue", wait_until="load")
            pg.wait_for_selector("details.qdots > summary[data-menu]")
            pg.evaluate(HEADMARK)
        pg.click("#" + name)
        pg.evaluate(CLOSE)
        pg.evaluate(f'''() => {{ const s = document.getElementById("{name}");
          s.dataset.ref = "TD-9999"; s.dataset.quote = "TD-9999 another entry's title"; }}''')
        pg.click("#" + name)
        refs = pg.evaluate(OPEN, "#" + name)["refs"]  # read before the press, whose re-read draws the mark afresh
        out["moved_" + name] = press("#" + name, "Done…", "moved")
        out["moved_" + name]["open"] = refs

    # a card's page, in a tab of its own (the presses above were the route's, and the home knows none of them): a
    # whole redraw (a back-forward return) reopens an open ⋯ with its second item focused
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    pg.on("pageerror", lambda e: out["console"].append(str(e)))
    # the fake host agent's events stream fails, and a stream that comes back reloads the page: held open and silent
    pg.route_web_socket("**/events*", lambda ws: None)
    # the page's own first read answered before the return is pressed (TD-3319: on the condition, not a time)
    with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=60000):
        pg.goto(url + "/card/" + "samscrape%23" + head, wait_until="load")
    pg.wait_for_selector(".qhead details.qdots > summary[data-menu]")
    out["card"] = pg.evaluate(LOADED)
    pg.focus(".qhead details.qdots > summary[data-menu]")
    pg.keyboard.press("ArrowDown"); pg.keyboard.press("ArrowDown")
    before = pg.evaluate(OPEN, ".qhead details.qdots > summary[data-menu]")
    pg.evaluate("document.querySelector('#cardlists .qhead').__probe = 1")
    # the return, pressed again on each poll until the head is replaced: one pressed while a read is still under way
    # is dropped by the page (its `busy`), and once the redraw lands the next poll sees it and presses no more
    # (TD-3319: a fixed 2500 ms read the old head under the suite's load)
    redrawn = '''() => { const h = document.querySelector('#cardlists .qhead');
      if (h && !h.__probe) return true;
      window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })); return false; }'''
    try:
        pg.wait_for_function(redrawn, polling=250, timeout=60000)
        out["redrawn"] = True
    except Exception:
        out["redrawn"] = False
    out["reopen"] = {"before": before, "after": pg.evaluate(OPEN, ".qhead details.qdots > summary[data-menu]")}
    pg.evaluate(CLOSE)

    # …and an unchanged re-read leaves a unit whose ⋯ was opened and closed in place, a selection in it kept
    pg.goto(url + "/card/" + "samscrape%23" + head, wait_until="load")
    pg.wait_for_selector(".qhead details.qdots > summary[data-menu]")
    pg.wait_for_timeout(1500)
    UNIT = '''() => { const s = [...document.querySelectorAll(".qrow details.qdots > summary[data-menu]")][0];
      return s ? s.closest(".qrow") : document.querySelector(".qhead .qright"); }'''
    def reread(open_first):
        if open_first:
            sel = ".qrow details.qdots > summary[data-menu]"
            if not pg.query_selector(sel):
                sel = ".qhead details.qdots > summary[data-menu]"
            pg.click(sel); pg.mouse.click(5, 300); pg.mouse.move(1, 1)
        pg.evaluate(f"() => {{ const u = ({UNIT})(); u.__probe = 'kept';"
                    "const t = u.querySelector('.qtitle, .qid') || u;"
                    "const r = document.createRange(); r.selectNodeContents(t);"
                    "getSelection().removeAllRanges(); getSelection().addRange(r); }")
        sel_before = pg.evaluate("String(getSelection())")
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        pg.wait_for_timeout(1500)
        return {"kept": pg.evaluate(f"() => ({UNIT})().__probe === 'kept'"),
                "selection": pg.evaluate("String(getSelection())") == sel_before and sel_before != "",
                "filled": pg.evaluate("!!document.querySelector('summary[data-filled]')")}
    out["plain"] = reread(False)
    out["opened"] = reread(True)

    pg.goto(url + "/repo/samscrape", wait_until="load")
    out["repo"] = pg.evaluate(LOADED)
    b.close()
print(json.dumps(out))
"""


def _parts(root: str) -> tuple[dict, list, dict]:
    """The seeded home with cards of rows: TD-1001…TD-1039, but each fourth, `Part of` the fourth before it."""
    repos, fleet, doing = _home(root)
    (reading,) = repos.values()
    for e in reading["ledger"]["entries"]:
        n = int(e["id"][3:])
        if 1000 < n < 1040 and n % 4:
            e["part_of"] = f"TD-{n - n % 4}"
    return repos, fleet, doing


_READ: dict = {}  # the one browser run, read by every test below


@pytest.fixture
def got(tmp_path, monkeypatch, browser_python):
    if _READ:
        return _READ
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
    try:
        p = subprocess.run(
            [browser_python, "-c", READ, f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=300
        )
    finally:
        server.should_exit = True
        t.join(10)
    assert p.returncode == 0, p.stderr
    _READ.update(json.loads(p.stdout))
    return _READ


def test_a_closed_menu_is_sent_as_its_mark_alone_on_every_page(got):
    for page in ("queue", "card", "repo"):
        assert got[page]["tpl"] == 1 and got[page]["items"] == 0, (page, got[page])
    # every drawn card's: Up next's thirty and Waiting's ten (TD-3330), their headers
    assert got["queue"]["marks"] >= 30 and got["card"]["marks"] >= 4
    # a ⋯ sent whole is an item's (or one holding Lift the hold or Go now): never a header's or a row's plain one
    assert set(got["queue"]["whole"]) <= {"item", "lift"}
    assert got["console"] == []


HEAD = ["Back to design…", "Done…", "Open"]


@pytest.mark.parametrize("mark", ["probehead", "proberow"])
@pytest.mark.parametrize("road", ["press", "Enter", "ArrowDown", "ArrowUp"])
def test_every_road_opens_a_filled_menu_placed_at_its_filled_size(got, mark, road):
    ref = got["head_ref" if mark == "probehead" else "row_ref"]
    o = got[mark][road]
    want = HEAD if mark == "probehead" else HEAD[1:]
    assert o["open"] and o["words"] == want, o
    assert o["refs"] == [ref] * (len(want) - 1) + [f"/repo/samscrape#{ref}"]
    assert all(q.startswith(ref + " an open entry") for q in o["quotes"][:-1]) and o["quotes"][-1] == ""
    assert o["names"][:-1] == ["samscrape's board"] * (len(want) - 1)
    assert o["acts"] == [f"ledger:{w}" for w in ("design", "done")[3 - len(want) :]] + [":"]
    # placed from its filled size, within the window; focus on the first name, or the last by ArrowUp
    assert o["fitted"] and o["inside"] and o["h"] >= 30 * len(want)
    assert o["focus"] == (o["moves"] + len(want) - 1 if road == "ArrowUp" else o["first"])


@pytest.mark.parametrize("mark", ["probehead", "proberow"])
@pytest.mark.parametrize("road", ["script", "pointerdown", "focusin"])
def test_each_road_alone_fills_an_unfilled_menu(got, mark, road):
    o = got[mark]["alone"][road]
    want = HEAD if mark == "probehead" else HEAD[1:]
    # the one event and no other, so no other road can have filled it
    assert o["seen"] == ["toggle" if road == "script" else road], o
    assert o["words"] == want and o["aria"] == [None] * len(want), o
    assert o["disabled"] == [False] * (len(want) - 1) + [None], o
    # opened by script, it is measured filled; the other two fill it closed, before the press opens it
    assert o["open"] == (road == "script") and o["fitted"] == (road == "script"), o
    assert road != "script" or o["h"] >= 30 * len(want), o


@pytest.mark.parametrize("mark", ["probehead", "proberow"])
def test_a_mark_turned_off_fills_its_items_turned_off(got, mark):
    o = got[mark]["alone"]["off"]
    want = HEAD if mark == "probehead" else HEAD[1:]
    assert o["words"] == want and o["aria"] == ["true"] * len(want), o
    assert o["disabled"] == [True] * (len(want) - 1) + [None], o  # Open is a link, off by its `aria-disabled` alone


def test_a_changed_mark_refills_and_done_and_back_to_design_press_as_before(got):
    assert got["refill"]["words"] == ["Open"] and got["refill"]["h"] < got["probehead"]["press"]["h"]
    ref = got["head_ref"]
    for road, words in (("done", "it was done"), ("design", "needs a design")):
        p = got[road]
        assert p["quote"].startswith(f"re: “{ref} an open entry"), p
        assert {k: p["post"][k] for k in ("repo", "id", "road", "words")} == {
            "repo": "samscrape", "id": ref, "road": road, "words": words}  # fmt: skip


@pytest.mark.parametrize("mark", ["probehead", "proberow"])
def test_a_filled_menu_acts_on_the_entry_its_mark_names_after_a_re_read(got, mark):
    m = got["moved_" + mark]
    assert m["quote"] == "re: “TD-9999 another entry's title”"
    assert m["post"]["id"] == "TD-9999" and m["post"]["road"] == "done"
    assert len(m["open"]) >= 2 and m["open"] == ["TD-9999"] * (len(m["open"]) - 1) + ["/repo/samscrape#TD-9999"]


def test_a_whole_redraw_reopens_the_menu_with_its_item_focused(got):
    assert got["redrawn"]
    before, after = got["reopen"]["before"], got["reopen"]["after"]
    assert before["focus"] == 1 and after["open"] and after["words"] == HEAD and after["focus"] == 1


def test_a_menu_opened_and_closed_is_no_change_on_a_cards_page(got):
    assert got["plain"]["kept"] and got["plain"]["selection"]
    assert got["opened"]["filled"]  # the menu was filled, and its unit still reads unchanged
    assert got["opened"]["kept"] and got["opened"]["selection"]
