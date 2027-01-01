"""A card the server kept carries its ages as it was drawn then: the page writes them as the Queue opens and after a
re-read puts the card in (design §4.5 screen 12 *The Queue's own time* item 5, TD-4846). Run in a browser on the seeded
home, with the one-second tick held back, so only the page's own calls can have written them."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_ui_reread_browser import INIT, served  # noqa: F401 — the seeded home's UI on a port of its own

pytestmark = pytest.mark.integration

RUN = r"""
import datetime, json, re, sys
from playwright.sync_api import sync_playwright
url, INIT = sys.argv[1], sys.stdin.read()
OLD = "77h 7m"
# an age on a card as an old drawing of it would carry one: a stamp from now, words from long ago
AGE = '<span class="age" data-since="' + "%s" + '">' + OLD + "</span>"
NOW = datetime.datetime.now(datetime.UTC).isoformat()
# no one-second tick: what is written was written by the page's open or a re-read's draw
HELD = ("(() => { const every = window.setInterval;"
        " window.setInterval = (f, ms, ...a) => ms >= 1000 ? 0 : every(f, ms, ...a); })();")
AGES = "() => [...document.querySelectorAll('#queuelists .qcard .age[data-since]')].map((e) => e.textContent)"

def stale(route):
    got = route.fetch()
    body, n = re.subn(r'<[a-z]+ [^<>]*class="[^"]*\bqhead\b[^"]*"[^<>]*>', lambda m: m[0] + AGE % NOW, got.text())
    assert n
    route.fulfill(response=got, body=body)

out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    ctx.add_init_script(INIT)
    ctx.add_init_script(HELD)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route(url + "/queue", stale)
    pg.goto(url + "/queue", wait_until="load")
    out["opened"] = pg.evaluate(AGES)
    pg.unroute(url + "/queue")
    pg.evaluate("T.ready('/queue?part=1')")
    # the home's next answer: one card with a word changed, so it is put in, and its ages those of an old drawing
    out["card"] = pg.evaluate('''(age) => {
      const id = [...document.querySelectorAll("#queuelists .qgroup .qcard[data-card]")]
        .find((c) => c.querySelector(".qhead")).dataset.card;
      T.put((d) => {
        const head = T.card(id, d).querySelector(".qhead");
        head.insertAdjacentHTML("beforeend", age + "<b>changed at the home</b>");
      });
      return id;
    }''', AGE % NOW)
    pg.evaluate("T.read()")
    out["put_in"] = pg.evaluate("(id) => T.card(id).textContent.includes('changed at the home')", out["card"])
    out["reread"] = pg.evaluate(AGES)
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


def test_the_ages_are_right_as_the_page_opens_and_after_a_re_read(served, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", RUN, served], input=INIT, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert not got["errors"] and got["put_in"], got
    for when in ("opened", "reread"):
        assert got[when] and "77h 7m" not in got[when], (when, got[when])
