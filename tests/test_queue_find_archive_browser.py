"""TD-3605, design §4.4 *A typed `TD` id reaches no further*: a bare `TD-n` typed in the find box, then Enter, is asked
of the server for the archive's line though another repo holds that number under its own short name, unless that repo is
picked."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_queue_card_find_browser import served  # noqa: F401 -- the fixture

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, out = sys.argv[1], {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, query in (("unpicked", ""), ("picked", "?team=samscrape")):
        pg = b.new_page()
        pg.route_web_socket("**/events*", lambda ws: None)
        asks = []
        pg.on("request", lambda r: asks.append(r.url) if "part=1" in r.url and "find=TD-7777" in r.url else None)
        pg.goto(url + "/queue" + query, wait_until="load")
        # the find box's first keystroke reads the rest of Up next, which redraws cards: read it before the card is set
        with pg.expect_response(lambda r: "open=up_next" in r.url, timeout=30000):
            pg.fill("#qfindbox", "x")
        pg.wait_for_timeout(1000)
        pg.fill("#qfindbox", "")
        pg.wait_for_timeout(500)
        # a card of a repo with a short name of its own holds number 7777
        pg.evaluate('''() => {
          document.body.dataset.prefixes = JSON.stringify({ samscrape: ["SL", "TD"] });
          document.querySelector(".qgroup .qcard:not(.qstand)").dataset.ids = "samscrape#SL-7777";
        }''')
        pg.fill("#qfindbox", "TD-7777")
        pg.press("#qfindbox", "Enter")
        if name == "unpicked":
            pg.wait_for_selector("#qfindmiss:not([hidden])", timeout=15000)
        else:
            pg.wait_for_timeout(3000)
        note = pg.locator("#qfindmiss:not([hidden])")
        out[name] = {"asked": bool(asks), "note": note.inner_text() if note.count() else ""}
        pg.close()
    b.close()
print(json.dumps(out))
"""


def test_enter_asks_the_archive_beside_another_repos_number(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", SCRIPT, served], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["unpicked"]["asked"] and "TD-7777 is on no open card" in got["unpicked"]["note"], got
    assert got["picked"] == {"asked": False, "note": ""}, got
