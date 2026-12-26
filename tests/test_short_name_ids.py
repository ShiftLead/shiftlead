"""A repo's entry ids may carry its short name (design §4.4 *An entry's id carries its repo's short name*; TD-3604):
the home and the `ao` command read, key and write them. The scratch repo's ledger lists `Prefix: SL` and holds
`TD-003` and `SL-004`."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _v3board import write_board
from conftest import park_ticks
from test_link import FakeMux

from sessionorc import agent_stage, entryid, entryref, mail, reports, seams, workorders
from sessionorc import ledger as ledger_mod
from sessionorc import queue as queue_mod
from sessionorc.agent_common import RpcError
from sessionorc.models import FindingEntry, ProgressEntry, Session
from shiftlead import cli, stage_end, stage_work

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
    entryid.learn(agent._repos)  # as the home's reading does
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


# -- across repos --------------------------------------------------------------------------------------------------


def _checkout_session(agent, tmp_path, name: str, *ids: str, prefixes=("SL", "TD")) -> Session:
    """A session in the main checkout of a repo `name`: its record has a `dir` and no `repo`."""
    root = tmp_path / name
    root.mkdir()
    agent._repos[str(root)] = _facts(root, *ids, prefixes=prefixes)
    s = Session(id=f"ao-{name}", name=name, kind="interactive", adapter="claude-code", dir=str(root), host=agent.host)
    agent.sessions[s.id] = s
    return s


async def test_two_repos_on_one_short_name_each_hold_their_own_claim(agent, tmp_path):
    await park_ticks(agent)
    one, two = (_checkout_session(agent, tmp_path, n, "SL-004") for n in ("one", "two"))
    try:
        for s in (one, two):
            await agent.rpc_progress(s.id, "SL-4")
            assert [e.ref for e in s.progress] == ["SL-004"]
        assert agent._lease_holders("SL-004", "one") == [one.id]
        records = [{**s.to_dict(), "claim_repo": agent._claim_repo(s)} for s in (one, two)]
        assert [r["id"] for r in mail.lease_holders("SL-4", records, datetime.now(UTC), "two")] == [two.id]
    finally:
        for s in (one, two):
            agent.sessions.pop(s.id)


def test_a_claim_before_the_merge_is_found_by_the_entrys_new_spelling():
    entryid.learn({"/x/r": {"name": "r", "ledger": {"prefixes": ["SL", "TD"]}}})
    at = datetime.now(UTC).isoformat()
    record = {"id": "a", "state": "working", "repo": "/x/r", "progress": [
        {"ref": "TD-006", "status": "claimed", "at": at}]}  # fmt: skip
    assert mail.lease_holders("SL-6", [record], datetime.now(UTC), "r") == [record]
    assert mail.lease_holders("SL-6", [record], datetime.now(UTC), "other") == []


async def test_a_number_of_another_repo_in_about_is_stored_qualified_and_two_listers_are_named(agent, tmp_path):
    await park_ticks(agent)
    mine = _checkout_session(agent, tmp_path, "mine", "SL-004")
    board = _checkout_session(agent, tmp_path, "board", "LB-004", prefixes=("LB", "TD"))
    third = None
    try:

        async def about(ref: str) -> str:
            got = await agent.rpc_msg(
                text=f"fyi {len(agent._repos)} {ref}", to="person", kind="note", about=ref, caller=mine.id
            )
            return got["entry"]["about"]

        assert await about("TD-4") == "SL-004"
        assert await about("LB-4") == "board#LB-004"
        third = _checkout_session(agent, tmp_path, "third", "LB-001", prefixes=("LB", "TD"))
        with pytest.raises(RpcError, match="board and third both list LB"):
            await about("LB-4")
    finally:
        for s in (mine, board, third):
            if s:
                agent.sessions.pop(s.id)


# -- the command line ----------------------------------------------------------------------------------------------


def test_ao_rank_finds_the_card_of_a_number_typed_by_another_name(tmp_path, monkeypatch, capsys):
    sent: list[dict] = []
    cards = [{"id": f"r#{i}", "order": [f"r#{i}"], "group": "up_next", "repos": ["r"]} for i in ("TD-003", "SL-004")]
    facts = {"/x/r": _facts(tmp_path, "TD-003", "SL-004")}

    def call(method, **p):
        if method == "queue":
            return {"cards": cards}
        if method == "repos":
            return facts
        sent.append(p)
        return {"moved": True, "card": p["ids"][0], "entries": 1, "place": 1}

    monkeypatch.setattr(cli, "call_sync", call)
    monkeypatch.setattr(cli, "_td_repo", lambda repo: ("/x/r", "/x/r"))
    assert cli.main(["rank", "TD-4", "--above", "sl-3"]) == 0
    assert sent[0]["ids"] == ["r#SL-004"] and sent[0]["next"] == "r#TD-003"
    assert cli.main(["rank", "XY-4", "--top"]) != 0
    assert "no repo lists the prefix XY" in capsys.readouterr().err


async def test_stage_show_takes_a_number_by_any_of_the_repos_names(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    s = _checkout_session(agent, tmp_path, "r", "TD-003", "SL-004")
    asked: list[dict] = []

    def show(**kw):
        asked.append(kw)
        return {"id": kw["tid"]}

    monkeypatch.setattr(agent_stage, "stage_calls", lambda: SimpleNamespace(show=show))
    try:
        assert await agent.rpc_stage_show(id=s.id, entry="TD-4") == {"id": "SL-004"}
        with pytest.raises(RpcError, match="XY"):
            await agent.rpc_stage_show(id=s.id, entry="XY-4")
    finally:
        agent.sessions.pop(s.id)
    assert [k["tid"] for k in asked] == ["SL-004"]


def test_a_rank_line_names_its_entry(tmp_path):
    _ledger(tmp_path, "SL", _entry("TD-003"), _entry("SL-004"))
    (tmp_path / "docs" / "ledger" / "rank.yml").write_text("SL-004: 0|5\n")
    got = {e["id"]: e for e in _read(tmp_path)["entries"]}
    assert got["SL-004"]["lined"] and got["SL-004"]["key"] == "0|5" and not got["TD-003"]["lined"]


def test_a_boards_context_is_read_by_its_repos_names(tmp_path):
    root = tmp_path / "mine"
    root.mkdir()
    write_board(root, "# User attention\n\nPeople: paul\n\n## Needs the user\n\n"
                "- [ ] act 2026-12-01 (n/a) — read UTF-8 output. Context: SL-004. Due: 2026-12-02.\n")  # fmt: skip
    entryid.learn({str(root): {"name": "mine", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004"]}}})
    got = workorders.read_boards(root, fetch=False)
    assert got["boards"][0]["items"][0]["refs"] == ["SL-004"]


@pytest.mark.parametrize("about", ["TD-006", "SL-006"])
def test_a_question_asked_before_the_merge_is_settled_by_the_entrys_close(about):
    asked = {"at": "2026-12-01T10:00:00Z", "about": about}
    led = {"prefixes": ["SL", "TD"], "entries": []}
    closed = {"completed": [{"id": "SL-006", "closed": "2026-12-02T10:00:00Z", "pr": 5}], "ledger": led}
    assert mail.work_settles(asked, closed, None) == ("settled", 5)
    archived = [{"id": "SL-006", "fields": {"resolved": "2026-12-03"}}]
    assert mail.work_settles(asked, {"ledger": led}, archived) == ("settled", None)


# -- a branch of two ids, a board's bare ref, mail sent before the merge -----------------------------------------


def _row(number: int, branch: str) -> dict:
    return {"number": number, "branch": branch, "state": "open", "head": "h", "filing_head": "h", "filing": False}


@pytest.mark.parametrize("branch", ["sl-4-sl-5", "td-4-sl-5"])
@pytest.mark.parametrize("tid", ["SL-004", "SL-005"])
def test_a_branch_of_two_short_name_ids_is_neither_entrys_work(branch, tid):
    entryid.learn({"/x/r": _facts(SimpleNamespace(name="r", __str__=lambda: "/x/r"), "SL-004")})
    assert len(stage_work.named_ids(branch, tid, "r")) == 2
    assert stage_work.entry_work(tid, [_row(1, branch)], repo="r").state == "none"
    assert stage_work.aside_work(tid, [_row(1, branch)], repo="r") == []


def test_a_stages_pushed_branch_of_two_short_name_ids_is_refused():
    entryid.learn({"/x/r": {"name": "r", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004"]}}})
    facts = SimpleNamespace(branch=lambda: "sl-4-sl-5")
    with pytest.raises(stage_end.Refused, match="does not name SL-004 alone"):
        stage_end._pushed_pr({"id": "SL-004"}, facts, "r")


def test_a_branch_of_one_short_name_id_is_still_the_entrys_work():
    assert stage_work.entry_work("SL-004", [_row(1, "sl-4-x")]).state == "take"
    assert stage_work.entry_work("SL-004", [_row(1, "td-4-x")]).state == "take"


@pytest.mark.parametrize("written", ["SL-004", "SL-4", "TD-4", "r#SL-4"])
def test_a_boards_bare_short_name_ref_covers_its_entry(written):
    entryid.learn({"/x/r": {"name": "r", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004"]}}})
    entries = {"r#SL-004": {"id": "SL-004", "repo": "r"}}
    linked = queue_mod.open_refs(entries)
    assert queue_mod.covers([written], (), "r", entries, linked) == {"r#SL-004"}
    item = {"kind": "decide", "key": "board:k", "refs": [written]}
    (line,) = queue_mod._board_lines({"r": [{"items": [item]}]})
    assert line["refs"] == [written]


def test_a_mail_sent_before_the_filing_merge_stays_on_its_entry():
    entryid.learn({"/x/r": {"name": "r", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-006"]}}})
    index = {"r#SL-006": ("card", "r#SL-006")}
    assert queue_mod.held_refs("TD-006", "", index, "r")[0] == ["r#SL-006"]
    assert queue_mod.held_refs("", "about r#TD-6 again", index, "r")[0] == ["r#SL-006"]
    assert queue_mod.first_ref("TD-006", "", "r") == "r#SL-006"
    question = {"to": ["person"], "about": "TD-006", "repo": "r"}
    assert queue_mod.holds_row(question, queue_mod.OnRow("r#SL-006", "r"), queue_mod.open_refs(["r#SL-006"]))


def test_a_repo_with_no_prefix_line_keeps_two_prefixes_apart():
    s = Session(id="a", name="a", kind="agent", adapter="claude-code", dir="/x/r", repo="/x/r")
    for ref in ("PR-12", "TD-012"):
        assert s.report_progress(ProgressEntry(ref=ref, status="claimed", source="declared"))
    assert [e.ref for e in s.progress] == ["PR-12", "TD-012"]
    at = datetime.now(UTC).isoformat()
    record = {"id": "a", "state": "working", "repo": "/x/r",
              "progress": [{"ref": "PR-012", "status": "claimed", "at": at}]}  # fmt: skip
    assert mail.lease_holders("TD-012", [record], datetime.now(UTC), "r") == []
    assert entryid.same("TD-9", "td-009") and not entryid.same("PR-12", "TD-012")


@pytest.mark.parametrize("repo", ["plain", None])
def test_another_repos_name_changes_nothing_in_a_repo_without_it(repo, monkeypatch):
    entryid.learn({"/x/web": {"name": "web", "ledger": {"prefixes": ["WEB", "TD"], "ids": ["WEB-003"]}}})
    branch = "td-204-web-3-layout"
    assert stage_work.named_ids(branch, "TD-204", repo) == {"TD-204"}
    assert stage_work.entry_work("TD-204", [_row(1, branch)], repo=repo).state == "take"
    assert [a.standing for a in stage_work.aside_work("TD-204", [_row(1, branch)], repo=repo)] == ["close"]
    pr = SimpleNamespace(number=1, fork=False, state="OPEN", head="h", outside=None)
    facts = SimpleNamespace(branch=lambda: branch, pull_request=lambda _b, _n: pr, worktree_head=lambda: "h")
    monkeypatch.setattr(stage_end, "not_ours", lambda _pr: "")
    assert stage_end._pushed_pr({"id": "TD-204"}, facts, repo or "") is pr


async def test_a_reference_of_a_prefix_the_repo_does_not_list_is_never_respelled(agent, tmp_path):
    await park_ticks(agent)
    s = _checkout_session(agent, tmp_path, "r")
    at = datetime.now(UTC).isoformat()
    s.progress = [ProgressEntry(ref="PR-012", status="claimed", source="declared", at=at)]
    s.findings = [FindingEntry(ref="PR-012", at=at)]
    s.lane = ["PR-012", "TD-012"]
    root = str(tmp_path / "r")
    agent._repos[root] = _facts(tmp_path / "r", "SL-012")
    assert agent._respell_claims(root)
    assert [e.ref for e in s.progress] == ["PR-012"] and [e.ref for e in s.findings] == ["PR-012"]
    assert s.lane == ["PR-012", "SL-012"]


# -- a node ----------------------------------------------------------------------------------------------------------


async def test_a_node_reads_its_sessions_short_name_branch_by_what_the_home_sends(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    entryid.learn({"/x/r": {"name": "r", "ledger": {"prefixes": ["SL", "TD"], "ids": ["SL-004"]}}})
    mux = FakeMux()
    agent._link_muxes["node"], agent._intent_sent["node"] = mux, {}
    try:
        await agent._push_repo_ids("node")
    finally:
        del agent._link_muxes["node"], agent._intent_sent["node"]
    ((method, params),) = mux.sent
    assert method == "repo_ids"

    entryid.take_named({})  # a node: nothing of its own read
    agent.mode = "node"
    sent: list = []
    s = Session(id="ao-n", name="n", kind="agent", adapter="claude-code", dir=str(tmp_path / "r"), host=agent.host)
    s.git = {"branch": "sl-4-x"}
    agent.sessions[s.id] = s

    async def send_derived(_live, progress, _findings, _retire):
        sent.extend(e.ref for e in progress)

    monkeypatch.setattr(agent, "_send_derived", send_derived)
    monkeypatch.setattr(reports, "_prs", lambda _d: [])
    monkeypatch.setattr(reports, "holds_directory", lambda _s: {s.id})
    monkeypatch.setattr(agent, "home_reachable", lambda: True)
    try:
        await agent._from_home(method, params)
        await agent._derive_reports(datetime.now(UTC))
    finally:
        agent.sessions.pop(s.id)
        agent.mode = "home"
    assert sent == ["SL-004"]
