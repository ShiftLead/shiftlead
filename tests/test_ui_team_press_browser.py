"""design §4.4 *A press is an operation* (TD-4309): a team's Start sent as an operation keeps *starting…*, disabled, on
whichever button is on the page until it ends, and reads *Start* again where it failed. In a browser, the start and its
operation routed: a Sessions card's header drawn again under the press, the team page's head read again, and its whole
region drawn again as a save does (a Delete's *deleting…* too); and Add entry's Start, its note drawn again."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_ui_member_line import _dc_team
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
    elif redraw == "save":
        pg.evaluate("() => AO.drawAgain(document.querySelector('#teamset'))")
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


def _run(browser_python, script, *args):
    served = _serve(uiapp.create_app())
    url = next(served)
    try:
        p = subprocess.run([browser_python, "-c", script, url, *args], capture_output=True, text=True, timeout=120)
    finally:
        next(served, None)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["errors"] == []
    return got


def _press(browser_python, path, team, button, redraw):
    got = _run(browser_python, RUN, path, team, button, redraw)
    assert got["before"] == ["Start", False]
    assert got["redrawn"] == ["starting…", True], "the word on the button drawn again"
    assert got["failed"] == ["Start", False], "the label back once the start failed"


def test_a_sessions_cards_start_drawn_again_reads_start_after_a_failure(world, browser_python):  # noqa: F811
    _press(browser_python, "/", "ao-grind", '#groups .ghead [data-team-act="start"]', "card")


def test_a_team_pages_head_read_again_keeps_starting_until_the_end(world, monkeypatch, browser_python):  # noqa: F811
    _solo(monkeypatch, world[1])
    _press(browser_python, "/teams/solo", "solo", '#teamhead [data-team-act="start"]', "head")


DELETE = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
state = {"state": "running"}
def ops(route):
    op = {"id": route.request.url.split("ids=")[-1], "error": "the push timed out", **state}
    route.fulfill(json={"ops": [op] if "ids=" in route.request.url else [], "started": "t"})
def delete(route):
    route.fulfill(json={"op": json.loads(route.request.post_data)["op"], "state": "running", "started": "t"})
READ = "() => { const b = document.querySelector('#teamdelete'); return [b.textContent, b.disabled]; }"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route("**/api/ops*", ops)
    pg.route("**/api/teams/solo/delete", delete)
    pg.goto(url + "/teams/solo", wait_until="load")
    out = {"before": pg.evaluate(READ)}
    pg.click("#teamdelete")
    pg.click("#teamdelete")
    pg.wait_for_function("() => document.querySelector('#teamdelete').textContent === 'deleting…'")
    # what a save does: the page's whole region drawn again
    pg.evaluate("async () => { window.PRESSED = document.querySelector('#teamdelete');"
                " await AO.drawAgain(document.querySelector('#teamset')); }")
    assert pg.evaluate("() => document.querySelector('#teamdelete') !== window.PRESSED")
    out["redrawn"] = pg.evaluate(READ)
    state["state"] = "failed"
    pg.wait_for_function("() => document.body.textContent.includes('the push timed out')", timeout=15000)
    pg.wait_for_timeout(300)
    out["failed"] = pg.evaluate(READ)
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


def _solo(monkeypatch, fleet):
    """`/teams/solo` as a switched team's page after the cut-over, stopped."""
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


def test_a_team_pages_start_keeps_starting_across_a_save(world, monkeypatch, browser_python):  # noqa: F811
    _solo(monkeypatch, world[1])
    _press(browser_python, "/teams/solo", "solo", '#teamhead [data-team-act="start"]', "save")


def test_a_delete_keeps_deleting_across_a_save(world, monkeypatch, browser_python):  # noqa: F811
    _solo(monkeypatch, world[1])
    got = _run(browser_python, DELETE)
    assert got["before"] == ["Delete solo", False]
    assert got["redrawn"] == ["deleting…", True], "the word on the button drawn again"
    assert got["failed"] == ["Delete solo", False], "the label back once the delete failed"


ADD = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, repo = sys.argv[1:3]
state = {"state": "running"}
def ops(route):
    op = {"id": route.request.url.split("ids=")[-1], "error": "the push timed out", **state}
    route.fulfill(json={"ops": [op] if "ids=" in route.request.url else [], "started": "t"})
def start(route):
    route.fulfill(json={"op": json.loads(route.request.post_data)["op"], "state": "running", "started": "t"})
READ = "() => { const b = document.querySelector('#memberteamstart'); return b && [b.textContent, b.disabled]; }"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route("**/api/ops*", ops)
    pg.route("**/api/teams/dc-grind/start", start)
    pg.goto(url + "/new", wait_until="load")
    pg.eval_on_selector("[name=dir]", "(e, v) => { e.value = v; e.dispatchEvent(new Event('change')); }", repo)
    pg.select_option("#team", "dc-grind")
    pg.wait_for_selector("select[name=role] option[value=grinder]", state="attached")
    pg.select_option("select[name=role]", "grinder")
    pg.wait_for_selector("#memberteamstart")
    out = {"before": pg.evaluate(READ)}
    pg.click("#memberteamstart")
    pg.wait_for_function("() => document.querySelector('#memberteamstart').textContent === 'starting…'")
    # the note drawn again under the press: the line's tick
    pg.check("#keep")
    out["redrawn"] = pg.evaluate(READ)
    state["state"] = "failed"
    pg.wait_for_function("() => document.body.textContent.includes('the push timed out')", timeout=15000)
    pg.wait_for_timeout(300)
    out["failed"] = pg.evaluate(READ)
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


@pytest.mark.first_shape
def test_add_entrys_start_keeps_its_word_and_stays_after_a_failure(world, monkeypatch, browser_python):  # noqa: F811
    tmp_path, fleet = world
    plain = fleet.handle
    # what New session asks of the home for the directory typed
    said = {"occupancy": {"occupants": []}, "host_room": {}}
    monkeypatch.setattr(fleet, "handle", lambda m, p: said[m] if m in said else plain(m, p))
    _dc_team(tmp_path)
    got = _run(browser_python, ADD, str(tmp_path / "shiftlead"))
    assert got["before"] == ["Start dc-grind", False]
    assert got["redrawn"] == ["starting…", True], "the word on the button drawn again"
    assert got["failed"] == ["Start dc-grind", False], "the button back to press again"
