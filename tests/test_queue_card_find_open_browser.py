"""TD-3761, §4.5 screen 12 *Filters*: *The line opens the match*. A card's *Matches* line is a link to its page, which
opens the fold holding the match, scrolls to it and highlights the words, in every place the find reads."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from test_queue_card_find_drawn import (  # noqa: F401  (the fixture: a word of its own in every field)
    BOARD,
    ITEMS,
    SYNOPSIS,
    served,
)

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
  // the marks a person can see: text in a shut fold reports a rectangle too
  const seen = ranges.filter((r) => r.startContainer.parentElement.checkVisibility());
  return { texts: ranges.map((r) => r.toString().toLowerCase()), open,
    connected: ranges.every((r) => r.startContainer.isConnected && r.toString().length > 0),
    shown: seen.length > 0,
    inview: seen.some((r) => { const b = r.getBoundingClientRect();
      return b.height > 0 && b.top >= 0 && b.bottom <= innerHeight; }) };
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
                pg.fill("#qfindbox", "8444")  # in a closed fold, which the link opens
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


# a paragraph taller than a phone's window, the typed word at its end
TALL = "filler words " * 300

TALL_SCRIPT = (
    SCRIPT.split("with sync_playwright() as p:")[0]
    + r"""
# where the typed word stands, and how tall its paragraph is, read without the highlights
WHERE = '''(word) => {
  const walk = document.createTreeWalker(document.querySelector('#cardlists'), NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const n = walk.currentNode, at = n.nodeValue.indexOf(word);
    if (at < 0 || !n.parentElement.getClientRects().length) continue;
    const r = document.createRange(); r.setStart(n, at); r.setEnd(n, at + word.length);
    const b = r.getBoundingClientRect();
    return { top: b.top, bottom: b.bottom, window: innerHeight,
      paragraph: n.parentElement.getBoundingClientRect().height };
  }
}'''
NONE = "Object.defineProperty(CSS, 'highlights', { value: undefined });"
with sync_playwright() as p:
    b = p.chromium.launch()
    for place, word in words.items():
        for name, script in (("marked", None), ("unmarked", NONE)):
            pg = page(b, 390, 800, script=script)
            open_line(pg, word)
            out["places"][place + " " + name] = pg.evaluate(WHERE, word)
            pg.context.close()
    b.close()
print(json.dumps(out))
"""
)


@pytest.fixture
def tall_text(monkeypatch):
    monkeypatch.setitem(ITEMS[0], "text", f"Should wq1x change?\n\n{TALL}wtallend1x")  # its context
    monkeypatch.setitem(ITEMS[3], "text", f"A plain wq4x note.\n\n{TALL}wtallnote1x")  # a note


def test_a_match_at_the_end_of_a_tall_paragraph_is_on_a_phones_screen(tall_text, served, browser_python):  # noqa: F811
    words = {"context": "wtallend1x", "notes": "wtallnote1x"}
    args = [browser_python, "-c", TALL_SCRIPT, served, json.dumps(words), ""]
    p = subprocess.run(args, capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    places = json.loads(p.stdout)["places"]
    assert len(places) == 4
    for name, got in places.items():
        assert got["paragraph"] > got["window"], (name, got)
        assert got["top"] >= 0 and got["bottom"] <= got["window"], (name, got)


LATER_SCRIPT = (
    SCRIPT.split("with sync_playwright() as p:")[0]
    + r"""
# the highlighted words that are drawn, under `sel`
DRAWN = '''(sel) => [...(CSS.highlights.get('cardfind') || [])].filter((r) =>
  r.startContainer.parentElement.closest(sel) && r.startContainer.parentElement.checkVisibility()).length'''
with sync_playwright() as p:
    b = p.chromium.launch()
    # a fold the find left shut is marked when the person opens it: card 13's open rows and its *n done* fold
    pg = page(b)
    pg.goto(url + "/card/samscrape%23TD-40013?find=td-", wait_until="load")
    pg.wait_for_timeout(500)
    fold = pg.locator("#cardlists details.qfold")
    got = [fold.get_attribute("open"), pg.evaluate(DRAWN, "details.qfold")]
    fold.locator("> summary").click()
    reread(pg)
    out["fold"] = got + [pg.evaluate(DRAWN, "details.qfold"), pg.locator("#qbar .qbarw").inner_text(), pg.errors]
    pg.context.close()

    # a synopsis past its first section: the button, the marks past the first section, and the bar after each step
    for name, find in (("first", "plain"), ("rest", "wsynrest1x")):
        pg = page(b, 390, 800)
        pg.goto(url + "/card/samscrape%23TD-40001?find=" + find + "&in=synopsis", wait_until="load")
        pg.wait_for_timeout(500)
        button = pg.locator("#cardlists .qsynmore")
        read = lambda: [button.inner_text(), pg.evaluate(DRAWN, ".qsynrest")]
        steps = [read()]
        for step in (lambda: reread(pg), button.click, lambda: reread(pg)):
            step()
            steps.append(read())
        out[name] = [steps, pg.locator("#qbar .qbarw").inner_text(), pg.errors]
        pg.context.close()
    b.close()
print(json.dumps(out))
"""
)


@pytest.fixture
def two_sections(served, monkeypatch):  # noqa: F811
    from shiftlead.ui import cardpage

    two = SYNOPSIS + "\n## A second head\n\nMore plain wsynrest1x words.\n"
    monkeypatch.setattr(cardpage, "_show", lambda *a: two)
    return served


def test_marks_wait_in_folds_and_sections_the_find_left_shut(two_sections, browser_python):
    args = [browser_python, "-c", LATER_SCRIPT, two_sections, "{}", ""]
    p = subprocess.run(args, capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    was_open, hidden, shown, bar, errors = got["fold"]
    assert was_open is None and hidden == 0 and shown > 0, got["fold"]
    assert (bar, errors) == ("· up to date", [])
    # a match in the first section leaves the rest shut, until the person asks for it
    shut, open_ = ["Show the rest", 0], ["Show less", 1]
    assert got["first"] == [[shut, shut, open_, open_], "· up to date", []]
    # one past it is shown by the find, and stays shut once the person shuts it
    assert got["rest"] == [[open_, open_, shut, shut], "· up to date", []]


QUALIFIED_SCRIPT = (
    SCRIPT.split("with sync_playwright() as p:")[0]
    + r"""
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = page(b)
    open_line(pg, words["pr"])
    out["places"]["pr"] = dict(pg.evaluate(STATE), errors=pg.errors)
    # a card draws an entry's id, so no line leads here: the address alone. And `#844` is not found in `#8444`
    card = pg.url.split("?")[0]
    for name, find in (("entry", words["entry"]), ("short", "#844")):
        pg.goto(card + "?find=" + quote(find) + "&in=entry%3ATD-40115", wait_until="load")
        pg.wait_for_timeout(500)
        out["places"][name] = dict(pg.evaluate(STATE), errors=pg.errors)
    pg.context.close()
    b.close()
print(json.dumps(out))
"""
)


def test_a_qualified_id_word_opens_the_match_the_page_draws_bare(full_notes, served, browser_python):  # noqa: F811
    words = {"pr": "samscrape#8444", "entry": "samscrape#td-40115"}
    args = [browser_python, "-c", QUALIFIED_SCRIPT, served, json.dumps(words), ""]
    p = subprocess.run(args, capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    for name, bare in (("pr", "#8444"), ("entry", "td-40115")):
        one = got["places"][name]
        assert bare in one["texts"] and one["open"] and one["inview"], (name, one)
        assert one["errors"] == [], (name, one)
    assert got["places"]["short"]["texts"] == [], got["places"]["short"]
