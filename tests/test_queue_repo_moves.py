"""TD-3504, design §4.5 screen 12 *A move stays among its repo's cards* (TD-3499): the place each arrow and a drop
names (node), and in a browser on a Queue of three repos the arrows, the drag's fade and line, the page keeping a
pressed card where it was, where focus goes, and the two arrows a touch screen draws on the card."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from conftest import scratch_dir
from test_ui_queue_cards import JS, card, row

from sessionorc import rank
from sessionorc.client import AgentError

# ---- the places, in node ------------------------------------------------------------------------------------------

PROBE = r"""
const src = require("fs").readFileSync(process.argv[2], "utf8"), AO = {};
for (const name of ["qNumbers", "qTurns", "qMates", "qMovingRepo", "qArrow", "qSpot", "qPlaced", "qMove"]) {
  const s = src.indexOf(`AO.${name} = function`), e = src.indexOf("\n  };\n", s);
  eval(src.slice(s, e + 5));
}
// a: a1 a2 a3 · b: b1 b2 b3 · ab: of both repos (its 4th in a and in b) · c1: alone in its repo
const order = ["a1", "b1", "a2", "b2", "c1", "b3", "a3", "ab"];
const cards = (hidden = [], stubs = []) => new Map(order.map((id) => [id,
  { repos: id === "ab" ? ["a", "b"] : [id[0]], shown: !hidden.includes(id), el: stubs.includes(id) ? null : {} }]));
