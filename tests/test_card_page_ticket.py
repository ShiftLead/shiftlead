"""A card's page draws the ticket card (design §4.5 screen 12 *The ticket card's page*, §4.5a *Card page*; TD-3495):
the same card first with its buttons as a list, *About the question* with a design's synopsis read at its pull
request's head, *What's left* as one list, the *n done* fold and the notes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from design_doc import section
from test_ui_queue import NOW, client, fake, mail, queue

from shiftlead.ui import app as _app  # noqa: F401 — the templates' globals, as the UI loads them
from shiftlead.ui import cardpage, ticket
from shiftlead.ui.common import templates
from shiftlead.ui.help import BUTTON_SENTENCES
from shiftlead.ui.queue import queue_view

pytestmark = pytest.mark.unit


def page(c, cid: str) -> str:
    return c.get(f"/card/{quote(cid, safe='')}?part=1").text


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def design(tmp_path: Path) -> dict:
    """A checkout whose synopsis changes after the pull request's head: the page reads the head's."""
    root = tmp_path / "s"
    (root / "docs" / "synopses").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    path = root / "docs" / "synopses" / "TD-20.md"
    words = (
        "# TD-20: the queue\n\n## What it does\n\nThe head's words <script>x()</script>.\n\n## What you see\n\n- One\n"
    )
    path.write_text(words)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "head")
    head = _git(root, "rev-parse", "HEAD")
    path.write_text("# TD-20\n\n## What it does\n\nLater words.\n")
    _git(root, "commit", "-q", "-am", "later")
    syn = {"sha": head, "exists": True, "editor_path": "", "branch": "main", "path": "docs/synopses/TD-20.md",
           "root": str(root)}  # fmt: skip
    return {"s#TD-20": {"n": 12, "root": str(root), "only": True, "own": True, "synopsis": syn}}


def test_a_designs_synopsis_is_the_pull_requests_heads_and_is_escaped(tmp_path, monkeypatch, design):
    q = {**queue(), "design_prs": design}
    c = client(monkeypatch, tmp_path, fake(q, [mail("m1", "Shall the design go?", about="TD-20")]))
    html = page(c, "s#TD-20")
    panel = html[html.index('class="qpsec qaboutp"') : html.index("qleft")]
    assert "the design in plain words" in panel and "What it does" in panel and "What you see" in panel
    assert "The head&#x27;s words &lt;script&gt;x()&lt;/script&gt;." in panel and "<script>x()" not in html
    assert "Later words" not in html
    assert "Design PR #12" in panel and 'class="btn sm ghost qsynmore"' in panel
    # the second section is the one a phone holds behind *Show the rest*
    assert panel.count("qsynsec qsynrest") == 1


ASKS = "Shall the design go?\n\nIt matters now.\n\nThe marker is quokka."


def _panel(html: str) -> str:
    return html[html.index('class="qpsec qaboutp"') : html.index('class="qpsec qleft"')]


def test_a_builds_question_keeps_its_own_context_under_a_design_with_a_synopsis(tmp_path, monkeypatch, design):
    build = {"s#TD-21": {**design["s#TD-20"], "own": False}}  # linked through `Part of:`: the parent's design
    q = {**queue(), "design_prs": {**design, **build}}
    c = client(monkeypatch, tmp_path, fake(q, [mail("m1", ASKS, about="TD-21")]))
    panel = _panel(page(c, "s#TD-20"))
    assert "quokka" in panel and "the design in plain words" not in panel and "head&#x27;s words" not in panel


def test_a_designs_own_question_draws_its_context_under_the_synopsis(tmp_path, monkeypatch, design):
    q = {**queue(), "design_prs": design}
    c = client(monkeypatch, tmp_path, fake(q, [mail("m1", ASKS, about="TD-20")]))
    panel = _panel(page(c, "s#TD-20"))
    assert panel.index("head&#x27;s words") < panel.index("quokka")


def _src(design: dict) -> dict:
    s = design["s#TD-20"]["synopsis"]
    return {"root": s["root"], "sha": s["sha"], "path": s["path"], "pr": 12}


def test_an_answered_question_still_landing_keeps_its_synopsis(design):
    item = {"id": "m1", "case": "applying", "synopsis_src": _src(design)}
    assert list(cardpage.synopses({"wants": {"read": {"waiting": [item]}}})) == ["m1"]


@pytest.mark.parametrize("where", ["with_you", "waiting"])
def test_a_design_question_with_no_context_still_draws_its_synopsis(design, where):
    html = '<div class="mailrow" data-msg="m1"><p>Shall the design go?</p></div>'
    m = {"id": "m1", "html": html, "on_row": "s#TD-20", "synopsis_src": _src(design), "case": "applying"}
    wants = {"with_you": [m]} if where == "with_you" else {"read": {"waiting": [m]}}
    c = _card("s#TD-20", wants=wants)
    assert "the design in plain words" in _render(c, page=True, syn=cardpage.synopses(c))


def test_two_questions_on_one_entry_are_each_named_by_their_sentence(tmp_path, monkeypatch):
    asks = [
        mail("m1", "Shall the first go?\n\nWhy one.", about="TD-21"),
        mail("m2", "Shall the second go?\n\nWhy two.", about="TD-21"),
    ]
    c = client(monkeypatch, tmp_path, fake(queue(), asks))
    html = page(c, "s#TD-20")
    heads = re.findall(r'<h3>About the question</h3><span class="meta">(.*?)</span></div>', html, re.S)
    assert len(heads) == 2
    assert "Shall the first go?" in heads[0] and "Shall the second go?" in heads[1]
    assert "TD-21" in heads[0] and "TD-21" in heads[1]


def test_a_synopsis_that_cannot_be_read_is_none(tmp_path):
    assert cardpage.synopsis({"root": str(tmp_path), "sha": "a" * 40, "path": "docs/synopses/TD-1.md"}) is None
    assert cardpage.synopsis({"root": str(tmp_path), "sha": "main", "path": "docs/synopses/TD-1.md"}) is None
    assert cardpage.synopsis({"root": str(tmp_path), "sha": "a" * 40, "path": "../secret.md"}) is None


BAR = (
    '<div class="mailrow x" data-msg="m1"><div class="row gap wrap qabar"><div class="row gap wrap sugg qanswers">'
    '<span class="qans"><button class="btn sm answer" type="button"><span class="alabel">Carry on</span></button>'
    '<span class="st alead">A session carries on.</span></span>'
    '<span class="qans"><button class="btn sm answer" type="button">'
    '<span class="alabel">One more</span></button></span>'
    '<span class="qans"><button class="btn sm answer" type="button" title="lifts the hold on TD-1">'
    '<span class="alabel">Go</span></button></span>'
    '<span class="qans"><button class="btn sm answer" type="button"><span class="alabel">Go</span></button></span>'
    '<button class="btn sm ghost" type="button" data-act="reply">Answer…</button></div></div></div>'
)


def _after(html: str, label: str, n: int = 0) -> str:
    """What follows the `n`th button reading `label`."""
    at = [m.end() for m in re.finditer(rf'<span class="alabel">{label}</span></button>', html)][n]
    return html[at : at + 60]


def test_an_answer_with_no_consequence_has_nothing_beside_it():
    html = str(ticket.item(BAR, page=True)["html"])
    assert _after(html, "Carry on").startswith('<span class="st alead">A session carries on.</span>')
    assert _after(html, "One more").startswith("</span>")
    # **Go** says the fixed sentence only where its press lifts the hold; another writer's *Go* says nothing
    assert _after(html, "Go").startswith(f'<span class="qbwhat">{BUTTON_SENTENCES["Go"]}')
    assert _after(html, "Go", 1).startswith("</span>")
    # and the Queue's card says no sentence beside a button
    assert "qbwhat" not in str(ticket.item(BAR)["html"])


def test_the_fixed_sentences_are_the_designs():
    text = " ".join(section("4.5").split())
    start = text.index("**The ticket card's page**")
    passage = text[start : text.index("**About the question**", start)]
    for label, sentence in BUTTON_SENTENCES.items():
        assert f"**{label}** *{sentence}*" in passage


def test_an_items_context_moves_to_about_the_question():
    fold = (
        '<details class="fold" data-fold="cb:1" open><summary>context</summary><div class="body md">why it asks</div>'
        '<details class="fold infull" data-fold="full:1"><summary>in full</summary><div>all of it</div></details>'
        "</details>"
    )
    got = ticket.item(f'<div class="mailrow" data-msg="m1">{fold}<p>rest</p></div>', page=True)
    assert "why it asks" not in str(got["html"]) and "rest" in str(got["html"])
    assert "why it asks" in str(got["context"]) and "all of it" not in str(got["context"])
    assert "The reviewer’s full notes" in str(got["full"]) and "all of it" in str(got["full"])


def _card(cid: str, **kw):
    v = queue_view(queue(), NOW)
    c = next(c for g in ("in_progress", "up_next") for c in v[g] if c["id"] == cid)
    return {**c, **kw}


def _render(c, **kw) -> str:
    return str(templates.env.get_template("queue_ticket.html").module.ticket(c, **kw))


def _controls(html: str) -> set[tuple[str, str]]:
    """Each press a drawn card carries, as `(data-act, what it acts on)`."""
    out = set()
    for tag in re.findall(r"<(?:button|a|summary)\b[^>]*>", html):
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if act := a.get("data-act") or a.get("data-menu"):
            out.add((act, a.get("data-ref") or a.get("data-msg") or ""))
    return out


def test_every_row_and_note_control_of_the_old_page_is_there():
    row = '<div class="mailrow" data-msg="n1"><button data-act="dismiss" data-msg="n1">x</button></div>'
    note = {"id": "n1", "html": row, "kind": "note", "on": ""}
    for cid in ("s#TD-10", "s#TD-20"):
        c = _card(cid, wants={"read": {"fyi": [note]}, "n": {"read": 1, "decide": 0, "do": 0}})
        had = _controls(str(templates.env.get_template("queue_card.html").module.card(c)))
        new = _render(c, page=True)
        assert had and had <= _controls(new), had - _controls(new)
        assert "1 note" in new and "Dismiss all" in new and 'data-fold="' + cid + ':read" open' in new


def test_the_page_draws_the_open_entries_as_one_list_and_folds_the_done():
    html = _render(_card("s#TD-10"), page=True)
    assert "What’s left" in _render(_card("s#TD-20"), page=True)
    assert 'data-fold="s#TD-10:done:all"' in html and "1 done" in html and "open>" not in html.split("done:all")[1][:40]
    assert 'class="qrows"' not in html  # TD-10's one row is archived
    twenty = _render(_card("s#TD-20"), page=True)
    assert "1 open, indented under the entry each is part of" in twenty and 'data-qid="s#TD-21"' in twenty


def test_the_page_card_has_plain_words_where_the_queue_links_and_no_moves():
    c = _card("s#TD-20")
    html, q = _render(c, page=True), _render(c)
    assert "data-cardhref" not in html and "data-cardhref" in q
    assert 'data-move="' not in html and "data-entries=" not in html


@pytest.mark.parametrize(
    "c, words",
    [
        ({"wants": {"decide": [{"id": "m"}]}, "top": {"qid": "a"}, "rows": []}, ""),
        (
            {
                "wants": {"decide": [{"id": "m"}]},
                "top": {"qid": "a", "state": "in review #1"},
                "rows": [],
                "group": "waiting",
                "wait": {"column": "Dec 22", "phrase": "waits until Dec 22"},
            },  # fmt: skip
            "Held up by your answer, one review and a date, Dec 22",
        ),
        ({"wants": {}, "top": {"qid": "a", "state": "in review #1"}, "rows": []}, ""),
    ],
)
def test_why_a_card_is_held_up_is_said_where_a_question_stands_beside_other_waits(c, words):
    assert ticket.held_up(c) == words
