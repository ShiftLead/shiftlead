"""TD-3760 in a browser on the seeded home (§4.5 screen 12 *While it is out*, *A landing waits for the answer*, *A
scroll offset waits for the answer too*): an answer only adds, counts and opens what holds a match; a patch asks
nothing; a landing and a Back's offset wait for the answer and give way to the person; a grouped step says why it
matched."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from _steady_load import STEADY
from test_ui_page_bytes import WAITING, _app

# each script loads many pages and waits for what they draw, however late on a loaded machine (TD-3890): above its
# own bound of 300 s, so that bound is the one that reports
pytestmark = [pytest.mark.integration, pytest.mark.timeout(360)]

SCRIPT = (
    STEADY
    + r"""
import json, sys
from urllib.parse import quote
from playwright.sync_api import sync_playwright

url, part, out = sys.argv[1], sys.argv[2], {}
Q = "long way round"
FIND = "**/api/queue/find*"
LINE = ".qgroup .qcard:not(.qoff) .qmatch:not([hidden])"
ids = "[...document.querySelectorAll('.qgroup .qcard:not(.qoff)[data-card]')].map((c) => c.dataset.card)"


# the find box's focus sends an ask with no words (TD-4157): neither counted nor held here
def empty(u):
    return u.endswith("?q=")


def fresh(b, hold=None, fail=False):
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    steady(pg)
    pg.asks, pg.held, pg.errors = [], [], []
    pg.on("request", lambda r: pg.asks.append(r.url) if "/api/queue/find" in r.url and not empty(r.url) else None)
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    # the page's finds and re-reads that are still out, and how many it has sent: what `settled` waits on
    pg.out, pg.sent = set(), 0

    def began(r):
        if r.is_navigation_request():
            pg.out.clear()  # a read a navigation cut off may never be said to have ended
        if "/api/queue/find" in r.url or "part=1" in r.url:
            pg.out.add(r)
            pg.sent += 1

    pg.on("request", began)
    pg.on("requestfinished", lambda r: pg.out.discard(r))
    pg.on("requestfailed", lambda r: pg.out.discard(r))
    # that an input reached the page, and that a load was shown, said by the page itself
    pg.add_init_script("addEventListener('wheel', () => { window.wheeled = true; }, {passive: true, capture: true});"
                       "addEventListener('pageshow', () => { window.shown = true; });")
    if hold:
        hold_finds(pg)
    if fail:
        pg.route(FIND, lambda r: r.fulfill(status=502, body="no"))
    return pg


# every find with words is kept from here, until `open_finds` lets them all through, those sent later too
def hold_finds(pg):
    pg.open = False
    pg.route(FIND, lambda r: r.continue_() if pg.open or empty(r.request.url) else pg.held.append(r))


def release(pg, i=0):
    try:
        pg.held.pop(i).continue_()
    except Exception:
        pass  # the page dropped it


def open_finds(pg):
    pg.open = True
    while pg.held:
        release(pg)


def settled(pg):
    # nothing out but what is held, and nothing sent for a second: what the page does with an answer it does as the
    # answer comes, so it is done. It never ends early on a slow machine, which keeps its request out
    for _ in range(90):
        n = pg.sent
        pg.wait_for_timeout(1000)
        if n == pg.sent and not pg.out - {r.request for r in pg.held}:
            return
    raise AssertionError(f"not settled: out {[r.url for r in pg.out]}")


# Up next's and Waiting's rest, read at a find's first key: until it is in, a group counts cards it has not drawn
def rest_in(pg):
    pg.wait_for_function("!AO.qStubbed(document.querySelector('#queuelists'))")


def waited(pg, n=1):
    for _ in range(600):  # as long as Playwright's own waits: a loaded machine sends it late
        if len(pg.held) >= n:
            return
        pg.wait_for_timeout(50)
    raise AssertionError(f"held {len(pg.held)}")


def done(pg):
    assert pg.errors == [], pg.errors
    pg.context.close()


