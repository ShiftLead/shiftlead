"""TD-2679, design §4.9c act 5 *An ended session is closed once nothing names it*: an `exited` session of a team that
the pass started, or that reads finished, and that no open record names, is closed on the second pass that reads it
so; and the holders it is compared with are every open stage, job and audit record's."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from sessionorc.client import AgentError
from sessionorc.models import ProgressEntry, Session
from shiftlead import stage_audit, stage_pass, stage_start
from shiftlead.stage_fetch import LedgerRead, RepoFacts, SessionsRead, lost_ids, started_by_pass, stranded
from shiftlead.stage_pass import Reach
from shiftlead.stagerecord import StageStore, new_record

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
DOC: dict[str, Any] = {
    "format": 3,
    "name": "f",
    "stages": [{"name": "Build", "does": "build", "model": "m", "takes": "any"}],
    "audits": [{"name": "Docs", "every": "10 merged-pull-requests"}],
}


def ended(name: str = "build-td-7", lane: tuple[str, ...] = ("TD-7",), **over: Any) -> Session:
    s = Session(id="a", name=name, dir="/r", kind="agent", adapter="claude-code", state="exited")
    s.team, s.lane, s.unattended = "t", list(lane), True
    for k, v in over.items():
        setattr(s, k, v)
    return s


def read_of(graph: dict[str, Session], nodes: tuple[str, ...] = ()) -> SessionsRead:
    return SessionsRead(graph, frozenset(nodes), frozenset())


def found(graph: dict[str, Session], records: dict | None = None, **kw: Any) -> Any:
    return stranded(read_of(graph, kw.pop("nodes", ())), records or {}, "t", DOC, local="home", **kw)


# -- which ended sessions are the pass's to close ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "lane"),
    [
        ("build-td-7", ("TD-7",)),
        ("old-stage-td-7", ("TD-7",)),  # a stage since renamed: a pattern, never the flow's present stages
        ("build-td-0007", ("TD-0007",)),  # the ledger's padded spelling
        ("job-board-1a2b3c4d", ("board:1a2b3c4d",)),
        ("job-pr-12", ("pr:12",)),
        ("review-job-pr-12", ("pr:12",)),
        ("audit-t-docs", ("audit:t/docs",)),
    ],
)
def test_an_ended_session_the_pass_started_is_closed_on_the_second_pass_not_the_first(name, lane) -> None:
    graph = {"a": ended(name, lane)}
    first = found(graph)
    assert first.ended == {"a": False} and first.close == () and first.seen == ()
    second = found(graph, ended_before=tuple(first.ended))
    assert second.close == ("a",)


@pytest.mark.parametrize(
    ("name", "lane"),
    [
        ("build-td-8", ("TD-7",)),  # another entry's name
        ("Build-td-7", ("TD-7",)),  # not the form `key_of` writes
        ("td-7", ("TD-7",)),  # no stage key
        ("job-pr-13", ("pr:12",)),
        ("audit-t-other", ("audit:t/other",)),  # an audit the team's flow does not name
        ("audit-u-docs", ("audit:u/docs",)),  # another team's audit
        ("build-td-7", ("TD-7", "TD-8")),  # two lane refs
        ("build-td-7", ()),
    ],
)
def test_a_name_or_lane_the_pass_never_gives_is_not_its_own(name, lane) -> None:
    assert not started_by_pass(name, list(lane), "t", DOC)
    assert found({"a": ended(name, lane)}).ended == {}


def test_a_member_from_before_the_switch_over_is_closed_where_it_reads_finished_and_left_where_not() -> None:
    done = ended("worker", progress=[ProgressEntry(ref="TD-7", status="done")])
    claimed = ended("worker", progress=[ProgressEntry(ref="TD-7", status="claimed")])
    assert found({"a": done}).ended == {"a": True}
    assert found({"a": claimed}).ended == {}


def test_one_lane_ref_and_no_progress_row_is_left_where_its_name_is_not_the_passs() -> None:
    assert found({"a": ended("worker")}).ended == {}


def test_a_session_the_person_started_is_left_where_only_its_name_matches_and_closed_where_it_reads_finished() -> None:
    assert found({"a": ended(by_person=True)}).ended == {}
    done = ended(by_person=True, progress=[ProgressEntry(ref="TD-7", status="dropped")])
    assert found({"a": done}).ended == {"a": True}


@pytest.mark.parametrize(
    "over",
    [
        {"unattended": False},
        {"seat": {"name": "techlead"}},
        {"superseded_by": "b"},
        {"suspended": {"at": "x", "by": "person", "why": "alarm"}},
        {"moving": {"at": "x", "from": "l1", "to": "l2"}},
        {"team": "other"},
        {"state": "closed"},
    ],
)
def test_an_attended_seat_superseded_suspended_moving_or_other_teams_session_is_left(over) -> None:
    assert found({"a": ended(**over)}).ended == {}


def test_one_on_a_node_not_read_is_left_and_one_on_a_node_read_is_the_passs() -> None:
    graph = {"a@n": ended()}
    assert found(graph).ended == {}
    assert found(graph, nodes=("n",)).ended == {"a@n": False}


@pytest.mark.parametrize("holder", ["a", "a@home"])
def test_a_holder_an_open_stage_record_names_is_left(holder) -> None:
    assert found({"a": ended()}, {"TD-7": {"holder": holder}}).ended == {}
    assert found({"a": ended()}, {"TD-7": {"holder": holder, "closed_at": "x"}}).ended == {"a": False}


def test_a_holder_an_open_job_or_audit_record_names_is_left() -> None:
    assert found({"a": ended("job-pr-12", ("pr:12",))}, holders=("a",)).ended == {}
    assert found({"a": ended("audit-t-docs", ("audit:t/docs",))}, holders=("a@home",)).ended == {}


def _twice_lost(**over: Any) -> dict[str, Any]:
    run = {"session": "a"}
    rows = [
        {"outcome": "lost", "reason": "lost", "run": {"session": "z"}},
        {"outcome": "lost", "reason": "to-person", "run": run},
    ]
    return {"holder": None, "waits": "person", "history": rows, **over}


def test_a_twice_lost_session_whose_question_stands_is_left_on_any_host() -> None:
    records = {"TD-7": _twice_lost()}
    assert lost_ids(records) == {"a"}
    graph = {"a": ended(), "a@n": ended()}
    assert found(graph, records, lost=lost_ids(records), nodes=("n",)).ended == {}
    # its question answered (no longer waiting on the person), or the record closed: nothing waits on it
    for gone in ({"waits": None}, {"closed_at": "x"}):
        assert lost_ids({"TD-7": _twice_lost(**gone)}) == set()
    assert lost_ids({"TD-7": _twice_lost(intent={"ask": "?"}, waits=None)}) == {"a"}


def test_an_ended_session_holds_no_entry_back_and_a_live_one_reads_as_before() -> None:
    got = found({"a": ended(), "b": replace(ended(), id="b", state="working")})
    assert got.seen == ("b",) and got.ended == {"a": False}


# -- the team pass: the holders it reads, the closes it makes ---------------------------------------------------------


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


@pytest.fixture
def store(tmp_path: Path) -> StageStore:
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    git(root, "push", "-q", "origin", "main")
    s = StageStore(root)
    s.ensure_branch()
    return s


def repo_facts(store: StageStore) -> RepoFacts:
    return RepoFacts(
        root=store.root,
        ref="origin/main",
        read=LedgerRead("docs/ledger", "", None, lambda _path: None),
        person="paul",
        team="t",
        now=NOW,
        doc=DOC,
        sessions={},
    )


class Closes:
    def __init__(self, fails: bool = False) -> None:
        self.closed: list[tuple[str, str]] = []
        self.fails = fails

    def __call__(self, address: str, why: str) -> None:
        if self.fails:
            raise AgentError("down")
        self.closed.append((address, why))

    def reach(self) -> Reach:
        none = lambda *_a: None  # noqa: E731
        return Reach(none, none, none, none, none, close_ended=self)


def two_passes(store: StageStore, graph: dict[str, Session], closes: Closes) -> stage_pass.TeamPass:
    read = read_of(graph)
    first = stage_pass.team_pass(store, repo_facts(store), read, closes.reach(), local="home")
    assert closes.closed == [], "never on the first pass"
    return stage_pass.team_pass(store, repo_facts(store), read, closes.reach(), local="home", ended_before=first.ended)


def test_the_pass_closes_an_ended_session_on_its_second_reading_with_its_why(store) -> None:
    closes = Closes()
    done = replace(ended("worker"), id="b", progress=[ProgressEntry(ref="TD-8", status="done")], lane=["TD-8"])
    got = two_passes(store, {"a": ended(), "b": done}, closes)
    assert sorted(closes.closed) == [("a", stage_start.NO_HOLDER), ("b", stage_start.FINISHED)]
    assert set(got.ended) == {"a", "b"} and got.seen == ()


def test_the_pass_reads_an_open_job_records_and_an_audit_runs_holder(store) -> None:
    store.put_job({"id": "pr-12", "waits": None, "holder": "a", "seat": "unheld-pull-requests", "object": 12}, "t")
    store.put_job({"id": "pr-13", "waits": None, "closed_at": "x", "closed_holder": "c"}, "t")
    store.put_audit("t", "docs", stage_audit.started("b", "beef", NOW))
    closes = Closes()
    graph = {
        "a": ended("job-pr-12", ("pr:12",)),
        "b": replace(ended("audit-t-docs", ("audit:t/docs",)), id="b"),
        "c": replace(ended("job-pr-13", ("pr:13",)), id="c"),
    }
    two_passes(store, graph, closes)
    assert closes.closed == [("c", stage_start.NO_HOLDER)], "a closed job record's closed_holder is no holder"


def test_a_stage_records_holder_and_a_twice_lost_one_are_left_by_the_pass(store) -> None:
    store.put_entry({**new_record("TD-7", "f", "build", team="t"), "holder": "a"}, "t")
    lost = {**_twice_lost(), "history": [{"outcome": "lost", "reason": "to-person", "run": {"session": "b"}}]}
    store.put_entry({**new_record("TD-8", "f", "build", team="t"), **lost}, "t")
    closes = Closes()
    two_passes(store, {"a": ended(), "b": replace(ended("build-td-8", ("TD-8",)), id="b")}, closes)
    assert closes.closed == []


def test_a_close_that_fails_is_logged_and_tried_again_next_pass(store) -> None:
    closes = Closes(fails=True)
    got = two_passes(store, {"a": ended()}, closes)
    assert got.ended == ("a",)
    closes.fails = False
    stage_pass.team_pass(
        store, repo_facts(store), read_of({"a": ended()}), closes.reach(), local="home", ended_before=got.ended
    )
    assert closes.closed == [("a", stage_start.NO_HOLDER)]


def test_a_reach_with_no_close_ended_closes_nothing(store) -> None:
    ended_ones: list[str] = []
    none = lambda *_a: None  # noqa: E731
    reach = Reach(none, none, none, none, ended_ones.append)
    read = read_of({"a": ended()})
    first = stage_pass.team_pass(store, repo_facts(store), read, reach, local="home")
    got = stage_pass.team_pass(store, repo_facts(store), read, reach, local="home", ended_before=first.ended)
    assert got.ended == ("a",) and got.unended == () and ended_ones == []


class Teams:
    def __init__(self, store: StageStore, closes: Closes) -> None:
        self.store, self.closes = store, closes

    def facts(self, team: str, flow: Any, _records: Any) -> RepoFacts:
        return replace(repo_facts(self.store), team=team, doc=flow.doc)

    def reach(self, _team: str, _doc: Any) -> Reach:
        return self.closes.reach()


GOOD = "format: 3\nname: f\nstages:\n- {name: build, does: build, model: m, takes: any}\n"


def test_the_repos_state_keeps_each_teams_ended_and_drops_a_team_no_longer_in_its_flows(store) -> None:
    closes = Closes()
    teams = Teams(store, closes)
    state = stage_pass.RepoState(ended={"gone": ("z",)})
    read = read_of({"a": ended()})
    for want in ([], [("a", stage_start.NO_HOLDER)]):
        stage_pass.repo_pass(store, state, {"t": (GOOD, ())}, teams.facts, read, teams.reach, local="h")
        assert state.ended == {"t": ("a",)} and closes.closed == want


def test_a_team_pass_with_no_reading_keeps_the_ended_it_was_given(store, monkeypatch) -> None:
    def fails() -> Any:
        raise ValueError("unreadable")

    monkeypatch.setattr(store, "entries", fails)
    got = stage_pass.team_pass(
        store, repo_facts(store), read_of({}), Closes().reach(), local="home", ended_before=("a",)
    )
    assert not got.read and got.ended == ("a",)


# -- what the pass tells the home's forget pass (§4.4 *What the stage passes tell it*, TD-3025) ------------------------


def test_the_team_pass_names_every_holder_qualified_and_the_ended_it_will_close(store) -> None:
    store.put_entry({**new_record("TD-7", "f", "build", team="t"), "holder": "a@home"}, "t")
    store.put_job({"id": "pr-12", "waits": None, "holder": "j@n1", "seat": "unheld-pull-requests", "object": 12}, "t")
    lost = {**_twice_lost(), "history": [{"outcome": "lost", "reason": "to-person", "run": {"session": "b@n2"}}]}
    store.put_entry({**new_record("TD-8", "f", "build", team="t"), **lost}, "t")
    graph = {"c@n1": replace(ended("build-td-9", ("TD-9",)), id="c")}
    got = stage_pass.team_pass(store, repo_facts(store), read_of(graph, ("n1",)), Closes().reach(), local="home")
    assert got.read and got.holders == {"a", "j@n1", "b"}, "after naming.qualify; a lost run's id bare, on any host"
    assert got.closing == {"c@n1"}


def test_the_repo_pass_holds_each_team_read_and_none_for_a_team_with_no_reading(store, monkeypatch) -> None:
    teams = Teams(store, Closes())
    state = stage_pass.RepoState()
    got = stage_pass.repo_pass(
        store, state, {"t": (GOOD, ()), "u": (None, ())}, teams.facts, read_of({}), teams.reach, local="h"
    )
    assert set(got.holds) == {"t"} and "u" in got.unread
    monkeypatch.setattr(store, "entries", lambda: (_ for _ in ()).throw(ValueError("unreadable")))
    got = stage_pass.repo_pass(store, state, {"t": (GOOD, ())}, teams.facts, read_of({}), teams.reach, local="h")
    assert got.holds == {} and not got.teams["t"].read, "a team pass answering read: false holds nothing"


# -- the close itself: `if_ended`, no `get` first ---------------------------------------------------------------------


class Calls:
    def __init__(self, answer: Any = None) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []
        self.answer = answer

    def __call__(self, method: str, **kw: Any) -> Any:
        self.seen.append((method, kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_the_close_carries_if_ended_and_its_why_with_no_get_first() -> None:
    call = Calls({"id": "a", "state": "closed"})
    assert stage_start.close_ended(call, "a", stage_start.NO_HOLDER) is True
    assert call.seen == [
        ("close", {"id": "a", "closer": {"by": "tick", "why": stage_start.NO_HOLDER}, "if_ended": True})
    ]


@pytest.mark.parametrize(
    "answer",
    [
        {"id": "a", "left": True},
        {"id": "a@n", "left": True, "skipped": "build"},
        AgentError("no session a"),
        AgentError("no session a@n"),
    ],
)
def test_a_left_a_skipped_or_a_gone_session_is_no_close_and_no_failure(answer) -> None:
    holder = "a@n" if "@n" in str(answer) else "a"
    assert stage_start.close_ended(Calls(answer), holder, stage_start.FINISHED) is False


def test_any_other_error_raises_for_the_pass_to_log() -> None:
    with pytest.raises(AgentError):
        stage_start.close_ended(Calls(AgentError("n: the link dropped")), "a@n", stage_start.FINISHED)


def test_the_built_reach_and_a_reach_for_a_team_the_org_does_not_define_both_close_ended(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from shiftlead import stage_tick

    call = Calls({"id": "a", "state": "closed"})
    built = stage_pass.reach_for(
        call, object(), SimpleNamespace(name="t"), {}, lambda *a: None, lambda *a: None, host="", here="h"
    )
    kept = stage_tick.Kept(gate_land=(lambda *a: None, lambda *a: None))
    undefined = stage_tick._reach(call, tmp_path, {}, "h", kept, "t", lambda: None, {})
    for reach in (built, undefined):
        assert reach.close_ended is not None and reach.close_ended("a", stage_start.NO_HOLDER) is True
    assert [kw.get("if_ended") for _m, kw in call.seen] == [True, True]
