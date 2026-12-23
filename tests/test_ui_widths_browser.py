"""design §4.5 *Widths* (TD-3168): what a browser alone can tell of a Queue card's head on a phone. Which line an id
or a priority lands on is the layout's, and no reading of the stylesheet's words says it."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from test_ui_inbox import entry
from test_ui_queue import card, client, fake, queue, row

from shiftlead.ui import app as ui

STYLE = Path(ui.__file__).parent / "static" / "app.css"

# each card's boxes of its head's first line, and how far the page passes its window
READ = r"""
import json, sys
from playwright.sync_api import sync_playwright
JS = '''() => ({
  over: document.documentElement.scrollWidth - innerWidth,
  heads: Object.fromEntries([...document.querySelectorAll(".qcard > .qhead")].map((h) => {
    const of = (rs) => rs.length && {x: rs[0].left, r: Math.max(...rs.map((r) => r.right)), y: rs[0].top,
      b: rs[0].bottom, n: new Set(rs.map((r) => r.top)).size};
    const box = (e) => of([e.getBoundingClientRect()]);
    const words = (e) => { const g = document.createRange(); g.selectNodeContents(e);
      return of([...g.getClientRects()]); };
    const main = h.querySelector(".qmain"), at = {};
    at.pri = box(main.querySelector(":scope > .qpword"));
    at.block = box(h.parentElement.querySelector(":scope > .qblock"));
    const dots = main.querySelector(":scope > .qright > details.qdots"); if (dots) at.dots = box(dots);
    const tid = main.querySelector(":scope > .qid > .qtid"); if (tid) at.tid = words(tid);
    at.id = words(main.querySelector(":scope > .qid")); at.title = words(main.querySelector(":scope > .qtitle"));
    at.card = box(h);
    return [h.parentElement.dataset.card, at];
  })),
})'''
files, widths = json.loads(sys.argv[1]), json.loads(sys.argv[2])
out = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for f in files:
        for w in widths:
            c = b.new_context(viewport={"width": w, "height": 800}, has_touch=True, is_mobile=True)
            pg = c.new_page()
            pg.set_content(open(f, encoding="utf-8").read())
            out.append([f, w, pg.evaluate(JS)])
            c.close()
    b.close()
