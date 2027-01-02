"""TD-3496, design §4.5 screen 12 *After an answer*, in a browser on the seeded home: a pressed answer is held with
**Undo**, sent once at the end of the wait or as the page is left, kept as *Not sent* where it fails, and sent at
once at a wait of 0."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from _steady_load import STEADY
from test_ticket_card_browser import served  # noqa: F401
from test_ui_page_bytes import WAITING, _app

from shiftlead.ui.app import _log_sends

# the longest script loads some thirty pages: 118 s at a load of 40, and its own bound is 240 s
pytestmark = [pytest.mark.integration, pytest.mark.timeout(300)]

SCRIPT = (
    STEADY
    + r"""
import json, sys, time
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
            if how["status"] == 0:
                return route.abort()
            if how["status"] != 200:
                return route.fulfill(status=how["status"], content_type="application/json",
                                     body='{"detail": "the home said no"}')
        route.fulfill(status=200, content_type="application/json", body="{}")

    ctx.route("**/api/**", api)
    pg = ctx.new_page()
    steady(pg)
    pg.clock.install()
    # stopped, so a hold runs down only by run_for, never while a loaded machine is slow (TD-3849)
    pg.clock.pause_at(time.time() + 60)
    was = pg.evaluate("Date.now()")
    pg.wait_for_timeout(50)
    out["still"] = pg.evaluate("Date.now()") == was
    item = ".qcard.tkt .mailrow[data-msg]:has([data-act='answer'])"

    def load():
        pg.goto("about:blank")
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector(item, state="attached")
        # the stopped clock holds the frame the page lays out what is out of the window on (`data-soon`, TD-4495), so
        # a row there is never visible: laid out here, as a page whose clock runs has done by now (TD-3890)
        pg.evaluate("AO.qLayRest()")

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

    # one the home never heard of, and cannot be reached with: *Sending* with no buttons, then *Not sent*
    how["status"] = 0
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
    how["status"] = 200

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

    # typed words and **Go with it**, sent: the lines the reading is read against
    # (test_queue_answer_bar.test_typed_words_and_go_with_it_read_at_the_reading_as_at_the_send)
    def sent_line():
        pg.clock.run_for(5200)
        pg.wait_for_function("document.querySelector('.qhold').innerText.startsWith('You answered')")
        return pg.locator(".qhold").first.inner_text()

    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    out["typed_sent"] = sent_line()
    load()
    pg.evaluate("localStorage.clear()")
    row = pg.locator(item).first
    row.evaluate("(r) => { const x = document.createElement('button'); x.type = 'button'; x.id = 'gwi';"
                 " Object.assign(x.dataset, {act: 'gowithit', msg: r.dataset.msg}); x.textContent = 'Go with it';"
                 " r.querySelector('.qanswers, .sugg').append(x); }")
    pg.click("#gwi", force=True)
    pg.wait_for_selector(".qhold")
    out["gwi_sent"] = sent_line()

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
)


