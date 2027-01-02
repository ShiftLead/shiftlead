# ruff: noqa: E501 — the driver's statements read as one line each
"""TD-3902, design §4.5d *Alerts and Also for you*, in a browser: an address of a row that is folded under *+n more* or
the snoozed line, or hidden by the picks, shows it and marks it until the page is left; a card with a words box keeps
it over a whole draw; a message page's team badge goes to the Queue; and a page loaded while the Queue is not served
still draws the rows that arrive."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_queue_alerts import mail, state
from test_ui_queue import client, fake, queue

pytestmark = [pytest.mark.integration, pytest.mark.keeps_rows]

# four rows of Also for you newer than the promote, so it is under *+n more*
STALLED = [state(f"g{n}", "stalled", at=f"2027-01-01T0{n}:00:00+00:00") for n in range(5, 9)]
PROMOTE = {
    "row": "promote",
    "sid": "promote:r",
    "id": "promote:r",
    "name": "r",
    "repo": "r",
    "subject": "promote",
    "team": "",
    "at": "2026-12-01T00:00:00+00:00",
    "age": "31d",
    "text": "main +3",
    "parts": [],
}
SNOOZED = mail("m-later", "steer", bound=864000, snoozed_until="2099-01-03T00:00:00+00:00")


def _served(monkeypatch, tmp_path, q, entries, states):
    from shiftlead.ui import app as ui
    from shiftlead.ui import rows

    real = ui.Readings.person_states

    async def with_states(self, *a, **k):
        return [*await real(self, *a, **k), *(dict(s) for s in states)]

    monkeypatch.setattr(ui.Readings, "person_states", with_states)
    keepers: list = []
    made = rows.RowsKeeper.__init__

    def init(self, *a, **k):
        made(self, *a, **k)
        keepers.append(self)

    monkeypatch.setattr(rows.RowsKeeper, "__init__", init)
    app = client(monkeypatch, tmp_path, fake(q, entries)).app

    @app.get("/_test/add/{mid}")
    async def add(mid: str):
        entries.append(mail(mid, text="the new one"))
        if keepers:
            await keepers[-1].build_once()

    return app


@pytest.fixture
def served(tmp_path, monkeypatch):
    entries = [mail("m-ask", text="which database?"), SNOOZED]
    yield from _serve(_served(monkeypatch, tmp_path, queue(), entries, [*STALLED, PROMOTE]))


@pytest.fixture
def unserved(tmp_path, monkeypatch):
    yield from _serve(_served(monkeypatch, tmp_path, None, [mail("m-ask")], []))


RUN = r"""
import json, sys
from playwright.sync_api import sync_playwright
base, name = sys.argv[1], sys.argv[2]
out, errs = {}, []
with sync_playwright() as p:
    br = p.chromium.launch()
    def page():
        got = br.new_page(viewport={"width": 1400, "height": 900})
        got.on("pageerror", lambda e: errs.append(str(e)))
        got.route_web_socket("**/events*", lambda ws: None)  # the fake home has no stream: a dropped one reloads
        return got
    pg = page()
    pg.request.get(base + "/queue"); pg.wait_for_timeout(1500)
    # a page of its own for each address, as a link pressed elsewhere opens one
    def go(path="/queue"):
        global pg
        pg.close(); pg = page(); pg.goto(base + path)
        pg.wait_for_function("() => window.AO && document.querySelector('#qneeds .qneed')")
        pg.wait_for_timeout(500)
    def row(mid): return pg.locator(f'.mailrow[data-msg="{mid}"]')
    def marked(mid): return pg.evaluate("m => document.querySelector(`.mailrow[data-msg=\"${m}\"]`).closest('.qneed').classList.contains('landed')", mid)
    # the back-forward return: a re-read drawn whole
    def redraw():
        pg.evaluate("() => { window.old = document.querySelector('#qalerts'); window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })); }")
        pg.wait_for_function("() => document.querySelector('#qalerts') !== window.old", timeout=10000)
        pg.wait_for_timeout(200)
    if name == "address":
        go()
        out["folded"] = row("promote:r").is_visible()
        for key, path in (("hash", "/queue#promote-r"), ("row", "/queue?row=promote:r"), ("picked_hash", "/queue?team=nope#promote-r"), ("picked_row", "/queue?team=nope&row=promote:r")):
            go(path)
            out[key] = row("promote:r").is_visible()
        out["marked"] = marked("promote:r")
        redraw()
        out["kept"] = [marked("promote:r"), row("promote:r").is_visible()]
        go("/queue?row=m-later")
        out["snoozed"] = [row("m-later").is_visible(), marked("m-later")]
        redraw()
        out["snoozed_kept"] = [row("m-later").is_visible(), marked("m-later")]
    elif name == "box":
        go()
        row("m-ask").locator("[data-act='reply']").first.click()
        pg.locator("#qalerts .qsay textarea").fill("half a thought")
        redraw()
        out["words"] = pg.locator("#qalerts .qsay textarea").input_value()
        out["rows"] = row("m-ask").count()
        # back to the tab: the card holds, so nothing is drawn over it
        pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        pg.wait_for_timeout(700)
        out["returned"] = pg.locator("#qalerts .qsay textarea").input_value()
    elif name == "badge":
        badge = lambda: pg.locator(".msgentry .badge.team").first
        for key, team in (("none", ""), ("team", "grind")):
            pg.goto(base + "/inbox/m-ask")
            pg.wait_for_function("() => window.AO && document.querySelector('.msgentry .badge.team')?.title.includes('Queue')")
            if team:  # the fake sender is in no team
                badge().evaluate("(b, t) => { b.dataset.team = t; }", team)
            badge().click()
            pg.wait_for_url("**/queue*")
            out[key] = pg.url.removeprefix(base)
    elif name == "unserved":
        go()
        pg.request.get(base + "/_test/add/m-new")
        pg.evaluate("() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))")
        pg.wait_for_selector('.mailrow[data-msg="m-new"]', timeout=10000)
        out["new"] = row("m-new").is_visible()
        out["bar"] = pg.locator("#qbar .qbarlive").inner_text()
    br.close()
out["errors"] = errs
print(json.dumps(out))
"""


def _run(py: str, base: str, name: str) -> dict:
    run = subprocess.run([py, "-c", RUN, base, name], capture_output=True, text=True, timeout=200)
    assert run.returncode == 0, run.stderr[-3000:]
    got = json.loads(run.stdout.strip().splitlines()[-1])
    assert got.pop("errors") == []
    return got


def test_an_address_shows_a_folded_or_hidden_row_and_the_mark_stays(browser_python, served):
    got = _run(browser_python, served, "address")
    assert got == {
        "folded": False,
        "hash": True,
        "row": True,
        "picked_hash": True,
        "picked_row": True,
        "marked": True,
        "kept": [True, True],
        "snoozed": [True, True],
        "snoozed_kept": [True, True],
    }


def test_words_typed_on_a_card_of_the_sections_stay_over_a_whole_draw(browser_python, served):
    got = _run(browser_python, served, "box")
    assert got == {"words": "half a thought", "rows": 1, "returned": "half a thought"}


def test_a_message_pages_team_badge_goes_to_the_queue(browser_python, served):
    assert _run(browser_python, served, "badge") == {"none": "/queue", "team": "/queue?team=grind"}


def test_a_page_loaded_while_the_queue_is_not_served_still_draws_what_arrives(browser_python, unserved):
    got = _run(browser_python, unserved, "unserved")
    assert got["new"] and "not live" not in got["bar"]
