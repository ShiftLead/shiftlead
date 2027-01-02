# ruff: noqa: E501 — the driver's statements read as one line each
"""TD-4157 in a browser on the seeded home (§4.5 screen 12 *The read*, *When it is asked*): the find box's focus sends
the ask with no words and draws nothing of it, and a hidden Queue's draw asks nothing, leaving one ask owed until the
tab is seen again."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_page_bytes import WAITING, _app

pytestmark = pytest.mark.integration


@pytest.fixture
def served(tmp_path, monkeypatch):
    yield from _serve(_app(tmp_path, monkeypatch, waiting=WAITING))


HEAD = r"""
import json, sys
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
words = lambda u: parse_qs(urlsplit(u).query, keep_blank_values=True).get("q", [""])[0]
def page(b, path="/queue"):
    pg = b.new_context(viewport={"width": 1200, "height": 900}).new_page()
    pg.route_web_socket("**/events*", lambda ws: None)
    errors, asks = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("request", lambda r: asks.append(words(r.url)) if "/api/queue/find" in r.url else None)
    pg.add_init_script("let hidden = false; Object.defineProperty(document, 'hidden', { get: () => hidden });"
                       "window.hide = (v) => { hidden = v; document.dispatchEvent(new Event('visibilitychange')); };")
    pg.goto(url + path, wait_until="load")
    return pg, asks, errors
def until(pg, met):  # what the page sends, waited for as it is sent: never a time the machine must meet
    for _ in range(600):
        if met():
            return
        pg.wait_for_timeout(50)
    raise AssertionError("not met")
"""

FOCUS = (
    HEAD
    + r"""
with sync_playwright() as p:
    b = p.chromium.launch()
    pg, asks, errors = page(b)
    held = []
    pg.route("**/api/queue/find*", lambda r: held.append(r) if words(r.request.url) == "" else r.continue_())
    pg.focus("#qfindbox")
    until(pg, lambda: held)
    out["on_focus"] = list(asks)
    # words asked while the empty ask is out: neither drops the other
    # filled at once: typed key by key, a slow machine asks for part of the words, and that answer marks first
    with pg.expect_response(lambda r: "/api/queue/find" in r.url and words(r.url) == "long way round"):
        pg.fill("#qfindbox", "long way round")
    pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) mark.findmark")
    # Up next's and Waiting's rest, read at a find's first key: until it is in, the shown cards are not all drawn
    pg.wait_for_function("!AO.qStubbed(document.querySelector('#queuelists'))")
    shown = lambda: pg.locator(".qgroup .qcard:not(.qoff)").count()
    was = shown()
    held.pop().fulfill(status=200, content_type="application/json", body='{"q": "", "cards": {}, "lines": {}}')
    pg.wait_for_timeout(500)
    out["after_answer"] = [was, shown(), pg.locator(".qmatch:not([hidden]) mark.findmark").count() > 0]
    # an empty ask that fails draws nothing
    pg.evaluate("document.querySelector('#qfindbox').blur()")
    pg.focus("#qfindbox")
    until(pg, lambda: held)
    held.pop().fulfill(status=502, body="no")
    pg.wait_for_timeout(500)
    out["failed"] = [pg.locator("#qfindfail:not([hidden])").count(), shown() == was]
    # …and a focus while an ask with words is out leaves that one to answer
    pg.unroute("**/api/queue/find*")
    pg.route("**/api/queue/find*", lambda r: held.append(r) if words(r.request.url) != "" else r.continue_())
    pg.fill("#qfindbox", "long way")
    until(pg, lambda: held)
    pg.evaluate("document.querySelector('#qfindbox').blur()")
    pg.focus("#qfindbox")
    until(pg, lambda: asks[-2:] == ["long way", ""])
    held.pop().continue_()
    pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) mark.findmark")
    out["words_stood"] = [asks[-2:], pg.locator("#qfindfail:not([hidden])").count()]
    # a hidden page's focus sends none
    n = len(asks)
    pg.evaluate("document.querySelector('#qfindbox').blur(); hide(true); document.querySelector('#qfindbox').focus()")
    pg.wait_for_timeout(500)
    out["hidden_focus"] = len(asks) - n
    out["errors"] = errors
    b.close()
