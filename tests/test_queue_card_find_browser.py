"""TD-3760 in a browser on the seeded home (§4.5 screen 12 *The find reads the card's page too*): a card found by
its page's words says where, a find asks once and only for words worth asking, a failed read says so and Enter asks
again, and an address with a find lands once the answer is drawn."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from _steady_load import STEADY
from test_ui_page_bytes import WAITING, _app

# two widths, some twenty pages: past 110 s on a loaded machine, where the dump of a test held to 120 s kills it
# (TD-3890, tests/_hang_dump.py). Above its script's own bound of 240 s, so that bound is the one that reports
pytestmark = [pytest.mark.integration, pytest.mark.timeout(360)]

SCRIPT = (
    STEADY
    + r"""
import json, sys
from playwright.sync_api import sync_playwright

url, shots, out = sys.argv[1], sys.argv[2], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, width, height, scheme in (("desk", 1200, 900, "light"), ("phone", 390, 800, "dark")):
        ctx = b.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
        ctx.route_web_socket("**/events*", lambda ws: None)
        pg = ctx.new_page()
        steady(pg)
        asks, errors, out_still = [], [], set()
        # the find box's focus sends an ask with no words (TD-4157), which is not counted here
        pg.on("request", lambda r: asks.append(r.url)
              if "/api/queue/find" in r.url and not r.url.endswith("?q=") else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        # every read that can still move the page: a find, and a re-read of the lists
        pg.on("request", lambda r: out_still.add(r) if "/api/queue/find" in r.url or "part=1" in r.url else None)
        # a read a navigation cut off may never be said to have ended
        pg.on("request", lambda r: out_still.clear() if r.is_navigation_request() else None)
        pg.on("requestfinished", lambda r: out_still.discard(r))
        pg.on("requestfailed", lambda r: out_still.discard(r))

        def settled(since):
            '''A find sent past the first `since`, nothing still out and nothing sent for a second: what the page
            does with an answer it does as the answer comes, so it is done. Never a time the machine must meet.'''
            for _ in range(60):
                n = len(asks)
                pg.wait_for_timeout(1000)
                if n > since and n == len(asks) and not out_still:
                    return
            raise AssertionError(f"not settled: {len(asks) - since} asks, out {[r.url for r in out_still]}")

        pg.goto(url + "/queue", wait_until="load")
        pg.fill("#qfindbox", "ab cd")
        pg.wait_for_timeout(800)
        short = len(asks)
        pg.fill("#qfindbox", "")
        pg.type("#qfindbox", "long way round", delay=20)
        pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) mark.findmark")
        pg.wait_for_timeout(600)
        line = pg.locator(".qgroup .qcard:not(.qoff) .qmatch:not([hidden])").first
        got = {"short_asks": short, "asks": len(asks), "line": line.inner_text(), "errors": errors,
               "cards": pg.locator(".qgroup .qcard:not(.qoff)").count()}
        if shots:
            whole = line.locator("xpath=ancestor::div[contains(concat(' ',@class,' '),' qcard ')]")
            whole.screenshot(path=f"{shots}/card-{name}.png")
        done = pg.locator(".qdline:not(.qoff):not([hidden]) .qmatch")
        pg.fill("#qfindbox", "script stub title theme")
        pg.wait_for_selector(".qdline:not(.qoff) .qmatch", state="attached")
        got["done"] = done.first.inner_text() if done.count() else pg.locator(".qdline .qmatch").first.text_content()
        if shots and done.count():
            whole = done.first.locator("xpath=ancestor::div[contains(concat(' ',@class,' '),' qdline ')]")
            whole.screenshot(path=f"{shots}/done-{name}.png")
        # an address with a find and a card only its page's words match: landed once the answer is drawn
        with pg.expect_response("**/api/queue/find*long*"):
            pg.fill("#qfindbox", "long way round")
        pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) mark.findmark")
        cid = pg.locator(".qgroup .qcard:not(.qoff)").first.get_attribute("data-card")
        pg.goto("about:blank")
        pg.goto(url + "/queue?find=long+way+round#" + cid.replace("#", "%23"), wait_until="load")
        pg.wait_for_selector(".qring")
        got["landed"] = pg.locator(".qring").count()
        got["kept"] = pg.input_value("#qfindbox")
        # words never asked for drop the find at once
        pg.goto("about:blank")
        n = len(asks)
        pg.goto(url + "/queue?find=zz#" + cid.replace("#", "%23"), wait_until="load")
        pg.wait_for_selector(".qring")
        got["short_drop"] = [pg.input_value("#qfindbox"), len(asks) - n]
        # a read that fails says so, and Enter asks again
        pg.goto(url + "/queue", wait_until="load")
        pg.route("**/api/queue/find*", lambda r: r.fulfill(status=502, body="no"))
        pg.fill("#qfindbox", "long way round")
        pg.wait_for_selector("#qfindfail:not([hidden])")
        got["failed"] = pg.locator("#qfindfail").inner_text()
        if shots:
            pg.locator("#qfilters").screenshot(path=f"{shots}/failed-{name}.png")
        pg.unroute("**/api/queue/find*")
        n = len(asks)
        pg.press("#qfindbox", "Enter")
        pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden])")
        got["again"] = [len(asks) - n, pg.locator("#qfindfail:not([hidden])").count()]
        # every card the answer names is drawn and counted, those past the first thirty too
        pg.goto("about:blank")
        n = len(asks)
        with pg.expect_response("**/api/queue/find*") as said:
            pg.goto(url + "/queue?find=long+way+round", wait_until="load")
        named = sorted(said.value.json()["cards"])
        pg.wait_for_function("!document.querySelector('#qfindfail:not([hidden])')")
        settled(n)
        drawn = pg.evaluate("[...document.querySelectorAll('.qgroup .qcard:not(.qoff)[data-card]')]"
                            ".map((c) => c.dataset.card)")
        got["named_not_drawn"] = sorted(set(named) - set(drawn))[:5]
        # Refresh asks again
        n = len(asks)
        pg.evaluate("document.querySelector('#qrefresh').click()")
        settled(n)
        got["refresh_asks"] = len(asks) - n
        # a whole draw's read that fails leaves the older answer standing, and its line says so
        pg.route("**/api/queue/find*", lambda r: r.fulfill(status=502, body="no"))
        pg.evaluate("document.querySelector('#qrefresh').click()")
        pg.wait_for_selector("#qfindfail:not([hidden])")
        got["stale"] = [pg.locator("#qfindfail").inner_text(),
                        pg.locator(".qgroup .qcard:not(.qoff) .qmatch:not([hidden])").count()]
        pg.unroute("**/api/queue/find*")
        n = len(asks)
        pg.press("#qfindbox", "Enter")
        pg.wait_for_function("!document.querySelector('#qfindfail:not([hidden])')")  # hidden as the ask is made
        settled(n)  # …and the answer in, so no line of it moves the place below
        got["stale_again"] = len(asks) - n
        # Back to a load with a find and no place: the offset stands once the answer is drawn
        target = named[-1]
        # the place is read once the page is laid out whole (§4.5 *Responsiveness* rule 4, TD-4495)
        pg.wait_for_function("document.documentElement.dataset.soon === undefined")
        pg.locator(f".qcard[data-card='{target}']").first.scroll_into_view_if_needed()
        pg.wait_for_timeout(300)
        was = pg.evaluate("window.scrollY")
        pg.evaluate("sessionStorage.clear()")
        pg.goto(url + "/settings", wait_until="load")
        pg.evaluate("sessionStorage.clear()")
        n = len(asks)
        pg.go_back(wait_until="load")
        settled(n)
        pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden])", state="attached")
        got["offset"] = [was, pg.evaluate("window.scrollY")]
        out[name] = got
        ctx.close()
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


def test_the_find_reads_a_cards_page(served, browser_python):
    args = [browser_python, "-c", SCRIPT, served, os.environ.get("FIND_SHOTS", "")]
    p = subprocess.run(args, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    for name, got in json.loads(p.stdout).items():
        assert got["errors"] == [], name
        assert got["short_asks"] == 0, "words all under three characters are never asked for"
        assert got["asks"] == 1, (name, got)
        assert got["line"].startswith("Matches in ") and got["cards"] >= 1, got
        assert got["done"].startswith("Matches in what was done:"), got
        assert got["landed"] == 1 and got["kept"] == "long way round", got
        assert got["short_drop"] == ["", 0], got
        assert got["failed"] == "Only ids and titles were searched. Press Enter to try again."
        assert got["again"] == [1, 0], got
        assert got["named_not_drawn"] == [] and got["refresh_asks"] >= 1, got
        assert got["stale"][0] == "The cards’ pages could not be read again. Press Enter to try again.", got
        assert got["stale"][1] > 0 and got["stale_again"] == 1, got
        assert got["offset"][0] > 0 and abs(got["offset"][0] - got["offset"][1]) <= 4, got
