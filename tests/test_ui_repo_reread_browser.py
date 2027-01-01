# ruff: noqa: E501, F811 — the driver's statements read as one line each; the fixtures are imported by name
"""TD-4775 (design §4.5 *Responsiveness*, *The Repo page's own time* item 2, *A re-read brings only the boxes that
moved*): the Repo page's half of the re-read, in a browser. A read with nothing moved replaces no element, one that
moved a box replaces that box alone, what the page keeps over a swap stands, and what no event tells is drawn by the
poll. The poll and a press ask by `AO.refreshInboxPage`, the page's own re-read."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from test_ui_board import item, report
from test_ui_board import reading as board_of
from test_ui_repo_kinds import _entry
from test_ui_repo_own_time import on_the_repo  # noqa: F401
from test_ui_repo_waiting_browser import _serve
from test_ui_sessions_own_time import NOW, app, ask, home, member  # noqa: F401

from shiftlead.ui import app as ui

pytestmark = pytest.mark.integration

SHA = "a" * 40


@pytest.fixture
def page_home(home, monkeypatch, tmp_path):
    """A home whose Repo page draws every box: nine builds so a column folds, a claim with its line, an open and a red
    pull request, closes in the day and in the week, a live divider, board lines due and not due, a second home, a
    decision the person has answered and a size line."""
    org = tmp_path / "home" / "org.yml"
    org.write_text(org.read_text().replace("  grind:\n", "  grind:\n    flows: [build-review]\n", 1))
    claim = {"ref": "TD-300", "status": "claimed", "at": NOW}
    home.fleet = [
        member("g2", home.root, role="grinder", progress=[claim], git={"branch": "td300"}, created=NOW),
        member("g3", home.root, created=NOW),
    ]
    r = home.repos[home.root]
    r["ledger"]["entries"] = [
        *(_entry(f"TD-{n}") for n in range(300, 310)),
        _entry("TD-222", blocked=("decision (paul)",)),
    ]
    r["prs"]["open"].append(
        {"number": 900, "title": "another", "created": NOW, "checks": "red", "red_since": NOW, "author": "eye"}
    )
    r["completed"] = [
        {"id": "TD-8", "title": "done today", "closed": NOW, "sha": SHA, "pr": 5},
        {
            "id": "TD-7",
            "title": "done this week",
            "closed": (datetime.now(UTC) - timedelta(days=3)).isoformat(),
            "sha": SHA,
            "pr": 4,
        },
    ]
    r["homes"] = {"band": {"homes": [{"name": "laptop", "this": False, "seen": NOW, "teams": {}, "entries": 1}]}}
    home.host = {
        "promotes": {
            "samscrape": {
                "root": home.root,
                "live": SHA,
                "pending": [],
                "promoted": {"by": "auto", "at": NOW, "subject": "x (#2)"},
            }
        }
    }
    home.doing = {
        "grind": [{"id": "g2", "text": "reading the fetcher", "at": NOW}, {"id": "g3", "text": "on call", "at": NOW}]
    }
    home.entries = [{**ask("g3", "m-answered"), "closed_at": NOW, "closed_reason": "replied"}]
    home.sized = 100
    lines = [item(i, f"line {i} is due. Due: 2026-09-0{i}.", f"2026-09-0{i}", "due") for i in range(1, 4)]
    # twelve not yet due: under `next:10` two of them are in the *not shown* fold
    lines += [item(10 + d, f"later {d}. Due: 2099-01-{d:02}.", f"2099-01-{d:02}", "due later") for d in range(1, 13)]
    board, note = ui.board_reading(board_of(report(home.root, *lines)))
    home.board = [{**b, "due_now": not str(b.get("due")).startswith("2099")} for b in board]

    async def board_all(self):
        return list(home.board), note

    monkeypatch.setattr(ui.Readings, "board_all", board_all)
    fake = ui.LocalClient
    real = fake.call

    async def call(self, method, **kw):
        if method == "ops":
            return {"ops": []}
        if method == "repo_size":
            n = {"then": 0, "now": home.sized, "added": 1, "removed": 0}
            return {"size": {"source": n, "tests": n, "since": "x", "base": SHA, "day": "2026-12-31"}}
        return await real(self, method, **kw)

    monkeypatch.setattr(fake, "call", call)
    return home


@pytest.fixture
def served(page_home):
    home = page_home
    made = app()

    @made.get("/_test/{what}")
    async def change(what: str):
        """What a test changes on the home, with no event pushed."""
        if what == "doing":  # pushed, as the events run holds the log the page is drawn from
            entry = {"id": "g2", "text": "a newer line", "at": NOW}
            home.doing["grind"].insert(0, entry)
            home.push({"event": "doing", "team": "grind", "entry": entry})
        elif what == "done":
            home.board = [b for b in home.board if "line 1 " not in json.dumps(b)]
        elif what == "live":
            home.host["promotes"]["samscrape"]["live"] = "b" * 40
        elif what == "size":
            home.sized = 200
        elif what == "ask":
            home.entries = [*home.entries, ask("g2", "m-waits")]

    yield from _serve(made)


RUN = r"""
import json, sys, time
from playwright.sync_api import sync_playwright
base, name = sys.argv[1], sys.argv[2]
out, errs, reads = {}, [], []
MARK = "() => document.querySelectorAll('.repopage [data-box], .repopage [data-box] *').forEach((el) => (el._kept = true))"
NEW = "() => [...new Set([...document.querySelectorAll('.repopage [data-box], .repopage [data-box] *')].filter((el) => !el._kept).map((el) => el.closest('[data-box]').dataset.box))].sort()"
with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1400, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    if name == "ages":
        pg.clock.install()
    def go(frag=""):
        pg.goto(base + "/repo/samscrape" + frag, wait_until="load")
        pg.wait_for_function("() => window.AO && AO.refreshInboxPage")
        pg.wait_for_timeout(700)
    def read():
        with pg.expect_response(lambda r: "part=1" in r.url) as got:
            pg.evaluate("() => AO.refreshInboxPage()")
        reads.append(got.value.request.url)
        pg.wait_for_timeout(300)
        return got.value.text()
    change = lambda what: pg.request.get(base + "/_test/" + what)
    mark = lambda: pg.evaluate(MARK)
    new = lambda: pg.evaluate(NEW)
    go("#TD-309" if name == "kept" else "")
    if name == "still":
        mark(); out["sent"] = "data-box" in read(); out["new"] = new()
        # a board row's Reply is a dialog outside the box, so what is half typed is a field put in the row
        pg.evaluate("() => { const i = document.createElement('input'); document.querySelector('#waiting .mailrow').append(i); i.value = 'half typed'; window.typed = i; }")
        mark()
        with pg.expect_response(lambda r: "part=1" in r.url):  # the event asks for the read
            change("doing")
        pg.wait_for_timeout(500)
        out["moved"] = new()
        out["line"] = [pg.locator("#col-s1 .bdoing").first.inner_text(), "a newer line" in pg.locator("#doing").inner_text()]
        out["typed"] = pg.evaluate("() => window.typed.isConnected && window.typed.value")
    elif name == "kept":
        out["landed"] = pg.locator("#TD-309").is_visible()
        pg.click('#completed .bwin button[data-win="week"]'); pg.wait_for_timeout(700)
        pg.click('.dchips .chip[data-who="g3"]')
        pg.click("#waiting details.boardfold > summary"); pg.wait_for_timeout(700)
        def standing():
            return {
                "anchor": pg.locator("#TD-309").is_visible(),
                "unfolded": pg.locator('[data-unfold="s1:queued"]:visible').count() == 0 and pg.locator("#col-s1 #TD-308").is_visible(),
                "week": pg.locator('#completed .bwin button[data-win="week"]:visible').get_attribute("aria-pressed"),
                "older": pg.locator('#completed .wv[data-wv="week"] .rrow:has-text("done this week")').is_visible(),
                "pick": pg.locator('.dchips .chip[data-who="g3"]').get_attribute("aria-pressed"),
                "doing": [t for t in pg.locator("#doing .drow:visible .dtext").all_inner_texts()],
                "fold": pg.locator("#waiting details.boardfold").get_attribute("open") is not None,
            }
        out["before"] = standing()
        mark(); read(); out["quiet_new"] = new(); out["quiet"] = standing()
        # each of those boxes moved: the ledger's column, Merged, Doing and Waiting on you
        pg.evaluate("() => document.querySelectorAll('.repopage [data-have]').forEach((el) => { delete el.dataset.have; })")
        mark(); read(); out["swapped_new"] = len(new()) > 0; out["swapped"] = standing()
    elif name == "poll":
        head = lambda: pg.locator("#col-s1 .bpeople").inner_text()
        size = lambda: pg.locator("#groups #sizeline").inner_text()
        live = lambda: pg.locator("#completed .livediv:visible").first.inner_text()
        out["before"] = [live()[:12], "100" in size(), head()]
        change("live"); change("size"); change("ask")
        time.sleep(5.5)  # what each card waits on is asked where the last answer is over five seconds old
        read()
        out["after"] = [live()[:12], "200" in size(), head()]
    elif name == "taken":
        rows = lambda: pg.locator("#waiting .mailrow").count()
        out["rows"] = rows()
        # a script takes a row out, its press never landing: the box's digest is let go, and the row comes back
        pg.evaluate("() => document.querySelector('#waiting .mailrow').remove()")
        pg.wait_for_timeout(100); read(); out["back"] = rows()
        # a press held out: a read meanwhile holds no digest, so what the press drew is drawn over
        held = []
        pg.route("**/api/person/board", lambda route: held.append(route))
        pg.locator("#waiting .mailrow").first.locator('[data-board-act="done"]').first.dispatch_event("click")
        pg.wait_for_timeout(500); out["pressed"] = len(held)
        read(); out["whole"] = "have=" not in reads[-1]
        held[0].fulfill(status=409, content_type="application/json", body='{"detail": "the write failed"}')
        pg.wait_for_timeout(500); read(); out["failed"] = [rows(), "line 1 is due" in pg.locator("#waiting").inner_text()]
        # a press that lands: the row the server no longer holds is never drawn back
        pg.unroute("**/api/person/board")
        pg.route("**/api/person/board", lambda route: (change("done"), route.fulfill(status=200, content_type="application/json", body="{}")))
        pg.locator("#waiting .mailrow:has-text('line 1 is due')").locator('[data-board-act="done"]').first.dispatch_event("click")
        pg.wait_for_timeout(700)
        seen = []
        for _ in range(2):
            read(); seen.append("line 1 is due" in pg.locator("#waiting").inner_text())
        out["gone"] = seen
    elif name == "ages":
        AGES = "() => [...document.querySelectorAll('.repopage [data-box] .age[data-since], .repopage [data-box] .dage[data-doing-at]')]"
        mark()
        pg.clock.fast_forward("01:00:00"); pg.wait_for_timeout(300)
        out["ages"] = pg.evaluate(AGES + ".map((el) => [(el.closest('[data-box]') || {dataset: {}}).dataset.box, el.closest('.homeline') ? 'home' : el.closest('.livediv') ? 'divider' : el.closest('.forkline, .rrow, .mailrow, .qpress, div').className.split(' ')[0], el.textContent])")
        out["sent"] = "data-box" in read()
    br.close()