print(json.dumps(out))
"""
)

HIDDEN = (
    HEAD
    + r"""
def sent(asks, n):
    return [q for q in asks[n:] if q]

with sync_playwright() as p:
    b = p.chromium.launch()
    for way in sys.argv[2:]:
        pg, asks, errors = page(b)
        if way != "empty":
            pg.fill("#qfindbox", "long way round")
            pg.wait_for_selector(".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) mark.findmark")
        pg.wait_for_timeout(600)
        if way == "patched":  # a menu open on a card holds it, hidden or not
            pg.locator(".qgroup .qcard:not(.qoff) details.qdots > summary").first.click()
            pg.wait_for_timeout(200)
        parts, state = [], {"body": False, "fail": False, "hold": False, "held": []}
        def part(route):
            if state["hold"]:
                state["held"].append(route)
                return
            if state["fail"]:
                route.fulfill(status=500, body="no")
                return
            h = dict(route.request.headers)
            if state["body"]:
                h.pop("if-none-match", None)
            elif "if-none-match" in h:
                route.fulfill(status=304, headers={"ETag": h["if-none-match"]})
                return
            route.continue_(headers=h)
        pg.route("**/queue?*part=1*", part)
        pg.on("response", lambda r: parts.append(r.status) if "part=1" in r.url else None)
        n = len(asks)
        pg.evaluate("hide(true)")
        for body in (False, True, False):
            state["body"] = body
            with pg.expect_response("**/queue?*part=1*"):
                pg.evaluate("AO.refreshInboxPage()")
            pg.wait_for_timeout(300)
        hidden = sent(asks, n)
        state["body"] = True
        state["hold"] = True
        pg.evaluate("hide(false)")
        until(pg, lambda: state["held"])  # the return's read is out, and held
        pg.wait_for_timeout(500)
        before_end = sent(asks, n)
        state["hold"] = False
        state["fail"] = way == "failed"
        with pg.expect_response("**/queue?*part=1*"):
            for route in state["held"]:
                part(route)
        if way != "empty":
            until(pg, lambda: sent(asks, n))  # the ask owed, sent once the return's read is drawn
        pg.wait_for_timeout(2000)  # …and no second one after it
        out[way] = {"hidden": hidden, "before_end": before_end, "returned": sent(asks, n), "statuses": parts,
                    "errors": errors}
        pg.context.close()
    b.close()
print(json.dumps(out))
"""
)


def _run(browser_python: str, script: str, url: str, *more: str):
    p = subprocess.run([browser_python, "-c", script, url, *more], capture_output=True, text=True, timeout=200)
    assert p.returncode == 0, p.stderr[-4000:]
    return json.loads(p.stdout)


def test_the_find_boxs_focus_warms_the_index_and_draws_nothing(served, browser_python):
    got = _run(browser_python, FOCUS, served)
    assert got["errors"] == []
    assert got["on_focus"] == [""], got
    assert got["after_answer"][0] == got["after_answer"][1] and got["after_answer"][2], got
    assert got["failed"] == [0, True], got
    assert got["words_stood"] == [["long way", ""], 0], got
    assert got["hidden_focus"] == 0, got


@pytest.mark.parametrize("way", ["whole", "patched", "failed", "empty"])
def test_a_hidden_queue_asks_nothing_and_asks_once_when_it_is_seen_again(served, browser_python, way):
    r = _run(browser_python, HIDDEN, served, way)[way]
    assert r["errors"] == []
    assert r["hidden"] == [], r
    assert r["before_end"] == [], r
    assert r["returned"] == ([] if way == "empty" else ["long way round"]), r
    assert {200, 304} <= set(r["statuses"]), r