const all = cards();
const sent = (map, id, how) => {
  const way = AO.qArrow(order, map, id, how);
  if (!way) return null;
  const m = AO.qMove(order, order, map, id, way, AO.qMovingRepo(order, map, id));
  return { way, prev: m.prev ?? null, next: m.next ?? null, scope: m.scope };
};
// every card's arrows, under each of the table's picks, asked with the numbers counted once and with none given
const counted = [[], ["a2"], ["a1"]].map((hidden) => { const map = cards(hidden), nums = AO.qNumbers(order, map);
  return order.flatMap((id) => ["top", "up", "down"].map((how) =>
    JSON.stringify(AO.qArrow(order, map, id, how, nums)) === JSON.stringify(AO.qArrow(order, map, id, how))));
}).flat();
const spot = (ns, k, at, y) => AO.qSpot(ns.map((n) => "n" + n), ns.map((n, i) => 100 * i + 50), ns, k, at, y);
console.log(JSON.stringify({
  counted: [counted.length, counted.every(Boolean)],
  mates_a2: AO.qMates(order, all, "a2"), mates_ab: AO.qMates(order, all, "ab"),
  up: sent(all, "a3", "up"), down: sent(all, "a2", "down"), top: sent(all, "a3", "top"),
  hidden_up: sent(cards(["a2"]), "a3", "up"), hidden_down: sent(cards(["a2"]), "a1", "down"),
  hidden_top: sent(cards(["a1"]), "a3", "top"), hidden_none: sent(cards(["a1"]), "a2", "up"),
  stub: AO.qArrow(order, cards([], ["a3"]), "a2", "down"),
  two_up: sent(all, "ab", "up"), two_top: sent(all, "ab", "top"),
  first_up: sent(all, "a1", "up"), first_top: sent(all, "a1", "top"), last_down: sent(all, "ab", "down"),
  alone: ["top", "up", "down"].map((h) => sent(all, "c1", h)),
  // mates numbered 1 2 3, the dragged card their 4th, picked up below them
  drop_up: spot([1, 2, 3], 4, 3, 120), drop_first: spot([1, 2, 3], 4, 3, -900),
  // the dragged card their 1st, picked up above them
  drop_down: spot([2, 3, 4], 1, 0, 180), drop_last: spot([2, 3, 4], 1, 0, 900),
  // where it was picked up, and where its number is already between the two
  drop_same: [60, 149].map((y) => spot([1, 3], 2, 1, y)), drop_between: spot([1, 3], 2, 0, 80),
}));
"""


@pytest.mark.unit
def test_the_place_each_arrow_and_drop_names():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the arithmetic is checked where it is")
    probe = scratch_dir("qarrow-") / "probe.js"
    probe.write_text(PROBE)
    out = subprocess.run([node, str(probe), str(JS)], check=True, capture_output=True, text=True).stdout
    got = json.loads(out)
    assert got["counted"] == [72, True], "the arrows' states are the same from numbers counted once (TD-4494)"
    assert got["mates_a2"] == ["a1", "a2", "a3", "ab"]
    assert got["mates_ab"] == ["a1", "b1", "a2", "b2", "b3", "a3", "ab"], "a card of two repos has both's mates"
    # the arrows step over the other repos' cards and name the one mate passed, and the repo
    assert got["up"] == {"way": {"before": "a2"}, "prev": None, "next": "a2", "scope": "a"}
    assert got["down"] == {"way": {"after": "a3"}, "prev": "a3", "next": None, "scope": "a"}
    assert got["top"] == {"way": {"before": "a1"}, "prev": None, "next": "a1", "scope": "a"}
    # a pick on: ↑ ↓ pass a shown mate, a hidden one among the cards stepped over; ⤒ goes before a hidden first mate
    assert got["hidden_up"]["way"] == {"before": "a1"} and got["hidden_down"]["way"] == {"after": "a3"}
    assert got["hidden_top"]["way"] == {"before": "a1"}
    assert got["hidden_none"] is None, "no shown mate that way: disabled"
    assert got["stub"] == {"after": "a3"}, "a stub is a mate"
    # a card of two repos: 4th in each, so it moves in the first by name
    assert got["two_up"]["way"] == {"before": "a3"} and got["two_up"]["scope"] == "a"
    assert got["two_top"]["way"] == {"before": "a1"}
    assert got["first_up"] is None and got["first_top"] is None and got["last_down"] is None
    assert got["alone"] == [None, None, None]
    # a drop goes between the two mates the pointer is between, beside the one it passes, with that one's number
    assert got["drop_up"] == {"way": {"before": "n2"}, "n": 2}
    assert got["drop_first"] == {"way": {"before": "n1"}, "n": 1}
    assert got["drop_down"] == {"way": {"after": "n3"}, "n": 3}
    assert got["drop_last"] == {"way": {"after": "n4"}, "n": 4}
    assert got["drop_same"] == [None, None] and got["drop_between"] is None, "where it would stay, nothing"


# ---- the page, in a browser ---------------------------------------------------------------------------------------

# Up next: repos a and b in turn with a c card between, long enough to scroll on either side of the middle
ORDER = [f"{'ab'[i % 2]}#TD-{i}" for i in range(24)]
ORDER.insert(12, "c#TD-99")


# six repos in turn: five other repos' cards between one card and its mate, all of which slide past on a press
SIX = [f"{'abcdef'[i % 6]}#TD-{i}" for i in range(30)]


def _queue(order: list[str], spans: dict[str, list[str]] | None = None) -> dict:
    cards = [card(row(i.split("#")[0], i.split("#")[1], f"entry {i}"), place=n + 1) for n, i in enumerate(order)]
    for i, c in zip(order, cards, strict=True):
        c["repos"] = (spans or {}).get(i, c["repos"])
    rank.number(cards)
    return {"cards": cards, "completed": [], "other_work": [], "at": "2026-12-23T00:00:00+00:00"}


@pytest.fixture
def served(tmp_path, monkeypatch):  # noqa: C901 — TD-3730
    """The UI on a port of its own, its host agent a fake that records each `rank_move` and refuses while told to."""
    said = {"moves": [], "refuse": "", "order": ORDER, "spans": {}}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "rank_move":
                if said["refuse"]:
                    raise AgentError(said["refuse"])
                said["moves"].append(kw)
                return {"moved": True}
            if method == "inbox":
                return {"entries": []}
            if method == "queue":
                return _queue(said["order"], said["spans"])
            return {"repos": {}, "doing_log": [], "list": [], "usage": {}, "host": {"name": "kmaster"}}.get(method, {})

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(ui.create_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}", said
    server.should_exit = True
    t.join(10)


HEAD = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, out = sys.argv[1], {}
CARD = lambda i: f'#qcards > .qcard[data-card="{i}"]'
ORDER = "() => [...document.querySelectorAll('#qcards > .qcard[data-card]')].map((c) => c.dataset.card)"
FOCUS = ("() => { const e = document.activeElement, c = e.closest('.qcard');"
         " return [c && c.dataset.card, e.dataset.move || e.tagName.toLowerCase()]; }")
def open_queue(b, **kw):
    ctx = b.new_context(**kw)
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector("#qcards > .qcard[data-card]")
    sent = []
    pg.on("request", lambda r: sent.append(json.loads(r.post_data)) if "/api/rank/move" in r.url else None)
    return ctx, pg, sent
with sync_playwright() as p:
    b = p.chromium.launch()
"""

