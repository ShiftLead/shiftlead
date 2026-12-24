"""A delegated answer on the board (ledgerboard v3.4, TD-1939): a `Decided:` written `by <delegate> for <person>
(<scope>)` is read as the person's answer, and every place that draws who answered names the delegate and its scope
beside it (design §4.4 *Board write-back*, §4.5 screen 6 and screen 12)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from _v3board import ref_of, write_board  # noqa: E402 — tests/ is on the path

from sessionorc import ledgerboard, workorders
from sessionorc import queue as queue_mod
from shiftlead.ui import inbox

OPEN = (
    "- [ ] decide 2026-11-10 (session n/a) — **Merge TD-90's PR?** Context: TD-90 decision (paul). Due: 2026-11-20. "
    "Answers: Merge | Hold. Decided: Merge (by paul) (2026-11-12)."
)
CLOSED = (
    "- [x] decide 2026-11-01 (session n/a) — **Ship TD-70's parts?** Context: TD-70 decision (paul). "
    "Due: 2026-11-02. Answers: Go | Not yet. Decided: Go (by paul) (2026-11-04). Closed: 2026-11-04 — lifted."
)
PLAIN = (
    "- [x] decide 2026-11-01 (session n/a) — **Keep TD-71?** Context: TD-71 decision (paul). "
    "Due: 2026-11-02. Answers: Keep | Drop. Decided: Keep (by paul) (2026-11-05). Closed: 2026-11-05 — lifted."
)


def _delegate(root: Path, text: str) -> None:
    """Rewrite the one item file holding `text`'s `Decided:` as a delegated answer: director for paul (merge-line)."""
    hits = [p for p in (root / "docs" / "user_attention").rglob("*.md") if text in p.read_text(encoding="utf-8")]
    assert len(hits) == 1, hits
    body = hits[0].read_text(encoding="utf-8")
    old = next(ln for ln in body.splitlines() if ln.startswith("**Decided:**"))
    date, _, said = old.removeprefix("**Decided:** ").partition(" by paul — ")
    new = f"**Decided:** {date} by director for paul (merge-line) — {said}"
    hits[0].write_text(body.replace(old, new), encoding="utf-8")


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    write_board(root, "\n".join(["# Board", "", OPEN, CLOSED, PLAIN, ""]))
    _delegate(root, "Merge TD-90's PR?")
    _delegate(root, "Ship TD-70's parts?")
    return root


@pytest.mark.unit
def test_the_reading_keeps_a_delegated_answer_the_persons_and_names_its_delegate_and_scope(tmp_path):
    """An open item's record and a closed one's `carried` row read `decided_by` as the person, with the delegate and
    the scope beside it; a plain answer's carried row has neither key, as before v3.4."""
    (b,) = workorders.read_boards(_repo(tmp_path), fetch=False)["boards"]
    (it,) = b["items"]
    assert (it["decided_by"], it["decided_delegate"], it["decided_scope"]) == ("paul", "director", "merge-line")
    shipped, kept = sorted(b["carried"], key=lambda c: c["ref"])
    assert (shipped["decided_by"], shipped["decided_delegate"], shipped["decided_scope"]) == (
        "paul",
        "director",
        "merge-line",
    )
    assert kept["decided_by"] == "paul" and "decided_delegate" not in kept and "decided_scope" not in kept


@pytest.mark.unit
def test_a_delegated_answer_is_a_work_order_naming_its_delegate(tmp_path):
    """The work order of a decided line carries `delegate` and `scope` in `decided` for a delegated answer alone."""
    root = _repo(tmp_path)
    (order,) = workorders.orders(workorders.read_boards(root, fetch=False))
    assert order["id"] == ref_of(OPEN)
    assert order["decided"] == {"text": "Merge", "date": "2026-11-12", "delegate": "director", "scope": "merge-line"}


@pytest.mark.unit
def test_the_queues_board_lines_carry_the_delegate_and_scope(tmp_path):
    """`_board_lines`, open and closed alike, carry `delegate` and `scope`; `by` stays the person, so the hold reads
    the line as the person's answer."""
    reading = workorders.read_boards(_repo(tmp_path), fetch=False)
    lines = {ln["said"]: ln for ln in queue_mod._board_lines({"repo": reading["boards"]})}
    assert {s: (ln["by"], ln["delegate"], ln["scope"]) for s, ln in lines.items()} == {
        "Merge": ("paul", "director", "merge-line"),
        "Go": ("paul", "director", "merge-line"),
        "Keep": ("paul", None, None),
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    ("delegate", "scope", "words"),
    [
        ("director", "merge-line", "director for you (merge-line)"),
        ("director", None, "director for you"),
        (None, "merge-line", ""),
        ("  ", None, ""),
    ],
)
def test_delegated_for_names_the_delegate_and_its_scope(delegate, scope, words):
    assert inbox.delegated_for(delegate, scope) == words


@pytest.mark.unit
def test_a_board_rows_decided_line_names_the_delegate():
    """The board row's *decided: <text> · <date>* gains *· <delegate> for you (<scope>)*; a person's own, no `for`."""
    got = inbox._decided(
        {"decided": {"text": "Go", "date": "2026-11-12"}, "decided_delegate": "director", "decided_scope": "merge-line"}
    )
    assert got == {"text": "Go", "date": "Nov 12", "for": "director for you (merge-line)"}
    assert "for" not in inbox._decided({"decided": {"text": "Go", "date": "2026-11-12"}, "decided_by": "paul"})