with sync_playwright() as p:
    b = p.chromium.launch()

    # where the landing is wanted: a card only its page's words match
    pg = fresh(b)
    pg.goto(url + "/queue?find=" + quote(Q), wait_until="load")
    pg.wait_for_selector(LINE, state="attached")
    target = pg.locator(".qgroup .qcard:not(.qoff)[data-card]").last.get_attribute("data-card")
    done(pg)
    frag = "#" + quote(target, safe="")

    if part == "answers":
        # counts, a folded group, and an answer that only adds
        pg = fresh(b, hold=True)
        pg.goto(url + "/queue", wait_until="load")
        group = "document.querySelector('#qwaiting').closest('.qgroup')"
        pg.locator(".qgroup:has(#qwaiting) .qghead, .qgroup#qwaiting .qghead").first.click()
        folded = group + ".classList.contains('qgfolded')"
        out["folded_before"] = pg.evaluate(folded)
        pg.fill("#qfindbox", Q)
        waited(pg)
        rest_in(pg)
        before = set(pg.evaluate(ids))
        open_finds(pg)
        pg.wait_for_selector(LINE, state="attached")
        after = set(pg.evaluate(ids))
        share = pg.evaluate(group + ".querySelector('.qshare').textContent")
        n = pg.evaluate(group + ".querySelectorAll('.qcard:not(.qoff)').length")
        out["only_adds"] = [before <= after, len(after) > len(before)]
        out["share"] = [share, n]
        out["summary"] = pg.evaluate("document.querySelector('#qfilters').innerText")
        out["folded_after"] = pg.evaluate(folded)
        done(pg)

        # an older answer arriving late changes nothing
        pg = fresh(b, hold=True)
        pg.goto(url + "/queue", wait_until="load")
        pg.fill("#qfindbox", Q)
        waited(pg)
        rest_in(pg)
        pg.fill("#qfindbox", "zzzznothing")
        for _ in range(600):
            newer = [i for i, r in enumerate(pg.held) if "zzzznothing" in r.request.url]
            if newer:
                break
            pg.wait_for_timeout(50)
        release(pg, newer[-1])
        pg.wait_for_function(f"{ids}.length === 0")
        second = pg.evaluate(ids)
        open_finds(pg)
        pg.wait_for_timeout(500)
        out["late"] = [second == pg.evaluate(ids), pg.locator(LINE).count()]
        done(pg)

        # a patch asks nothing
        pg = fresh(b)
        pg.goto(url + "/queue?find=" + quote(Q), wait_until="load")
        pg.wait_for_selector(LINE, state="attached")
        settled(pg)
        changed = []

        def change(r):
            res = r.fetch()
            body = res.text().replace("qpword p-medium\">Medium", "qpword p-low\">Low", 1)
            changed.append(1)
            r.fulfill(response=res, body=body, headers={k: v for k, v in res.headers.items() if k != "etag"})

        pg.route("**/queue?*part=1*", change)
        n = len(pg.asks)
        with pg.expect_response("**/queue?*part=1*"):
            pg.evaluate("AO.refreshInboxPage()")
        pg.wait_for_timeout(2000)
        out["patch"] = [len(changed) >= 1, len(pg.asks) - n]
        out["patch_lines"] = pg.locator(LINE).count()

        # the line is words, never markup
        cid = pg.locator(".qgroup .qcard:not(.qoff)[data-card]").first.get_attribute("data-card")
        pg.route(FIND, lambda r: r.fulfill(json={"q": "xyzzy", "lines": {}, "cards": {
            cid: {"label": "in the notes", "text": "<img src=x onerror=alert(1)>", "more": 2}}}))
        pg.fill("#qfindbox", "xyzzy")
        pg.wait_for_function("[...document.querySelectorAll('.qmatch')].some((e) => e.textContent.includes('<img'))")
        out["escaped"] = [pg.locator(LINE).first.inner_text(), pg.locator(".qmatch img").count()]
        done(pg)

        # a grouped step says why it matched
        pg = fresh(b)
        pg.goto(url + "/queue?find=after+the+promote", wait_until="load")
        pg.wait_for_selector(".qgroup .qcard.qstep:not(.qoff) .qmatch", state="attached")
        out["step"] = pg.locator(".qcard.qstep:not(.qoff) .qmatch").first.text_content()
        done(pg)

    elif part == "landing":
        def landing(name, query, then=None, ring=True, fail=False, **kw):
            pg = fresh(b, fail=fail, **kw)
            pg.goto(url + query + frag, wait_until="load")
            if then:
                then(pg)
            # the landing where one is wanted, else the answer drawn, which lands in the same turn: never a time
            pg.wait_for_selector(".qring" if ring else LINE, state="attached")
            settled(pg)
            out[name] = [pg.locator(".qring").count(), pg.input_value("#qfindbox"), len(pg.asks)]
            if fail:
                out["failed_said"] = pg.locator("#qfindfail:not([hidden])").count()
            done(pg)

        def wheel(pg):
            waited(pg)
            pg.mouse.move(600, 400)
            pg.mouse.wheel(0, 100)
            pg.wait_for_function("window.wheeled")  # sent to the browser, it is not yet the page's
            open_finds(pg)

        def key(pg):
            waited(pg)
            pg.keyboard.press("PageDown")
            open_finds(pg)

        landing("wheel", "/queue?find=" + quote(Q), wheel, ring=False, hold=True)
        landing("key", "/queue?find=" + quote(Q), key, ring=False, hold=True)
        landing("failed", "/queue?find=" + quote(Q), fail=True)
        landing("unnamed", "/queue?find=zzzz")
        landing("chip", "/queue?team=nobody&find=" + quote(Q), hold=True)
        landing("short", "/queue?find=ab")

        # a stored ‹ Queue place only the page's words show
        pg = fresh(b)
        pg.goto(url + "/queue?find=" + quote(Q), wait_until="load")
        pg.wait_for_selector(LINE, state="attached")
        # the place is read once the page is laid out whole (§4.5 *Responsiveness* rule 4, TD-4495)
        pg.wait_for_function("document.documentElement.dataset.soon === undefined")
        card = pg.locator(f".qgroup .qcard[data-card='{target}']").first
        card.scroll_into_view_if_needed()
        top = card.bounding_box()["y"]
        card.locator("a[data-cardhref]").first.click()
        pg.wait_for_url("**/card/**")
        hold_finds(pg)
        pg.go_back(wait_until="load")
        waited(pg)
        pg.wait_for_function("window.shown")  # the return has read the place, and waits for the answer
        n = len(pg.asks)
        open_finds(pg)
        for _ in range(600):  # the whole draw on the place asks again, after it has set the scroll
            if len(pg.asks) > n:
                break
            pg.wait_for_timeout(50)
        settled(pg)
        now = pg.locator(f".qgroup .qcard[data-card='{target}']").first.bounding_box()["y"]
        out["place"] = [round(top), round(now), pg.input_value("#qfindbox")]
        done(pg)

    else:
        # a Back with no place stored: the offset waits for the answer
        def back(name, mode):
            pg = fresh(b)
            pg.goto(url + "/queue?find=" + quote(Q), wait_until="load")
            pg.wait_for_selector(LINE, state="attached")
            settled(pg)
            # the place is read once the page is laid out whole (§4.5 *Responsiveness* rule 4, TD-4495)
            pg.wait_for_function("document.documentElement.dataset.soon === undefined")
            pg.locator(f".qgroup .qcard[data-card='{target}']").first.scroll_into_view_if_needed()
            pg.wait_for_timeout(300)
            was = pg.evaluate("window.scrollY")
            pg.goto(url + "/settings", wait_until="load")
            pg.evaluate("sessionStorage.clear()")
            if mode == "failed":
                pg.route(FIND, lambda r: r.fulfill(status=502, body="no"))
            else:
                hold_finds(pg)
            pg.go_back(wait_until="load")
            # the boot's ask, then the return's whole draw's, which drops it: the answer is the second one's to give
            if mode != "failed":
                waited(pg, 2)
            if mode == "wheel":
                pg.mouse.move(600, 400)
                pg.mouse.wheel(0, 100)
                pg.wait_for_function("window.wheeled")
            if mode == "again":
                pg.held.clear()
                pg.goto(url + "/settings", wait_until="load")
                pg.evaluate("sessionStorage.clear()")
                pg.go_back(wait_until="load")
                waited(pg, 2)
            if mode == "failed":
                pg.wait_for_selector("#qfindfail:not([hidden])", state="attached")
            pg.wait_for_timeout(1500)
            stood = pg.evaluate("window.scrollY")
            if mode != "failed":
                open_finds(pg)
                pg.wait_for_selector(LINE, state="attached")  # drawn and the offset set in one turn
            settled(pg)
            out[name] = [was, stood, pg.evaluate("window.scrollY")]
            done(pg)

        for mode in ("plain", "wheel", "failed", "again"):
            back("back_" + mode, mode)
    b.close()