TOUCH = (
    HEAD
    + r"""
    for width in (400, 1000):
        ctx, pg, sent = open_queue(b, viewport={"width": width, "height": 800}, has_touch=True, is_mobile=True)
        card = CARD("b#TD-15")
        boxes = pg.evaluate("(s) => [...document.querySelectorAll(s + ' > .qblock > .qarrow')]"
                            ".map((e) => e.getBoundingClientRect()).map((r) => [r.width, r.height, r.left, r.top])",
                            card)
        out[f"arrows{width}"] = boxes
        out[f"sideways{width}"] = pg.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        out[f"menu{width}"] = pg.evaluate("(s) => [...document.querySelectorAll(s + ' .qdots .qmove')]"
                                          ".map((e) => [e.dataset.move, getComputedStyle(e).display !== 'none'])", card)
        out[f"names{width}"] = pg.get_attribute(card + " .qdots > summary", "aria-label")
        out[f"grip{width}"] = pg.evaluate("(s) => getComputedStyle(document.querySelector(s + ' .qgrip')).display",
                                          card)
        # three taps on one spot
        up = pg.locator(card + " > .qblock > .qarrowup")
        up.evaluate("(e) => e.scrollIntoView({block: 'center'})")
        at = up.bounding_box()
        x, y = at["x"] + at["width"] / 2, at["y"] + at["height"] / 2
        places, tops, focus = [], [], []
        for _ in range(3):
            pg.touchscreen.tap(x, y)
            pg.wait_for_timeout(400)
            places.append(pg.evaluate(ORDER).index("b#TD-15"))
            tops.append(up.bounding_box()["y"] - at["y"])
            focus.append(pg.evaluate(FOCUS))
        out[f"taps{width}"] = {"places": places, "tops": tops, "focus": focus, "sent": sent[:]}
        ctx.close()
    b.close()
print(json.dumps(out))
"""
)

# a second tap while the cards still slide: the slide is held where it starts, then set to each moment of its run
INSIDE = (
    HEAD
    + r"""
    HOLD = ("() => { const run = Element.prototype.animate; window.slides = [];"
            " Element.prototype.animate = function (...a) { const x = run.apply(this, a);"
            " x.pause(); window.slides.push(x); return x; }; }")
    AT = "([t, x, y]) => { window.slides.forEach((a) => { if (a.playState === 'paused') a.currentTime = t; });" \
         " const c = document.elementFromPoint(x, y).closest('.qcard'); return c && c.dataset.card; }"
    for width in (400, 1000):
        ctx, pg, sent = open_queue(b, viewport={"width": width, "height": 800}, has_touch=True, is_mobile=True)
        pg.evaluate(HOLD)
        up = pg.locator(CARD("d#TD-21") + " > .qblock > .qarrowup")
        up.evaluate("(e) => e.scrollIntoView({block: 'center'})")
        at = up.bounding_box()
        x, y = at["x"] + at["width"] / 2, at["y"] + at["height"] / 2
        under, slid = [], []
        for _ in range(3):
            pg.evaluate("window.slides = []")
            pg.touchscreen.tap(x, y)
            pg.wait_for_function("window.slides.length > 0")
            slid.append(pg.evaluate("window.slides.length"))
            under += [pg.evaluate(AT, [t, x, y]) for t in range(0, 200, 5)]
            pg.evaluate(AT, [120, x, y])  # the next tap lands here, mid-slide
        pg.wait_for_timeout(300)
        out[str(width)] = {"under": sorted(set(map(str, under))), "slid": slid, "sent": [m["ids"] for m in sent],
                           "left": pg.evaluate("[...document.querySelectorAll('#qcards > .qcard')]"
                                               ".filter((c) => c.style.pointerEvents).length")}
        pg.evaluate("window.slides.forEach((a) => a.playState === 'paused' && a.finish())")
        pg.wait_for_timeout(100)
        out[str(width)]["after"] = pg.evaluate("[...document.querySelectorAll('#qcards > .qcard')]"
                                               ".filter((c) => c.style.pointerEvents).length")
        ctx.close()
    b.close()
print(json.dumps(out))
"""
)

