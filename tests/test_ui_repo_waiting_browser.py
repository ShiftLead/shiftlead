"""TD-3362, design §4.5 screen 11 *Waiting on you* and screen 12 *Three verbs* (a board line's **Open**), §4.5a *Repo
page, Waiting on you: +n more waiting on you*: in a browser against `test_ui_repo_waiting`'s seeded home (80 due board
lines, 10 in the *not shown* fold), a load of `/repo/<repo>#board:<key>` for a line the page did not send — the 40th
due line, and a line in the fold — reads the panel whole once and lands on its row, the fold opened; the line's press
and the fold's opening each read the panel whole."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import _app
from test_ui_repo_waiting import _decided_due, _due80, _item, _seed

pytestmark = pytest.mark.integration

FORTIETH, IN_FOLD = "board:00000027", "board:00000067"

READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
url = sys.argv[1]
AT = '''(key) => {
  const el = document.getElementById(key);
  if (!el) return null;
  const r = el.getBoundingClientRect(), fold = el.closest("details.boardfold");
  return { seen: r.bottom > 0 && r.top < innerHeight, fold: fold ? fold.open : null };
}'''
ROWS = '''() => ({
  rows: document.querySelectorAll("#waiting .boardrow").length,
  more: !!document.querySelector("#waiting [data-waitmore]"),
  fold: document.querySelectorAll("#rows-unshown .boardrow").length,
  open: !!document.querySelector("#waiting details.boardfold[open]"),
})'''
WHOLE = "() => !document.querySelector('#waiting [data-waitmore], #waiting details.boardfold[data-unsent]')"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for key in sys.argv[2:]:
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        pg.goto(f"{url}#{key}", wait_until="load")
        pg.wait_for_function(f"() => !!document.getElementById('{key}')", timeout=20000)
        pg.wait_for_timeout(300)
        out[key] = pg.evaluate(AT, key)
        pg.close()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    pg.goto(url, wait_until="load")
    pg.wait_for_selector("#waiting [data-waitmore]")
    out["load"] = pg.evaluate(ROWS)
    pg.click("#waiting [data-waitmore]")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["pressed"] = pg.evaluate(ROWS)
    pg.goto(url, wait_until="load")
    pg.wait_for_selector("#waiting details.boardfold[data-unsent]")
    pg.click("#waiting details.boardfold > summary")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["fold"] = pg.evaluate(ROWS)
    b.close()
print(json.dumps(out))
"""


def _serve(app):
    """`app` on a free port of its own, for the length of the test."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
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


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home's UI (80 due lines, 10 in the fold), for the length of the test."""
    yield from _serve(_app(tmp_path, monkeypatch, home=_seed(_due80(), doing=False)))


@pytest.fixture
def served_order(tmp_path, monkeypatch):
    """20 due lines, then a decided due line past the tenth that is a work order of the lanes (`_decided_due`), and
    10 not due in the fold."""
    fold = [_item(100 + n, 30 + n) for n in range(10)]
    yield from _serve(_app(tmp_path, monkeypatch, home=_decided_due([_item(n, -1) for n in range(20)] + fold)))


def test_a_board_lines_address_lands_on_its_row_and_the_line_and_the_fold_read_the_panel(served, browser_python):
    p = subprocess.run(
        [browser_python, "-c", READ, served + "/repo/samscrape", FORTIETH, IN_FOLD],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got[FORTIETH] == {"seen": True, "fold": None}, got[FORTIETH]
    assert got[IN_FOLD] == {"seen": True, "fold": True}, got[IN_FOLD]
    assert got["load"] == {"rows": 10, "more": True, "fold": 0, "open": False}, got["load"]
    assert got["pressed"] == {"rows": 89, "more": False, "fold": 10, "open": False}, got["pressed"]
    assert got["fold"] == {"rows": 89, "more": False, "fold": 10, "open": True}, got["fold"]


ORDER = "board:3f9a1c07"

FAILED = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, key = sys.argv[1], sys.argv[2]
AT = '''(key) => {
  const el = document.getElementById(key);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { seen: r.bottom > 0 && r.top < innerHeight, cls: el.className,
           ids: document.querySelectorAll(`[id="${key}"]`).length, order: !!document.getElementById("order-" + key) };
}'''
FOLD = '''() => { const d = document.querySelector("#waiting details.boardfold");
  return { open: d.open, unsent: d.hasAttribute("data-unsent"), says: d.querySelector("summary").textContent,
           rows: document.querySelectorAll("#waiting .boardrow").length }; }'''
WHOLE = "() => !document.querySelector('#waiting [data-waitmore], #waiting details.boardfold[data-unsent]')"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    pg.goto(f"{url}#{key}", wait_until="load")
    pg.wait_for_function(f"() => !!document.querySelector('.mailrow.boardrow[id=\"{key}\"]')", timeout=20000)
    pg.wait_for_timeout(300)
    out["order"] = pg.evaluate(AT, key)
    pg.close()
    # a failed read from the fold's opening, then from **show**: each says so, the fold shut; a press again reads
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    pg.goto(url, wait_until="load")
    pg.wait_for_selector("#waiting details.boardfold[data-unsent]")
    fail = lambda route: route.abort() if "open=waiting" in route.request.url else route.continue_()
    pg.route("**/repo/**", fail)
    pg.click("#waiting details.boardfold > summary")
    pg.wait_for_selector("#waiting details.boardfold [data-waiterr]")
    pg.wait_for_timeout(200)
    out["fold_failed"] = pg.evaluate(FOLD)
    pg.click("#waiting a.boardshow")
    pg.wait_for_timeout(500)
    out["show_failed"] = pg.evaluate(FOLD)
    pg.unroute("**/repo/**")
    pg.click("#waiting details.boardfold > summary")
    pg.wait_for_function(WHOLE, timeout=20000)
    out["again"] = pg.evaluate(FOLD)
    b.close()
print(json.dumps(out))
"""


def test_a_decided_lines_address_lands_on_its_waiting_row_and_a_failed_read_says_so(served_order, browser_python):
    """A decided due line past the tenth that is also a work order: its address lands on its Waiting on you row, the
    one element with its id, the work order's row beside it as `order-board:<key>`; a failed read from the fold's
    opening and from **show** shuts the fold with *could not read — press again*, and a press again reads it whole."""
    p = subprocess.run(
        [browser_python, "-c", FAILED, served_order + "/repo/samscrape", ORDER],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["order"]["seen"] and "boardrow" in got["order"]["cls"], got["order"]
    assert got["order"]["ids"] == 1 and got["order"]["order"], got["order"]
    says = "not shown (10) · could not read — press again"
    assert got["fold_failed"] == {"open": False, "unsent": True, "says": says, "rows": 10}, got["fold_failed"]
    assert got["show_failed"] == {"open": False, "unsent": True, "says": says, "rows": 10}, got["show_failed"]
    assert got["again"]["open"] and not got["again"]["unsent"] and got["again"]["rows"] == 31, got["again"]