@pytest.fixture
def got(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", SCRIPT, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_a_held_answer_is_taken_back_sent_once_and_kept_where_it_fails(got):
    assert got["still"] is True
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
    assert got["typed_sent"] == "You answered: take the short way. A session picks this up next."
    assert got["gwi_sent"] == "You answered: Go with it. A session picks this up next."
    assert got["old"] == [0, "{}"]
    assert got["zero"] == [1, 0]
    assert got["elsewhere"] == [0, True, 0]
    assert got["undo_focus"] == "answer" and got["hid"] == 1
    assert "take the short way" in got["typed"] and got["box"] == "take the short way"
    assert got["near"] == [1, 0] and got["elsewise"] is False


# the second pass (TD-3496's review): the failures with no way out, the card that holds still, and the rest of the
# *Done when*. A control the seeded home draws none of (Go now, Done, Not right…) is put on a drawn row, as the
# server draws it: what is under test is what the page does with the press.
MORE = (
    STEADY
    + r"""
import json, sys, time
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    sent, how = [], {"status": 200, "sent": False, "running": False, "ops": [], "edit": None}
    hung = []

    def api(route):
        u = route.request.url
        if route.request.method != "POST":
            if "/api/ops" in u:
                ids = u.split("ids=")[-1].split("%2C")
                ops = [{**how["ops"], "id": i} for i in ids] if how["ops"] else []
                return route.fulfill(status=200, content_type="application/json", body=json.dumps({"ops": ops}))
            if "part=1" in u and how["edit"]:
                got = route.fetch(headers={k: v for k, v in route.request.headers.items() if k != "if-none-match"})
                return route.fulfill(response=got, body=how["edit"](got.text()), headers={"content-type": "text/html"})
            return route.continue_()
        if "/api/person/" not in u:
            return route.fulfill(status=200, content_type="application/json", body="{}")
        sent.append(json.loads(route.request.post_data or "{}"))
        if how.get("hang"):
            how["hang"] = False
            return hung.append(route)
        if how["status"] == 0:
            return route.abort()
        if how["status"] != 200:
            return route.fulfill(status=how["status"], content_type="application/json",
                                 headers={"X-AO-Sent": "1"} if how["sent"] else {},
                                 body='{"detail": "the home said no"}')
        body = {"state": "running", "op": sent[-1].get("op"), "started": "s"} if how["running"] else {}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    ctx.route("**/api/**", api)
    ctx.route("**/queue**", api)
    ctx.route("**/card/**", api)
    pg = ctx.new_page()
    steady(pg)
    pg.clock.install()
    # stopped, so a hold runs down only by run_for, never while a loaded machine is slow (TD-3849)
    pg.clock.pause_at(time.time() + 60)
    was = pg.evaluate("Date.now()")
    pg.wait_for_timeout(50)
    out["still"] = pg.evaluate("Date.now()") == was
    item = ".qcard.tkt .mailrow[data-msg]:has([data-act='answer'])"

    def load(wait=None, path="/queue"):
        how["edit"] = None
        pg.goto("about:blank")
        pg.goto(url + path, wait_until="load")
        pg.wait_for_selector(".qcard.tkt .mailrow[data-msg]", state="attached")
        pg.evaluate("AO.qLayRest()")  # the stopped clock never gets to it: see the first script's `load`
        # what asks to confirm, recorded and refused
        pg.evaluate("() => { window.asked = []; window.confirm = (m) => { window.asked.push(m); return false; }; }")
        if wait is not None:
            pg.evaluate("(w) => { document.body.dataset.undo = w; }", str(wait))

    def clear():
        pg.evaluate("localStorage.clear()")
        sent.clear()
        how.update(status=200, sent=False, running=False, ops=[])

    def posted(n):
        for _ in range(200):
            if len(sent) >= n:
                return
            pg.wait_for_timeout(100)

    def first():
        mid = pg.locator(item).first.get_attribute("data-msg")
        return mid, pg.locator(f'.mailrow[data-msg="{mid}"]').first

    def press():
        mid, row = first()
        row.locator("[data-act='answer']").first.dispatch_event("click")
        pg.wait_for_selector(f'.mailrow[data-msg="{mid}"] .qhold')
        return mid, row

    def put(row, data, label="Press", step=False):
        row.evaluate("(r, [d, label, step]) => { const x = document.createElement('button'); x.type = 'button';"
                     " x.id = 'put'; Object.assign(x.dataset, d); x.textContent = label;"
                     " (r.querySelector('.qanswers, .sugg') || r).append(x);"
                     " if (step) r.closest('.qcard').classList.add('qstep'); }", [data, label, step])

    def shown(mid):
        row = pg.locator(f'.mailrow[data-msg="{mid}"]').first
        return [row.locator("[data-answer-retry]").count(), row.locator("[data-answer-change]").count(),
                row.locator("[data-act='answer']").first.is_visible()]

    # the home down: a 503 that wrote nothing has both ways out, over a reload too; one that wrote has Change answer
    for name, wrote in (("down", False), ("wrote", True)):
        load()
        clear()
        how.update(status=503, sent=wrote)
        mid, row = press()
        pg.clock.run_for(5200)
        pg.wait_for_selector("[data-answer-change]")
        out[name] = [shown(mid)]
        out[name + "_why"] = pg.locator(f'.mailrow[data-msg="{mid}"] .qhold').first.inner_text()
        load()
        pg.wait_for_selector("[data-answer-change]")
        out[name].append(shown(mid))

    # cut off by a restart: **Change answer** on every load
    load()
    clear()
    mid, row = first()
    pg.evaluate("(m) => localStorage.setItem('ao.unsent', JSON.stringify({cut: {id: 'cut', key: m, words: 'Yes',"
                " said: 'x', url: '/api/person/reply', body: {reply_to: m, answer: 0, op: 'cut'}, sig: '',"
                " at: Date.now()}}))", mid)
    how["ops"] = {"state": "failed", "error": "cut short — look before you press again", "sent": True}
    out["cut"] = []
    for _ in range(3):
        load()
        pg.wait_for_selector("[data-answer-change]")
        out["cut"].append(shown(mid))
    pg.click("[data-answer-change]")
    out["cut_back"] = [pg.locator(".qhold").count(), shown(mid)[2]]

    # a press answered *running* that then fails: one line, on a reload too
    load()
    clear()
    how.update(running=True)
    mid, row = press()
    pg.clock.run_for(5200)
    posted(1)
    how["ops"] = {"state": "failed", "error": "the disk gave out", "sent": True}
    pg.clock.run_for(6000)
    pg.wait_for_selector("[data-answer-change]")
    lines = "(m) => document.querySelectorAll(`.mailrow[data-msg=\"${m}\"] :is(.qpress, .rowerr:not([hidden]))`).length"
    out["ran"] = [pg.evaluate(lines, mid), shown(mid)]
    load()
    pg.wait_for_selector("[data-answer-change]")
    out["ran"] += [pg.evaluate(lines, mid), shown(mid)]

    # a sent record that landed draws nothing on the next load
    how["ops"] = {"state": "done"}
    pg.evaluate("(m) => localStorage.setItem('ao.unsent', JSON.stringify({ok: {id: 'ok', key: m, words: 'Yes',"
                " said: 'x', url: '/api/person/reply', body: {reply_to: m, answer: 0, op: 'ok'}, sig: '',"
                " at: Date.now()}}))", mid)
    load()
    pg.wait_for_function("localStorage.getItem('ao.unsent') === '{}'")
    out["landed"] = [pg.locator(".qhold").count(), shown(mid)[2]]

    # **Go now**'s line names every entry it lifts
    go = {"act": "ledger", "id": "person", "repo": "r", "ref": "TD-1", "words": "go ahead", "lift": "1",
          "builds": "TD-2,TD-3", "confirm": "Lift TD-1, TD-2, TD-3?"}
    load()
    clear()
    mid, row = first()
    put(row, go, "Go now — build TD-2, TD-3")
    pg.dispatch_event("#put", "click")
    pg.wait_for_selector(".qhold")
    out["gonow"] = row.locator(".qhold").inner_text()
    pg.clock.run_for(5200)
    posted(1)
    out["gonow_body"] = [sent[0]["lift"], sent[0]["builds"]]

    # a wait of 0 asks nothing and draws no **Undo**: **Done**, **Go with it**, **Lift the hold**, **Go now**
    out["zero"] = []
    for data in ({"act": "board", "boardAct": "done", "board": "/b.md", "line": "3", "confirm": "Done?"},
                 {"act": "gowithit", "msg": "m-1", "confirm": "Go with it?"},
                 {**go, "builds": "", "confirm": "Lift the hold?"}, go):
        load(wait=0)
        clear()
        mid, row = first()
        put(row, data)
        pg.dispatch_event("#put", "click")
        posted(1)
        out["zero"].append([len(sent), len(pg.evaluate("window.asked")), pg.locator("[data-answer-undo]").count()])
    # the Inbox's still asks, and sends nothing when refused
    load()
    clear()
    mid, row = first()
    put(row, {"act": "board", "boardAct": "done", "board": "/b.md", "line": "3", "confirm": "Done?"})
    pg.evaluate("history.replaceState(null, '', '/inbox')")
    pg.dispatch_event("#put", "click")
    pg.wait_for_timeout(300)
    out["inbox"] = [len(sent), pg.evaluate("window.asked")]

    # a press on a stopped session is not held: sent by the page's own handler
    load()
    mid, row = first()
    out["stopped"] = row.evaluate("(r) => { r.classList.add('staterow');"
                                  " return AO.heldPress(r.querySelector(\"[data-act='answer']\")); }")

    # a line's **Done** in the grouped card is held, then leaves it
    load()
    clear()
    mid, row = first()
    put(row, {"act": "board", "boardAct": "done", "board": "/b.md", "line": "3"}, "Done", step=True)
    pg.dispatch_event("#put", "click")
    pg.wait_for_selector(".qhold")
    out["grouped"] = [len(sent), row.locator(".qhold").inner_text()]
    pg.clock.run_for(5200)
    posted(1)
    row.wait_for(state="detached")
    out["grouped"] += [len(sent), sent[0]["action"]]

    # the card holds still under a held answer: a reading's new words wait, and are drawn once it is taken back
    card = lambda mid: f".qcard:has(.mailrow[data-msg='{mid}'])"
    for name, path in (("queue", "/queue"), ("card", None)):
        load()
        clear()
        if path is None:
            href = "/card/" + pg.locator(card(out["held_on"])).first.get_attribute("data-card").replace("#", "%23")
            load(path=href)
        mid, row = press()
        out["held_on"] = mid
        title = pg.locator(card(mid) + " .qhead .qtitle").first
        was = title.inner_text()
        how["edit"] = lambda t: t.replace('<span class="qtitle">', '<span class="qtitle">Renamed ')
        with pg.expect_response("**/*part=1*"):
            pg.evaluate("AO.refreshInboxPage()")
        pg.clock.run_for(1500)
        pg.wait_for_timeout(500)
        during = [title.inner_text() == was, row.locator(".qhold").count()]
        pg.evaluate("document.querySelector('[data-answer-undo]').click()")
        pg.evaluate("document.activeElement.blur()")  # **Undo** left the focus on the card, which holds it too
        pg.clock.run_for(100)
        # the words that waited are drawn: waited for, however long the machine takes to draw them
        pg.wait_for_function("(s) => document.querySelector(s).innerText.startsWith('Renamed ')",
                             arg=card(mid) + " .qhead .qtitle")
        out[name] = during + [title.inner_text().startswith("Renamed ")]

        # one the reading holds as answered is dropped and said, under the hold
        load(path=href) if path is None else load()
        clear()
        mid, row = press()
        how["edit"] = lambda t: t.replace("qanswers", "qx-answered").replace("sugg", "sx-answered")
        pg.evaluate("AO.refreshInboxPage()")
        pg.clock.run_for(1500)
        pg.wait_for_function("!document.querySelector('.qhold')")
        said = "already answered" in pg.inner_text("body")
        pg.clock.run_for(8000)
        out[name + "_gone"] = [said, len(sent)]
    b.close()
print(json.dumps(out))
"""
)


@pytest.fixture
def more(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", MORE, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_a_failed_answer_has_a_way_out_and_a_held_one_holds_its_card(more):
    got = more
    assert got["still"] is True
    assert got["down"] == [[1, 1, False]] * 2 and "Shiftlead did not respond" in got["down_why"]
    assert "The home said no" in got["wrote_why"]
    assert got["wrote"] == [[0, 1, False]] * 2
    assert got["cut"] == [[0, 1, False]] * 3 and got["cut_back"] == [0, True]
    assert got["ran"] == [1, [0, 1, False], 1, [0, 1, False]]
    assert got["landed"] == [0, True]
    assert "lifts TD-1, TD-2, TD-3" in got["gonow"] and got["gonow_body"] == [True, ["TD-2", "TD-3"]]
    assert got["zero"] == [[1, 0, 0]] * 4
    assert got["inbox"] == [0, ["Done?"]]
    assert got["stopped"] is False
    assert got["grouped"][0] == 0 and "Done" in got["grouped"][1] and got["grouped"][2:] == [1, "done"]
    for name in ("queue", "card"):
        assert got[name] == [True, 1, True], name
        assert got[name + "_gone"] == [True, 0], name


# a page truly left: nothing is intercepted, so what arrives is what the browser sent after the page had gone
LEFT = (
    STEADY
    + r"""
import json, sys, time
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1200, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    steady(pg)
    item = ".qcard.tkt .mailrow[data-msg]:has([data-act='answer'])"

    def load():
        pg.goto("about:blank")
        pg.goto(url + "/queue", wait_until="load")
        pg.wait_for_selector(item, state="attached")
        pg.evaluate("localStorage.clear()")
        pg.reload(wait_until="load")  # drawn with nothing kept from the answer before
        pg.wait_for_selector(item, state="attached")

    for go in (lambda: pg.reload(wait_until="load"), lambda: pg.goto(url + "/settings", wait_until="load")):
        load()
        pg.locator(item).first.locator("[data-act='answer']").first.dispatch_event("click")
        pg.wait_for_selector(".qhold")
        go()
        time.sleep(1)

    # a live look's *Not right*, put on a drawn row as the server draws it: sent with what hands its entry on
    load()
    row = pg.locator(item).first
    row.evaluate("(r) => { const x = document.createElement('button'); x.type = 'button'; x.id = 'put';"
                 " Object.assign(x.dataset, {act: 'board_notright', board: '/b.md', line: '3', pair: '1', repo: 'r',"
                 " head: 'The keys', answers: JSON.stringify(['Works', 'Not right: <what>'])});"
                 " r.querySelector('.qanswers, .sugg').append(x); }")
    pg.dispatch_event("#put", "click")
    pg.wait_for_selector(".qsay textarea")
    pg.fill(".qsay textarea", "Not right: amber")
    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    pg.goto(url + "/settings", wait_until="load")
    time.sleep(1)
    b.close()
print(json.dumps(out))
"""
)


@pytest.fixture
def arrived(tmp_path, monkeypatch):
    """The seeded home on a port of its own, keeping each answer that reaches it."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = _app(tmp_path, monkeypatch, waiting=WAITING)
    got: list[dict] = []

    async def keeping(scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or not scope["path"].startswith("/api/person/"):
            return await app(scope, receive, send)
        body = b""
        while True:
            more = await receive()
            body += more.get("body", b"")
            if not more.get("more_body"):
                break
        got.append({"path": scope["path"], **json.loads(body or b"{}")})
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b"{}"})

    server = uvicorn.Server(uvicorn.Config(keeping, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}", got
    server.should_exit = True
    t.join(10)


def test_a_page_reloaded_or_navigated_away_from_sends_what_it_held(arrived, browser_python):
    url, got = arrived
    p = subprocess.run([browser_python, "-c", LEFT, url], capture_output=True, text=True, timeout=200)
    assert p.returncode == 0, p.stderr
    assert [x["path"] for x in got] == ["/api/person/reply", "/api/person/reply", "/api/person/board"], got
    assert got[2]["hand"] == {"repo": "r", "head": "The keys"} and got[2]["answer"] == "Not right: amber"


# **Undo** takes back the press it was made on, whatever else of the same `act` the item offers (TD-3496's second
# review): each control is put on a drawn row or header in the order the templates draw them.
UNDO = (
    MORE[: MORE.index("    # the home down")]
    + r"""
    say = ".qcard.tkt .mailrow[data-msg]:has([data-act='reply'])"

    def held():
        return pg.locator(".qhold").count()

    def undo():
        pg.wait_for_selector("[data-answer-undo]")
        pg.click("[data-answer-undo]")

    def nothing():
        pg.clock.run_for(8000)
        pg.wait_for_timeout(300)
        return [len(sent), held()]

    def before(row, data):  # ahead of the row's own **Answer…**, as the plain answers and the forms are drawn
        row.evaluate("(r, d) => { const x = document.createElement('button'); x.type = 'button';"
                     " x.id = 'put' + (d.says || d.form || ''); Object.assign(x.dataset, d);"
                     " x.textContent = d.says || 'F';"
                     " r.querySelector('.qanswers, .sugg').prepend(x); }", data)

    def type_in(words):
        pg.wait_for_selector(".qsay textarea")
        pg.fill(".qsay textarea", words)
        pg.click(".qsay button[type=submit]")

    def box():
        pg.wait_for_selector(".qsay textarea")
        return pg.input_value(".qsay textarea")

    def row_of_answer():
        load()
        clear()
        mid = pg.locator(say).first.get_attribute("data-msg")
        return mid, pg.locator(f'.mailrow[data-msg="{mid}"]').first

    # a *could not be done* item's plain answers: the second is taken back, and the first is not held in its place
    mid, row = row_of_answer()
    for words in ("Stop it", "Carry on"):
        before(row, {"act": "reply", "msg": mid, "says": words})
    pg.click("[id='putStop it']", force=True)
    pg.wait_for_selector(".qhold")
    out["second"] = pg.locator(".qhold").first.inner_text()
    undo()
    out["second_back"] = nothing()

    # own words on the same item: its box again, not the first plain answer
    row.locator("[data-act='reply']:not([data-says])").first.dispatch_event("click")
    type_in("wait a day")
    undo()
    out["own"] = box()
    out["own_held"] = nothing()

    # a form beside **Answer…**: own words come back to **Answer…**'s box and are sent as no form
    mid, row = row_of_answer()
    before(row, {"act": "reply", "msg": mid, "form": "3", "begun": "Another date: "})
    before(row, {"act": "reply", "msg": mid, "form": "2", "begun": "Hold: "})
    row.locator("[data-act='reply']:not([data-form])").first.dispatch_event("click")
    type_in("not this week")
    undo()
    out["plain"] = box()
    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    pg.clock.run_for(5200)
    posted(1)
    out["plain_sent"] = [sent[0].get("text"), "form" in sent[0]]

    # and the second of two forms comes back to its own
    mid, row = row_of_answer()
    before(row, {"act": "reply", "msg": mid, "form": "3", "begun": "Another date: "})
    before(row, {"act": "reply", "msg": mid, "form": "2", "begun": "Hold: "})
    pg.click("[id='put3']", force=True)
    type_in("Another date: Friday")
    undo()
    out["form"] = box()
    pg.click(".qsay button[type=submit]")
    pg.wait_for_selector(".qhold")
    pg.clock.run_for(5200)
    posted(1)
    out["form_sent"] = [sent[0].get("text"), sent[0].get("form")]

    # a header's **Done…** beside its **Lift the hold**: **Undo** lifts nothing, and the road's words are kept
    load()
    clear()
    pg.evaluate("() => { const h = document.querySelector('.qcard .qhead[data-qid]');"
                " for (const [id, d] of [['lift', {act: 'ledger', repo: 'r', ref: 'TD-1', words: 'go ahead',"
                " lift: '1'}], ['done', {act: 'ledger', repo: 'r', ref: 'TD-1', road: 'done'}]]) {"
                " const x = document.createElement('button'); x.type = 'button'; x.id = id;"
                " Object.assign(x.dataset, d); x.textContent = id; h.append(x); } }")
    pg.click("#done", force=True)
    pg.wait_for_selector("#mailbox[open]")
    pg.fill("#mailtext", "shipped already")
    pg.click("#mailsend")
    undo()
    pg.wait_for_selector("#mailbox[open]")
    out["road"] = [pg.input_value("#mailtext"), held()]
    pg.click("#mailsend")
    pg.wait_for_selector(".qhold")
    pg.clock.run_for(5200)
    posted(1)
    out["road_sent"] = [len(sent), sent[0].get("road"), sent[0].get("words"), "lift" in sent[0]]
    b.close()
print(json.dumps(out))
"""
)


def test_undo_takes_back_the_control_that_was_pressed(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", UNDO, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["still"] is True
    assert "Stop it" in got["second"] and got["second_back"] == [0, 0]
    assert got["own"] == "wait a day" and got["own_held"] == [0, 0]
    assert got["plain"] == "not this week" and got["plain_sent"] == ["not this week", False]
    assert got["form"] == "Another date: Friday" and got["form_sent"] == ["Another date: Friday", 3]
    assert got["road"] == ["shipped already", 0]
    assert got["road_sent"] == [1, "done", "shipped already", False]


# a phone's ways to lose an answer (TD-4405): the send cut off as the page is hidden, the page gone before it could send
CUT = (
    MORE[: MORE.index("    # the home down")]
    + r"""
    hide = ("(v) => { Object.defineProperty(document, 'visibilityState', {get: () => v, configurable: true});"
            " document.dispatchEvent(new Event('visibilitychange')); }")

    def wait(ms):  # timers run a second at a time, each with its requests made and heard
        for _ in range(ms // 1000):
            pg.clock.run_for(1000)
            pg.wait_for_timeout(150)

    def stored():
        return list(json.loads(pg.evaluate("localStorage.getItem('ao.unsent') || '{}'")).values())

    def line(mid):
        return pg.locator(f'.mailrow[data-msg="{mid}"] .qhold').first.inner_text()

    def said():
        return [[s[0] for s in x.get("sends", [])] for x in sent]

    # the screen locked inside the wait, and the send cut off: nothing is said while hidden, sent again on the return
    load()
    clear()
    how["status"] = 0
    mid, row = press()
    pg.evaluate(hide, "hidden")
    posted(1)
    wait(15000)
    out["hidden"] = [len(sent), line(mid)]
    how["status"] = 200
    pg.evaluate(hide, "visible")
    wait(3000)
    out["back"] = [len({x["op"] for x in sent}), said(), line(mid), stored()]

    # a reload that cuts the send off: the next page sends it again, under its id
    load()
    clear()
    how["status"] = 0
    mid, row = press()
    pg.clock.run_for(5200)
    posted(1)
    pg.wait_for_timeout(300)
    out["cut"] = [line(mid), [r["why"] for r in stored()]]
    how["status"] = 200
    load()
    wait(3000)
    out["cut_back"] = [len({x["op"] for x in sent}), said()[-1], line(mid)]

    # a page that went with the answer still held, as a phone that discards it: written at the press, sent on a load
    load()
    clear()
    mid, row = press()
    kept = stored()
    out["kept"] = [len(sent), [r["held"] > 0 for r in kept]]
    row.locator("[data-answer-undo]").click()
    out["undone"] = stored()

    def plant(held):
        rec = {**kept[0]}
        load()
        pg.evaluate("([r, held]) => localStorage.setItem('ao.unsent', JSON.stringify({[r.id]:"
                    " {...r, held: Date.now() + held, at: Date.now()}}))", [rec, held])
        sent.clear()
        pg.reload(wait_until="load")
        pg.wait_for_selector(".qcard.tkt .mailrow[data-msg]", state="attached")
        wait(2000)

    plant(-60000)
    out["gone"] = [len(sent), said(), [x["op"] == kept[0]["id"] for x in sent], line(mid)]
    # one another tab may still be counting down is left to it, and taken only once well past its end
    plant(5000)
    out["theirs"] = [len(sent), pg.locator(".qhold").count()]
    wait(16000)
    out["overdue"] = len(sent)

    # never reached, however often: *Not sent*, its two ways out
    load()
    clear()
    how["status"] = 0
    mid, row = press()
    pg.clock.run_for(5200)
    posted(1)
    wait(14000)
    out["never"] = [len(sent) > 2, len({x["op"] for x in sent}), line(mid), shown(mid)]

    b.close()
print(json.dumps(out))
"""
)


def test_an_answer_a_phone_cuts_off_or_never_sends_arrives_when_the_page_is_back(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", CUT, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["still"] is True
    assert got["hidden"][0] == 1 and got["hidden"][1].startswith("Sending")
    ops, said, line, stored = got["back"]
    assert ops == 1 and said == [["hidden"], ["hidden", "return"]] and line.startswith("You answered") and stored == []
    assert got["cut"][0].startswith("Sending") and got["cut"][1] == [""]
    assert got["cut_back"][:2] == [1, ["timer", "return"]] and got["cut_back"][2].startswith("You answered")
    assert got["kept"] == [0, [True]] and got["undone"] == []
    assert got["gone"][:3] == [1, [["return"]], [True]] and got["gone"][3].startswith("You answered")
    assert got["theirs"] == [0, 0] and got["overdue"] == 1
    assert got["never"][:2] == [True, 1] and "did not reach shiftlead" in got["never"][2]
    assert got["never"][3] == [1, 1, False]


# what a send not heard goes through afterwards: locked again, its card not drawn, its item gone
AFTER = (
    CUT[: CUT.index("    # the screen locked inside")]
    + r"""
    # one the home says it is writing, the phone locked meanwhile: asked after again on the return
    load()
    clear()
    how.update(status=0, ops={"state": "running"})
    mid, row = press()
    pg.clock.run_for(5200)
    posted(1)
    wait(3000)
    out["writing"] = line(mid)
    pg.evaluate(hide, "hidden")
    wait(3000)
    pg.evaluate(hide, "visible")
    how["ops"] = {"state": "failed", "error": "the disk gave out"}
    wait(3000)
    out["written"] = [line(mid), shown(mid)]

    # locked again with the second send still out, which is heard to fail after the return: the ten seconds start over
    load()
    clear()
    how["status"] = 0
    mid, row = press()
    pg.evaluate(hide, "hidden")
    posted(1)
    wait(2000)
    how["hang"] = True
    pg.evaluate(hide, "visible")
    wait(1000)
    posted(2)
    pg.evaluate(hide, "hidden")
    wait(20000)
    pg.evaluate(hide, "visible")
    how["status"] = 200
    hung.pop().abort()
    wait(4000)
    out["twice"] = [len(sent), line(mid)]

    # a kept answer whose card is not drawn at the load, as one past the Queue's cut, is sent once it is
    load()
    clear()
    mid, row = first()
    pg.evaluate("(m) => { const r = document.querySelector(`.qcard .mailrow[data-msg='${m}']`);"
                " const at = r.parentElement; r.remove(); window.draw = () => at.append(r);"
                " localStorage.setItem('ao.unsent', JSON.stringify({stub: {id: 'stub', key: m, words: 'Yes',"
                " said: 'x', url: '/api/person/reply', body: {reply_to: m, answer: 0, op: 'stub'}, sig: '',"
                " at: Date.now()}})); return AO.answersResume(); }", mid)
    wait(2000)
    out["stub"] = [len(sent)]
    pg.evaluate("draw()")
    wait(3000)
    out["stub"] += [len(sent), line(mid)]

    # given up on where its item has left the page: said in a toast, and the page read again
    load()
    clear()
    how["status"] = 0
    mid, row = press()
    pg.evaluate("() => { window.toasts = []; window.reads = 0; AO.toast = (m) => window.toasts.push(m);"
                " AO.refreshInboxPage = () => { window.reads += 1; }; }")
    pg.clock.run_for(5200)
    posted(1)
    row.evaluate("(r) => r.remove()")
    wait(14000)
    out["off"] = [pg.evaluate("window.toasts"), pg.evaluate("window.reads")]
    b.close()
print(json.dumps(out))
"""
)


def test_a_cut_off_answer_is_followed_through_a_second_lock_and_an_undrawn_card(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", AFTER, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert "Being written" in got["writing"]
    assert "The disk gave out" in got["written"][0] and got["written"][1][:2] == [1, 1]
    assert got["twice"][0] == 3 and got["twice"][1].startswith("You answered")
    assert got["stub"][:2] == [0, 1] and got["stub"][2].startswith("You answered")
    assert len(got["off"][0]) == 1 and "did not reach shiftlead" in got["off"][0][0] and got["off"][1] == 1


def test_the_log_says_what_sent_an_answer_and_every_send_before(monkeypatch):
    said: list[str] = []
    monkeypatch.setattr("shiftlead.ui.app.log.info", lambda line, *args: said.append(line % args))
    _log_sends({"op": "a1", "sends": [["hidden", 12300], ["return", 0], "not a send"]})
    _log_sends({"op": "a2"})  # a press that was never held says nothing
    assert said == ["answer a1 arrived; sent by hidden 12.3 s ago, return 0.0 s ago"]
