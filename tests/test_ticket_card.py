"""The Queue's ticket card (design §4.5 screen 12 *The ticket card*, §4.5a *Queue card, the ticket*; TD-3494):
the block's table and its order, which entry heads a card, what sessions do on its other entries, what the card
keeps of the entries it does not draw, and the controls it draws or puts in a ⋯."""

from __future__ import annotations

import re
from collections import Counter

import pytest
from test_ui_queue import client, fake, mail, queue
from test_ui_queue_picks import _node

from shiftlead.ui import app as _app  # noqa: F401 — the templates' globals, as the UI loads them
from shiftlead.ui import ticket


def row(n: int, state: str = "ready", **kw):
    return {"qid": f"s#TD-{n}", "show": f"TD-{n}", "title": f"entry {n}", "state": state, "priority": "medium", **kw}


def held(n: int, name: str = "build-1"):
    return row(n, f"held by {name}", holder={"id": name, "name": name})


def card(top=None, rows=(), **kw):
    return {"id": "s#TD-1", "group": "up_next", "status": "ready", "top": top or row(1), "rows": list(rows),
            "places": [{"repo": "s", "n": 7}], "wants": {}, **kw}  # fmt: skip


ASK = {"decide": [{"id": "m1", "on_row": "s#TD-1"}], "n": {"decide": 1, "do": 0}}
ANSWERED = {"answered": [{"id": "m1", "case": "waiting"}]}
STALLED = dict(status="stalled", stalled_holder={"id": "g1", "name": "g1", "state": "idle"})
WITH = row(1, "with you in mine", holder={"id": "mine", "name": "mine"})
REVIEW = row(1, "in review #6433")
WAITS = dict(group="waiting", status="waiting", places=[], would_be=[{"repo": "s", "n": 4}],
             wait={"column": "Dec 23", "phrase": "waits until Dec 23"})  # fmt: skip


@pytest.mark.parametrize(
    "c, word, lines, css",
    [
        (card(wants=ASK, status="needs you"), "You", ["No. 7 in s"], "you"),
        (card(row(1, "stalled"), **STALLED), "Stalled", [], "stalled"),
        (card(WITH), "With you", ["in mine"], "with"),
        (card(wants=ANSWERED), "Answered", [], "answered"),
        (card(held(1)), "Working", ["build-1"], "working"),
        (card(REVIEW), "In review", ["#6433"], "review"),
        (card(**WAITS), "Dec 23", ["waits until then"], "waiting"),
        (card(), "7", ["next in s"], "next"),
    ],
)
def test_each_row_of_the_blocks_table(c, word, lines, css):
    b = ticket.block(c)
    assert (b["word"], [x["text"] for x in b["lines"]], b["css"]) == (word, lines, css)


@pytest.mark.parametrize(
    "c, word",
    [
        # each card holds what two rows of the table read: the first of them is the block
        (card(row(1, "stalled"), wants=ASK, **STALLED), "You"),
        (card(WITH, [row(2, "stalled")], **STALLED), "Stalled"),
        (card(WITH, wants=ANSWERED), "With you"),
        (card(held(1), wants=ANSWERED), "Answered"),
        (card(held(1), **WAITS), "Working"),
        (card(REVIEW, **WAITS), "In review"),
    ],
)
def test_the_blocks_order(c, word):
    assert ticket.block(c)["word"] == word


def test_a_waiting_cards_block_says_where_it_would_be_and_a_steer_is_the_word():
    assert ticket.block(card(**WAITS))["title"] == "would be 4 in s"
    assert ticket.block(card(status="steer", wants=ASK))["word"] == "steer"


def test_which_entry_heads_the_card():
    rows = [row(2), row(3)]
    on = lambda *qids: {"decide": [{"id": q, "on_row": q} for q in qids]}  # noqa: E731
    assert ticket.head_entry(card(rows=rows, wants=on("s#TD-2")))["qid"] == "s#TD-2"  # every question is about it
    assert ticket.head_entry(card(rows=rows, wants=on("s#TD-2", "s#TD-2")))["qid"] == "s#TD-2"
    assert ticket.head_entry(card(rows=rows, wants=on("s#TD-2", "s#TD-3")))["qid"] == "s#TD-1"
    assert ticket.head_entry(card(rows=rows, wants=on("s#TD-1")))["qid"] == "s#TD-1"
    assert ticket.head_entry(card(rows=rows))["qid"] == "s#TD-1"