MOUSE = (
    HEAD
    + r"""
    ctx, pg, sent = open_queue(b, viewport={"width": 1200, "height": 900})
    out["step_shown"] = pg.locator(CARD("a#TD-0") + " .qarrow").first.is_visible()
    off = "(s) => [...document.querySelectorAll(s + ' .qdots .qmove')].map((e) => e.disabled)"
    out["first"] = pg.evaluate(off, CARD("a#TD-0"))
    out["alone"] = [pg.evaluate(off, CARD("c#TD-99")),
                    pg.evaluate("(s) => getComputedStyle(document.querySelector(s + ' .qgrip')).display",
                                CARD("c#TD-99"))]

    def press(cid, how):
        d = pg.locator(CARD(cid) + " .qhead .qright details.qdots")
        if d.get_attribute("open") is None:
            d.locator("summary").click()
        d.locator(f".qmove[data-move='{how}']").click()
        pg.wait_for_timeout(300)
        return {"focus": pg.evaluate(FOCUS), "open": d.get_attribute("open") is not None}

    # a#TD-4 up: past a#TD-2, then past a#TD-0 to the first place among its mates, where ↑ is disabled
    out["up1"] = press("a#TD-4", "up")
    out["up2"] = press("a#TD-4", "up")
    out["top"] = press("a#TD-10", "top")
    out["sent_menu"] = sent[:]
    pg.keyboard.press("Escape")

    # a refused move puts the card back, with the home's words
    pg.route("**/api/rank/move", lambda r: r.fulfill(status=409, content_type="application/json",
                                                     body=json.dumps({"detail": "not adjacent"})))
    BOTH = "() => { const q = document.querySelector('#qcards'); return [q.dataset.upnext, q.dataset.uprank]; }"
    before, both = pg.evaluate(ORDER), pg.evaluate(BOTH)
    press("b#TD-7", "up")
    out["refused"] = [pg.evaluate(ORDER) == before, pg.inner_text("#qwhy"), pg.evaluate(BOTH) == both]
    pg.unroute("**/api/rank/move")
    pg.keyboard.press("Escape")

    # the drag: mates stay, the rest fades; let go on a faded card it lands beside the mate it passes
    FADED = ("(s) => { let e = document.querySelector(s), o = 1;"
             " while (e) { o *= +getComputedStyle(e).opacity; e = e.parentElement; } return o; }")

    def lift(cid):
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector("#qcards > .qcard[data-card]")
        pg.locator(CARD(cid)).evaluate("(e) => e.scrollIntoView({block: 'center'})")
        pg.hover(CARD(cid) + " .qgrip")
        pg.mouse.down()

    def over(cid, part):
        r = pg.locator(CARD(cid)).bounding_box()
        for _ in range(2):
            pg.mouse.move(r["x"] + 300, r["y"] + r["height"] * part, steps=4)
        pg.wait_for_timeout(400)

    # the classes a drag puts on and takes off work out no arrow again; a class of any other kind does
    MARKS = ("() => { const run = DOMTokenList.prototype.toggle; window.marks = 0;"
             " DOMTokenList.prototype.toggle = function (...a) {"
             " if (a[0] === 'qnomate') window.marks++; return run.apply(this, a); }; }")
    lift("a#TD-12")
    pg.evaluate(MARKS)
    for cid in ("b#TD-9", "a#TD-8", "b#TD-7", "a#TD-10"):
        over(cid, 0.3)
    out["drag_marks"] = pg.evaluate("window.marks")
    pg.keyboard.press("Escape")
    pg.mouse.up()
    pg.wait_for_timeout(200)
    out["end_marks"] = pg.evaluate("window.marks")
    pg.evaluate("(s) => document.querySelector(s).classList.add('qoff')", CARD("a#TD-8"))
    pg.wait_for_timeout(100)
    out["pick_marks"] = pg.evaluate("window.marks")

    sent.clear()
    lift("a#TD-12")
    over("b#TD-9", 0.5)  # a faded card, between the mates a#TD-8 and a#TD-10
    out["fade"] = [pg.evaluate(FADED, CARD(i)) for i in ("a#TD-10", "a#TD-8", "b#TD-9", "c#TD-99")]
    out["fade_heading"] = pg.evaluate(FADED, "#qupnext .qghead")
    # what the script marked is what the rule it replaced found for itself: all that is no mate and holds none
    out["fade_as_ruled"] = pg.evaluate(
        "() => { const q = document.querySelector('#queuelists'), all = [...q.querySelectorAll('*')];"
        " const no = ':not(.qmate):not(:has(.qmate))';"
        " q.classList.add('qdg');"
        " const old = '#queuelists.qdg > ' + no + ', #queuelists.qdg :has(.qmate) > ' + no;"
        " const ruled = all.filter((e) => e.matches(old));"
        " q.classList.remove('qdg');"
        " const marked = all.filter((e) => e.classList.contains('qfaded'));"
        " return [ruled.length > 0, ruled.length === marked.length && ruled.every((e, i) => e === marked[i])]; }")
    out["line"] = pg.evaluate("[...document.querySelectorAll('.dropbefore, .dropafter')]"
                              ".map((c) => [c.dataset.card, c.classList.contains('dropbefore'), c.dataset.dropn])")
    pg.mouse.up()
    pg.wait_for_timeout(400)
    out["dropped"] = sent[:]
    out["numbers"] = [pg.inner_text(CARD(i) + " > .qblock .qbword") for i in ("a#TD-12", "a#TD-10")]
    out["drawn"] = pg.evaluate(ORDER)[10:14]
    out["after_drop"] = [pg.evaluate(FADED, CARD("b#TD-9")), pg.locator(".qfaded, .qmate").count()]

    # where letting go would leave it among its mates as it is: no line, nothing sent
    sent.clear()
    lift("a#TD-12")
    over("b#TD-11", 0.5)
    out["same_line"] = pg.locator(".dropbefore, .dropafter").count()
    pg.mouse.up()
    pg.wait_for_timeout(400)
    out["same_sent"] = sent[:]

    # Escape ends the fade
    lift("a#TD-12")
    over("b#TD-9", 0.5)
    pg.keyboard.press("Escape")
    pg.mouse.up()
    pg.wait_for_timeout(400)
    out["escaped"] = [pg.evaluate(FADED, CARD("b#TD-9")), pg.locator(".qfaded, .qmate, .dragging").count(), sent[:]]
    b.close()
print(json.dumps(out))
"""
)


