"""TD-3760, §4.5 screen 12 *Filters*: the find's words are held to the drawn markup. Cards with every kind of item and
row, a word of its own in every field. What the browser shows on the card or on its page is what the read finds, and
it says the place the design's lists and tables give the word."""

from __future__ import annotations

import json
import re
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
SHA = "a" * 40


def _mail(n: int, kind: str, **kw) -> dict:
    return {"id": f"m-{n:012x}", "from": f"wfrom{n}x", "repo": PLACE, "to": "person", "kind": kind,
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
    # a question passed up with the passer's own words, and a seat's *read it* line
    _mail(8, "ask", text="The asker's wc8x long words.", passed_up=True,
          recommend={"by": "s-3", "text": "wr8x go", "question": "Shall wq8x be done?\n\nIt is wz8x."},
          passer_name="wp8x", looked_by={"name": "wl8x", "text": "wk8x fine"},
          routed={"name": "wt8x", "why": "wy8x limited"}),
    # one answered for the person from the record
    _mail(10, "fyi", text="An answered wq10x.", answered={"question": "wx10x which?", "asker": "s-5",
                                                          "answerer": "s-6", "source": "wz10x section"}),
]  # fmt: skip
# a step the person handed a seat, with what the seat is doing and its stuck line
HANDED = [
    _mail(9, "ask", text="Handed wq9x step.", want="do", holder="wh9x", holder_state="working",
          entry={"about": "TD-40009"}),
]  # fmt: skip
# the home's stuck reading of the handed step
STUCK = {f"ask:{HANDED[0]['id']}": {"since": _iso(NOW - timedelta(hours=5)), "actor": {"id": "wh9x", "name": "wst1x"},
         "reason": {"state": "idle"}, "work": {"from": "person", "to_names": ["wst1x"], "about": "TD-40009",
                                               "repo": PLACE}}}  # fmt: skip
SYNOPSIS = "# t\n\n## wsynhead1x\n\nPlain wsynbody1x words.\n"
BOARD = {
    "at": 0,
    "text": "decide 2026-12-01 — **Take the wbq1x step.** Then wbl1x follows. Context: TD-40010. Answers: Go / Stop.",
    "context": "TD-40010", "kind": "decide", "due": NOW.date().isoformat(), "refs": ["TD-40010"],
    "key": "board:0000abcd", "due_tag": "due today",
    "replies": [{"by": "wby1x", "date": "Dec 19", "text": "wbr1x reply"}],
}  # fmt: skip
LEDGER = {"id": "TD-40011", "title": "A wlt1x title", "priority": "medium", "owner": "paul", "for_page": "for-you",
          "ask": "Should wlq1x run?", "detail": ["wld1x detail"], "why": "wlw1x never searched"}  # fmt: skip
RED = {"number": 8222, "title": "TD-40012 wrp1x", "url": "https://github.com/eye/samscrape/pull/8222",
       "author": "wra1x", "checks": "red", "failing": ["wrf1x"], "red_since": _iso(NOW - timedelta(days=3)),
       "branch": "x", "draft": False}  # fmt: skip
STOPPED = {"id": "wsid1x", "name": "wsn1x", "state": "needs-you", "kind": "agent",
           "pending": {"kind": "question", "text": "wsq1x pick one"}, "since": _iso(NOW),
           "doing": {"text": "wsd1x tidying", "at": _iso(NOW)}, "unattended": True}  # fmt: skip
CARDS = [*range(1, 15)]
STATE_NAMES = "wst2x wst3x wst4x wst5x"  # sessions that rows' state words name
FIELDS = [ITEMS, HANDED, SYNOPSIS, BOARD, LEDGER, RED, STOPPED, STUCK, "whd1x wrh1x wri1x wrd1x wdn1x", STATE_NAMES]
WORDS = sorted(set(re.findall(r"\bw[a-z]+\d+x\b", json.dumps(FIELDS))))

TITLE_WORDS = {"wlt1x"}

