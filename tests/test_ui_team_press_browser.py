"""design §4.4 *A press is an operation* (TD-4309): a team's Start sent as an operation keeps *starting…*, disabled, on
whichever button is on the page until it ends, and reads *Start* again where it failed. In a browser, the start and its
operation routed: a Sessions card's header drawn again under the press, and the team page's head read again."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_teams import _switched_show, _switched_tools, world  # noqa: F401 — `world` is a fixture

from sessionorc import teamstore
from shiftlead.ui import app as uiapp

pytestmark = pytest.mark.integration

RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, path, team, button, redraw = sys.argv[1:6]
state = {"state": "running"}
def ops(route):
    op = {"id": route.request.url.split("ids=")[-1], "error": "the push timed out", **state}
    route.fulfill(json={"ops": [op] if "ids=" in route.request.url else [], "started": "t"})
def start(route):
    route.fulfill(json={"op": json.loads(route.request.post_data)["op"], "state": "running", "started": "t"})
READ = "(s) => { const b = document.querySelector(s); return [b.textContent, b.disabled]; }"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    pg.add_init_script("window.WebSocket = class { constructor() { this.readyState = 0; } send() {} close() {} };")
    pg.route("**/api/ops*", ops)
    pg.route(f"**/api/teams/{team}/start", start)
    pg.route(f"**/api/teams/{team}/lanes", lambda r: r.fulfill(json={"line": "", "empty": False}))
    pg.goto(url + path, wait_until="load")
    drawn = pg.evaluate("(s) => (window.DRAWN = document.querySelector(s).parentElement.innerHTML)", button)
    out = {"before": pg.evaluate(READ, button)}
    pg.click(button)
    pg.wait_for_function("(s) => document.querySelector(s).textContent === 'starting…'", arg=button)
    # the node pressed is gone: the server's button stands in its place
    pg.evaluate("(s) => { window.PRESSED = document.querySelector(s); }", button)
    if redraw == "card":
        DRAW = "(s) => { document.querySelector(s).parentElement.innerHTML = window.DRAWN; AO.orgLayout(); }"
        pg.evaluate(DRAW, button)
    else:
        pg.evaluate("() => AO.teamHeadMoved()")
    pg.wait_for_function("(s) => document.querySelector(s) !== window.PRESSED", arg=button)
    pg.wait_for_timeout(300)
    out["redrawn"] = pg.evaluate(READ, button)
    state["state"] = "failed"
    pg.wait_for_function("() => document.body.textContent.includes('the push timed out')", timeout=15000)
    pg.wait_for_timeout(300)
    out["failed"] = pg.evaluate(READ, button)
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


def _press(browser_python, path, team, button, redraw):
    served = _serve(uiapp.create_app())
    url = next(served)
    try:
        p = subprocess.run(
            [browser_python, "-c", RUN, url, path, team, button, redraw], capture_output=True, text=True, timeout=120
        )
    finally:
        next(served, None)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["errors"] == []
    assert got["before"] == ["Start", False]
    assert got["redrawn"] == ["starting…", True], "the word on the button drawn again"
    assert got["failed"] == ["Start", False], "the label back once the start failed"


def test_a_sessions_cards_start_drawn_again_reads_start_after_a_failure(world, browser_python):  # noqa: F811
    _press(browser_python, "/", "ao-grind", '#groups .ghead [data-team-act="start"]', "card")


def test_a_team_pages_head_read_again_keeps_starting_until_the_end(world, monkeypatch, browser_python):  # noqa: F811
    _tmp_path, fleet = world
    plain = fleet.handle

    def handle(method, params):
        if method == "settings":
            return {"teams": {}, "labels": {}, "switched_teams": {"solo": "shiftlead"}, "cut_over": "2026-12-01"}
        if method == "team_show":
            return _switched_show(head={"word": "stopped", "sessions": 0, "by": "person", "most": 3})
        if method == "tools":
            return _switched_tools()
        if method == "flows":
            return {"flows": [{"name": "build"}]}
        return plain(method, params)

    monkeypatch.setattr(fleet, "handle", handle)
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    _press(browser_python, "/teams/solo", "solo", '#teamhead [data-team-act="start"]', "head")