print(json.dumps(out))
"""


def _page(html: str, to: Path) -> str:
    """The page with its stylesheet in it and no script, so that it is read with no server behind it."""
    html = re.sub(r"<script\b.*?</script>", "", html, flags=re.S)
    html, n = re.subn(
        r'<link rel="stylesheet" href="[^"]*app\.css[^"]*">',
        lambda _: f"<style>{STYLE.read_text(encoding='utf-8')}</style>",
        html,
    )
    assert n == 1
    to.write_text(html, encoding="utf-8")
    return str(to)


def _several(names: list[str]) -> dict:
    """A Queue of several repos: an Up next card in each, its place 28, and a Waiting one, then a card in two repos."""
    q = queue(repo2=True)
    q["cards"] = []
    for name in names:
        up = card(row(name, "TD-3168", "A title that takes more than one line of a phone", priority="High"), place=28)
        up["places"] = [{"repo": name, "n": 28}]
        wait = card(row(name, "TD-50", "A card that waits on its date"), group="waiting", status="waiting")
        wait["wait"] = {"id": wait["id"], "column": "Dec 30", "phrase": "waits until Dec 30"}
        wait["would_be"] = [{"repo": name, "n": 3}]
        q["cards"] += [up, wait]
    both = card(row(names[-1], "TD-7", "A card with entries in two repos"), place=1)
    both["places"] = [{"repo": n, "n": 1} for n in names[-2:]]
    q["cards"].append(both)
    return q


@pytest.mark.integration
def test_a_ticket_cards_heading_on_a_phone_is_the_strip_the_title_then_the_id_line(
    tmp_path, monkeypatch, browser_python
):
    """TD-3494 (§4.5 screen 12 *The ticket card on a phone*): the block is a strip over the card, the title has the ⋯
    at its right, and the id and the priority stand under it, the entry's number never broken."""
    names = ["db", "shiftlead", "contractmatch", "samscrape-notices", "samscrape-notices-engine"]
    html = client(monkeypatch, tmp_path, fake(_several(names))).get("/queue").text
    files = [_page(html, tmp_path / "queue.html")]
    p = subprocess.run(
        [browser_python, "-c", READ, json.dumps(files), json.dumps([360, 390, 430, 720])],
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert p.returncode == 0, p.stderr
    for _, width, got in json.loads(p.stdout):
        assert got["over"] <= 0, width
        assert len(got["heads"]) == 2 * len(names) + 1
        for cid, at in got["heads"].items():
            said = f"{cid} at {width}: {at}"
            assert at["block"]["b"] <= at["title"]["y"] + 0.5, "the strip is over the title: " + said
            assert at["title"]["b"] <= at["id"]["y"] + 0.5, "the title is over the id: " + said
            if "dots" in at:
                assert at["dots"]["y"] < at["title"]["b"] and at["title"]["r"] <= at["dots"]["x"] + 0.5, said
            assert at["tid"]["n"] == 1, "its entry's number is never broken: " + said
            assert at["pri"]["r"] <= at["card"]["r"] + 0.5, said
            if cid.startswith("db#"):
                assert at["id"]["n"] == 1 and at["pri"]["y"] < at["id"]["b"], "a short id shares its line: " + said


WIDE_IMG = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1600' height='500'%3E%3C/svg%3E"
LONG_WAIT = "waits on " + "docs/a/path/that/never/breaks/" * 6 + " and then words that go on " * 14

# the page's width past its window, the why line's right edge past its card's, and each look's thumbnail
LONG = r"""
import json, sys
from playwright.sync_api import sync_playwright
JS = '''() => ({
  over: document.documentElement.scrollWidth - innerWidth,
  why: [...document.querySelectorAll(".qwhy1")].map((e) =>
    e.getBoundingClientRect().right - e.closest(".qcard").getBoundingClientRect().right),
  shots: [...document.querySelectorAll(".qcard a.shot")].map((a) => ({target: a.target,
    w: a.querySelector("img").getBoundingClientRect().width,
    h: a.querySelector("img").getBoundingClientRect().height})),
})'''
f, widths = sys.argv[1], json.loads(sys.argv[2])
out = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w in widths:
        c = b.new_context(viewport={"width": w, "height": 800}, has_touch=w < 1101, is_mobile=w < 721)
        pg = c.new_page()
        pg.set_content(open(f, encoding="utf-8").read())
        pg.wait_for_load_state("load")
        out.append([w, pg.evaluate(JS)])
        c.close()
    b.close()
print(json.dumps(out))
"""


@pytest.mark.integration
def test_a_long_why_line_and_a_wide_screenshot_leave_the_queue_no_wider_than_its_window(
    tmp_path, monkeypatch, browser_python
):
    """TD-3699: the why line wraps inside its card, and a look's screenshots on the Queue are thumbnails that open in
    a new tab (§4.5a **Inbox row: a look**)."""
    q = queue()
    wait = card(row("shiftlead", "TD-50", "A card that waits on an event"), group="waiting", status="waiting")
    wait["wait"] = {"id": wait["id"], "column": "event", "phrase": LONG_WAIT}
    q["cards"] = [wait]
    ask = entry("m-1", "ask", about="TD-50", answers=["Works", "Not right: <what>"], shots=["a.png"])
    monkeypatch.setattr(ui, "look_shots", lambda *a: [{"name": "a.png", "url": WIDE_IMG}])
    records = [{"id": "ao-w1", "name": "w1", "repo": "/x/shiftlead", "state": "working", "adapter": "shell"}]
    Fake = fake(q, entries=[ask])

    class Listed(Fake):
        async def call(self, method, **kw):
            return records if method == "list" else await super().call(method, **kw)

    html = client(monkeypatch, tmp_path, Listed).get("/queue").text
    assert 'class="qwhy1"' in html and 'class="shot"' in html
    p = subprocess.run(
        [browser_python, "-c", LONG, _page(html, tmp_path / "queue.html"), json.dumps([360, 390, 721, 1101, 1440])],
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert p.returncode == 0, p.stderr
    for width, got in json.loads(p.stdout):
        assert got["over"] <= 0, (width, got)
        assert got["why"] and all(x <= 0.5 for x in got["why"]), (width, got)
        assert got["shots"] and all(
            s["target"] == "_blank" and 0 < s["w"] <= 180.5 and s["h"] <= 120.5 for s in got["shots"]
        ), (width, got)