# where the design says each word is, for those the card does not draw itself (the rest are drawn, or nowhere)
WHO, NOTES, CTX = "in who asked", "in the notes", "in the context"
EXPECT = {
    **{f"wfrom{n}x": WHO for n in (1, 2, 3, 6, 7, 8)},
    "wsn1x": WHO,  # a stopped session's name, on its kind line
    **{w: NOTES for w in ("wfrom4x", "wfrom5x", "wq4x", "wc4x", "wq5x", "ws5x")},  # a note and an fyi
    **{w: NOTES for w in ("wfrom10x", "wq10x", "wx10x", "wz10x")},  # an answered one, from the record
    "wh9x": WHO,  # a handed step, a need once it is stuck: its holder is on its kind line
    **{w: NOTES for w in ("wbq1x", "wbl1x", "wbr1x", "wby1x")},  # a replied board line, which waits on a session
    **{w: CTX for w in ("wc1x", "wc6x", "wc8x", "wz8x", "wld1x", "wr8x", "wp8x")},  # a passed-up question keeps its
    # recommendation inside its context
    "wn6x": "in the other answers' results",  # a consequence the card leaves out
    "wn7x": "in the other answers' results",
    "wsynhead1x": "in the design in plain words",
    "wsynbody1x": "in the design in plain words",
    **{f"wst{n}x": f"TD-{40116 + n}" for n in (2, 3, 4, 5)},  # a session a row's state word names
}

SCRIPT = r"""
import json, sys
from urllib.parse import quote
from playwright.sync_api import sync_playwright

url, words, out = sys.argv[1], json.loads(sys.argv[2]), {"shown": {}, "found": {}, "card": {}}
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
        # a skipped card has no inner text: read once the page is laid out whole (§4.5 rule 4, TD-4495)
        pg.wait_for_function("document.documentElement.dataset.soon === undefined")
        sel = f".qcard[data-card='{cid}']"
        on_card = pg.evaluate(text.replace("SEL", json.dumps(sel)))
        pg.goto(url + "/card/" + quote(cid, safe=""), wait_until="load")
        shown = on_card + pg.evaluate(text.replace("SEL", json.dumps(".qcard")))
        out["shown"][cid] = [w for w in words if w in shown]
        out["card"][cid] = [w for w in words if w in on_card]
        out["found"][cid] = {w: reads[w]["cards"][cid] for w in words if cid in reads[w]["cards"]}
    # the completed line, opened
    pg.goto(url + "/queue", wait_until="load")
    # a skipped card has no inner text: read once the page is laid out whole (§4.5 rule 4, TD-4495)
    pg.wait_for_function("document.documentElement.dataset.soon === undefined")
    pg.evaluate("document.querySelectorAll('.qdline .qdhead').forEach((h) => h.click())")
    pg.wait_for_timeout(800)
    pg.evaluate("document.querySelectorAll('.qdline .qdbody').forEach((d) => { d.hidden = false; })")
    out["line"] = pg.evaluate(text.replace("SEL", json.dumps(".qdline")))
    out["lines"] = {w: reads[w]["lines"] for w in words}
    b.close()
print(json.dumps(out))
"""


def _card(n: int, root: str, **top) -> dict:
    tid = f"TD-{40000 + n}"
    q = f"{PLACE}#{tid}"
    return {"id": q, "key": f"1{n:04d}", "lined": True, "top": _row(tid, n, **{"state": "waiting", **top}),
            "rows": [], "done": 0, "of": 1, "status": "ready", "group": "waiting", "place": None, "places": [],
            "order": [q], "repos": [PLACE], "passed_over": [], "start": q, "wait": None, "would_be": []}  # fmt: skip


# the fields a session, the ledger, a board or the forge writes whole, where a number can be put after each word
FREE = {"text", "answers", "consequences", "default", "subject", "question", "source", "detail", "ask", "resolved"}


