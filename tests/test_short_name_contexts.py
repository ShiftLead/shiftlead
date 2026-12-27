"""A board line's words, a `Context:`, a ledger row and mail are read by their own repo's prefixes and no others
(design §4.4 *Whose prefixes a bare id is read by*; TD-3604, the third review): a `Closed:` reason's ids, the gate a
`Context:` names and the design link."""

from types import SimpleNamespace

import pytest
from test_board_lift import ASKED, _push, git, repo  # noqa: F401 — `repo` is a fixture
from test_queue import _cards, _entry, _repo
from test_queue_board_hold import _board, _closed, _row, _worker

from sessionorc import agent_mail, board, entryid, ledgerboard, queue, workorders
from shiftlead import stage_audit_end
from shiftlead.ui import inbox
from shiftlead.ui.queue import DESIGN_KEY, covered, covered_by, design_link, item_home, line_names

WORDS = ["see PR-12: done", "see SHA-256 note", "see UTF-8"]


@pytest.fixture(autouse=True)
def _forget_prefixes(monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {})
    monkeypatch.setattr(entryid, "_REPO_IDS", {})


def _named(repo_name: str, *prefixes: str) -> None:
    entryid._REPO_PREFIXES[repo_name] = prefixes


@pytest.mark.unit
@pytest.mark.parametrize("reason", WORDS)
def test_a_closed_reasons_ordinary_words_are_no_ids(reason):
    assert workorders.carried_to(reason) == []


@pytest.mark.unit
def test_a_closed_reasons_ids_are_read_by_the_boards_repos_prefixes():
    named = ("SL", "TD")
    assert workorders.carried_to("see SL-4 and TD-3", named) == ["SL-4", "TD-3"]
    assert workorders.carried_to("see LB-4", named) == []  # another repo's name changes nothing here
    assert workorders.carried_to("carried to ledgerboard#LB-4") == ["ledgerboard#LB-4"]  # by its shape


@pytest.mark.unit
@pytest.mark.parametrize("word", ["PR-12", "SHA-256", "UTF-8"])
def test_a_line_closed_see_ordinary_words_holds_its_claimed_entry_as_before(tmp_path, word):
    held = _entry(5, "the held one", Priority="High", Blocked_by="decision (paul)", Added="2026-10-01")
    root, r = _repo(tmp_path, "r", [held])
    r["boards"] = _board(root, _closed("TD-005", f"see {word}: a session is on it", decided="Go (2026-10-15)"))
    assert r["boards"]["boards"][0]["carried"][0]["to"] == []
    rec = _worker("ao-r-grinder", "TD-005")
    rec.repo = rec.dir = root
    assert _row(_cards({root: r}, [rec], questions=[]), "r#TD-005")["state"] == "answered — waiting on grinder"


# -- a `Context:`'s gate, outside the reading that scoped it -----------------------------------------------------


@pytest.mark.unit
def test_a_design_answered_on_the_board_is_found_under_a_short_name():
    order = {"context": "SL-004 decision (paul)", "refs": ["SL-004"]}
    assert workorders.design_of(order) == "SL-004"
    assert workorders.design_of({"context": "LB-004 decision (paul)", "refs": []}) is None


@pytest.mark.unit
def test_a_case_d_line_is_read_by_its_repos_prefixes():
    item = {"kind": "decide", "context": "SL-004 decision (paul)", "key": "board:00000001", "refs": ["SL-004"]}
    boards = {"r": [{"people": ["paul"], "items": [item]}]}
    assert queue._case_d_lines(boards, "r") == (("SL-004", (), "board:00000001"),)


@pytest.mark.unit
def test_a_line_marked_not_clear_takes_its_answers_again_under_a_short_name():
    said = board.NOT_CLEAR
    assert board.reanswers("decide", said, "SL-004 decision (paul)", ["SL-004"])
    assert not board.reanswers("decide", said, "PR-12 decision (paul)", [])


