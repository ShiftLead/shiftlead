"""TD-3197, design §4.5a *Repo page: doing filters* (*Only what is shown*): the Repo page's Doing sends its newest
rows, so a chip's pick, pressed now or remembered from an earlier view, reads the section whole first. Without the
read a pick filters only the rows sent: on the seeded home a stage's doer has five calls in the log and one among
the rows the load sends. And the script's per-row work at load is done once (§4.5 *Responsiveness* rule 4): the
summaries' pass, which ages every Doing row on the page, runs once a load, where the top bar's counts and the Repo
page's own first drawing each ran it again. Run in a browser against the seeded home of `test_ui_page_bytes`,
served on a port of its own."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import _app

pytestmark = pytest.mark.integration

WHO = "grind-stage-199"  # five calls in its team's log, its newest among the rows a load sends, the other four not

READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
url, who = sys.argv[1], sys.argv[2]
SHOWN = '''(who) => ({
  rows: [...document.querySelectorAll("#doing .drow")].filter((r) => !r.hidden).map((r) => r.dataset.who),
  more: !!document.querySelector('#doing [data-unfold="doing"][data-unsent]:not([hidden])'),
})'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    pg.goto(url, wait_until="load")
    pg.wait_for_selector("#doing .dchips .chip[data-who]")
    out["load"] = pg.evaluate(SHOWN, who)
    pg.click(f'#doing .dchips .chip[data-who="{who}"]')
    pg.wait_for_function("() => !document.querySelector('#doing [data-unfold=\"doing\"][data-unsent]')", timeout=20000)
    out["pressed"] = pg.evaluate(SHOWN, who)
    pg.goto(url, wait_until="load")  # the pick is remembered: the load reads the section whole itself
    pg.wait_for_function("() => !document.querySelector('#doing [data-unfold=\"doing\"][data-unsent]')", timeout=20000)
    out["remembered"] = pg.evaluate(SHOWN, who)
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home's UI on a free port of its own, for the length of the test."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(_app(tmp_path, monkeypatch), host="127.0.0.1", port=port, log_level="error"))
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


def test_a_doers_pick_pressed_or_remembered_reads_the_doing_whole(served, browser_python):
    p = subprocess.run(
        [browser_python, "-c", READ, served + "/repo/samscrape", WHO], capture_output=True, text=True, timeout=120
    )
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["load"]["more"] and got["load"]["rows"].count(WHO) == 1, got["load"]
    for when in ("pressed", "remembered"):
        assert got[when]["rows"] == [WHO] * 5 and not got[when]["more"], (when, got[when])


PASSES = r"""
import json, sys
from playwright.sync_api import sync_playwright
# every pass of the summaries ages the whole page's Doing rows through `AO.showDoingAges()` with no root: count them
COUNT = '''(() => {
  window.__passes = 0;
  let ao;
  Object.defineProperty(window, "AO", { configurable: true, get: () => ao, set: (v) => {
    ao = v; let f;
    Object.defineProperty(v, "showDoingAges", { configurable: true, get: () => f, set: (g) => {
      f = (root) => { if (!root) window.__passes++; return g(root); };
    } });
  } });
})()'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for path in sys.argv[2:]:
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        pg.add_init_script(COUNT)
        pg.goto(sys.argv[1] + path, wait_until="load")
        pg.wait_for_timeout(2500)  # the top bar's first count read, and the stream's first message
        out[path] = pg.evaluate("window.__passes")
        pg.close()
    b.close()
print(json.dumps(out))
"""


def test_the_summaries_pass_runs_once_a_load(served, browser_python):
    pages = ["/", "/repo/samscrape"]
    p = subprocess.run([browser_python, "-c", PASSES, served, *pages], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == dict.fromkeys(pages, 1)
