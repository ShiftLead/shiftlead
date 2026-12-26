"""The whole runs on an entry whose id carries its repo's short name (design §4.4 *An entry's id carries its repo's
short name*; TD-3604): an id reserved by the real script, a stage from offer to archive, and the lift of its hold. The
reader, claim and lookup pieces are `test_short_name_ids`'."""

from __future__ import annotations

import pytest
import test_stage_end as ends
import test_stage_pass as passes
from _v3board import write_board
from conftest import park_ticks, pinned_script, served
from test_ledger_lift_press import BOARD_HEAD, ENTRY, _entry, _home, git
from test_stage_pass import store  # noqa: F401 — the git-backed record store's fixture
from test_td_next import LEDGER, _one, _v2, gh, home  # noqa: F401 — fixtures

from sessionorc.client import LocalClient
from shiftlead import stage_pass
from shiftlead.stage_end import end
from shiftlead.stage_read import EntryLedger

TID = "SL-004"


@pytest.mark.integration
async def test_a_reserve_gives_the_next_number_under_the_repos_name(home, gh, tmp_path):  # noqa: F811
    scripts = pinned_script("ledger.py").parent
    files = {
        f"scripts/{p.relative_to(scripts)}": p.read_text()
        for p in [*scripts.glob("*.py"), *scripts.glob("*.json"), *(scripts / "ledgerboard").glob("*.py")]
    }
    ledger = _v2(nums=(), archived=(), readme="# Ledger\n\nLedgerboard: 4\nPrefix: SL\n")
    for tid in ("TD-003", "SL-004"):
        ledger[f"docs/ledger/{tid}.md"] = f"## {tid}: a title\n\n**Priority:** Low\n**Status:** Open\n\n**Why:** x\n"
    _one(tmp_path, gh, files={**files, **ledger})
    got = await home.rpc_td_next(repo="shiftlead", caller="ao-w")
    assert got["ids"] == ["SL-005"], got
    assert LEDGER  # the ledger's path is the v1 file's: this one is the directory


def test_a_stage_runs_on_the_entry_from_offer_to_archive(store, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stage_pass, "facts_on", lambda _repo, tid, _record: passes.offerable(tid))
    world, row = passes.World(), passes.row(TID)
    got = stage_pass.team_pass(store, passes.repo_facts(store, row), passes.no_sessions(), world.reach, local="home")
    assert [(s.tid, s.act.name) for s in got.steps] == [(TID, "offer")]
    record = store.entry("TD-4")  # found by number; its id and its file are the entry's own spelling
    assert record["id"] == TID and record["holder"] == "s2" and list(store.entries()) == [TID]

    branch = "sl-4-thing"
    pr = ends._pr(branch=branch, files=("src/x.py", f"docs/ledger/archive/{TID}.md"))
    built = end(store, TID, "s2", "work-pushed", "", ends.FLOW, ends.Fake(pr, on=branch), "paul")
    assert built["entry"] == TID and built["went"] == "review"
    assert store.entry(TID)["branch"] == branch

    store.put_entry({**store.entry(TID), "holder": "s3"}, "offered")
    shipped = end(store, TID, "s3", "ship", "", ends.FLOW, ends.Fake(pr, on=branch), "paul")
    assert shipped["went"] == "merge" and store.entry(TID)["waits"] == "merging"

    archived = passes.facts(tid=TID, ledger=EntryLedger("archived"))
    monkeypatch.setattr(stage_pass, "facts_on", lambda _repo, _tid, _record: archived)
    stage_pass.team_pass(store, passes.repo_facts(store), passes.no_sessions(), world.reach, local="home")
    assert store.entry(TID)["closed_at"] and list(store.entries()) == [TID]


async def test_the_hold_on_the_entry_is_lifted_by_any_spelling_and_the_lift_names_it(
    agent, tmp_path, forge, monkeypatch
):
    await park_ticks(agent)
    root = tmp_path / "repo"
    (root / "docs" / "ledger").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "ledger" / "README.md").write_text("# Ledger\n\nLedgerboard: 4\nPrefix: SL\n")
    text = ENTRY.format(n=4, owner="grinder").replace("TD-4", TID)
    (root / "docs" / "ledger" / f"{TID}.md").write_text(text)
    decided = (
        "decide 2026-11-05 (session n/a) — **Go on SL-004?** Say. Context: SL-004 decision (paul). Due: 2026-11-06. "
        "Answers: Go | Not yet. Decided: Not yet (by paul) (2026-11-15)."
    )
    write_board(root, BOARD_HEAD + f"- [ ] {decided}\n")
    served(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    entry = {**_entry(4), "id": TID}
    home_root = await _home(agent, root, monkeypatch, [entry])
    agent._repos[home_root]["ledger"].update(prefixes=["SL", "TD"], ids=[TID])
    async with LocalClient() as me:
        got = await me.call("ledger_decide", repo=home_root, id="TD-4", lift=True)
    assert got == {"repo": home_root, "id": TID, "lifted": True}
    git(root, "fetch", "-q", "origin")
    assert "gate lifted: decision (paul)" in git(root, "show", f"origin/main:docs/ledger/{TID}.md")
    subject = git(root, "show", "--stat", "--format=%s", "origin/main")
    assert subject.startswith(f"shiftlead: lift decision (paul) on {TID} (session n/a)")
