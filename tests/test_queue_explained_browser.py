"""TD-4168, design §4.9i *The card* (§4.5 *The page holds still*), in a browser: words that arrive under a drawn card
change nothing but the quiet line until **Show them** or the next load, and an open box is kept."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import _serve
from test_moved_needs import _moved, _q
from test_queue_explained import ANSWERS, WORDS
from test_ui_page_bytes import _app

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    socks, rev = [], [1000]
    ctx.route_web_socket("**/events*", lambda ws: socks.append(ws))
    errs = []

    def load(path="/queue"):
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url + path, wait_until="load")
        pg.wait_for_selector(".qcard .qxwait")
        return pg

    def seen(pg):
        card = pg.locator(".qcard", has=pg.locator(".sentence", has_text="Do it?")).first
        return {"words": card.locator(".qxp").count(), "line": card.locator(".qxwait").all_inner_texts(),
                "sentence": card.locator(".sentence").first.inner_text(),
                "buttons": card.locator(".qabar .btn:visible").all_inner_texts()}

    def moved(pg):
        for _ in range(2):  # the first says what the page drew from, the second moves it
            rev[0] += 1
            for ws in socks:
                try:
                    ws.send(json.dumps({"event": "rows", "rev": rev[0]}))
                except Exception:
                    pass  # a closed page's socket
            pg.wait_for_timeout(200)
        pg.wait_for_timeout(15000)  # the read gate spaces its reads

    pg = load()
    out["before"] = seen(pg)
    pg.request.get(url + "/test/arrive")
    moved(pg)
    out["arrived"] = seen(pg)
    pg.click("[data-xshow]")
    out["shown"] = seen(pg)
    pg.close()
    pg = ctx.new_page()
    pg.goto(url + "/queue", wait_until="load")
    pg.wait_for_selector(".qcard .qxp")
    out["next_load"] = seen(pg)
    pg.close()

    # an open box keeps the card, whatever arrives
    ctx.request.get(url + "/test/leave")
    pg = load()
    pg.click(".qcard .qabar button:has-text('Something else…')")
    pg.fill(".qcard .qsay textarea", "half a thought")
    pg.request.get(url + "/test/arrive")
    moved(pg)
    out["boxed"] = {"text": pg.input_value(".qcard .qsay textarea"), "words": pg.locator(".qcard .qxp").count()}
    pg.close()

    # a box opened once **Show them** stands: the press keeps it and says, once, why nothing is drawn
    ctx.request.get(url + "/test/leave")
    pg = load()
    pg.request.get(url + "/test/arrive")
    moved(pg)
    pg.click(".qcard .qabar button:has-text('Something else…')")
    pg.fill(".qcard .qsay textarea", "half a thought")
    for _ in range(2):
        pg.click("[data-xshow]")
    out["offered"] = {"text": pg.input_value(".qcard .qsay textarea"), "words": pg.locator(".qcard .qxp").count(),
                      "why": [t.strip() for t in pg.locator(".qcard .qxboxed").all_inner_texts()]}
    pg.close()

    # the card's page: its panel waits with the row, and Show them draws both
    def panel(pg):
        return {"open": pg.locator(".qaboutp .qpctx:visible").all_inner_texts(),
                "how": pg.locator(".qaboutp details.qhow").count()}

    ctx.request.get(url + "/test/leave")
    pg = load("/card/m%23TD-001")
    out["page_before"] = {**seen(pg), **panel(pg)}
    pg.request.get(url + "/test/arrive")
    moved(pg)
    out["page_arrived"] = {**seen(pg), **panel(pg)}
    pg.click("[data-xshow]")
    out["page_shown"] = {**seen(pg), **panel(pg)}
    out["pressed"] = []  # *How it got here* opens its fold at every press, the address already naming it too
    for _ in range(2):
        pg.click("a.qxhow")
        pg.wait_for_timeout(300)
        out["pressed"].append(pg.eval_on_selector("details.qhow", "d => d.open"))
        pg.click("details.qhow > summary")
    pg.close()

    # other answers under the same Ask are another question: nothing of the old one waits to be shown
    for path in ("/queue", "/card/m%23TD-001"):
        ctx.request.get(url + "/test/leave")
        pg = load(path)
        pg.request.get(url + "/test/reword")
        moved(pg)
        out["reworded" + ("" if path == "/queue" else "_page")] = seen(pg)
        pg.close()
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    _root, reading = _moved(tmp_path, _q(1, "nothing reads the notes", body=ANSWERS))
    (entry,) = reading["ledger"]["entries"]
    entry["explained"] = {"words": None, "pr": None}
    app = _app(tmp_path, monkeypatch, home=lambda root: ({root: reading}, [], {}))
    asked = dict(entry)
    other = _moved(tmp_path / "r", _q(1, "nothing reads the notes", body=ANSWERS.replace("Hold —", "Park —")))[1]
    (reworded,) = other["ledger"]["entries"]

    def put(words, now=asked):
        entry.clear()
        entry.update(now, explained={"words": words, "pr": None})
        return {}

    app.add_api_route("/test/arrive", lambda: put(WORDS))
    app.add_api_route("/test/leave", lambda: put(None))
    app.add_api_route("/test/reword", lambda: put(WORDS, reworded))
    app.router.routes[:0] = [app.router.routes.pop() for _ in range(3)]  # ahead of any catch-all
    yield from _serve(app)


def test_words_that_arrive_wait_for_show_them_and_an_open_box_is_kept(served, browser_python):
    p = subprocess.run([browser_python, "-c", SCRIPT, served], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    before, arrived, shown = got["before"], got["arrived"], got["shown"]
    assert before["words"] == 0 and before["line"] == ["A session is putting this in plainer words."]
    # nothing but the quiet line changes
    assert arrived == {**before, "line": arrived["line"]}
    assert arrived["line"][0].startswith("Plainer words are ready") and "Show them" in arrived["line"][0]
    assert shown["words"] == 1 and shown["line"] == []
    assert got["next_load"]["words"] == 1 and got["next_load"]["line"] == []
    assert got["boxed"] == {"text": "half a thought", "words": 0}
    assert got["offered"] == {**got["boxed"], "why": ["Send or close what you are writing first."]}
    assert got["pressed"] == [True, True]
    page = got["page_before"]
    assert page["words"] == 0 and page["how"] == 0 and page["open"] == ["Context: The quokka rounds."]
    assert got["page_arrived"] == {**page, "line": got["page_arrived"]["line"]}
    assert got["page_arrived"]["line"][0].startswith("Plainer words are ready")
    assert got["page_shown"]["words"] == 1 and got["page_shown"]["how"] == 1 and got["page_shown"]["open"] == []
    for drawn in (got["reworded"], got["reworded_page"]):
        assert any("Park" in b for b in drawn["buttons"]) and drawn["line"] == []
    assert got["errors"] == []
