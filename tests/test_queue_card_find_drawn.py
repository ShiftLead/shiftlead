"""TD-3760, §4.5 screen 12 *Filters*: the find's words are held to the drawn markup. A card with an item of each mail
kind, a word of its own in every field; what the browser shows on the card or on its page is what the read finds."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from datetime import timedelta

import pytest
import uvicorn
from test_ui_page_bytes import NOW, _home, _iso, _row

from sessionorc import queue as queue_mod

pytestmark = pytest.mark.integration

PLACE = "samscrape"


def _mail(n: int, kind: str, **kw) -> dict:
    return {"id": f"m-{n:012x}", "from": "grind-1", "from_name": f"wfrom{n}x", "to": "person", "kind": kind,
            "about": f"TD-{40000 + n}", "at": _iso(NOW - timedelta(minutes=5)), **kw}  # fmt: skip


ITEMS = [
    _mail(1, "ask", text="Should wq1x change?\n\nThe reasons are wc1x.", answers=["wa1x keep", "wb1x change"],
          consequences=["then wm1x", "then wn1x"], recommended=0, pr=8111,
          outcome={"state": "blocked", "text": "wo1x stopped"}),
    _mail(2, "steer", text="Which way for wq2x?", default="wd2x stays", answers=["wa2x", "wb2x"],
          deadline=_iso(NOW + timedelta(days=2)), asker_doing={"text": "wg2x sorting"}),
    _mail(3, "ask", text="Is wq3x right?", subject="ws3x heading",
          unanswered={"by": "s-9", "name": "wu3x", "at": _iso(NOW), "state": "exited"}),
    _mail(4, "note", text="A plain wq4x note.\n\nMore about wc4x."),
    _mail(5, "fyi", text="An fyi wq5x.", subject="ws5x subject"),
    _mail(6, "ask", text="Do the wq6x step.\n\nContext wc6x.", want="do", answers=["wa6x done", "wb6x not"],
          consequences=["then wm6x", "then wn6x"], recommended=0),
    _mail(7, "ask", text="Should wq7x go?", answers=["wa7x", "wb7x"], consequences=["then wm7x", "then wn7x"],
          recommended=0),
]  # fmt: skip
WORDS = sorted({w for e in ITEMS for w in __import__("re").findall(r"\bw[a-z]+\dx\b", json.dumps(e))})

SCRIPT = r"""
import json, sys
from urllib.parse import quote
from playwright.sync_api import sync_playwright

url, words, out = sys.argv[1], json.loads(sys.argv[2]), {"shown": {}, "found": {}}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1200, "height": 900})
    pg.context.route_web_socket("**/events*", lambda ws: None)
    text = "(() => { document.querySelectorAll('details').forEach((d) => { d.open = true; });"
    text += " return [...document.querySelectorAll(SEL)].map((c) => c.innerText).join('\\n').toLowerCase(); })()"
    pg.goto(url + "/queue", wait_until="load")
    ids = pg.evaluate("[...document.querySelectorAll('#queuelists .qcard[data-card]')].map((c) => c.dataset.card)")
    ids = [i for i in ids if "#TD-400" in i]
    reads = {w: pg.evaluate(f"fetch('/api/queue/find?q={w}').then((r) => r.json())") for w in words}
    for cid in ids:
        pg.goto(url + "/queue", wait_until="load")
        sel = f".qcard[data-card='{cid}']"
        shown = pg.evaluate(text.replace("SEL", json.dumps(sel)))
        pg.goto(url + "/card/" + quote(cid, safe=""), wait_until="load")
        shown += pg.evaluate(text.replace("SEL", json.dumps(".qcard")))
        out["shown"][cid] = [w for w in words if w in shown]
        out["found"][cid] = [w for w in words if cid in reads[w]["cards"]]
    b.close()
print(json.dumps(out))
"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    repos, fleet, doing = _home(str(tmp_path / PLACE))
    queue = queue_mod.reading(repos, [], NOW)
    cards = []
    for n, e in enumerate(ITEMS, 1):
        q = f"{PLACE}#{e['about']}"
        cards.append({"id": q, "key": f"1{n:04d}", "lined": True, "top": _row(e["about"], n, state="waiting"),
                      "rows": [], "done": 0, "of": 1, "status": "ready", "group": "waiting", "place": None,
                      "places": [], "order": [q], "repos": [PLACE], "passed_over": [], "start": q, "wait": None,
                      "would_be": []})  # fmt: skip
    queue = {**queue, "cards": cards}

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return {"entries": ITEMS}
            if method == "queue":
                return queue
            got = {"repos": repos, "doing_log": doing, "list": fleet, "usage": {}, "host": {"name": "kmaster"}}
            return got.get(method, {})

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(ui.create_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(10)


def test_what_a_card_or_its_page_shows_is_what_the_find_reads(served, browser_python):
    args = [browser_python, "-c", SCRIPT, served, json.dumps(WORDS)]
    p = subprocess.run(args, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert len(got["shown"]) == len(ITEMS)
    assert all(len(shown) >= 2 for shown in got["shown"].values()), got["shown"]
    apart = {
        cid: {"shown, not found": sorted(set(shown) - set(got["found"][cid])),
              "found, not shown": sorted(set(got["found"][cid]) - set(shown))}
        for cid, shown in got["shown"].items()
        if set(shown) != set(got["found"][cid])
    }  # fmt: skip
    assert apart == {}