# a card of both repos, 2nd in a and 6th in b, drawn at its 2 between b's 2 and 3: out of turn among b's cards
SPANNING = ["b#TD-1", "b#TD-2", "b#TD-3", "b#TD-4", "b#TD-5", "a#TD-6", "a#TD-50", "b#TD-7"]

SPAN_DRAG = (
    HEAD
    + r"""
    ctx, pg, sent = open_queue(b, viewport={"width": 1200, "height": 900})
    pg.route("**/api/rank/move", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
    out["drawn"] = pg.evaluate(ORDER)
    pg.hover(CARD("b#TD-4") + " .qgrip")
    pg.mouse.down()
    r = pg.locator(CARD("a#TD-50")).bounding_box()
    for _ in range(2):
        pg.mouse.move(r["x"] + 300, r["y"] + r["height"] * 0.3, steps=4)
    pg.wait_for_timeout(400)
    out["mates"] = pg.evaluate("[...document.querySelectorAll('#qcards > .qcard.qmate')].map((c) => c.dataset.card)")
    out["opacity"] = pg.evaluate("(s) => getComputedStyle(document.querySelector(s)).opacity", CARD("a#TD-50"))
    out["line"] = pg.evaluate("[...document.querySelectorAll('.dropbefore, .dropafter')]"
                              ".map((c) => [c.dataset.card, c.classList.contains('dropbefore'), c.dataset.dropn])")
    pg.mouse.up()
    pg.wait_for_timeout(400)
    out["sent"] = sent[:]
    b.close()
print(json.dumps(out))
"""
)


