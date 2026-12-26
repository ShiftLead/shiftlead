"""A repo's entry ids may carry its short name (design §4.4 *An entry's id carries its repo's short name*; TD-3604):
the home and the `ao` command read, key and write them. The scratch repo's ledger lists `Prefix: SL` and holds
`TD-003` and `SL-004`."""

from datetime import UTC, datetime

import pytest
from conftest import park_ticks

from sessionorc import entryid, entryref, reports, seams
from sessionorc import ledger as ledger_mod
from sessionorc import queue as queue_mod
from sessionorc.agent_common import RpcError
from sessionorc.models import Session

NOW = datetime(2026, 12, 25, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _forget_prefixes(monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {})
    monkeypatch.setattr(entryid, "_REPO_IDS", {})


def _entry(tid: str, extra: str = "") -> str:
    return f"## {tid}: a title\n\n**Priority:** Low\n**Status:** Open\n{extra}\n**Why:** x\n"


def _ledger(root, prefix: str | None, *entries: str, version: int = 4) -> None:
    d = root / "docs" / "ledger"
    d.mkdir(parents=True, exist_ok=True)
    head = f"# Ledger\n\nLedgerboard: {version}\n" + (f"Prefix: {prefix}\n" if prefix else "")
    (d / "README.md").write_text(head)
    for text in entries:
        (d / f"{text.split()[1].rstrip(':')}.md").write_text(text)


def _facts(root, *ids: str, prefixes=("SL", "TD")) -> dict:
    named = {"ids": list(ids)} if len(prefixes) > 1 else {}
    led = {"prefixes": list(prefixes), "entries": [{"id": i} for i in ids], **named}
    return {"name": root.name, "root": str(root), "remote": "", "ledger": led}


def _read(root) -> dict:
    return ledger_mod.reading(root, NOW, with_history=False)


def test_a_ledger_reading_carries_its_prefixes_ids_and_blockers_by_number(tmp_path):
    _ledger(tmp_path, "SL", _entry("TD-003"), _entry("SL-004"), _entry("SL-005", "**Blocked by:** TD-4, SL-3\n"))
    got = _read(tmp_path)
    assert got["prefixes"] == ["SL", "TD"] and got["ids"] == ["SL-004", "SL-005", "TD-003"]
    five = next(e for e in got["entries"] if e["id"] == "SL-005")
    assert five["blocked_ids"] == ["SL-004", "TD-003"] and five["pickable"] == "no"


def test_a_repo_with_no_prefix_line_reads_as_it_did(tmp_path):
    _ledger(tmp_path, None, _entry("TD-003"), _entry("TD-004", "**Blocked by:** TD-3\n"))
    got = _read(tmp_path)
    assert "ids" not in got and got["prefixes"] == ["TD"]
    assert [e["blocked_ids"] for e in got["entries"]] == [[], ["TD-003"]]


def test_a_ledger_declaring_version_5_is_unserved_and_says_so(tmp_path):
    _ledger(tmp_path, "SL", _entry("SL-004"), version=5)
    got = seams.ledger(tmp_path)
    assert got["state"] == "newer" and "Ledgerboard: 5" in got["why"]


def test_a_cross_repo_blocker_resolves_by_repo_and_number(tmp_path):
    other = tmp_path / "other"
    _ledger(other, "SL", _entry("SL-004"))
    resolve = ledger_mod.Registry([str(other)])
    assert resolve("other#SL-004") == ("open", "") and resolve("other#TD-4") == ("open", "")
    state, why = resolve("other#XY-4")
    assert state == "unresolved" and "SL, TD" in why


@pytest.mark.parametrize("typed", ["TD-4", "sl-4", "SL-004"])
def test_a_typed_id_is_its_entrys_own_spelling(tmp_path, typed):
    repos = {"r": entryref.Repo("r", ("SL", "TD"), ("TD-003", "SL-004"))}
    assert entryref.typed(typed, "r", repos) == "SL-004"


def test_an_unlisted_prefix_is_refused_and_a_number_not_held_is_as_given_or_typed():
    repos = {"r": entryref.Repo("r", ("SL", "TD"), ("TD-003",), lambda: ["SL-007"])}
    with pytest.raises(ValueError, match="XY is no prefix"):
        entryref.spelling("XY-4", repos["r"])
    assert entryref.typed("TD-7", "r", repos) == "SL-007"  # given by the home
    assert entryref.typed("td-6", "r", repos) == "TD-006"  # as typed, in capitals


def test_a_bare_id_typed_reaches_past_its_own_repo_and_two_listers_are_named():
    mine = entryref.Repo("mine", ("SL", "TD"), ("SL-001",))
    lb = entryref.Repo("board", ("LB", "TD"), ("LB-004",))
    repos = {"mine": mine, "board": lb}
    assert entryref.typed("LB-4", "mine", repos) == "board#LB-004"
    assert entryref.typed("TD-4", "mine", repos) == "TD-004"  # a TD id reaches no further
    repos["third"] = entryref.Repo("third", ("LB", "TD"))
    with pytest.raises(ValueError, match="board and third both list LB"):
        entryref.typed("LB-4", "mine", repos)
    with pytest.raises(ValueError, match="no repo lists"):
        entryref.typed("XY-4", "mine", repos)


def test_prose_reads_the_texts_own_prefixes_alone(tmp_path):
    entryid.learn({"/x/mine": {"name": "mine", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004"]}},
                   "/x/board": {"name": "board", "ledger": {"prefixes": ["LB", "TD"], "ids": ["LB-004"]}}})  # fmt: skip
    text = "UTF-8, SHA-256, LB-4, SL-4 and board#LB-4"
    assert queue_mod.refs(text, "mine") == ["SL-004", "board#LB-004"]
    assert queue_mod.first_ref(None, "about LB-4", "mine") is None
    assert queue_mod.first_ref(None, "about board#LB-4", "mine") == "board#LB-004"


def test_a_branch_of_a_short_name_counts_only_where_it_is_held():
    held = ("SL-004", "TD-003")
    assert reports.branch_ref("sl-4-x", ("SL", "TD"), held) == "SL-004"
    assert reports.branch_ref("td-4-x", ("SL", "TD"), held) == "SL-004"
    assert reports.branch_ref("fix-sl-9", ("SL", "TD"), held) is None
    assert reports.branch_ref("sl-9-x", ("SL", "TD"), held) is None
    assert reports.branch_ref("sl4-x", ("SL", "TD"), held) is None  # the hyphen is required
    assert reports.branch_ref("td3506-x") == "TD-3506"


async def test_claims_of_any_spelling_are_one_claim_and_a_number_not_held_is_respelled(agent, tmp_path):
    await park_ticks(agent)
    root = tmp_path / "r"
    root.mkdir()
    agent._repos[str(root)] = _facts(root, "TD-003", "SL-004")
    first, second = (
        Session(id=i, name=i, kind="interactive", adapter="claude-code", dir=str(root), repo=str(root))
        for i in ("ao-r-a", "ao-r-b")
    )
    agent.sessions.update({first.id: first, second.id: second})
    try:
        for ref in ("TD-4", "sl-4", "SL-004"):
            await agent.rpc_progress(first.id, ref)
        assert [e.ref for e in first.progress] == ["SL-004"]
        with pytest.raises(RpcError, match="no repo lists the prefix XY"):
            await agent.rpc_progress(first.id, "XY-4")
        # claimed before any ledger holds it, then the entry merges as SL-006
        await agent.rpc_progress(first.id, "TD-6")
        with pytest.raises(RpcError, match="claimed by ao-r-a"):
            await agent.rpc_progress(second.id, "SL-6")
        agent._repos[str(root)] = _facts(root, "TD-003", "SL-004", "SL-006")
        assert agent._respell_claims(str(root))
        assert [e.ref for e in first.progress] == ["SL-004", "SL-006"]
        with pytest.raises(RpcError, match="SL-006 is claimed"):
            await agent.rpc_progress(second.id, "SL-6")
    finally:
        for s in (first, second):
            agent.sessions.pop(s.id)


async def test_two_repos_on_one_short_name_keep_apart(agent, tmp_path):
    await park_ticks(agent)
    records = []
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        agent._repos[str(root)] = _facts(root, "SL-004")
        s = Session(id=f"ao-{name}", name=name, kind="interactive", adapter="claude-code", dir=str(root),
                    repo=str(root))  # fmt: skip
        agent.sessions[s.id] = s
        records.append(s)
    try:
        assert agent._typed_ref("SL-4", records[0].repo) == "SL-004"
        assert queue_mod.qid("one", "SL-4") != queue_mod.qid("two", "SL-4")
    finally:
        for s in records:
            agent.sessions.pop(s.id)
