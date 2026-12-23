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

from sessionorc import board, workorders

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, shots, words, out = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), {}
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
    started = []

    def start(route):
        started.append(json.loads(route.request.post_data))
        route.fulfill(status=409, content_type="application/json", body=json.dumps({"detail": "not here"}))

    pg.route("**/api/ledger/start", start)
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
    plan["why"] = {keys[1]: "the tree is locked", keys[2]: words["gone"], keys[3]: words["closed"]}
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_selector(".qsteps [data-steps-retry]")
    out["asked"] = list(asked)
    out["sent"] = list(sent)
    out["said"] = pg.locator(".qsteps-said").inner_text()
    out["back"] = pg.locator(".qstep .mailrow").count()
    out["head_after"] = pg.locator(".qsteps-words strong").inner_text()
    if shots:
        pg.locator(".qsteps").screenshot(path=shots + "/steps-refused.png")

    # Try again takes the refused one alone
    del sent[:]
    plan["why"] = {}
    pg.click(".qsteps [data-steps-retry]")
    pg.wait_for_function("document.querySelector('.qsteps-said').hidden")
    out["retried"] = list(sent)

    def load():
        del sent[:], asked[:]
        pg.goto("about:blank")
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector(".qsteps .qstep", state="attached")

    def find(n):
        pg.fill("#qfindbox", pg.locator(".qsteps .qstep").nth(n).locator(".qid").text_content().strip())
        pg.wait_for_function("document.querySelectorAll('.qstep:not(.qoff)').length === 1")

    # a find on: the heading, All done and Start session take the line it leaves
    load()
    plan["why"] = {}
    find(5)
    out["found_head"] = pg.locator(".qsteps-words strong").inner_text()
    pg.click(".qsteps [data-act=ledger_start]")
    pg.wait_for_function("document.body.innerText.includes('not here')")
    out["started"] = [x["item"] for x in started[-1]["items"]]
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_function("!document.querySelector('.qsteps .qstep:not(.qoff) .mailrow')")
    out["found_asked"], out["found_sent"] = list(asked), list(sent)

    # Try again under a find takes the refused line listed, and the hidden one stays refused
    load()
    plan["why"] = {keys[0]: "the tree is locked", keys[1]: "the tree is locked"}
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_selector(".qsteps [data-steps-retry]")
    find(0)
    del sent[:]
    plan["why"] = {}
    pg.click(".qsteps [data-steps-retry]")
    pg.wait_for_function("document.querySelector('.qsteps-said').innerText.startsWith('1 of')")
    out["held_sent"], out["held_said"] = list(sent), pg.locator(".qsteps-said").inner_text()

    # a refused line closed by its own Done takes the box with it
    load()
    plan["why"] = {keys[0]: "the tree is locked"}
    pg.click(".qsteps [data-steps-all]")
    pg.wait_for_selector(".qsteps [data-steps-retry]")
    plan["why"] = {}
    pg.locator(".qstep [data-board-act=done]:visible").click()
    pg.wait_for_selector(".qsteps", state="hidden", timeout=10000)
    out["gone_said"] = pg.locator(".qsteps-said").is_hidden()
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
    # the two refusals that say a line is closed, as the home words them
    words = {"gone": workorders.NO_LINE.format(ref="x"), "closed": f"x was closed 2026-12-23: {board.MOVED}"}
    args = [browser_python, "-c", SCRIPT, served, shots, json.dumps(words)]
    p = subprocess.run(args, capture_output=True, text=True, timeout=240)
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
    assert ": 1 finished entry waits for one step of yours" in got["head_after"], "the count falls as lines close"
    one = got["keys"][5]
    assert ": 1 finished entry waits for one step of yours" in got["found_head"]
    assert [x.removeprefix("board:") for x in got["started"]] == [one.removeprefix("board:")]
    assert got["found_sent"] == [one] and "all 1 of these" in got["found_asked"][0]
    assert got["held_sent"] == [got["keys"][0]]
    assert got["held_said"].startswith("1 of 2 not closed: the tree is locked"), "the hidden one stays refused"
    assert got["gone_said"]