print(json.dumps(out))
"""
)


@pytest.fixture
def served(tmp_path, monkeypatch):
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


def _run(url: str, python: str, part: str) -> dict:
    p = subprocess.run([python, "-c", SCRIPT, url, part], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_answers(served, browser_python):
    got = _run(served, browser_python, "answers")
    assert got["folded_before"] and not got["folded_after"], "a folded group holding a match opens"
    assert got["only_adds"] == [True, True], got
    assert got["share"][0].startswith(f"({got['share'][1]} of "), got
    switch = re.search(r"Needs you\s+(\d+)", got["summary"]).group(1)
    assert re.search(rf"{switch}\s*need you", got["summary"]) and re.search(r"\d+ of \d+ cards", got["summary"]), got
    assert got["late"] == [True, 0], got
    assert got["patch"] == [True, 0] and got["patch_lines"] >= 1, got
    assert got["escaped"] == ["Matches in the notes: <img src=x onerror=alert(1)> and 2 more places", 0], got
    assert got["step"].startswith("Matches in "), got


def test_landing(served, browser_python):
    got = _run(served, browser_python, "landing")
    q = "long way round"
    assert got["wheel"][:2] == [0, q] and got["key"][:2] == [0, q], got
    assert got["failed"][:2] == [1, ""] and got["unnamed"][:2] == [1, ""], got
    assert got["failed_said"] == 0, "the failed read's line goes with the words it was about"
    assert got["chip"][:2] == [1, ""], "a chip hides it: the picks drop at once"
    assert got["short"] == [1, "", 0], got
    assert got["place"][2] == q and abs(got["place"][0] - got["place"][1]) <= 40, got


def test_back(served, browser_python):
    got = _run(served, browser_python, "back")
    was, _, now = got["back_plain"]
    assert was > 0 and abs(now - was) <= 4, got
    assert abs(got["back_wheel"][2] - got["back_wheel"][1]) <= 4 < abs(got["back_wheel"][2] - got["back_wheel"][0]), got
    assert abs(got["back_failed"][2] - got["back_failed"][1]) <= 4, got
    was, _, now = got["back_again"]
    assert abs(now - was) <= 4, got
