"""**An item marked Not clear still takes its answers** (design §4.4 *Decide*, *Lift the hold is a lift on the press*
case (b), *Where Lift the hold is drawn*; §4.9c *The person may answer meanwhile*; TD-3455): Not clear answers nothing,
so until the question is rewritten its board item takes one of its own answers, and **Lift the hold** passes a claim
on the entry — the rewriting session's — while a claim on the item's own `board:<key>` still refuses both.

The presses run through the real RPCs, with a live unattended record holding an unexpired claim on the entry."""

from __future__ import annotations

import html as html_mod
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _v3board import item as v3_item
from _v3board import ref_of, write_board
from conftest import served
from test_board import _registered
from test_ledger_lift_press import ENTRY, git

from sessionorc import board, ledgerboard, queue
from sessionorc.client import AgentError, LocalClient

BOARD_HEAD = "# User attention\n\nFormat: `- [ ] …`\n\nPeople: paul\n\n## Needs the user\n\n"
FILLER = "2026-09-21 (n/a) — an unrelated item."
ASK = (
    "decide 2026-11-05 (session `designer-ao-1` on kmaster) — **Go on TD-190?** Say. Context: TD-190 decision (paul). "
    "Due: 2026-11-06. Answers: Go | Not yet | Something else: <what>. Lifts: Go | Something else: <what>."
)
ANSWERS = ["Go", "Not yet", "Something else: <what>"]
KEY = ref_of(ASK)
HOLDER = "w"  # the rewriting session's record name


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    root = tmp_path / "repo"
    (root / "docs" / "ledger").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 2\n")
    (root / "docs" / "ledger" / "TD-190.md").write_text(ENTRY.format(n=190, owner="grinder"))
    write_board(root, BOARD_HEAD + f"- [ ] {FILLER}\n- [ ] {ASK}\n")
    served(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    shutil.copytree(Path(__file__).resolve().parent.parent / "scripts", root / "scripts", dirs_exist_ok=True)
    return root


async def _home(agent, repo: Path, tmp_path: Path, monkeypatch) -> str:
    """`repo` registered and read once by the home, as the page's presses find it (`test_board._registered`)."""
    await _registered(agent, repo, tmp_path, monkeypatch)
    return str(repo)


async def _holder(me: LocalClient, agent, repo: Path, ref: str) -> str:
    """A live unattended record of the repo holding an unexpired claim on `ref` (the entry, or the item's key)."""
    w = (await me.call("create", name=HOLDER, dir=str(repo.parent), adapter="shell", argv=["bash", "--norc"]))["id"]
    agent.sessions[w].repo = str(repo)
    agent.sessions[w].unattended = True
    await me.call("progress", id=w, ref=ref, status="claimed", force=True)
    assert queue.held_claims(agent.sessions.values(), agent._repos, datetime.now(UTC))
    return w


async def _not_clear(me: LocalClient, root: str, repo: Path) -> None:
    await me.call("board_edit", board=str(repo / "docs/user_attention.md"), action="decide", key=KEY,
                  answer=board.NOT_CLEAR, answers=ANSWERS)  # fmt: skip


async def _decide(me: LocalClient, repo: Path, answer: str, **kw) -> dict:
    return await me.call("board_edit", board=str(repo / "docs/user_attention.md"), action="decide", key=KEY,
                         answer=answer, answers=ANSWERS, **kw)  # fmt: skip


def _origin(repo: Path, path: str) -> str:
    git(repo, "fetch", "-q", "origin")
    return git(repo, "show", f"origin/main:{path}")


def _closed(repo: Path) -> str:
    """The item's file as origin's archive holds it ("" where it is still open)."""
    git(repo, "fetch", "-q", "origin")
    names = git(repo, "ls-tree", "-r", "--name-only", "origin/main", "docs/user_attention/archive").split()
    hit = [n for n in names if n.endswith(f"{KEY.removeprefix('board:')}.md")]
    return git(repo, "show", f"origin/main:{hit[0]}") if hit else ""


@pytest.mark.integration
async def test_a_lifting_answer_after_not_clear_lifts_the_gate_in_one_decide_commit(agent, repo, tmp_path, monkeypatch):
    """After **Not clear** on the covering item, a decide of a lifting answer lifts the gate with that answer's label
    in the Log and closes the item, in the board decide's one commit under the decide form `check_cadence.py`
    accepts; a second **Not clear** is refused as already decided."""
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _holder(me, agent, repo, "TD-190")
        await _not_clear(me, root, repo)
        with pytest.raises(AgentError, match="already decided"):
            await _not_clear(me, root, repo)
        before = git(repo, "rev-parse", "origin/main")
        got = await _decide(me, repo, "Go")
    assert got["answer"] == "Go"
    entry = _origin(repo, "docs/ledger/TD-190.md")
    assert "**Blocked by:**" not in entry and 'gate lifted: decision (paul) — by paul; answer "Go"' in entry
    item = _closed(repo)
    assert "**Decided:**" in item and "— Go" in item and "kept waiting" not in item and board.NOT_CLEAR not in item
    assert git(repo, "rev-parse", "origin/main^") == before, "one commit"
    subject = git(repo, "log", "-1", "--format=%s", "origin/main")
    assert ledgerboard.EDIT_SUBJECT_RE.match(subject.removesuffix(f" (#{got['pr']})"))
    assert subject.startswith("shiftlead: decide ") and ": Go (session " in subject


@pytest.mark.integration
async def test_not_yet_after_not_clear_closes_it_kept_waiting_and_the_gate_stands(agent, repo, tmp_path, monkeypatch):
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _holder(me, agent, repo, "TD-190")
        await _not_clear(me, root, repo)
        await _decide(me, repo, "Not yet")
    assert "**Blocked by:** decision (paul)" in _origin(repo, "docs/ledger/TD-190.md")
    assert "kept waiting" in _closed(repo)


@pytest.mark.integration
async def test_a_form_filled_after_not_clear_lifts_where_its_form_does(agent, repo, tmp_path, monkeypatch):
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _holder(me, agent, repo, "TD-190")
        await _not_clear(me, root, repo)
        got = await _decide(me, repo, "cut the scope to the first case", form=2)
    assert got["answer"] == "Something else: cut the scope to the first case"
    entry = _origin(repo, "docs/ledger/TD-190.md")
    assert "**Blocked by:**" not in entry
    assert 'answer "Something else: cut the scope to the first case"' in entry


@pytest.mark.integration
async def test_lift_the_hold_after_not_clear_lifts_past_a_claim_on_the_entry(agent, repo, tmp_path, monkeypatch):
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _holder(me, agent, repo, "TD-190")
        await _not_clear(me, root, repo)
        got = await me.call("ledger_decide", repo=root, id="TD-190", lift=True)
    assert got == {"repo": root, "id": "TD-190", "lifted": True}
    assert "**Blocked by:**" not in _origin(repo, "docs/ledger/TD-190.md")
    assert re.search(r"\*\*Closed:\*\* \S+ — lifted", _closed(repo))


@pytest.mark.integration
async def test_a_claim_on_the_items_own_key_refuses_both_naming_the_holder(agent, repo, tmp_path, monkeypatch):
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _not_clear(me, root, repo)
        await _holder(me, agent, repo, KEY)
        head = git(repo, "rev-parse", "origin/main")
        with pytest.raises(AgentError, match=f"{KEY} is being acted on by {HOLDER}"):
            await _decide(me, repo, "Go")
        with pytest.raises(AgentError, match=f"{KEY} is being acted on by {HOLDER}"):
            await me.call("ledger_decide", repo=root, id="TD-190", lift=True)
    git(repo, "fetch", "-q", "origin")
    assert git(repo, "rev-parse", "origin/main") == head


@pytest.mark.integration
async def test_an_item_decided_with_other_words_still_refuses_a_decide_and_a_held_lift(
    agent, repo, tmp_path, monkeypatch
):
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _holder(me, agent, repo, "TD-190")
        # an open decided line with other words: a Reply that is no answer of the item cannot make one, so the
        # line is decided on origin by hand, as a session's own decide would leave it
        it = v3_item(repo, KEY)
        f = repo / "docs" / "user_attention" / it.path
        f.write_text(ledgerboard.edit_item(it.raw, "decide", answer="Something else: ask again", by="paul"))
        git(repo, "commit", "-qam", "decided by hand")
        git(repo, "push", "-q", "origin", "main")
        with pytest.raises(AgentError, match="already decided"):
            await _decide(me, repo, "Go")
        with pytest.raises(AgentError, match=f"{KEY} is being acted on by {HOLDER}"):
            await me.call("ledger_decide", repo=root, id="TD-190", lift=True)


# -- the write's own check, on the found item --------------------------------------------------------------------------


def _item(tmp_path, said: str | None, context: str = "TD-190 decision (paul)", kind: str = "decide"):
    text = ASK.replace("Context: TD-190 decision (paul).", f"Context: {context}.").replace("decide ", f"{kind} ", 1)
    write_board(tmp_path, f"# User attention\n\n- [ ] {text}\n")
    it = v3_item(tmp_path, ref_of(text))
    if said is not None:
        f = tmp_path / "docs" / "user_attention" / it.path
        f.write_text(ledgerboard.edit_item(it.raw, "decide", answer=said, by="paul"))
        it = v3_item(tmp_path, ref_of(text))
    return it


@pytest.mark.unit
def test_either_not_clear_text_reads_as_no_answer_and_takes_only_the_items_own_answers(tmp_path):
    assert board.said_not_clear(board.NOT_CLEAR) and board.said_not_clear(f"  {board.LEDGER_NOT_CLEAR} ")
    assert not board.said_not_clear("Go") and not board.said_not_clear("")
    for said in (board.NOT_CLEAR, board.LEDGER_NOT_CLEAR):
        it = _item(tmp_path, said)
        assert board.reanswers_not_clear(it)
        for answer in ("Go", "Something else: cut it"):
            assert answer in board.edit_item(it, "decide", answer=answer, today="2026-11-07")
        for answer in (board.NOT_CLEAR, "anything else"):
            with pytest.raises(board.Refused, match="already decided"):
                board.edit_item(it, "decide", answer=answer)
        with pytest.raises(board.Refused, match=f"{board.item_ref(it)} is being acted on by w"):
            board.edit_item(it, "decide", answer="Go", holder={"id": "ao-w", "name": "w"})
    # no gate in the Context, another kind, or other words: decided as before
    for it in (_item(tmp_path, board.NOT_CLEAR, context="TD-190"), _item(tmp_path, "Not yet")):
        assert not board.reanswers_not_clear(it)
        with pytest.raises(board.Refused, match="already decided"):
            board.edit_item(it, "decide", answer="Go")


# -- Lift the hold's stamp over a Not clear line (`queue.lift_here`) ---------------------------------------------------


def _lines(said: str) -> dict:
    item = {"key": "board:0000000a", "kind": "decide", "decided": {"text": said, "date": "2026-12-17"},
            "decided_by": "paul", "refs": ["TD-190"], "parts": [], "session": "s"}  # fmt: skip
    return {"repo": [{"items": [item]}]}


@pytest.mark.unit
@pytest.mark.parametrize("said", [board.NOT_CLEAR, board.LEDGER_NOT_CLEAR, "Not yet"])
def test_lift_here_over_a_not_clear_line_reads_a_claim_on_the_line_alone(said):
    member = {"repo": "repo", "id": "TD-190", "owner": "grinder", "blocked_by": ["decision (paul)"]}
    entries = {"repo#TD-190": member}
    boards = _lines(said)
    lines = queue.open_decided_lines(boards, entries, {}, person_only=True)
    assert lines and lines[0][0]["said"] == said

    def here(claims, live=None):
        return queue.lift_here(member, lines, claims, live or {}, boards, entries, "repo")

    assert here({}) is True
    nc = board.said_not_clear(said)
    assert here({"repo#TD-190": "ao-w"}) is nc, "a claim on the entry hides it only over an ordinary line"
    assert here({"board:0000000a": "ao-w"}) is False
    assert here({}, {"s": "ao-s"}) is False, "the line's live recorded session holds it"


@pytest.mark.integration
async def test_an_answer_on_the_entry_still_refuses_where_either_not_clear_line_covers_it(agent, repo, tmp_path,
                                                                                          monkeypatch):  # fmt: skip
    """`ledger_decide` without `lift` writes a decided line that lifts nothing: refused where the board's Not clear
    covers the entry's gate, and where the entry's own Not clear (`Context: TD-n`) names it."""
    root = await _home(agent, repo, tmp_path, monkeypatch)
    async with LocalClient() as me:
        await _not_clear(me, root, repo)
        with pytest.raises(AgentError, match="TD-190 is already decided on repo's board"):
            await me.call("ledger_decide", repo=root, id="TD-190", go=True)
        await _decide(me, repo, "Not yet")  # the item closed, kept waiting: the entry asks on its own row again
        await me.call("ledger_decide", repo=root, id="TD-190", words=board.LEDGER_NOT_CLEAR)
        with pytest.raises(AgentError, match="TD-190 is already decided on repo's board"):
            await me.call("ledger_decide", repo=root, id="TD-190", go=True)


# -- the row: its answers under *decided: Not clear…* (§4.5 screen 6, TD-3455) -----------------------------------------


def _row(tmp_path, said: str | None, context: str = "TD-190 decision (paul)") -> dict:
    from sessionorc import workorders
    from shiftlead.ui import inbox

    _item(tmp_path, said, context)
    (row,) = inbox.board_rows(workorders.read_boards(tmp_path, fetch=False))
    return row


def _html(row: dict, mode: str, section: str) -> str:
    from shiftlead.ui.app import templates

    mod = templates.get_template("inbox_row.html").make_module({"mode": mode})
    return str(mod.board({**row, "waiting_on": "waiting on designer-ao-1"}, section))


LINE = "being rewritten — you can still answer it as it was"


@pytest.mark.unit
def test_the_reader_marks_a_not_clear_item_that_asks_a_gate_and_it_waits_in_no_count(tmp_path):
    from shiftlead.ui import inbox

    for said in (board.NOT_CLEAR, board.LEDGER_NOT_CLEAR):
        row = _row(tmp_path, said)
        assert row["reanswer"] is True and row["answers"] == ANSWERS
        assert inbox.board_waits(row), "under Waiting on them: in no count"
    assert _row(tmp_path, "Not yet")["reanswer"] is False
    assert _row(tmp_path, board.NOT_CLEAR, context="TD-190")["reanswer"] is False
    assert _row(tmp_path, None)["reanswer"] is False


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["inbox", "card"])
def test_the_row_draws_its_answers_under_decided_not_clear_and_no_second_not_clear(tmp_path, mode):
    html = _html(_row(tmp_path, board.NOT_CLEAR), mode, "waiting")
    assert f"decided: {board.NOT_CLEAR}" in html and LINE in html
    assert html.index(f"decided: {board.NOT_CLEAR}") < html.index(LINE)
    sugg = html[html.index('class="row gap wrap sugg"') :]
    labels = [
        html_mod.unescape(re.sub(r"<[^>]+>", "", b)).strip()
        for b in re.findall(r"<button[^>]*>.*?</button>", sugg, re.S)
    ]
    assert labels[:3] == ["“Go”", "“Not yet”", "Something else…"], labels
    assert ">Not clear<" not in html and 'data-answer="Go"' in html and 'data-board-act="decide"' in html
    # an ordinary decided row draws as before: its decided line, no answers, no such line
    plain = _html(_row(tmp_path, "Not yet"), mode, "waiting")
    assert "decided: Not yet" in plain and LINE not in plain and 'class="row gap wrap sugg"' not in plain


@pytest.mark.unit
def test_a_whole_card_item_draws_them_in_its_answer_bar_without_not_clear(tmp_path):
    row = {**_row(tmp_path, board.NOT_CLEAR), "want": "decide"}
    html = _html(row, "card", "needs")
    bar = html[html.index('class="row gap wrap sugg qanswers"') :]
    assert 'data-answer="Go"' in bar and 'data-answer="Not yet"' in bar and ">Not clear<" not in bar
    assert LINE in html
    # under a press's mark the row reads its press: no answers, no line
    applying = _html({**row, "applying": {"act": "decide"}}, "card", "needs")
    assert LINE not in applying and 'data-answer="Go"' not in applying
