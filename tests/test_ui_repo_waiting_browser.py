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
from test_ui_repo_waiting import _due80, _seed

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


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home's UI on a free port of its own, for the length of the test."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, home=_seed(_due80(), doing=False))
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
