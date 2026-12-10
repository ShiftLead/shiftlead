"""TD-3131, design §4.9b *Acting by delegation* (`decide`), §4.4 *A delegated answer*, §4.4a `board_decide`, §4.7
`ao board decide` and `ao board list --json`'s `scope` and `granted`, §4.8 the `work` grant, §4.5a the Director card's
**delegate** (*decide* and the boards that grant it), §5 `director.delegate`: the director answers a board `decide`
item for the person where the item's own board grants its seat the item's scope, through the host agent."""

from __future__ import annotations

import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest
from _v3board import ref_of, write_board
from conftest import park_ticks, served

from sessionorc import board, director_work, ledgerboard, modes, workorders
from sessionorc import ledger as ledger_mod
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.client import LocalClient
from sessionorc.models import PERSON
from shiftlead import cli
from shiftlead.ui.settings_page import director_card, director_grants

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}
SEAT = "director"
WORDING = "decide 2026-12-01 (n/a) — **Keep the old wording?** Say. Due: 2026-12-20. Answers: Keep | Change."
FORMED = "decide 2026-12-01 (n/a) — **Which name?** Say. Due: 2026-12-20. Answers: Old | Other: <what>."
GATED = "decide 2026-12-01 (n/a) — **Go on TD-190?** Say. Context: TD-190 decision (paul). Due: 2026-12-20."
UNSCOPED = "decide 2026-12-01 (n/a) — **Pick a colour?** Say. Due: 2026-12-20. Answers: Red | Blue."
OTHER = "decide 2026-12-01 (n/a) — **Rename the page?** Say. Due: 2026-12-20. Answers: Yes | No."
ACT = "act 2026-12-01 (n/a) — **Tidy the notes.** Due: 2026-12-20."
LINES = (WORDING, FORMED, GATED, UNSCOPED, OTHER, ACT)
GATED_ENTRY = """## TD-190: A window to keep

**Priority:** Low
**Added:** 2026-11-01
**Owner:** paul
**Status:** Open
**Blocked by:** decision (paul)

**Ask:** Go on TD-190?

**Why:** a test's.
"""
SCOPES = {WORDING: "docs-wording", FORMED: "docs-wording", GATED: "docs-wording", OTHER: "naming"}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def _board_text(delegates: str = f"Delegates: {SEAT} for paul (docs-wording)") -> str:
    lines = "".join(f"- [ ] {x}\n" for x in LINES)
    return f"# User attention\n\nPeople: paul\n{delegates}\n\n## Needs the user\n\n{lines}"


def _scoped(root: Path) -> None:
    """Each item of `SCOPES` gains its `Scope:` field, written in its file after its `Kind:` (v3.4)."""
    d = root / "docs" / "user_attention"
    for line, scope in SCOPES.items():
        nonce = ref_of(line).removeprefix("board:")
        (path,) = [p for p in d.glob(f"*-{nonce}.md")]
        text = path.read_text()
        path.write_text(re.sub(r"(\*\*Kind:\*\* decide\n)", rf"\1**Scope:** {scope}\n", text, count=1))


