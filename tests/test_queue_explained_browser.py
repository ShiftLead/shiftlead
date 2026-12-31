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
    ctx.route_web_socket("**/events*", lambda ws: socks.append(ws))  # the page's stream, held here: a `rows` event makes it re-read
    errs = []

    def load():
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url + "/queue", wait_until="load")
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

    def put(words):
        entry["explained"] = {"words": words, "pr": None}
        return {}

    app.add_api_route("/test/arrive", lambda: put(WORDS))
    app.add_api_route("/test/leave", lambda: put(None))
    app.router.routes[:0] = [app.router.routes.pop(), app.router.routes.pop()]  # ahead of any catch-all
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
    assert got["errors"] == []
