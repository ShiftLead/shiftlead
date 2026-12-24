"""TD-3761, §4.5 screen 12 *Filters*: *The line opens the match*. A card's *Matches* line is a link to its page, which
opens the fold holding the match, scrolls to it and highlights the words, in every place the find reads."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from test_queue_card_find_drawn import BOARD, served  # noqa: F401  (the fixture: a word of its own in every field)

pytestmark = pytest.mark.integration

# one word for each place `ui/cardfind.py` names, by the card that holds it
WORDS = {
    "asked": "wfrom3x",
    "others": "wn6x",
    "synopsis": "wsynbody1x",
    "context": "wc1x",
    "notes": "wq5x",
    "entry:TD-40118": "wst2x",
    "entry:TD-40115": "8444",  # in the *n done* fold, closed
    "full": "wfull1x",  # in *The reviewer's full notes*, closed
}

SCRIPT = r"""
import json, sys
from urllib.parse import quote
from playwright.sync_api import sync_playwright

url, words, shots = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
out = {"places": {}}
LINE = ".qgroup .qcard:not(.qoff) .qmatch:not([hidden]) a[data-cardhref]"
# the highlighted text, where the first mark stands, and what holds it
STATE = '''() => {
  const h = window.CSS && CSS.highlights && CSS.highlights.get('cardfind');
  const ranges = h ? [...h] : [];
  const open = [...document.querySelectorAll('#cardlists details[data-findopen]')].map((d) => d.className);
  if (!ranges.length) return { texts: [], open, y: window.scrollY };
  const scoped = ranges.map((r) => r.startContainer.parentElement);
  return { texts: ranges.map((r) => r.toString().toLowerCase()), open,
    connected: ranges.every((r) => r.startContainer.isConnected && r.toString().length > 0),
    shown: scoped.every((e) => e.getClientRects().length > 0),
    inview: scoped.some((e) => { const b = e.getBoundingClientRect();
      return b.top >= 0 && b.bottom <= innerHeight; }) };
}'''


def page(b, width=1200, height=700, scheme="light", script=None):
    ctx = b.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
    ctx.route_web_socket("**/events*", lambda ws: None)
    if script:
        ctx.add_init_script(script)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    return pg


def open_line(pg, word):
    pg.goto(url + "/queue", wait_until="load")
    pg.fill("#qfindbox", word)
    pg.wait_for_selector(LINE, state="attached")
    link = pg.locator(LINE).first
    line = [link.inner_text(), link.get_attribute("href")]
    link.click()
    pg.wait_for_selector("#cardpage .qcard")
    pg.wait_for_timeout(300)
    return line


def reread(pg):
    with pg.expect_response("**/card/*part=1*"):
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_timeout(300)