@pytest.fixture
def repo(tmp_path, forge) -> Path:
    root = tmp_path / "shiftlead"
    (root / "docs" / "ledger").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 2\n")
    (root / "docs" / "ledger" / "TD-190.md").write_text(GATED_ENTRY)
    write_board(root, _board_text())
    _scoped(root)
    served(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    return root


def _raw(root: Path, spec: str) -> str:
    """A file at `spec` (`<rev>:<path>`), every byte: the verdict compares texts byte for byte."""
    return subprocess.run(["git", "-C", str(root), "show", spec], capture_output=True, text=True, check=True).stdout


def _push(root: Path, msg: str = "the board") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", msg)
    git(root, "push", "-q", "origin", "main")


def origin_item(root: Path, line: str) -> ledgerboard.BoardItem:
    git(root, "fetch", "-q", "origin")
    b = ledgerboard.load_board(board.BOARD.as_posix(), *ledger_mod.git_io(root, "origin/main", under="docs"))
    nonce = ref_of(line).removeprefix("board:")
    return next(it for it in [*b.items, *b.closed] if it.id and it.id.endswith("-" + nonce))


def _item_file(root: Path, line: str) -> Path:
    nonce = ref_of(line).removeprefix("board:")
    (path,) = (root / "docs" / "user_attention").glob(f"*-{nonce}.md")
    return path


# -- the board: the delegated answer, written and landed by the write-back ------------------------------------------


def test_a_delegated_decide_on_an_ungated_item_lands_in_the_delegated_form(repo):
    """§4.4 *A delegated answer*: `Decided: <date> by <seat> for <person> (<scope>) — <label>`, committed with the
    write-back's subject naming the seat as its session, landed on origin; the checkout is never written."""
    got = board.delegated_decide(repo, ref_of(WORDING), "Keep", SEAT)
    assert (got["person"], got["scope"], got["answer"]) == ("paul", "docs-wording", "Keep")
    assert got["message"].startswith(f"shiftlead: decide {got['id']} ") and got["message"].endswith(f"(session {SEAT})")
    assert ": Keep (session" in got["message"]
    assert git(repo, "status", "--porcelain") == ""
    it = origin_item(repo, WORDING)
    assert it.decided[0] == "Keep" and it.decided_by == "paul"
    assert (it.decided_delegate, it.decided_scope) == (SEAT, "docs-wording")
    day = date.today().isoformat()
    raw = git(repo, "show", f"origin/main:docs/user_attention/{it.path}")
    assert f"**Decided:** {day} by {SEAT} for paul (docs-wording) — Keep" in raw


def test_a_delegated_go_on_a_gated_item_is_the_decide_lift_in_the_same_commit(repo):
    """§4.9b *`decide`*: a gated item that offers no answers takes `Go`, written through the tree's ledger so the gate
    lifts in the same commit, its Log line in the delegated form; ledgerboard's lift-PR verdict takes it as the carve
    out, since the base board's grant covers it."""
    base = git(repo, "rev-parse", "HEAD")
    got = board.delegated_decide(repo, ref_of(GATED), "go", SEAT)
    assert got["answer"] == "Go" and got["entries"] == ["TD-190"]
    entry = git(repo, "show", "origin/main:docs/ledger/TD-190.md")
    assert "**Blocked by:**" not in entry
    assert re.search(rf"gate lifted: decision \(paul\).*{SEAT}.*docs-wording", entry), entry
    it = origin_item(repo, GATED)
    assert it.decided[0] == "Go" and it.decided_delegate == SEAT
    # the PR's verdict, as check_cadence's board and gates rows read it (ledgerboard's lift_pr_verdict)
    head = git(repo, "rev-parse", "origin/main")
    files = git(repo, "diff", "--name-only", base, head).splitlines()

    def tree(rev: str) -> dict[str, str]:
        names = git(repo, "ls-tree", "-r", "--name-only", rev, "docs").splitlines()
        return {n: _raw(repo, f"{rev}:{n}") for n in names}

    verdict = ledgerboard.lift_pr_verdict(
        tree(base), tree(head), files, got["message"], 1, date.today(), None, "shiftlead"
    )
    assert verdict["carve_out"], verdict


def test_the_refusals_on_the_item_each_in_its_words(repo):
    """§4.7: no line, not a decide, already decided, hidden, the person's reply, not an offered answer, a form, and
    ledgerboard's own rule verbatim; nothing lands."""
    before = git(repo, "rev-parse", "origin/main")

    def refused(key: str, answer: str = "Keep") -> str:
        with pytest.raises(board.Refused) as e:
            board.delegated_decide(repo, key, answer, SEAT)
        return str(e.value)

    assert refused("board:00000000") == workorders.NO_LINE.format(ref="board:00000000")
    assert refused(ref_of(ACT)) == board.NOT_A_DECIDE
    assert refused(ref_of(WORDING), "Maybe") == board.NOT_OFFERED
    assert refused(ref_of(FORMED), "Other: <what>") == board.A_FORM
    assert refused(ref_of(FORMED), "Other: a new name") == board.A_FORM
    assert refused(ref_of(GATED), "Keep") == board.NOT_OFFERED
    assert refused(ref_of(UNSCOPED), "Red") == "rule 1: the item has no Scope"
    assert refused(ref_of(OTHER), "Yes") == f"rule 2: no faultless Delegates: grant covers {SEAT} for paul (naming)"
    # hidden by a snooze still ahead, then replied to by the person, then decided
    path = _item_file(repo, WORDING)
    ahead = (date.today() + timedelta(days=3)).isoformat()
    path.write_text(path.read_text().replace("**Due:**", f"**Hide until:** {ahead}\n**Due:**", 1))
    _push(repo)
    assert refused(ref_of(WORDING)) == board.HIDDEN_UNTIL.format(date=ahead)
    path.write_text(
        path.read_text().replace(f"**Hide until:** {ahead}\n", "") + "\n**Log:**\n- 2026-12-02: paul: wait\n"
    )
    _push(repo)
    assert refused(ref_of(WORDING)) == board.YOU_REPLIED
    assert git(repo, "rev-parse", "origin/main") != before  # only the test's own pushes moved it
    board.delegated_decide(repo, ref_of(FORMED), "Old", SEAT)
    assert refused(ref_of(FORMED), "Old") == board.ALREADY_DECIDED, "an ungated decide leaves the item open, decided"


def test_an_already_decided_item_is_refused(repo):
    path = _item_file(repo, WORDING)
    path.write_text(path.read_text().replace("**Due:**", "**Decided:** 2026-12-02 by paul — Change\n**Due:**", 1))
    _push(repo)
    with pytest.raises(board.Refused, match=f"^{board.ALREADY_DECIDED}$"):
        board.delegated_decide(repo, ref_of(WORDING), "Keep", SEAT)


def test_a_seat_granted_for_several_people_answers_the_gates_person_else_asks_for_whom(repo):
    """§4.9b *`decide`*: where the seat holds grants for several people on the board, the gated item's person, and an
    ungated item is refused *for whom: <names>*."""
    readme = repo / "docs" / "user_attention" / "README.md"
    text = readme.read_text().replace("People: paul", "People: paul, sam")
    two = f"Delegates: {SEAT} for paul (docs-wording); {SEAT} for sam (docs-wording)"
    readme.write_text(text.replace(f"Delegates: {SEAT} for paul (docs-wording)", two))
    _push(repo)
    with pytest.raises(board.Refused, match="^for whom: paul, sam$"):
        board.delegated_decide(repo, ref_of(WORDING), "Keep", SEAT)
    got = board.delegated_decide(repo, ref_of(GATED), "Go", SEAT)
    assert got["person"] == "paul"


def test_the_persons_reply_is_read_by_their_people_name():
    it = ledgerboard.BoardItem(due=None, replies=[("Paul Smith", "2026-12-02", "hold on")])
    assert board.persons_reply(it, ["paul"])
    assert board.persons_reply(ledgerboard.BoardItem(due=None, replies=[("the person", "2026-12-02", "x")]), ["paul"])
    assert not board.persons_reply(
        ledgerboard.BoardItem(due=None, replies=[("grinder-1", "2026-12-02", "x")]), ["paul"]
    )


# -- the reading: scope and granted, and the card's grants ------------------------------------------------------------


def _reading(root: Path) -> dict:
    return {str(root): {"name": "shiftlead", "root": str(root), "boards": workorders.read_boards(root, fetch=False)}}


def test_ao_board_list_json_carries_scope_and_granted(repo):
    readings = _reading(repo)
    got = {x["key"]: x for x in workorders.open_lines(readings, None, SEAT)}
    assert got[ref_of(WORDING)]["scope"] == "docs-wording" and got[ref_of(WORDING)]["granted"] is True
    assert got[ref_of(OTHER)]["scope"] == "naming" and got[ref_of(OTHER)]["granted"] is False
    assert got[ref_of(UNSCOPED)]["scope"] is None and got[ref_of(UNSCOPED)]["granted"] is False
    assert not any(x["granted"] for x in workorders.open_lines(readings, None, None)), "no director seat: none"
    assert workorders.open_lines(readings, None, "DIRECTOR")[0]["granted"] is not None
    assert {x["key"] for x in workorders.open_lines(readings, None, "Director") if x["granted"]} == {
        ref_of(WORDING),
        ref_of(FORMED),
        ref_of(GATED),
    }, "the seat's name is case-folded"


def test_a_faulty_delegates_line_grants_nothing(repo):
    readme = repo / "docs" / "user_attention" / "README.md"
    readme.write_text(readme.read_text().replace(f"{SEAT} for paul", "paul for paul"))
    assert workorders.read_boards(repo, fetch=False)["boards"][0]["delegates"] == []
    assert not any(x["granted"] for x in workorders.open_lines(_reading(repo), None, SEAT))


def test_the_director_card_draws_the_decide_tick_and_the_boards_that_grant_it(repo, tmp_path):
    grants = director_grants(_reading(repo), SEAT)
    assert grants == [{"repo": "shiftlead", "grants": [{"person": "paul", "scopes": ["docs-wording"]}]}]
    assert director_grants(_reading(repo), "someone-else") == []
    card = director_card(True, {"level": "conservative", "work": "on", "delegate": ["decide"]}, [], grants=grants)
    assert card["decide"] and not card["merge"] and card["grants"] == grants
    assert not director_card(True, {"level": "conservative"}, [])["decide"]
    here = Path(__file__).parent.parent / "src" / "shiftlead" / "ui" / "templates" / "settings.html"
    text = here.read_text()
    assert 'name="director_decide"' in text and "no board grants the director yet" in text


def test_director_delegate_takes_decide():
    on = {"director": {"work": "on", "delegate": ["decide", "merge"]}}
    assert settings_mod.director(on)["delegate"] == ["merge", "decide"]
    assert settings_mod.decide_delegated(on)
    assert not settings_mod.decide_delegated({"director": {"work": "off", "delegate": ["decide"]}})
    assert not settings_mod.decide_delegated({"director": {"work": "on", "delegate": ["merge"]}})


def test_the_seats_name_is_the_live_director_records():
    old = {"name": "director", "seat": {"trigger": "prompt"}, "created": "2026-12-01", "superseded_by": "x"}
    new = {"name": "Director-2", "seat": {"trigger": "prompt"}, "created": "2026-12-02"}
    seat = {"name": "techlead", "seat": {"trigger": "mail"}, "created": "2026-12-03"}
    built = {"name": "prompts", "seat": {"trigger": "prompt"}, "builtin": "default", "created": "2026-12-04"}
    assert director_work.seat_name([old, new, seat, built]) == "Director-2"
    assert director_work.seat_name([seat, built]) is None


# -- the agent: the RPC's refusals in order, the write and the act record ---------------------------------------------


async def _director(agent, person, tmp_path) -> str:
    (tmp_path / "director").mkdir(exist_ok=True)
    got = await person.call(
        "create", **SHELL, name=SEAT, dir=str(tmp_path / "director"), prompt="brief", seat={"trigger": "prompt"}
    )
    await agent._director_work_pass(agent.sessions[got["id"]])
    return got["id"]


def _delegate(work: str = "on", delegate=("decide",)) -> None:
    settings_mod.save({"director": {"work": work, "delegate": list(delegate)}})


async def test_board_decide_refuses_in_order_and_writes_the_act_record(agent, repo, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent, "_reread_board", lambda *a, **kw: _none())
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        (tmp_path / "other").mkdir()
        other = (await person.call("create", **SHELL, name="other", dir=str(tmp_path / "other")))["id"]
        agent._repos = _reading(repo)
        key = ref_of(WORDING)

        async def refused(caller, **kw) -> str:
            args = {"repo": "shiftlead", "key": key, "answer": "Keep", "why": "your note", "for_": "person", **kw}
            with pytest.raises(RpcError) as e:
                await agent.rpc_board_decide(caller=caller, **args)
            return str(e.value)

        _delegate()
        assert (await refused(other)) == board.NOT_DIRECTOR
        assert (await refused(None)) == board.NOT_DIRECTOR
        _delegate(delegate=("merge",))
        assert (await refused(d)) == board.DECIDE_NOT_DELEGATED
        _delegate(work="off")
        assert (await refused(d)) == director_work.WORK_OFF
        _delegate()
        await agent._director_work_pass(agent.sessions[d])  # the grant follows the setting at the pass
        assert "--why" in await refused(d, why=" ")
        assert "--for person" in await refused(d, for_="sam")
        assert (await refused(d, repo="nowhere")).startswith(board.NO_BOARD)
        assert (await refused(d, answer="Maybe")) == board.NOT_OFFERED

        got = await agent.rpc_board_decide(
            repo="shiftlead", key=key, answer="Keep", why="your preference: keep wording", for_="person", caller=d
        )
        assert got["repo"] == "shiftlead" and got["person"] == "paul" and got["scope"] == "docs-wording"
        assert origin_item(repo, WORDING).decided_delegate == SEAT
        act = next(e for e in agent.person_inbox if e.id == got["act"])
        assert (act.shows, act.about, act.kind, act.to) == ("act", key, "note", [PERSON])
        assert act.text.startswith('answered for you: "Keep" — your preference: keep wording')
        assert act.from_ == agent._address(agent.sessions[d])
        assert f"shiftlead#{got['pr']}" in act.text, "the write-back PR that landed it, which the digest links"
        await person.call("kill", id=d)
        await person.call("kill", id=other)


async def _none() -> bool:
    return False


def test_board_decide_is_forwarded_and_refused_offline():
    assert "board_decide" in modes.FORWARDED and "board_decide" in modes.DECIDES
    why = modes.offline_refusal("board_decide", "ao-d", {}, host="laptop", home="kmaster")
    assert why and "kmaster (home) is unreachable" in why


def test_ao_board_decide_parses(monkeypatch):
    seen = {}

    def call(method, **kw):
        seen.update(method=method, **kw)
        return {"repo": "shiftlead", "key": "board:0123abcd", "id": "x", "person": "paul", "answer": "Keep",
                "pr": 9, "act": "m-1"}  # fmt: skip

    monkeypatch.setattr(cli, "call_sync", call)
    argv = ["board", "decide", "shiftlead", "board:0123abcd", "--answer", "Keep", "--for", "person", "--why", "w"]
    assert cli.main(argv) == 0
    assert seen == {"method": "board_decide", "repo": "shiftlead", "key": "board:0123abcd", "answer": "Keep",
                    "why": "w", "for_": "person"}  # fmt: skip
    with pytest.raises(SystemExit):
        cli.main(["board", "decide", "shiftlead", "board:0123abcd", "--answer", "Keep", "--for", "sam", "--why", "w"])
