"""TD-4342, design §4.5 *Page loads* (*A ticket sends what it shows*), in a browser on the seeded home: nothing inside
a ticket's or a step line's row is hidden by the sheet but the ⋯'s own controls; a ⋯'s names are built on its first
open, by a press, `Enter` or an arrow, and each presses its control; Undo opens its box with the words again; and a
step line's refused **Done** is drawn under it, after a load as before it."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from test_queue_grouped_steps_browser import served  # noqa: F401 — the seeded home, served

pytestmark = pytest.mark.integration

SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

url, shots, out = sys.argv[1], sys.argv[2], {}
# every element inside a ticket's or a line's row that the sheet hides, but the ⋯'s controls (`data-px`), what a closed
# menu holds and what the server sends `hidden` or empty for the script to fill
HIDDEN = '''() => [...document.querySelectorAll(".qcard .qmail .mailrow *")].filter((x) =>
  getComputedStyle(x).display === "none" && x.childNodes.length
  && !x.closest("[data-px], .menu, [hidden]") && !x.querySelector("[data-px]")
).map((x) => x.tagName + "." + x.className)'''
NAMES = '''(s) => [...s.parentElement.querySelectorAll('.menu [role="menuitem"]')].map((x) => x.textContent.trim())'''
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    ctx.route_web_socket("**/events*", lambda ws: None)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    pg.route("**/api/person/board", lambda r: r.fulfill(
        status=400, content_type="application/json", body=json.dumps({"detail": "the tree is locked"})))
    pg.route("**/api/person/mail**", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))

    def load(path="/queue"):
        pg.goto("about:blank")
        pg.goto(url + path, wait_until="load")

    load()
    pg.wait_for_selector(".qsteps .qstep", state="attached")
    out["hidden"] = pg.evaluate(HIDDEN)
    out["rows"] = pg.locator(".qcard .qmail .mailrow").count()
    out["sent_proxies"] = pg.locator(".qproxy").count()
    # a ticket's mark whose one question keeps controls in the ⋯
    pg.evaluate('''() => { const d = [...document.querySelectorAll(".qcard.tkt > .qhead .qright > details.qdots")]
      .find((d) => d.closest(".qcard").querySelector('.qask:not(.boxed) [data-pxl="Answer in your own words…"]')
        && d.getBoundingClientRect().height > 0);
      d.querySelector("summary").id = "probe"; d.closest(".qcard").id = "probecard"; }''')
    mark = pg.locator("#probe")
    out["label"] = mark.get_attribute("aria-label")
    mark.click()
    out["press"] = pg.evaluate(NAMES, mark.element_handle())
    pg.keyboard.press("Escape")
    for key in ("Enter", "ArrowDown"):
        load()
        pg.evaluate('''(label) => { const s = [...document.querySelectorAll("summary.qdotsbtn")]
          .find((s) => s.getAttribute("aria-label") === label && s.getBoundingClientRect().height > 0);
          s.id = "probe"; s.closest(".qcard").id = "probecard"; }''', out["label"])
        mark = pg.locator("#probe")
        mark.focus()
        pg.keyboard.press(key)
        out[key] = pg.evaluate(NAMES, mark.element_handle())
    # a name presses the row's control: the box opens, the words are sent and Undo brings them back
    pg.keyboard.press("Escape")
    mark.click()
    pg.click("#probecard .qproxy >> text=Answer in your own words…")
    pg.wait_for_selector("#probecard .qsay textarea")
    pg.fill("#probecard .qsay textarea", "my own words")
    pg.click("#probecard .qsay button[type=submit]")
    pg.locator("#probecard button:has-text('Undo')").click()
    pg.wait_for_selector("#probecard .qsay textarea")
    out["undone"] = pg.input_value("#probecard .qsay textarea")

    # a step line's refused Done, before and after a load
    load()
    line = pg.locator(".qsteps .qstep").first
    item = line.get_attribute("data-item")
    out["line_buttons"] = line.locator("button:visible").all_inner_texts()
    line.locator("[data-board-act=done]").click()
    pg.locator(f'.qstep[data-item="{item}"] [data-answer-retry]').wait_for(timeout=15000)
    said = pg.locator(f'.qstep[data-item="{item}"]')
    out["err"] = said.inner_text()
    if shots:
        pg.locator(".qsteps").screenshot(path=shots + "/steps.png")
    load()
    pg.locator(f'.qstep[data-item="{item}"] [data-answer-retry]').wait_for(timeout=15000)
    out["err_again"] = said.inner_text()
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


def test_the_queue_sends_only_what_its_tickets_show(served, browser_python):  # noqa: F811
    args = [browser_python, "-c", SCRIPT, served, os.environ.get("SENDS_SHOTS", "")]
    p = subprocess.run(args, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["rows"] > 3 and got["hidden"] == [] and got["sent_proxies"] == 0, got["hidden"]
    names = got["press"]
    assert "Answer in your own words…" in names and got["Enter"] == names and got["ArrowDown"] == names
    # the mark names what the menu lists (a second card **Open** beside an item's own is filed apart)
    assert set(got["label"].removeprefix("more: ").split(", ")) == set(names)
    assert got["undone"] == "my own words"
    assert got["line_buttons"] == ["Done"]
    assert all("Not sent: Done. The tree is locked." in got[k] for k in ("err", "err_again")), got["err"]
    assert got["errors"] == []
