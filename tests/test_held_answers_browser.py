"""TD-3496, design §4.5 screen 12 *After an answer*, in a browser on the seeded home: a pressed answer is held with
**Undo**, sent once at the end of the wait or as the page is left, kept as *Not sent* where it fails, and sent at
once at a wait of 0."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ticket_card_browser import served  # noqa: F401

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    sent = []
    how = {"status": 200}

    def api(route):
        if route.request.method != "POST":
            if "/api/ops" in route.request.url:
                return route.fulfill(status=200, content_type="application/json", body='{"ops": []}')
            return route.continue_()
        body = route.request.post_data or ""
        if "reply_to" in body:
            sent.append(json.loads(body))
            if how["status"] != 200:
                return route.fulfill(status=how["status"], content_type="application/json",
                                     body='{"detail": "the home said no"}')
        route.fulfill(status=200, content_type="application/json", body="{}")

    ctx.route("**/api/**", api)
    pg = ctx.new_page()
    pg.clock.install()
    item = ".qcard.tkt .mailrow[data-msg]:has([data-act='answer'])"

    def load():
        pg.goto("about:blank")
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector(item, state="attached")

    def posted(n):  # a send, waited on as it is made, however slow the machine
        for _ in range(200):
            if len(sent) >= n:
                return
            pg.wait_for_timeout(100)

    def press(n=0):
        row = pg.locator(item).nth(n)
        mid = row.get_attribute("data-msg")
        row.locator("[data-act='answer']").first.dispatch_event("click")
        pg.wait_for_selector(f'.mailrow[data-msg="{mid}"] .qhold')
        return mid, pg.locator(f'.mailrow[data-msg="{mid}"]').first

    def line(row):
        return row.locator(".qhold").inner_text()

    load()
    mid, row = press()
    out["held"] = line(row)
    out["focus"] = pg.evaluate("document.activeElement.hasAttribute('data-answer-undo')")
    out["hidden"] = row.locator(".qhcount").get_attribute("aria-hidden")
    out["buttons"] = row.locator("[data-act='answer']").first.is_visible()
    pg.clock.run_for(4100)
    out["last"] = row.locator(".qhn").inner_text()
    # a redraw puts the line back with the time it has left
    pg.evaluate("document.querySelector('.qhold').remove(); document.body.append(document.createElement('i'))")
    pg.wait_for_selector(".qhold")
    out["redrawn"] = row.locator(".qhn").inner_text()
    row.locator("[data-answer-undo]").click()
    pg.clock.run_for(8000)
    out["undone"] = [len(sent), pg.locator(".qhold").count(), row.locator("[data-act='answer']").first.is_visible()]

    # left inside the wait: sent once
    mid, row = press()
    pg.evaluate("window.dispatchEvent(new Event('pagehide'))")
    posted(1)
    pg.clock.run_for(8000)
    pg.wait_for_timeout(300)
    out["left"] = len(sent)

    # refused: one line, kept over a reload, sent again under its id
    load()
    sent.clear()
    how["status"] = 400
    mid, row = press()
    pg.clock.run_for(5200)
    pg.wait_for_selector("[data-answer-retry]")
    out["failed"] = line(row)
    load()
    pg.wait_for_selector("[data-answer-retry]")
    out["reloaded"] = line(pg.locator(f'.mailrow[data-msg="{mid}"]').first)
    how["status"] = 200
    pg.click("[data-answer-retry]")
    posted(2)
    pg.wait_for_function("localStorage.getItem('ao.unsent') === '{}'")
    out["ids"] = [x["op"] for x in sent]
    out["stored"] = pg.evaluate("localStorage.getItem('ao.unsent')")

    # Change answer: a new press, a new id
    load()
    sent.clear()
    how["status"] = 400
    mid, row = press()
    pg.clock.run_for(5200)
    pg.wait_for_selector("[data-answer-change]")
    pg.click("[data-answer-change]")
    how["status"] = 200
    mid, row = press()
    pg.clock.run_for(5200)
    posted(2)
    out["fresh"] = [x["op"] for x in sent]

    # one the home never heard of: *Sending* with no buttons, then *Not sent*
    load()
    pg.evaluate("(m) => localStorage.setItem('ao.unsent', JSON.stringify({lost: {id: 'lost', key: m, words: 'Yes',"
                " said: 'x', url: '/api/person/reply', body: {reply_to: m, answer: 0, op: 'lost'}, sig: '',"
                " at: Date.now()}}))", mid)
    pg.reload(wait_until="load")
    pg.wait_for_selector(".qhold")
    out["asking"] = [pg.locator(".qhold").first.inner_text(), pg.locator(".qhold button").count()]
    pg.clock.run_for(12000)
    pg.wait_for_selector("[data-answer-retry]")
    out["lost"] = pg.locator(".qhold").first.inner_text()

    # a record a day old draws nothing
    pg.evaluate("localStorage.setItem('ao.unsent', JSON.stringify({old: {id: 'old', key: 'x', at: 0}}))")
    load()
    pg.wait_for_timeout(500)
    out["old"] = [pg.locator(".qhold").count(), pg.evaluate("localStorage.getItem('ao.unsent')")]

    # a wait of 0, and storage that refuses: sent on the press, no Undo
    pg.evaluate("() => { document.body.dataset.undo = '0';"
                " Storage.prototype.setItem = () => { throw new Error('full') }; }")
    sent.clear()
    pg.locator(item).first.locator("[data-act='answer']").first.dispatch_event("click")
    posted(1)
    out["zero"] = [len(sent), pg.locator("[data-answer-undo]").count()]
    # answered elsewhere inside the wait: the held answer dropped, and said
    how["status"] = 200
    load()
    pg.evaluate("localStorage.clear()")
    sent.clear()
    mid, row = press()
    row.evaluate("(r) => { r.querySelectorAll('.qanswers, .sugg').forEach((x) => x.remove()); r.append('.'); }")
    pg.wait_for_timeout(300)
    out["elsewhere"] = [row.locator(".qhold").count(), "already answered" in pg.inner_text("body")]
    pg.clock.run_for(8000)
    out["elsewhere"].append(len(sent))

    # hidden inside the wait sends once; Undo leaves focus on the first answer
    load()
    mid, row = press()
    row.locator("[data-answer-undo]").click()
    out["undo_focus"] = pg.evaluate("document.activeElement.dataset.act || ''")
    mid, row = press()
    pg.evaluate("() => { Object.defineProperty(document, 'visibilityState', {get: () => 'hidden'});"
                " document.dispatchEvent(new Event('visibilitychange')); }")
    posted(1)
    pg.clock.run_for(8000)
    out["hid"] = len(sent)

    # typed words refused: still *Not sent* with them after a reload, and back in the box on **Change answer**
    load()
    pg.evaluate("localStorage.clear()")
    how["status"] = 400
    say = ".qcard.tkt .mailrow[data-msg]:has([data-act='reply'])"
    mid = pg.locator(say).first.get_attribute("data-msg")
    pg.locator(say).first.locator("[data-act='reply']").first.dispatch_event("click")
    pg.wait_for_selector(".qsay textarea")
    pg.fill(".qsay textarea", "take the short way")
    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    pg.clock.run_for(5200)
    pg.wait_for_selector("[data-answer-retry]")
    load()
    pg.wait_for_selector("[data-answer-change]")
    out["typed"] = pg.locator(".qhold").first.inner_text()
    pg.click("[data-answer-change]")
    pg.wait_for_selector(".qsay textarea")
    out["box"] = pg.input_value(".qsay textarea")
    how["status"] = 200

    # a steer whose bound would pass inside the wait is sent on the press
    load()
    sent.clear()
    row = pg.locator(item).first
    row.evaluate("(r) => { const t = document.createElement('span'); t.className = 'timeleft';"
                 " t.dataset.deadline = new Date(Date.now() + 2000).toISOString(); r.append(t); }")
    row.locator("[data-act='answer']").first.dispatch_event("click")
    posted(1)
    out["near"] = [len(sent), pg.locator("[data-answer-undo]").count()]

    # off the Queue and a card's page nothing is claimed: the same control is sent by the page's own handler
    load()
    out["elsewise"] = pg.evaluate("(s) => { history.replaceState(null, '', '/inbox');"
                                  " return AO.heldPress(document.querySelector(s)); }", item + " [data-act='answer']")
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def got(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", SCRIPT, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_a_held_answer_is_taken_back_sent_once_and_kept_where_it_fails(got):
    assert got["held"].startswith("Sending in 5s: ") and "Undo" in got["held"]
    assert got["focus"] is True and got["hidden"] == "true" and got["buttons"] is False
    assert got["last"] == got["redrawn"] == "1s"
    assert got["undone"] == [0, 0, True]
    assert got["left"] == 1
    assert got["failed"].startswith("Not sent: ") and "The home said no" in got["failed"]
    assert got["reloaded"] == got["failed"]
    assert len(got["ids"]) == 2 and got["ids"][0] == got["ids"][1] and got["stored"] == "{}"
    assert len(got["fresh"]) == 2 and got["fresh"][0] != got["fresh"][1]
    assert got["asking"][0].startswith("Sending: ") and got["asking"][1] == 0
    assert "It did not reach shiftlead" in got["lost"]
    assert got["old"] == [0, "{}"]
    assert got["zero"] == [1, 0]
    assert got["elsewhere"] == [0, True, 0]
    assert got["undo_focus"] == "answer" and got["hid"] == 1
    assert "take the short way" in got["typed"] and got["box"] == "take the short way"
    assert got["near"] == [1, 0] and got["elsewise"] is False