with sync_playwright() as p:
    b = p.chromium.launch()
    for place, word in words.items():
        pg = page(b)
        line = open_line(pg, word)
        got = {"line": line, "first": pg.evaluate(STATE), "address": pg.url}
        reread(pg)
        got["reread"] = pg.evaluate(STATE)
        got["bar"] = pg.locator("#qbar .qbarw").inner_text()
        got["errors"] = pg.errors
        out["places"][place] = got
        pg.context.close()

    # a fold the person shuts stays shut over a re-read; ‹ Queue comes back with the find in its box
    pg = page(b)
    open_line(pg, "8444")
    pg.locator("#cardlists details[data-findopen] > summary").click()
    reread(pg)
    reread(pg)
    out["shut"] = pg.locator("#cardlists details.qfold[open]").count()
    pg.locator("#cardback").click()
    pg.wait_for_selector("#qfindbox")
    out["back"] = [pg.url.split(url)[1], pg.input_value("#qfindbox")]
    pg.context.close()

    # an unknown `in=` takes the first match; words no longer on the page leave it at its top
    pg = page(b)
    href = None
    open_line(pg, "wc1x")
    card = pg.url.split("?")[0]
    for name, query in (("unknown", "find=wc1x&in=nowhere"), ("gone", "find=zzzgonezzz&in=notes"), ("none", "")):
        pg.goto(card + "?" + query, wait_until="load")
        pg.wait_for_timeout(500)
        out[name] = pg.evaluate(STATE)
    out["odd_errors"] = pg.errors
    pg.context.close()

    # a browser without CSS.highlights opens the fold and scrolls all the same
    pg = page(b, script="Object.defineProperty(CSS, 'highlights', { value: undefined });")
    open_line(pg, "8444")
    out["plain"] = {
        "open": pg.locator("#cardlists details.qfold[open]").count(),
        "inview": pg.evaluate("(() => { const b = document.querySelector('#cardlists details.qfold[open] .qstate')"
                              ".getBoundingClientRect(); return b.top >= 0 && b.bottom <= innerHeight; })()"),
        "errors": pg.errors,
    }
    pg.context.close()

    # a completed line's line is plain text
    pg = page(b)
    pg.goto(url + "/queue", wait_until="load")
    pg.fill("#qfindbox", "wdn1x")
    pg.wait_for_selector(".qdline .qmatch", state="attached")
    out["completed"] = [pg.locator(".qdline .qmatch").count(), pg.locator(".qdline .qmatch a").count()]
    pg.context.close()

    if shots:
        for width, height, name in ((1200, 800, "desk"), (390, 800, "phone")):
            for scheme in ("light", "dark"):
                pg = page(b, width, height, scheme)
                pg.goto(url + "/queue", wait_until="load")
                pg.fill("#qfindbox", "wq5x")
                pg.wait_for_selector(LINE, state="attached")
                pg.locator(LINE).first.scroll_into_view_if_needed()
                pg.screenshot(path=f"{shots}/queue-{name}-{scheme}.png")
                pg.locator(LINE).first.click()
                pg.wait_for_selector("#cardpage .qcard")
                pg.wait_for_timeout(500)
                pg.screenshot(path=f"{shots}/card-{name}-{scheme}.png")
                pg.context.close()
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def full_notes(monkeypatch):
    monkeypatch.setitem(BOARD, "detail", ["- **Context:** wctx1x", "  - **In full:** wfull1x the reviewer's notes"])
    monkeypatch.delitem(BOARD, "replies")  # a replied line is a note, whose every place is *the notes*


def test_the_matches_line_opens_the_match(full_notes, served, browser_python):  # noqa: F811
    args = [browser_python, "-c", SCRIPT, served, json.dumps(WORDS), os.environ.get("FIND_SHOTS", "")]
    p = subprocess.run(args, capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    for place, word in WORDS.items():
        one = got["places"][place]
        assert f"&in={place.replace(':', '%3A')}" in one["line"][1], (place, one)
        assert one["address"].endswith(one["line"][1]), place
        first = one["first"]
        assert word in first["texts"] or f"#{word}" in first["texts"], (place, first)
        assert first["connected"] and first["shown"] and first["inview"], (place, first)
        # a re-read after the highlight counts no change, and the marked words stand
        assert one["bar"] == "· up to date", (place, one["bar"])
        assert one["reread"] == first, (place, one["reread"])
        assert one["errors"] == [], (place, one["errors"])
    for place in ("notes", "entry:TD-40115", "full"):
        assert got["places"][place]["first"]["open"], (place, "a closed fold is opened")
    assert got["shut"] == 0
    assert got["back"][1] == "8444" and "find=8444" in got["back"][0]
    assert "wc1x" in got["unknown"]["texts"] and got["unknown"]["inview"]
    assert got["gone"]["texts"] == [] and got["gone"]["y"] == 0 and got["gone"]["open"] == []
    assert got["none"]["texts"] == []
    assert got["odd_errors"] == []
    assert got["plain"] == {"open": 1, "inview": True, "errors": []}
    assert got["completed"] == [1, 0]
