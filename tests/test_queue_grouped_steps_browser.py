"""TD-3497, design §4.5 screen 12 *The grouped steps*, in a browser on the seeded home: **All done** asks once, closes
every line the box lists (the folded ones too) one at a time, going on past a refusal, a line closed meanwhile counting
as closed, the rest under *n of m not closed: <why>* with **Try again**, which takes those alone; an address opens the
fold on its line; and a line's **Done** is that line's own."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import KEPT, WAITING, _app

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, shots, out = sys.argv[1], sys.argv[2], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    sent = []
    plan = {"why": {}}

    def board(route):
        body = json.loads(route.request.post_data)
        sent.append(body["key"])
        why = plan["why"].get(body["key"])
        if why:
            route.fulfill(status=400, content_type="application/json", body=json.dumps({"detail": why}))
        else:
            route.fulfill(status=200, content_type="application/json", body="{}")

    pg.route("**/api/person/board", board)
    asked = []
    pg.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    pg.on("pageerror", lambda e: print("PAGEERR", e, file=sys.stderr))
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(".qsteps .qstep", state="attached")
    out["boxes"] = pg.locator(".qsteps").count()
    out["head"] = pg.locator(".qsteps-words strong").inner_text()
    out["lines"] = pg.locator(".qsteps .qstep").count()
    out["shown"] = pg.locator(".qsteps .qstep:visible").count()
    out["buttons"] = pg.locator(".qsteps .qstep").first.locator("button:visible").all_inner_texts()
    out["more"] = pg.locator(".qsteps-rest > summary").inner_text()
    keys = pg.evaluate("[...document.querySelectorAll('.qstep [data-board-act=done]')].map((b) => b.dataset.key)")
    out["keys"] = keys
    if shots:
        pg.locator(".qsteps").screenshot(path=shots + "/steps-desk.png")

    # an address opens the fold on its line
    last = pg.locator(".qsteps .qstep").last
    qid = last.locator(".qhead").get_attribute("data-qid")
    pg.goto("about:blank")
    pg.goto(url + "/queue#" + qid, wait_until="load")
    pg.wait_for_selector(".qstep.qring")
    out["opened"] = pg.evaluate("document.querySelector('.qsteps-rest').open")
    out["ringed"] = pg.locator(".qstep.qring .qhead").get_attribute("data-qid") == qid

    # All done: one line refused, one closed meanwhile, the others closed
    plan["why"] = {keys[1]: "the tree is locked", keys[2]: "no line x on the board — reworded or closed"}
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_selector(".qsteps [data-steps-retry]")
    out["asked"] = list(asked)
    out["sent"] = list(sent)
    out["said"] = pg.locator(".qsteps-said").inner_text()
    out["back"] = pg.locator(".qstep .mailrow").count()
    if shots:
        pg.locator(".qsteps").screenshot(path=shots + "/steps-refused.png")

    # Try again takes the refused one alone
    del sent[:]
    plan["why"] = {}
    pg.click(".qsteps [data-steps-retry]")
    pg.wait_for_function("document.querySelector('.qsteps-said').hidden")
    out["retried"] = list(sent)
    b.close()
print(json.dumps(out))
"""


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


def test_the_box_all_done_try_again_and_the_address(served, browser_python):
    shots = os.environ.get("STEPS_SHOTS", "")
    p = subprocess.run([browser_python, "-c", SCRIPT, served, shots], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["boxes"] == 1 and got["lines"] == KEPT and got["shown"] == 3
    assert f": {KEPT} finished entries each wait for one step of yours" in got["head"]
    assert got["buttons"] == ["Done"] and got["more"] == f"{KEPT - 3} more"
    assert got["opened"] and got["ringed"]
    assert len(got["asked"]) == 1 and str(KEPT) in got["asked"][0]
    assert got["sent"] == got["keys"], "every line, the folded ones too, one at a time and in order"
    assert got["said"].startswith(f"1 of {KEPT} not closed: the tree is locked")
    assert got["back"] == 1, "the line that would not close is drawn again, the closed ones gone"
    assert got["retried"] == [got["keys"][1]]
