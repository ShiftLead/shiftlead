"""TD-3495, design §4.5 screen 12 *The ticket card's page*, §4.5a *Card page* (*each kept as left*), in a browser on the
seeded home: what the person opened or shut on a card's page is no change to a re-read, so an unchanged one leaves the
panel's node, and a selection in it, alone; a changed one swaps it and puts the folds back; and a fold the address
opened stays shut once the person shuts it.

The panel's *full notes* fold, its synopsis and the *n done* fold are put into the server's answers, which the seeded
home draws none of; the notes fold is the page's own."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_help_tip_browser import served_context  # noqa: F401 — the fixture, a card page with an *About the question*

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, out, words = sys.argv[1], {}, {"v": "NOTES ONE"}
PANEL = '<section class="qpsec qaboutp"'
DONE = ('<section class="qpsec"><details class="qfold qpbox" data-fold="t:done:all"><summary class="qfoldsum">1 done'
        '</summary><div class="qrow" id="TD-999" data-qid="samscrape#TD-999">a done row</div></details></section>')
SYN = ('<div class="qsyn"><div class="qsynsec"><h4>One</h4><div class="md">first</div></div><div class="qsynsec '
       'qsynrest"><h4>Two</h4><div class="md">second</div></div></div>'
       '<button type="button" class="btn sm ghost qsynmore" aria-expanded="false">Show the rest</button>')


def served(route):
    got = route.fetch(headers={k: v for k, v in route.request.headers.items() if k != "if-none-match"})
    body = got.text()
    i = body.find(PANEL)
    if i >= 0:
        j = body.index('<div class="qpbox">', i) + len('<div class="qpbox">')
        notes = ('<details class="fold infull" data-fold="full:t"><summary>The reviewer’s full notes</summary>'
                 '<div class="body md">' + words["v"] + '</div></details>')
        body = body[:i] + DONE + body[i:j] + SYN + notes + body[j:]
    route.fulfill(response=got, body=body)


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 390, "height": 844}).new_page()
    pg.route("**/card/**", served)
    pg.clock.install()

    def reread():
        pg.hover("#cardback")  # the pointer off the card lets the page patch it
        pg.wait_for_timeout(100)
        with pg.expect_response(lambda r: "/card/" in r.url and "part=1" in r.url, timeout=20000):
            pg.evaluate("AO.refreshInboxPage()")
        pg.wait_for_timeout(300)

    def state():
        return pg.evaluate('''() => { const box = document.querySelector('.qaboutp .qpbox');
          const more = box.querySelector('.qsynmore');
          return { kept: box.__kept === 1, notes: box.querySelector('details.infull').open,
            words: box.querySelector('details.infull .body').textContent, more: more.textContent,
            expanded: more.getAttribute('aria-expanded'), selected: getSelection().toString() }; }''')

    pg.goto(url + "/card/samscrape%23TD-1010?row=TD-999", wait_until="networkidle")
    done = "() => document.querySelector('details[data-fold=\"t:done:all\"]').open"
    out["ringed"] = pg.evaluate(done)
    pg.click('details[data-fold="t:done:all"] > summary')
    pg.click(".qaboutp .qsynmore")
    pg.click(".qaboutp details.infull > summary")
    note = "() => document.querySelector('.qnotesp details.qread').open"
    out["note_words"] = pg.inner_text(".qnotesp details.qread > summary")
    pg.click(".qnotesp details.qread > summary")
    pg.wait_for_timeout(300)  # shutting it is a re-read's cue
    out["note_shut"] = pg.evaluate(note)
    pg.evaluate('''() => { const box = document.querySelector('.qaboutp .qpbox'); box.__kept = 1;
      const g = document.createRange(); g.selectNodeContents(box.querySelector('details.infull .body'));
      const s = getSelection(); s.removeAllRanges(); s.addRange(g); }''')
    reread()
    out["unchanged"], out["done_unchanged"], out["note_unchanged"] = state(), pg.evaluate(done), pg.evaluate(note)
    words["v"] = "NOTES TWO"
    reread()
    out["changed"], out["done_changed"], out["note_changed"] = state(), pg.evaluate(done), pg.evaluate(note)
    b.close()
print(json.dumps(out))
"""


def test_what_the_person_opened_or_shut_is_kept_through_a_reread(served_context, browser_python):  # noqa: F811
    p = subprocess.run([browser_python, "-c", SCRIPT, served_context], capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["note_words"].startswith("1 note"), got  # the page's own notes fold, nothing put into it
    assert got["ringed"] is True, got  # the address's row, in the *n done* fold, is opened to at load
    assert got["unchanged"] == {
        "kept": True,
        "notes": True,
        "words": "NOTES ONE",
        "more": "Show less",
        "expanded": "true",
        "selected": "NOTES ONE",
    }, got
    changed = got["changed"]
    assert (changed["kept"], changed["words"]) == (False, "NOTES TWO"), got
    assert (changed["notes"], changed["more"], changed["expanded"]) == (True, "Show less", "true"), got
    assert got["done_unchanged"] is False and got["done_changed"] is False, got
    assert [got[k] for k in ("note_shut", "note_unchanged", "note_changed")] == [False, False, False], got
