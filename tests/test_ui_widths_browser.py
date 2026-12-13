"""design §4.5 *Widths* (TD-3168): what a browser alone can tell of a Queue card's head on a phone. Which line an id
or a priority lands on is the layout's, and no reading of the stylesheet's words says it."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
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
    for (const [k, s] of [["place", ".qplace .qn"], ["moves", ".qmoves"], ["pri", ".qpri"]])
      { const e = h.querySelector(s); if (e) at[k] = box(e); }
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
def test_a_cards_first_line_on_a_phone_holds_its_place_moves_id_and_priority(tmp_path, monkeypatch, browser_python):
    """The id breaks inside itself where it is long: neither it nor the priority goes to a line of its own."""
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
        two = got["heads"].pop(f"{names[-1]}#TD-7")  # its numbers keep their repos' chips, so its line may wrap
        assert two["pri"]["y"] < two["id"]["b"] and two["id"]["y"] < two["pri"]["b"], f"parted at {width}: {two}"
        assert two["pri"]["r"] <= two["card"]["r"], two
        assert len(got["heads"]) == 2 * len(names)
        for cid, at in got["heads"].items():
            said = f"{cid} at {width}: {at}"
            line = [at[k] for k in ("place", "moves", "id", "pri") if k in at]
            assert len(line) == (4 if cid.endswith("3168") else 3), said
            top, bottom = max(b["y"] for b in line), min(b["b"] for b in line)
            assert top < bottom, "not one line: " + said
            for a, b in zip(line, line[1:], strict=False):
                assert a["r"] <= b["x"] + 0.5, "out of order or overlapping: " + said
            assert at["tid"]["n"] == 1, "its entry's number is never broken: " + said
            if at["id"]["n"] == 1:
                assert at["pri"]["x"] - at["id"]["r"] < 10, "the priority is beside its id: " + said
            assert at["pri"]["r"] <= at["card"]["r"], said
            assert at["title"]["y"] >= bottom, said
            if cid.startswith("db#"):
                assert at["id"]["n"] == 1, "a short id is whole: " + said