@pytest.mark.unit
@pytest.mark.parametrize(
    ("line", "words"),
    [
        (
            {"said": "Go", "delegate": "director", "scope": "merge-line"},
            "director answered “Go” for you on the board (merge-line)",
        ),
        (
            {"said": "", "delegate": "director", "scope": "merge-line"},
            "director answered for you on the board (merge-line)",
        ),
        ({"said": "Go"}, "you answered “Go” on the board"),
        ({"said": ""}, "you answered on the board"),
    ],
)
def test_a_board_answers_foot_names_the_delegate(line, words):
    """The Queue's foot for a board answer (§4.5 screen 12 *A held entry the person has answered*)."""
    got = {"kind": "board", "asker": "s-1", "closed_at": "2026-11-12"}
    got["line"] = {"key": "board:1", "open": False, **line}
    now = datetime(2026, 11, 14, 12, tzinfo=UTC)
    assert inbox._held_answered(got, [], {"s-1": "grinder"}, now)["words"] == words


# TD-1957: the three places that draw who answered, each read end to end from the board's own reading, so that
# dropping the line in `board_hold`, `inbox_row.html` or `repo_part.html` that names the delegate fails a test here.

NOW = datetime(2026, 11, 14, 12, tzinfo=UTC)


def _own(tmp_path: Path) -> Path:
    """The same board with every answer the person's own: no line delegated."""
    root = tmp_path / "own"
    (root / "docs").mkdir(parents=True)
    write_board(root, "\n".join(["# Board", "", OPEN, CLOSED, PLAIN, ""]))
    return root


def _hold(root: Path) -> dict | None:
    reading = workorders.read_boards(root, fetch=False)
    member = {"repo": "repo", "id": "TD-90"}
    return queue_mod.board_hold(member, {"repo": reading["boards"]}, {}, NOW, claims={}, entries={}, live={})


@pytest.mark.unit
def test_board_hold_carries_the_delegate_and_scope_to_the_queues_foot(tmp_path):
    """`board_hold` copies a delegated line's `delegate` and `scope` into the held answer's `line`, so the Queue's
    foot names the delegate; a person's own answer's `line` has neither and reads *you answered*."""
    got = _hold(_repo(tmp_path))
    assert got is not None and (got["line"]["delegate"], got["line"]["scope"]) == ("director", "merge-line")
    words = inbox._held_answered(got, [], {}, NOW)["words"]
    assert words == "director answered “Merge” for you on the board (merge-line)"
    own = _hold(_own(tmp_path))
    assert own is not None and "delegate" not in own["line"] and "scope" not in own["line"]
    assert inbox._held_answered(own, [], {}, NOW)["words"] == "you answered “Merge” on the board"


def _inbox_html(root: Path) -> str:
    from shiftlead.ui.app import templates

    (row,) = inbox.board_rows(workorders.read_boards(root, fetch=False))
    return str(templates.env.get_template("inbox_row.html").module.row(row, "later"))


@pytest.mark.unit
def test_the_inbox_board_rows_html_names_the_delegate(tmp_path):
    """The Inbox board row of a delegated `Decided:` draws *decided: … · director for you (merge-line)*; a person's
    own answer draws no *for you*."""
    assert "decided: Merge · Nov 12 · director for you (merge-line)</div>" in _inbox_html(_repo(tmp_path))
    own = _inbox_html(_own(tmp_path))
    assert "decided: Merge · Nov 12</div>" in own and "for you" not in own


@pytest.mark.unit
def test_the_repo_pages_decided_line_names_the_delegate(tmp_path, monkeypatch):
    """The Repo page's decided-lines row (`repo_part.html`'s `order_row`) draws *decided … · <date> · director for
    you (merge-line)*; a person's own answer draws no *for you*."""
    from test_ui_repo_page import ORDER, client, fake, reading, rec

    root = str(tmp_path / "samscrape")

    def debt(decided: dict) -> str:
        r = {**reading(root), "work_orders": {"orders": [{**ORDER, "decided": decided}]}}
        html = (
            client(monkeypatch, tmp_path, fake({root: r}, [rec("g1", root, lane=["free-pick"])]))
            .get("/repo/samscrape")
            .text
        )
        row = html[html.index('id="debt"') :]
        row = row[row.index(f'id="order-{ORDER["id"]}"') :]  # its work-order row (TD-3362)
        return row[: row.index("</div>")]

    plain = {"text": "keep", "date": "2026-10-03"}
    assert "decided keep · 2026-10-03 · director for you (merge-line) ·" in debt(
        {**plain, "delegate": "director", "scope": "merge-line"}
    )
    own = debt(plain)
    assert "decided keep · 2026-10-03 ·" in own and "for you" not in own and "director" not in own


@pytest.mark.unit
def test_the_line_written_for_an_entrys_answer_is_told_from_one_answered_on_the_board(tmp_path):
    """The reading's press line follows the road an answer took (§4.5 screen 12 *After an answer*, TD-3496): the item
    `decided_file` writes for a ledger entry's answer is marked, open or closed; a line asked on the board is not."""
    root = _repo(tmp_path)
    text = ledgerboard.decided_file("Ship TD-95?", "TD-95", ["Go", "Not yet"], None, "Not yet", "2026-11-12")
    (root / "docs" / "user_attention" / "2026-11-12-95959595.md").write_text(text, encoding="utf-8")
    reading = workorders.read_boards(root, fetch=False)
    lines = {ln["said"]: ln.get("entry_answer", False) for ln in queue_mod._board_lines({"repo": reading["boards"]})}
    assert lines == {"Merge": False, "Go": False, "Keep": False, "Not yet": True}
    member = {"repo": "repo", "id": "TD-95", "blocked_by": ["decision (paul)"], "written": "2026-11-12T00:00:00+00:00"}
    got = queue_mod.board_hold(member, {"repo": reading["boards"]}, {}, NOW, claims={}, entries={}, live={})
    assert inbox._held_answered(got, [], {}, NOW)["road"] == "ledger"
