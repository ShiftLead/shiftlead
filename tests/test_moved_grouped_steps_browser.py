"""TD-4092, design §4.5 screen 12 *The grouped steps*, in a browser: a moved repo's lines are entries' steps. A line's
**Done** and **Not yet** write its entry and take the line out of the box, and **All done** presses each entry's
**Done**, a line whose entry no longer asks counting as closed."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_moved_grouped_steps import _started, _step

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, gone, out = sys.argv[1], sys.argv[2], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    sent = []
    plan = {}

    def ledger(route):
        body = json.loads(route.request.post_data)
        sent.append([body["id"], body["words"]])
        why = plan.get(body["id"])
        if why:
            route.fulfill(status=400, content_type="application/json", body=json.dumps({"detail": why}))
        else:
            route.fulfill(status=200, content_type="application/json", body="{}")

    pg.route("**/api/person/ledger", ledger)
    pg.on("dialog", lambda d: d.accept())
    pg.on("pageerror", lambda e: print("PAGEERR", e, file=sys.stderr))
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(".qsteps .qstep", state="attached")
    line = lambda n: pg.locator(f'.qsteps .qstep[data-item="samscrape#TD-00{n}"]')
    out["head"] = pg.locator(".qsteps-words strong").inner_text()
    out["buttons"] = line(1).locator("button:visible").all_inner_texts()

    # one line's Done, another's Not yet: each is held for its Undo, sent, and leaves the box
    line(1).locator('[data-words="done"]').click()
    line(2).locator('button.notyet[data-words="not yet"]').click()
    for n in (1, 2):
        line(n).locator(".mailrow").wait_for(state="detached", timeout=20000)
    out["pressed"] = sorted(sent)
    out["head_after"] = pg.locator(".qsteps-words strong").inner_text()

    # All done: one line refused, one whose entry no longer asks, one closed
    del sent[:]
    plan.update({"TD-003": "the tree is locked", "TD-004": gone})
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_selector(".qsteps [data-steps-retry]")
    out["all"] = list(sent)
    out["said"] = pg.locator(".qsteps-said").inner_text()
    out["left"] = pg.locator(".qstep .mailrow").count()
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    client, _ = _started(tmp_path, monkeypatch, *map(_step, range(1, 6)))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port, log_level="error"))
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


def test_a_lines_done_and_not_yet_and_all_done_write_the_entries(served, browser_python):
    gone = "TD-004 no longer waits on you in samscrape's ledger: reload the Inbox"
    p = subprocess.run([browser_python, "-c", SCRIPT, served, gone], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert ": 5 entries each wait for one step of yours" in got["head"]
    assert got["buttons"][:2] == ["Done", "Not yet"]
    assert got["pressed"] == [["TD-001", "done"], ["TD-002", "not yet"]]
    assert ": 3 entries each wait" in got["head_after"]
    assert got["all"] == [["TD-003", "done"], ["TD-004", "done"], ["TD-005", "done"]]
    assert got["said"].startswith("1 of 3 not closed: the tree is locked")
    assert got["left"] == 1