print(json.dumps({"got": out, "errs": errs}))
"""


def run(served: str, browser_python: str, name: str) -> dict:
    p = subprocess.run([browser_python, "-c", RUN, served, name], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert not got["errs"], got["errs"]
    return got["got"]


def test_a_read_with_nothing_moved_replaces_nothing_and_a_doing_line_its_own_boxes(served, browser_python):
    got = run(served, browser_python, "still")
    assert got["sent"] is False and got["new"] == [], got
    assert got["moved"] == ["col-s1", "doing"], got
    assert "a newer line" in got["line"][0] and got["line"][1], got
    assert got["typed"] == "half typed", got


def test_what_the_page_keeps_stands_over_a_box_swapped_and_one_not_sent(served, browser_python):
    got = run(served, browser_python, "kept")
    want = {
        "anchor": True,
        "unfolded": True,
        "week": "true",
        "older": True,
        "pick": "true",
        "doing": ["on call"],
        "fold": True,
    }
    assert got["landed"] and got["before"] == want, got
    assert got["quiet_new"] == [] and got["quiet"] == want, got
    assert got["swapped_new"] and got["swapped"] == want, got


def test_the_poll_draws_what_no_event_tells(served, browser_python):
    got = run(served, browser_python, "poll")
    assert got["before"][0] == "live aaaaaaa" and got["before"][1] and "g2 · idle" in got["before"][2], got
    assert got["after"][0] == "live bbbbbbb" and got["after"][1] and "g2 · waiting" in got["after"][2], got


def test_a_row_taken_out_by_a_press_that_failed_comes_back_and_a_landed_one_does_not(served, browser_python):
    got = run(served, browser_python, "taken")
    assert got["back"] == got["rows"] > 0, got
    assert got["pressed"] == 1 and got["whole"], got
    assert got["failed"] == [got["rows"], True], got
    assert got["gone"] == [False, False], got


def test_every_age_in_a_box_not_sent_reads_the_hour_after_the_pages_tick(served, browser_python):
    got = run(served, browser_python, "ages")
    assert got["sent"] is False, got
    boxes = {box for box, _, _ in got["ages"]}
    assert {"head", "col-review", "col-merged", "doing", "col-foryou"} <= boxes, got  # a due line carries no age
    assert any(at == "divider" for _, at, _ in got["ages"]), got
    # an hour on the page's clock past instants made as the suite began, so the minutes past it are the suite's own
    assert all(re.fullmatch(r"1h( \d+m)?", text) for _, _, text in got["ages"]), got
    assert {"home", "divider", "rrow"} <= {at for _, at, _ in got["ages"]}, got