def test_a_card_asking_the_person_says_what_sessions_are_doing_on_its_other_entries():
    c = card(rows=[held(2), row(3, "in review #9"), row(4, "stalled"), row(5)], wants=ASK, status="needs you")
    v = ticket.view(c)
    assert v["block"]["word"] == "You"
    assert v["under"]["parts"] == [("1 being worked on", False), ("1 in review", False), ("1 stalled", True)]
    one = ticket.view(card(rows=[held(2)], wants=ASK, status="needs you"))["under"]["one"]
    assert one == {"show": "TD-2", "word": "held by build-1"}
    # the entry the block reads its words from is not counted again
    assert ticket.view(card(held(1)))["under"] is None


def test_the_find_keeps_a_card_for_an_entry_it_does_not_draw_and_says_which():
    entries = [
        {"q": "s#TD-1", "s": "TD-1", "t": "the design"},
        {"q": "s#TD-2", "s": "TD-2", "t": "build the grip"},
        {"q": "s#TD-3", "s": "TD-3", "t": "the grip's help", "d": 1},
    ]
    got = _node([{"search": "", "items": [], "teams": {}}])  # the script loads
    assert got
    out = _matched(entries, ["grip", "design", "TD-3", "the", "nothing"])
    assert out == [["s#TD-2", "s#TD-3"], [], ["s#TD-3"], [], []]  # open or done; none where the lead holds it