@pytest.mark.unit
@pytest.mark.parametrize("offered", [True, False], ids=["answers", "gate-alone"])
def test_a_go_on_a_short_name_line_lifts_its_entrys_gate(repo, offered):  # noqa: F811
    """With no `Answers:`, *Go* is offered only where the `Context:` names one entry and a gate, which the write
    reads by the repo's prefixes."""
    _named("repo", "SL", "TD")
    led = repo / "docs" / "ledger"
    (led / "README.md").write_text("# Ledger\n\nLedgerboard: 4\nPrefix: SL\n")
    entry = (led / "TD-190.md").read_text().replace("TD-190", "SL-190")
    (led / "TD-190.md").unlink()
    (led / "SL-190.md").write_text(entry)
    line = ASKED.replace("TD-190", "SL-190")
    if not offered:
        line = line.replace(" Answers: Go | Not yet.", "")
    _push(repo, [line])
    key = "board:" + ledgerboard.key_id(ledgerboard.item_key("- [ ] " + line))
    assert board.write_back(repo, None, "", "decide", answer="Go", key=key)["commit"]
    git(repo, "fetch", "-q", "origin")
    assert "decision (paul)" not in git(repo, "show", "origin/main:docs/ledger/SL-190.md").split("**Ask:**")[0]


@pytest.mark.unit
def test_not_clear_on_a_short_name_line_writes_the_board_alone(repo):  # noqa: F811
    """As on a `TD` line: the write finds the line's entry in its `Context:`, and so writes nothing to the ledger."""
    _named("repo", "SL", "TD")
    led = repo / "docs" / "ledger"
    (led / "README.md").write_text("# Ledger\n\nLedgerboard: 4\nPrefix: SL\n")
    entry = (led / "TD-190.md").read_text().replace("TD-190", "SL-190")
    (led / "TD-190.md").unlink()
    (led / "SL-190.md").write_text(entry)
    line = ASKED.replace("TD-190", "SL-190")
    _push(repo, [line])
    before = git(repo, "rev-parse", "origin/main")
    key = "board:" + ledgerboard.key_id(ledgerboard.item_key("- [ ] " + line))
    board.write_back(repo, None, "", "decide", answer=board.NOT_CLEAR, key=key)
    git(repo, "fetch", "-q", "origin")
    changed = git(repo, "diff", "--name-only", before, "origin/main").splitlines()
    assert changed and not [p for p in changed if p.startswith("docs/ledger/")]


# -- the design link ---------------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("tid", ["TD-003", "SL-004"])
def test_a_ledger_row_and_mail_link_their_entrys_design(tid):
    _named("r", "SL", "TD")
    index = {DESIGN_KEY + f"r#{tid}": ("7", "")}
    row = {"row": "ledger", "id": tid, "name": "r"}
    mail = {"kind": "ask", "id": "m1", "about": tid, "repo": "r"}
    assert design_link(row, index)["design_pr"] == 7
    assert design_link(mail, index)["design_pr"] == 7


# -- the Queue page's own readers, which took the prefixes for a repo's name -------------------------------------


@pytest.mark.unit
def test_the_queue_places_a_row_that_names_a_short_name_entry_on_its_card():
    _named("r", "SL", "TD")
    index = {"r#SL-004": ("r#SL-004", "r#SL-004")}
    line = {"row": "board", "kind": "decide", "repo_name": "r", "context": "SL-004 decision (paul)", "parts": []}
    assert line_names(line) == {"r#SL-004"}
    assert covered(line) == ["r#SL-004"]
    assert covered_by({"name": "r", "id": "SL-004"}, {"r#SL-004"})
    red = {"row": "red_pr", "repo": "r", "title": "SL-004: a title"}
    for row in (line, red):
        assert item_home(row, index)["on_card"] == "r#SL-004", row["row"]


@pytest.mark.unit
def test_an_audits_reason_is_read_by_its_repos_prefixes():
    _named("r", "SL", "TD")
    _named("other", "LB", "TD")
    assert stage_audit_end.named("filed SL-12 and LB-4", "r") == ["SL-12"]


@pytest.mark.unit
def test_a_hand_offs_outcome_keeps_pictures_for_its_repos_ids_alone(tmp_path, monkeypatch):
    _named("r", "SL", "TD")
    (tmp_path / "d").mkdir()
    kept: list[list[str]] = []
    monkeypatch.setattr(agent_mail.paths, "attachments_dir", lambda: tmp_path)
    monkeypatch.setattr(agent_mail.agent_common, "claim_entries", lambda folder, name, ids, at: kept.append(ids))
    handed = SimpleNamespace(entry={"repo": "r"}, draft="d", id="m-1")
    agent_mail.MailMixin._keep_pictures(None, handed, "filed SL-4; the UTF-8 and PR-12 words")
    assert kept == [["SL-4"]]


@pytest.mark.unit
def test_a_restart_rows_search_words_name_its_short_name_entry():
    _named("r", "SL", "TD")
    row = {"row": "restart", "repo": "r", "name": "g", "text": "restart wanted · SL-4 — a reason"}
    assert any("SL-004" in searched for _, _, searched, _, _ in inbox.row_words(row))