def _run(python: str, script: str, url: str) -> dict:
    p = subprocess.run([python, "-c", script, url], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr[-4000:]
    return json.loads(p.stdout.splitlines()[-1])


@pytest.mark.integration
def test_the_touch_arrows_keep_the_card_under_the_finger(served, browser_python):
    url, _ = served
    got = _run(browser_python, TOUCH, url)
    for width in (400, 1000):
        arrows = got[f"arrows{width}"]
        assert len(arrows) == 2 and all(w >= 44 and h >= 44 for w, h, *_ in arrows), arrows
        assert got[f"sideways{width}"] <= 0 and got[f"grip{width}"] == "none"
        assert got[f"menu{width}"] == [["top", True], ["up", False], ["down", False]]
        assert "Move to top" in got[f"names{width}"] and "Move up" not in got[f"names{width}"]
        taps = got[f"taps{width}"]
        assert taps["places"] == [sorted(taps["places"], reverse=True)[i] for i in range(3)]
        assert len(set(taps["places"])) == 3 and all(abs(t) <= 1 for t in taps["tops"]), taps
        assert taps["focus"] == [["b#TD-15", "up"]] * 3
        assert [m["next"] for m in taps["sent"]] == ["b#TD-13", "b#TD-11", "b#TD-9"]
    # the two arrows of a phone stand at the strip's two ends; wider, side by side at the block's foot
    (_, _, lx, ly), (_, _, rx, ry) = got["arrows400"]
    assert rx - lx > 250 and ry == ly
    (_, _, lx, ly), (_, _, rx, ry) = got["arrows1000"]
    assert 44 <= rx - lx <= 60 and ry == ly


@pytest.mark.integration
def test_a_second_tap_inside_the_slide_moves_the_same_card(served, browser_python):
    url, said = served
    said["order"] = SIX
    got = _run(browser_python, INSIDE, url)
    for width in ("400", "1000"):
        assert min(got[width]["slid"]) >= 5, "other repos' cards slid past"
        assert got[width]["under"] == ["d#TD-21"], "no sliding card takes the press"
        assert got[width]["sent"] == [["d#TD-21"]] * 3, got[width]["sent"]
        assert got[width]["after"] == 0, "a card takes presses again once it has slid"


@pytest.mark.integration
def test_the_arrows_focus_and_the_drag_with_a_mouse(served, browser_python):
    url, _ = served
    got = _run(browser_python, MOUSE, url)
    assert got["drag_marks"] == got["end_marks"] == 0 and got["pick_marks"] > 0, "a drag's classes mark nothing"
    assert got["step_shown"] is False, "no arrows on the card with a mouse"
    assert got["first"] == [True, True, False]
    assert got["alone"] == [[True, True, True], "none"], "no mate: every arrow disabled and no grip"
    assert got["up1"] == {"focus": ["a#TD-4", "up"], "open": True}
    assert got["up2"] == {"focus": ["a#TD-4", "down"], "open": True}, "↑ disabled now: the arrow beside it"
    assert got["top"] == {"focus": ["a#TD-10", "summary"], "open": True}
    assert [(m.get("prev"), m.get("next"), m["scope"]) for m in got["sent_menu"]] == [
        (None, "a#TD-2", "a"), (None, "a#TD-0", "a"), (None, "a#TD-4", "a"),
    ]  # fmt: skip
    assert got["refused"][0] and "not adjacent" in got["refused"][1]
    assert got["refused"][2], "both orders are put back"
    assert got["fade"][0] == got["fade"][1] == 1 and all(o < 0.4 for o in got["fade"][2:]), got["fade"]
    assert got["fade_heading"] < 0.4
    assert got["fade_as_ruled"] == [True, True], "the marked elements are those the replaced rule faded"
    assert got["line"] == [["a#TD-10", True, "6 in a"]], "the one line, before the mate it passes, with its number"
    assert [(m.get("prev"), m.get("next"), m["scope"]) for m in got["dropped"]] == [(None, "a#TD-10", "a")]
    # the card takes the number the line said, drawn where the card it passed stood, and the turns are counted again
    assert got["numbers"] == ["6", "7"] and got["drawn"].index("a#TD-12") < got["drawn"].index("a#TD-10"), got
    assert got["after_drop"] == [1, 0]
    assert got["same_line"] == 0 and got["same_sent"] == []
    assert got["escaped"] == [1, 0, []]


@pytest.mark.integration
def test_no_drop_is_beside_a_card_of_two_repos_where_it_is_out_of_turn(served, browser_python):
    url, said = served
    said["order"], said["spans"] = SPANNING, {"a#TD-50": ["a", "b"]}
    got = _run(browser_python, SPAN_DRAG, url)
    assert got["drawn"] == ["b#TD-1", "a#TD-6", "b#TD-2", "a#TD-50", "b#TD-3", "b#TD-4", "b#TD-5", "b#TD-7"]
    assert got["mates"] == ["b#TD-1", "b#TD-2", "b#TD-3", "b#TD-4", "b#TD-5", "b#TD-7"]
    assert float(got["opacity"]) < 0.4, "the card of two repos is faded"
    # over it, the line is on the in-turn mate below, with the number the card takes
    assert got["line"] == [["b#TD-3", True, "3 in b"]]
    assert [(m.get("prev"), m.get("next"), m["scope"]) for m in got["sent"]] == [(None, "b#TD-3", "b")]