def _matched(entries, finds):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    js = Path(__file__).parents[1] / "src/shiftlead/ui/static/app.js"
    probe = (
        "const noop=()=>{};global.window={addEventListener:noop};"
        "global.document={addEventListener:noop,querySelector:()=>null,querySelectorAll:()=>[],"
        "documentElement:{dataset:{},classList:{add:noop}}};"
        "global.location={search:''};global.localStorage={getItem:()=>null,setItem:noop};"
        "global.setInterval=noop;global.setTimeout=noop;global.clearTimeout=noop;global.matchMedia=()=>({matches:false});"
        "const fs=require('fs');new Function(fs.readFileSync(process.argv[1],'utf8')+';')();const AO=window.AO;"
        "const [es,fs2]=JSON.parse(process.argv[2]);"
        "console.log(JSON.stringify(fs2.map(f=>AO.qMatched(es,'s#TD-1',f).map(e=>e.q))))"
    )
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    p = subprocess.run([node, "-e", probe, str(js), json.dumps([entries, finds])], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_the_card_draws_no_rows_and_keeps_every_entry_as_data(tmp_path, monkeypatch):
    html = client(monkeypatch, tmp_path, fake(queue(), [mail("m1", "TD-21: which one?")])).get("/queue").text
    card20 = html[html.index('data-card="s#TD-20"') : html.index('data-card="s#TD-30"')]
    assert 'class="qrows"' not in card20 and '"q": "s#TD-21"' in card20
    # the one question is about TD-21: that entry heads the card, the top named by *Part of* (§4.5 screen 12)
    assert 'data-lead="s#TD-21"' in card20 and "<span>Part of " in card20 and 'class="qabout"' not in card20


def test_every_control_of_an_item_is_on_the_card_or_in_a_menu(tmp_path, monkeypatch):
    html = (
        client(monkeypatch, tmp_path, fake(queue(), [mail("m1", "TD-21: which one?", answers=["a", "b"])]))
        .get("/queue")
        .text
    )
    card20 = html[html.index('data-card="s#TD-20"') : html.index('data-card="s#TD-30"')]
    bar = card20[card20.index('data-msg="m1"') :]
    hidden = [x for x in bar.split("<button")[1:] if x.split(">")[0].count("qhid")]
    assert hidden  # Not clear waits in the ⋯, which the browser builds from the row's controls (TD-4342)
    mark = card20[: card20.index('data-msg="m1"')]
    for x in hidden:
        label = re.search(r'data-pxl="([^"]*)"', x.split(">")[0]).group(1)
        assert re.search(rf'aria-label="more: [^"]*{label}', mark), label
    assert 'class="qproxy"' not in card20 and 'data-act="answer"' in bar


@pytest.mark.parametrize("word", ["blocked", "waiting"])
def test_an_up_next_card_says_blocked_or_waiting_quietly_under_its_title(tmp_path, monkeypatch, word):
    """§4.5 screen 12 *The block*: the block keeps its number, and the ledger's word stands on the line under the
    title; *ready* is drawn nowhere."""
    q = queue()
    html = client(monkeypatch, tmp_path, fake(q, [])).get("/queue").text
    assert 'class="qsword' not in html
    for c in q["cards"]:
        if c["group"] == "up_next":
            c["status"] = word
    html = client(monkeypatch, tmp_path, fake(q, [])).get("/queue").text
    assert f'<span class="qsword meta">{word}</span>' in html


def test_one_button_is_filled():
    bar = (
        '<div class="mailrow" data-msg="m1"><div class="row gap wrap qabar">'
        '<div class="row gap wrap sugg qanswers"><button class="btn sm answer rec" data-act="answer">'
        '<span class="alabel">Go</span></button><button class="btn sm qstart qistart" data-act="ledger_start">'
        "Start session</button></div></div></div>"
    )
    asked, do = ticket.item(bar, "decide"), ticket.item(bar, "do")
    assert "answer rec" in asked["html"] and "primary" not in asked["html"]
    assert "answer rec" not in do["html"] and "primary btn sm qstart" in do["html"]


def test_a_board_line_landing_is_no_note_and_its_card_says_answered():
    """A line the person has answered is *waiting on them* to the Inbox; the card draws it, says **Answered**, and
    counts no note for it."""
    landing = {"html": "<div></div>", "case": "applying"}
    plain = {"html": "<div></div>"}
    c = {"wants": {"read": {"waiting": [landing, plain]}, "n": {"read": 2}}, "group": "up_next", "place": 1}
    v = ticket.view(c)
    assert v["block"]["word"] == "Answered" and v["acted"] == [landing] and v["notes"] == 1


BAR_CONTROL = re.compile(r"<(button|a)\b[^>]*>(.*?)</\1>", re.S)


def _labels(markup):
    return sorted(" ".join(re.sub(r"<[^>]+>", " ", body).split()) for _, body in BAR_CONTROL.findall(markup))


def _kinds(tmp_path, monkeypatch):
    """One drawn item of each kind a ticket card holds besides a plain mail ask, `(name, html, want)`."""
    from test_queue_card_verbs import _fold_world
    from test_queue_item_shape import card as drawn
    from test_ui_board import item, look_item, report
    from test_ui_inbox import PERMISSION, answered, entry, rec, state_rows_of

    from shiftlead.ui.app import board_rows, ledger_for_you

    rs, _ = _fold_world(tmp_path, monkeypatch)
    led = rs[next(iter(rs))]["ledger"]["entries"][0]
    led.update(owner="paul", answers=["now", "later"], default=1)
    ledger = {**next(r for g in ledger_for_you(rs, [], {})["groups"] for r in g["rows"]), "home": "queue"}
    root = tmp_path / "samscrape"
    (act,) = board_rows(report(root, item(9, "press the button. Due: 2026-09-20.", "2026-09-20", "2d")))
    (look,) = board_rows(report(root, look_item()))
    red = {"row": "red_pr", "sid": "red_pr:s:14", "id": "red_pr:s:14", "name": "s", "repo": "s", "pr": 14,
           "url": "https://x/14", "title": "t", "subject": "red PR s #14", "team": "", "at": "2026-09-19T01:00:00Z",
           "age": "11h 0m", "text": "s #14 · red 11h 0m · test · eye", "parts": ["s #14", "red 11h 0m"]}  # fmt: skip
    (perm,) = state_rows_of([rec("ao-p", "needs-you", pending=PERMISSION, team="ao-grind")])
    steer = entry("m-s", "steer", text="I will merge it.", default="Merge it", bound=3600)
    blocked = answered("m-b", outcome={"state": "blocked", "text": "needs a token", "at": "2026-09-19T11:30:00Z"})
    return [
        ("board decide", drawn(look, "decide"), "decide"),
        ("board act", drawn(act, "do"), "do"),
        ("ledger decision", drawn(ledger, "decide"), "decide"),
        ("steer", drawn(steer, "decide"), "decide"),
        ("blocked outcome", drawn(blocked, "do"), "do"),
        ("permission", drawn(perm, "decide"), "decide"),
        ("red PR", drawn(red, "do"), "do"),
    ]


@pytest.mark.parametrize("page", [True, False])
def test_every_kind_of_item_keeps_its_controls_on_the_card_or_in_a_menu(tmp_path, monkeypatch, page):
    """The card rewrites the renderer's HTML: of every kind, no control is lost, on the card's page or on the Queue,
    and each one hidden is in a ⋯ under its name. One goes: an **Answer…** beside its item's **Something else** box.
    The Queue is not sent the kind line, a fold or the foot (§4.5 *A ticket sends what it shows*), nor theirs."""
    hid = 0
    for name, before, want in _kinds(tmp_path, monkeypatch):
        got = ticket.item(before, want, "/card/x", page=page)
        after = str(got["html"]) + str(got["context"]) + str(got["full"])
        kept = before if page else ticket._cut(before, ticket._not_on_ticket)
        assert _labels(kept), name
        lost = Counter(_labels(kept)) - Counter(_labels(after))
        assert set(lost) <= ({"Answer…"} if "Something else" in after else set()), (name, lost)
        for tag in re.findall(r"<(?:button|a)\b[^>]*qhid[^>]*>", after):
            px = re.search(r'data-px="(\d+)"', tag)
            assert px and len(got["more"]) > int(px.group(1)), (name, tag)
            hid += 1
    assert hid  # at least one kind has controls behind the ⋯