def _numbered(v, free=False):
    """`v` with a pull request's number of its own after each word of its free text."""
    if isinstance(v, str):
        return re.sub(r"\bw[a-z]+\d+x\b", lambda m: f"{m[0]} #{60000 + WORDS.index(m[0])}", v) if free else v
    if isinstance(v, list | tuple):
        return [_numbered(x, free) for x in v]
    if isinstance(v, dict):
        return {k: _numbered(x, free or k in FREE) for k, x in v.items()}
    return v


@pytest.fixture
def served(tmp_path, monkeypatch, request):  # noqa: C901 — TD-3730
    param = getattr(request, "param", "")
    numbered = param == "numbered"
    # a note about no entry, which the Inbox draws in its own list where every other item here is on a card
    loose = [{"id": f"m-{12:012x}", "from": "s-9", "to": "person", "kind": "note", "at": _iso(NOW),
              "text": "A loose note."}] if param == "loose" else []  # fmt: skip
    say = _numbered if numbered else (lambda v, free=False: v)
    root = str(tmp_path / PLACE)
    repos, fleet, doing = _home(root)
    reading = repos[root]
    reading["boards"]["boards"][0]["items"] = [BOARD]
    reading["ledger"]["entries"] = [{**LEDGER, "blocked_by": ["decision (paul)"]}]
    reading["prs"]["open"] = [RED]
    reading["pr_orders"] = {"orders": [{**RED, "id": "samscrape#8222", "pr": 8222}]}
    queue = queue_mod.reading(repos, [], NOW)
    cards = [_card(n, root) for n in CARDS]
    cards[10]["top"]["title"] = LEDGER["title"]  # an entry's title is its card's own
    # an entry's rows under card 13, open and done
    cards[12]["rows"] = [
        _row("TD-40113", 1, depth=1, state="held by wrh1x", after=["TD-40913"]),
        _row("TD-40114", 2, depth=1, state="in review #8333", holder={"id": "x", "name": "wri1x", "state": "working"}),
        _row("TD-40115", 3, depth=1, state="done #8444", pr=8444, archived=True, closed=_iso(NOW), resolved="wrd1x"),
        # each state word that names something (`sessionorc.queue`'s rows)
        _row("TD-40116", 4, depth=1, state="waits until 2031-01-19"),
        _row("TD-40117", 5, depth=1, state="waits on TD-40555's question"),
        _row("TD-40118", 6, depth=1, state="handed to wst2x"),
        _row("TD-40119", 7, depth=1, state="answered — waiting on wst3x"),
        _row("TD-40120", 8, depth=1, state="deciding — by wst4x"),
        _row("TD-40121", 9, depth=1, state="restart wanted · repeats wst5x"),
    ]
    stopped = {**STOPPED, "repo": root, "dir": root}
    # a sender that is doing something, and whoever passed a question up
    others = [{"id": "wfrom2x", "name": "wfrom2x", "state": "working", "kind": "agent",
               "doing": {"text": "wg2x sorting", "at": _iso(NOW)}},
              {"id": "s-3", "name": "wp8x", "state": "working", "kind": "agent"},
              {"id": "wh9x", "name": "wh9x", "state": "working", "kind": "agent",
               "doing": {"text": "whd1x handling", "at": _iso(NOW)}}]  # fmt: skip
    # no member of the repo, so its red PR is the person's and has a row
    fleet = [stopped, *others]
    done = {"id": f"{PLACE}#TD-40200", "ids": [f"{PLACE}#TD-40200"], "titles": {}, "closed": _iso(NOW)[:10],
            "pr": 8555, "at": _iso(NOW),
            "entries": [{"qid": f"{PLACE}#TD-40200", "id": "TD-40200", "title": "a line", "priority": "low",
                         "closed": _iso(NOW), "pr": 8555, "sha": "0" * 40, "resolved": "wdn1x built"}]}  # fmt: skip
    queue = {
        **queue,
        "cards": cards,
        "completed": [done],
        "holds": [{"sid": "wsid1x", "qid": f"{PLACE}#TD-40014", "source": "declared", "at": _iso(NOW), "n": 0}],
    }

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "inbox":
                return say({"entries": ITEMS + loose, "handed": HANDED})
            if method == "queue":
                return say(queue)
            got = {"repos": repos, "doing_log": doing, "list": fleet, "usage": {},
                   "host": {"name": "kmaster", "stuck": STUCK}}  # fmt: skip
            return say(got.get(method, {}))

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui
    from shiftlead.ui import cardpage
    from shiftlead.ui import inbox as ui_inbox

    linked = ui_inbox.design_link

    def design_link(e, index, askers=None):
        got = linked(e, index, askers)
        if e.get("id") == ITEMS[0]["id"]:  # the first question is about a design with a synopsis
            got = {**got, "synopsis_src": {"root": root, "sha": SHA, "path": "docs/synopses/TD-1.md", "pr": 8666,
                                           "pr_url": ""}}  # fmt: skip
        return got

    monkeypatch.setattr(ui_inbox, "design_link", design_link)
    monkeypatch.setattr(cardpage, "_show", lambda *a: say(SYNOPSIS, True))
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
    p = subprocess.run(args, capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    # a title's words are the browser's own to find: the server only adds to them
    shown = {cid: set(w) - TITLE_WORDS for cid, w in got["shown"].items()}
    apart = {
        cid: {"shown, not found": sorted(w - set(got["found"][cid])),
              "found, not shown": sorted(set(got["found"][cid]) - w)}
        for cid, w in shown.items()
        if w != set(got["found"][cid])
    }  # fmt: skip
    assert apart == {}
    seen = set().union(*shown.values()) | TITLE_WORDS | {w for w in WORDS if w in got["line"]}
    assert sorted(set(WORDS) - seen) == sorted(NOWHERE), "every other field's word is drawn somewhere"
    wrong = {
        (cid, w): (where.get("label"), EXPECT.get(w))
        for cid, found in got["found"].items()
        for w, where in found.items()
        if where.get("label") != (None if w in got["card"][cid] else EXPECT.get(w, "?"))
    }
    assert wrong == {}
    for w in WORDS:
        assert bool(got["lines"][w]) == (w in got["line"]), w
        for where in got["lines"][w].values():
            assert where.get("label") in (None, "in what was done"), (w, where)


# fields no card and no page draws
NOWHERE = [
    "wfrom9x",  # a handed step reads *from you*
    "wm1x", "wn1x",  # an owed question draws its answers alone
    "wlw1x",  # an entry's Why
    "ws3x",  # a one-sentence question is its own headline
    "wsid1x",  # a session's id
    "wg2x",  # the asker's *doing:* is drawn under *Waiting on them* alone
    "wri1x",  # the holder of an *in review* row, which the page hides
]  # fmt: skip


NUMBERS = r"""
import json, re, sys
from urllib.parse import quote
from playwright.sync_api import sync_playwright

url = sys.argv[1]
out = {"lost": [], "read": 0}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1200, "height": 900})
    pg.context.route_web_socket("**/events*", lambda ws: None)
    text = "(() => { document.querySelectorAll('details').forEach((d) => { d.open = true; });"
    text += " return [...document.querySelectorAll(SEL)].map((c) => c.innerText).join('\\n'); })()"
    pg.goto(url + "/queue", wait_until="load")
    ids = pg.evaluate("[...document.querySelectorAll('#queuelists .qcard[data-card]')].map((c) => c.dataset.card)")
    reads = {}

    def read(n):
        if n not in reads:
            reads[n] = pg.evaluate(f"fetch('/api/queue/find?q=%23{n[1:]}').then((r) => r.json())")
        return reads[n]

    for cid in [i for i in ids if "#TD-400" in i]:
        pg.goto(url + "/queue", wait_until="load")
        # a skipped card has no inner text: read once the page is laid out whole (§4.5 rule 4, TD-4495)
        pg.wait_for_function("document.documentElement.dataset.soon === undefined")
        sel = f".qcard[data-card='{cid}']"
        shown = pg.evaluate(text.replace("SEL", json.dumps(sel)))
        find = pg.evaluate(f"document.querySelector({json.dumps(sel)}).dataset.find || ''")
        pg.goto(url + "/card/" + quote(cid, safe=""), wait_until="load")
        shown += pg.evaluate(text.replace("SEL", json.dumps(".qcard")))
        for n in sorted(set(re.findall(r"#\d{4,}", shown))):
            out["read"] += 1
            if n not in find and cid not in read(n)["cards"]:
                out["lost"].append([cid, n])
    pg.goto(url + "/queue", wait_until="load")
    # a skipped card has no inner text: read once the page is laid out whole (§4.5 rule 4, TD-4495)
    pg.wait_for_function("document.documentElement.dataset.soon === undefined")
    pg.evaluate("document.querySelectorAll('.qdline .qdhead').forEach((h) => h.click())")
    pg.wait_for_timeout(800)
    pg.evaluate("document.querySelectorAll('.qdline .qdbody').forEach((d) => { d.hidden = false; })")
    for n in sorted(set(re.findall(r"#\d{4,}", pg.evaluate(text.replace("SEL", json.dumps(".qdline")))))):
        out["read"] += 1
        if not read(n)["lines"]:
            out["lost"].append(["line", n])
    b.close()
print(json.dumps(out))
"""


@pytest.mark.parametrize("served", ["numbered"], indirect=True)
def test_every_number_a_card_its_page_or_a_line_shows_finds_it(served, browser_python):
    """TD-2429, §4.5 screen 12 *A reference finds the cards that name it*: a number after each word of every field."""
    p = subprocess.run([browser_python, "-c", NUMBERS, served], capture_output=True, text=True, timeout=400)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["read"] > 40 and got["lost"] == [], got


ENTER = r"""
import json, sys
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import sync_playwright

url, ids = sys.argv[1], {"/queue": sys.argv[2]}
NONE = "m-ffffffffffff"
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1200, "height": 900})
    pg.context.route_web_socket("**/events*", lambda ws: None)

    def where():
        u = urlsplit(pg.url)
        return u.path, parse_qs(u.query)

    for page, box in (("/queue", "#qfindbox"), ("/inbox", "#ifilter")):
        got = out[page] = {}
        # an id a drawn row or card holds: nothing opens
        pg.goto(url + page, wait_until="load")
        if page == "/inbox":
            ids[page] = pg.evaluate("[...document.querySelectorAll('.inboxpage .mailrow[data-msg^=\"m-\"]')]"
                                    ".map((r) => r.dataset.msg)[0] || ''")
        got["asked"] = ids[page]
        pg.fill(box, ids[page])
        pg.press(box, "Enter")
        pg.wait_for_timeout(1500)
        got["held"] = where()[0]
        if got["held"] != page:
            continue
        # one nothing holds: its message page, and Back to the list as it was
        pg.fill(box, NONE)
        pg.press(box, "Enter")
        pg.wait_for_url("**/inbox/" + NONE + "**")
        got["path"], got["query"] = where()
        got["back"] = pg.get_attribute("#msgback", "href")
    b.close()
print(json.dumps(out))
"""


@pytest.mark.parametrize("served", ["loose"], indirect=True)
def test_enter_on_a_message_id_nothing_drawn_holds_opens_its_page(served, browser_python):
    """TD-2429, §4.5 screen 6 *Find* and screen 12 *Filters*, on both pages."""
    args = [browser_python, "-c", ENTER, served, ITEMS[0]["id"]]
    p = subprocess.run(args, capture_output=True, text=True, timeout=200)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    queue, mail = got["/queue"], got["/inbox"]
    assert queue["asked"] and mail["asked"], got
    assert queue["held"] == "/queue" and mail["held"] == "/inbox", got
    assert queue["path"] == mail["path"] == "/inbox/m-ffffffffffff"
    # no card holds it: the Queue's Back has no fragment
    assert queue["query"]["held"] == ["0"]
    assert queue["back"] == "/queue?find=m-ffffffffffff", got
    assert mail["back"].startswith("/inbox?find=m-ffffffffffff"), got
