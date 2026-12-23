"""TD-3494, design §4.5 screen 12 *The ticket card*, in a browser on the seeded home: the box of *Answer in your own
words…* opens in the card, keeps its words through a re-read and sends them to its own item; a row's address lands
on the card that holds it, which draws no row; and a patch never changes a card's heading."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from test_ui_page_bytes import WAITING, _app

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    pg.clock.install()
    moved = {"on": False}
    sent = []

    def reads(route):
        # no validator sent, so every read is answered whole, never 304 (TD-3481)
        got = route.fetch(headers={k: v for k, v in route.request.headers.items() if k != "if-none-match"})
        body = got.text()
        if moved["on"] and 'class="qcard tkt' in body:  # another entry heads card 1
            i = body.index('class="qcard tkt')
            j = body.index('data-lead="', i) + len('data-lead="')
            body = body[:j] + "other#" + body[j:]
            k = body.index('data-cardhref', body.index('<span class="qtitle">', i))
            k = body.index(">", k) + 1
            body = body[:k] + "ANOTHER HEADING " + body[k:]
            out["moved_reads"] = out.get("moved_reads", 0) + 1
        route.fulfill(response=got, body=body)

    def answer(route):
        sent.append(route.request.post_data or "")
        route.fulfill(status=200, content_type="application/json", body="{}")

    pg.route("**/queue?*part=1*", reads)
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(".qcard.tkt .mailrow[data-msg] [data-act='reply']", state="attached")
    row = pg.locator(".qcard.tkt .mailrow[data-msg]:has([data-act='reply'])").first
    mid = row.get_attribute("data-msg")
    out["msg"] = mid
    row.locator("[data-act='reply']").dispatch_event("click")
    pg.wait_for_selector(".qsay")
    out["dialogs"] = pg.locator("dialog[open]").count()
    pg.fill(".qsay textarea", "take the short way")
    pg.clock.run_for(31000)
    pg.wait_for_timeout(1500)
    out["kept"] = pg.input_value(".qsay textarea")
    pg.route("**/api/**", lambda r: answer(r) if r.request.method == "POST" else r.continue_())
    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    out["held"] = [x for x in sent if "reply_to" in x]  # held for the undo wait (TD-3496)
    pg.clock.run_for(6000)
    for _ in range(200):  # the send, waited on as it is made, however slow the machine
        if any("reply_to" in x for x in sent):
            break
        pg.wait_for_timeout(100)
    out["sent"] = sent
    pg.unroute("**/api/**")

    # an entry that is a card's row, not its top: its address lands on the card
    pg.goto("about:blank")
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(".qcard.tkt", state="attached")
    found = pg.evaluate("[...document.querySelectorAll('.qcard.tkt')]"
                        ".map((c) => JSON.parse(c.dataset.entries)).filter((e) => e.length > 1).map((e) => e[1].q)")
    assert found, pg.evaluate("document.querySelector('#queuelists').innerText.slice(0, 600)")
    qid = found[0]
    out["qid"] = qid
    pg.goto("about:blank")
    pg.goto(url + "/queue#" + qid, wait_until="load")
    pg.wait_for_selector(".qcard.tkt.qring")
    out["landed"] = pg.evaluate("(q) => JSON.parse(document.querySelector('.qcard.qring').dataset.entries)"
                                ".some((e) => e.q === q)", qid)

    # a patch never changes a heading
    pg.goto("about:blank")
    pg.goto(url + "/queue", wait_until="load")
    title = ".qcard.tkt .qtitle"
    out["before"] = pg.locator(title).first.inner_text()
    pg.mouse.move(*[v + 5 for v in list(pg.locator(".qcard.tkt .qblock").first.bounding_box().values())[:2]])
    moved["on"] = True
    pg.mouse.move(0, 0)
    pg.clock.run_for(31000)
    pg.wait_for_timeout(1500)
    out["after"] = pg.locator(title).first.inner_text()
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    """The seeded home with its Waiting cards, whose cards hold several entries, on a port of its own."""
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


@pytest.fixture
def got(served, browser_python):
    p = subprocess.run([browser_python, "-c", SCRIPT, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_the_words_box_the_address_and_the_heading(got):
    assert got["dialogs"] == 0 and got["kept"] == "take the short way"
    assert got["held"] == []
    replies = [json.loads(x) for x in got["sent"] if "reply_to" in x]  # beside the page's press timing
    assert [(r["reply_to"], r["text"]) for r in replies] == [(got["msg"], "take the short way")] and replies[0]["op"]
    assert got["landed"] is True
    assert got["moved_reads"] >= 1 and got["after"] == got["before"]
