"""TD-4342, design §4.5 *Page loads* (*A ticket sends what it shows*): the Queue is sent a ticket's row and a grouped
step's line without what its stylesheet would hide, the card's page is sent all of it, and nothing shown goes."""

from __future__ import annotations

import re

import pytest
from test_queue_item_shape import card as drawn
from test_ticket_card import _kinds
from test_ui_board import item, report
from test_ui_inbox import entry

from shiftlead.ui import ticket
from shiftlead.ui.app import board_rows

pytestmark = pytest.mark.unit

GONE = ('class="row gap wrap mhead"', 'class="fold', "mfoot", 'class="qrule"', 'class="st alead"')
BUTTON = re.compile(r"<(?:button|a)\b[^>]*>(.*?)</(?:button|a)>", re.S)


def _labels(markup: str) -> list[str]:
    bar = markup[markup.index('class="row gap wrap qabar"') :] if 'class="row gap wrap qabar"' in markup else ""
    return [" ".join(re.sub(r"<[^>]+>", " ", body).split()) for body in BUTTON.findall(bar)]


def _kind(tmp_path, monkeypatch, want_name: str) -> tuple[str, str]:
    return next((html, want) for name, html, want in _kinds(tmp_path, monkeypatch) if name == want_name)


def _mail() -> tuple[str, str]:
    text = "Which account?\n\nThe long context of it, folded."
    e = entry("m-1", "ask", text=text, answers=["work", "home"], consequences=["the paid seat", "the free one"])
    return str(drawn(e, "decide")), "decide"


def _act(tmp_path) -> str:
    """A board line of kind `act`, the grouped steps' own: **Done** in its answer row."""
    root = tmp_path / "samscrape"
    line = {**item(9, "press the button. Due: 2026-09-20.", "2026-09-20", "2d"), "kind": "act"}
    (row,) = board_rows(report(root, line))
    row["start"] = {"repo": "s", "ref": "TD-9", "card": "s#TD-9", "item": "TD-9", "own": False}  # its own Start session
    return str(drawn(row, "do"))


def _rows(tmp_path, monkeypatch):
    for name in ("board decide", "ledger decision"):
        yield (name, *_kind(tmp_path, monkeypatch, name))
    yield ("board act", _act(tmp_path), "do")
    yield ("mail", *_mail())


def test_the_queue_leaves_out_what_a_ticket_hides_and_the_cards_page_is_sent_it(tmp_path, monkeypatch):
    seen = set()
    for name, before, want in _rows(tmp_path, monkeypatch):
        queue = str(ticket.item(before, want, "/card/x")["html"])
        got = ticket.item(before, want, page=True)
        page = str(got["html"]) + str(got["context"]) + str(got["full"])
        for gone in GONE:
            assert gone not in queue, (name, gone)
        for kept in GONE:
            # the context's fold is moved to the page's *About the question* panel, not dropped
            if kept in before and kept != 'class="fold':
                assert kept in page, (name, kept)
                seen.add(kept)
        assert "sentence" in queue, name
    assert seen >= {'class="row gap wrap mhead"', "mfoot", 'class="qrule"', 'class="st alead"'}, seen
    # the consequence a button drops is said above the buttons
    assert '<p class="qlead">Work: the paid seat.</p>' in str(ticket.item(*_mail())["html"])


def test_a_steps_line_sends_done_alone_and_a_moved_repos_not_yet_beside_it(tmp_path, monkeypatch):
    before = _act(tmp_path)
    line = str(ticket.item(before, "do", line=True)["html"])
    for gone in (*GONE, "leads", "qlead", "qdetails", "data-pxl"):
        assert gone not in line, gone
    assert _labels(line) == ["Done"] and len(_labels(before)) > 1
    moved = entry("ledger:s:TD-9", "ledger · yours")
    moved.update(row="ledger", root="s", name="s", id="TD-9", title="a step", why="yours", home="queue", look=False,
                 moved=True, step=True, not_yet=True, later=None, tomorrow="2026-09-20")  # fmt: skip
    before = str(drawn(moved, "do"))
    line = str(ticket.item(before, "do", line=True)["html"])
    assert _labels(line)[0] == "Done" and set(_labels(line)) == {"Done", "Not yet"}, _labels(line)
    assert 'class="input notyetdate"' in line and "data-notyet" in line


@pytest.mark.parametrize("line", [False, True])
def test_nothing_a_row_shows_is_dropped(tmp_path, monkeypatch, line):
    """Every line a ticket's row and a step's line draw under the sentence: the place for a press's error, empty or with
    the home's held words, the person's replies, *decided:*, *holds* and the press lines."""
    before = _act(tmp_path)
    extra = (
        '<div class="st boardreply">paul, 2026-09-20: not yet sure</div>'
        '<div class="st decided">decided: go · 2026-09-20</div>'
        '<div class="st holds">holds <a class="holdsref" href="/card/s%23TD-9">TD-9</a></div>'
        '<div class="row gap wrap stuckline"><span class="st">stuck on it</span></div>'
        '<div class="qpress qp-idle" role="status">You answered: <strong>go</strong>.</div>'
        '<div class="st rowerr" role="alert" data-op="op-1" data-words="done">could not write it</div>'
    )
    bar = '<div class="row gap wrap qabar">'
    assert bar in before
    for row in (before, before.replace(bar, extra + bar)):
        got = str(ticket.item(row, "do", line=line)["html"])
        for shown in re.findall(r'<div class="(?:body(?: md)?|subj) sentence">.*?</div>', before, re.S):
            assert shown in got
        assert 'class="st rowerr"' in got
        if extra in row:
            assert extra in got
