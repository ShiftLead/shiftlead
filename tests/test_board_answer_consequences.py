"""TD-3269, design §4.5a *Queue card: answers, Answer…* and *Due strip / Inbox board row: answers*, §4.10 *The answers'
split*: a board item's answers show what each leads to — beside its button and in its `title` — on the Queue card, the
card's page and the Inbox's board row, as a mail entry's do. The reader splits each `Answers:` line on its first ` — `;
the row carries the split, nothing stored changes, and a press still sends the label."""

from __future__ import annotations

import re
from datetime import date

from test_queue_item_shape import card, inbox
from test_ui_board import host, item, report
from test_ui_inbox import entry

from sessionorc import ledgerboard as lb
from shiftlead import stage_end
from shiftlead.ui import inbox as inbox_mod
from shiftlead.ui.app import board_rows

BACK = "Back to Build — a session takes it back to this stage"
LINE = (
    "decide 2026-12-14 (session `s-1` on kmaster) — **TD-3196 stopped at its limit: will a session carry on?** "
    "Context: TD-3196. Due: 2026-12-16. "
    f"Answers: {stage_end.CARRY_ON} (default) | {BACK}."
)


def _read(line: str) -> dict:
    """The line as the board's reader gives it: its answers, consequences and default from ledgerboard's own split."""
    for name, body in lb.split_board(f"- [ ] {line}\n").items():
        if name.endswith(".md") and name != "README.md":
            rec = lb.item_record(lb.parse_item(body, name), date(2026, 12, 15))
            return {k: rec[k] for k in ("answers", "consequences", "default")}
    raise AssertionError("the line did not split")


def _row(tmp_path, monkeypatch) -> dict:
    host(tmp_path, monkeypatch)
    root = tmp_path / "shiftlead"
    it = {**item(3, LINE, "2026-12-16", "due today"), "kind": "decide", "key": "0d026b48", **_read(LINE)}
    (row,) = board_rows(report(root, it), {str(root.resolve()): {"name": "shiftlead", "label": "shiftlead"}})
    return {**row, "key": "board:0d026b48"}


def _carry() -> str:
    return stage_end.CARRY_ON.split(" — ", 1)[1]


def test_a_stage_end_decide_line_carries_each_answers_consequence_beside_its_label(tmp_path, monkeypatch):
    row = _row(tmp_path, monkeypatch)
    assert row["answers"] == ["Carry on", "Back to Build"] and row["default"] == "Carry on"
    assert row["consequences"] == [_carry(), "a session takes it back to this stage"]


def test_the_queue_card_draws_each_consequence_beside_its_button_and_in_its_title(tmp_path, monkeypatch):
    html = card(_row(tmp_path, monkeypatch), "decide")
    ans = html[html.index("qanswers") :]
    carry = re.search(r'<span class="qans"><button[^>]*data-answer="Carry on"[^>]*>(.*?)</span></span>', ans, re.S)
    assert carry and f'title="{_carry()}"' in carry.group(0)
    assert f'</button><span class="st alead">{_carry()}</span>' in carry.group(0)
    back = re.search(r'<button[^>]*data-answer="Back to Build"[^>]*>', ans).group(0)
    assert 'title="a session takes it back to this stage"' in back
    # the press sends the label, never the stored line
    assert 'data-answers=\'["Carry on", "Back to Build"]\'' in ans


def test_the_inbox_board_row_draws_each_consequence_beside_its_button_and_in_its_title(tmp_path, monkeypatch):
    page = inbox(_row(tmp_path, monkeypatch))
    group = page[page.index('aria-label="this item\'s answers"') :]
    group = group[: group.index("</div>")]
    carry = re.search(r'<button[^>]*data-answer="Carry on"[^>]*>', group).group(0)
    assert f'title="{_carry()}"' in carry
    assert f'<span class="st alead">{_carry()}</span>' in group
    assert '<span class="st alead">a session takes it back to this stage</span>' in group


def test_an_answer_with_no_consequence_draws_none_and_keeps_its_label_as_its_title(tmp_path, monkeypatch):
    row = {**_row(tmp_path, monkeypatch), "answers": ["Keep", "Drop"], "consequences": ["", ""], "default": ""}
    for html in (card(row, "decide"), inbox(row)):
        assert 'class="st alead"' not in html
        assert re.search(r'data-answer="Keep"[^>]*title="Keep"', html)


def test_the_consequences_keep_step_with_the_answers_the_row_keeps():
    # a blank answer is dropped from `answers`, and its consequence with it; a short list is padded with ''
    it = {"answers": ["A", " ", "B", "C"], "consequences": ["leads a", "x", "leads b"]}
    assert inbox_mod.board_consequences(it) == ["leads a", "leads b", ""]
    assert inbox_mod.board_consequences({"answers": ["A"], "consequences": None}) == [""]


def test_a_mail_answers_title_repeats_its_consequence():
    e = entry("m-1", "ask", text="Which account?", answers=["work", "home"], consequences=["the paid seat", ""])
    html = card(e, "decide")
    assert re.search(r'data-index="0"[^>]*title="the paid seat"', html)
    assert not re.search(r'data-index="1"[^>]*title=', html)
