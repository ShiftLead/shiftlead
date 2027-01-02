"""One entry's turn in the tick's pass (design §4.9c *The home acts only where no session will*, TD-2051), on a real
`shiftlead/state` branch in a scratch repo and its bare origin."""

from __future__ import annotations

import asyncio
import gc
import hashlib
import logging
import subprocess
import threading
import time
import warnings
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sessionorc import agent_stage
from sessionorc.client import AgentError, AgentUnavailable, HomeStopping
from sessionorc.models import ProgressEntry, Session
from shiftlead import ending, stage_fetch, stage_pass, stage_size, stage_start
from shiftlead.stage_acts import Act
from shiftlead.stage_fetch import LedgerRead, RepoFacts, SessionsRead
from shiftlead.stage_make import Made
from shiftlead.stage_pass import Reach, Step, step
from shiftlead.stage_read import EntryFacts, EntryLedger
from shiftlead.stage_start import Work
from shiftlead.stagerecord import StageStore, StateError, StateMoved, flow_version, new_record

TID = "TD-7"
HEAD = "a" * 40
NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
TEXT = "## TD-7: An entry\n\n**Priority:** Low\n**Status:** Open\n\n**Why:** It matters.\n"
FLOW: dict[str, Any] = {
    "format": 3,
    "name": "f",
    "stages": [
        {"name": "build", "does": "build", "model": "m", "takes": "any", "work-pushed": "review"},
        {"name": "review", "does": "review", "model": "m", "ship": "merge"},
    ],
}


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


def facts(**over: Any) -> EntryFacts:
    base: dict[str, Any] = {
        "tid": TID,
        "person": "paul",
        "team": "t",
        "now": NOW,
        "doc": FLOW,
        "ledger": EntryLedger("open"),
        "text": TEXT,
    }
    return EntryFacts(**{**base, **over})


class World:
    """A `Reach` that records what was called."""

    def __init__(self, *, started: str | None = "s2", refused: str | None = None, end_fails: bool = False) -> None:
        self.started, self.refused, self.end_fails = started, refused, end_fails
        self.gates: list[tuple[int, str]] = []
        self.landed: list[tuple[int, str]] = []
        self.ended: list[str] = []
        self.reach = Reach(self.gate, self.land, self.start, self.claim, self.end)

    def gate(self, pr: int, head: str) -> dict[str, Any]:
        self.gates.append((pr, head))
        return {"verdict": "pass", "failed": []}

    def land(self, pr: int, head: str) -> None:
        self.landed.append((pr, head))

    def start(self, _key: str, _work: Any) -> str | None:
        return self.started

    def claim(self, _holder: str, _tid: str) -> str | None:
        return self.refused

    def end(self, sid: str) -> None:
        if self.end_fails:
            raise OSError("no such session")
        self.ended.append(sid)


def put(store: StageStore, **over: Any) -> dict[str, Any]:
    record = {**new_record(TID, "f", "build", team="t"), **over}
    store.put_entry(record, "test")
    return record


def test_no_reading_of_the_entry_takes_no_act(store):
    world = World()
    got = step(store, put(store, holder="s1"), facts(ledger=None), world.reach)
    assert (got.read, got.act, got.made) == (False, None, None)
    assert store.entry(TID)["holder"] == "s1"


def test_a_record_with_nothing_to_do_takes_no_act(store):
    world = World()
    got = step(store, put(store, holder=None, waits="parts"), facts(), world.reach)
    assert got.read and got.act is None and got.made is None


def test_a_write_that_takes_the_record_from_its_holder_ends_that_session(store):
    world = World()
    got = step(store, put(store, holder="s1"), facts(ledger=EntryLedger("archived")), world.reach)
    assert got.made.made and got.unended is None
    assert world.ended == ["s1"]
    assert store.entry(TID)["closed_at"]


def test_a_session_that_cannot_be_ended_is_reported_and_the_write_stands(store):
    world = World(end_fails=True)
    got = step(store, put(store, holder="s1"), facts(ledger=EntryLedger("archived")), world.reach)
    assert got.made.made and got.unended == "s1"
    assert store.entry(TID)["closed_at"]


def test_a_record_with_no_holder_is_offered_through_the_start_and_the_claim(store):
    world = World()
    got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), world.reach)
    assert got.act.name == "offer" and got.made.made
    assert store.entry(TID)["holder"] == "s2"
    assert world.ended == []


def test_an_offer_keeps_the_spend_the_reach_reads_for_its_holder(store):
    """§4.9c *Each holder leaves a `run`* (TD-2228): the pass hands `offer` the reach's `spent`, so the record keeps
    the holder's sums at the offer under its bare id."""
    world = World(started="s2@node")
    asked: list[str] = []
    sums = {"opus": {"input": 10, "output": 2}}
    reach = replace(world.reach, spent=lambda sid: asked.append(sid) or sums)
    got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), reach)
    assert got.act.name == "offer" and got.made.made and asked == ["s2"]
    assert store.entry(TID)["spent_before"] == {"s2": sums}


def test_an_act_whose_write_found_the_branch_moved_is_chosen_again_and_counts_no_refusal(store, monkeypatch):
    """§4.9c *A write is made only over the tip its act read* (TD-2586): a moved act is logged, its step says so, and
    it neither starts nor ends a refusal's spell."""
    from datetime import timedelta

    def moved(*_a: Any, **_k: Any) -> Any:
        raise StateMoved()

    monkeypatch.setattr(stage_pass, "_make", moved)
    got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), World().reach)
    assert got.act.name == "offer" and got.moved and got.made is None
    state = stage_pass.RepoState()
    no = Step(TID, act=got.act, made=Made(False, "x"))
    stage_pass.note_refusals(state, "t", [no], NOW)
    stage_pass.note_refusals(state, "t", [got], NOW + timedelta(minutes=5))
    assert state.spells[("t", TID)].passes == 1, "a moved act neither counts nor ends the spell"
    assert stage_pass.note_refusals(stage_pass.RepoState(), "t", [got], NOW) == []


def _push_from_another_clone(store: StageStore, tmp_path: Path) -> None:
    """A writer outside the home moves `shiftlead/state`: a file pushed to it by plain git from a second clone."""
    other = tmp_path / "other"
    origin = subprocess.run(
        ["git", "-C", str(store.root), "remote", "get-url", "origin"], capture_output=True, text=True, check=True
    ).stdout.strip()
    subprocess.run(["git", "clone", "-q", "-b", "shiftlead/state", origin, str(other)], check=True)
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "t")
    (other / "flows").mkdir(exist_ok=True)
    (other / "flows" / "theirs.yml").write_text("theirs\n")
    git(other, "add", "flows/theirs.yml")
    git(other, "commit", "-q", "-m", "theirs")
    git(other, "push", "-q", "origin", "HEAD:shiftlead/state")


def test_an_offer_whose_write_finds_the_branch_moved_ends_its_session_and_counts_no_refusal(store, tmp_path):
    """§4.9c *A write is made only over the tip its act read* (TD-2586), through the real offer: another clone pushes
    while the offer's claim is made, so its write is refused its lease. The session it started is ended, the step is
    moved, nothing of the offer is written over the other's commit, and no refusal's spell is started."""
    world = World()
    claimed = world.claim

    def claim(holder: str, tid: str) -> str | None:
        _push_from_another_clone(store, tmp_path)
        return claimed(holder, tid)

    world.reach = replace(world.reach, claim=claim)
    got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), world.reach)
    assert got.act.name == "offer" and got.moved and not got.made.made
    assert world.ended == ["s2"], "the session the moved offer started is ended"
    assert store.entry(TID)["holder"] is None
    assert store.flow("theirs") == "theirs\n", "the other writer's commit stands"
    state = stage_pass.RepoState()
    assert stage_pass.note_refusals(state, "t", [got], NOW) == [] and state.spells == {}


def test_an_offer_whose_claim_is_refused_ends_the_session_it_started(store):
    world = World(refused="over its line")
    got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), world.reach)
    assert not got.made.made and "over its line" in got.made.why
    assert world.ended == ["s2"]
    assert store.entry(TID)["holder"] is None


def test_a_record_marked_merging_runs_the_gate_and_the_merge(store):
    world = World()
    record = put(
        store,
        stage="review",
        holder=None,
        pr=7,
        waits="merging",
        merging={"head": HEAD, "stage": "review", "outcome": "ship"},
    )
    rows = ({"number": 7, "state": "open", "head": HEAD},)
    got = step(store, record, facts(rows=rows), world.reach)
    assert got.act.case == "merging" and got.made.made
    assert world.gates == [(7, HEAD)] and world.landed == [(7, HEAD)]


def test_an_act_that_raises_is_that_entrys_failure_and_never_the_pass(store, monkeypatch):
    world = World()
    record = put(store, holder="s1")

    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("the disk is full")

    monkeypatch.setattr(store, "put_entry", boom)
    got = step(store, record, facts(ledger=EntryLedger("archived")), world.reach)
    assert not got.made.made and "the disk is full" in got.made.why
    assert world.ended == []


def test_an_entry_with_no_record_is_offered_and_its_record_written(store):
    world = World()
    entry = {"id": TID, "kind": "build", "owner": "grinder", "pickable": "yes", "team": ""}
    got = step(store, None, facts(entry=entry, may_start=True, within_size=True), world.reach)
    assert got.act.name == "offer" and got.made.made
    assert (store.entry(TID)["holder"], store.entry(TID)["stage"]) == ("s2", "build")


def test_a_lost_holder_is_ended_and_its_offer_counted(store):
    world = World()
    got = step(store, put(store, holder="s1", offers=1), facts(may_start=True, within_size=True), world.reach)
    assert (got.act.name, got.act.case) == ("offer-again", "lost") and got.made.made
    assert world.ended == ["s1"]
    assert (store.entry(TID)["holder"], store.entry(TID)["offers"]) == (None, 2)


def _at_rest(idle: timedelta) -> Session:
    at = (NOW - idle).isoformat()
    s = Session(id="s1", name="s1", kind="agent", adapter="claude-code", dir="/r", state="idle", confidence="hook")
    s.unattended, s.created, s.turn_at, s.since = True, at, at, at
    return s


def test_a_holder_at_rest_is_sent_its_line_and_its_record_is_unchanged(store):
    """TD-3459, §4.9c act 4 *Nudged before it is replaced*."""
    before, world, sent = put(store, holder="s1", offers=1), World(), []
    reach = replace(world.reach, nudge=lambda *a: sent.append(a) or {"answer": "sent"})
    got = step(store, before, facts(may_start=True, session=_at_rest(timedelta(minutes=20))), reach)
    assert got.act.name == "nudge" and got.made.made and got.made.why == "sent"
    assert store.entry(TID) == before and world.ended == []
    assert sent == [("s1", NOW - timedelta(minutes=20), stage_start.nudge_line("stage", TID, 20, "build"))]


def test_a_holder_a_full_disk_stopped_is_sent_the_disk_line(store):
    """TD-3461, §4.9c act 4: the spell's end sends it at once, through the step."""
    record, world, sent = put(store, holder="s1", offers=1), World(), []
    reach = replace(world.reach, nudge=lambda *a: sent.append(a) or {"answer": "sent"})
    s = _at_rest(timedelta(minutes=5))
    got = step(
        store,
        record,
        facts(
            may_start=True,
            session=s,
            disk_full={"": [{"since": "2000-01-01T00:00:00Z", "until": NOW.strftime("%Y-%m-%dT%H:%M:%SZ")}]},
        ),
        reach,
    )
    assert got.act.name == "nudge" and "disk was full" in sent[0][2] and store.entry(TID) == record


def test_a_holder_no_line_reaches_is_replaced_at_two_hours_and_a_failed_nudge_is_its_own(store):
    """TD-3459: a node at another build is learnt from the answer, and the silent act passes the write's own choice."""
    record, world = put(store, holder="s1", offers=1), World()
    reach = replace(world.reach, nudge=lambda *_a: {"answer": "left", "skipped": "build"})
    assert step(store, record, facts(may_start=True, session=_at_rest(timedelta(hours=1))), reach).act is None
    got = step(store, record, facts(may_start=True, session=_at_rest(timedelta(hours=2))), reach)
    assert (got.act.name, got.act.case) == ("offer-again", "silent") and got.made.made and world.ended == ["s1"]

    def down(*_a):
        raise AgentUnavailable("no answer")

    record = put(store, holder="s1", offers=1)
    reach = replace(world.reach, nudge=down)
    got = step(store, record, facts(may_start=True, session=_at_rest(timedelta(hours=1))), reach)
    assert got.made.why == "left" and store.entry(TID) == record


def test_a_record_that_moved_since_its_reading_ends_no_session(store):
    world = World()
    stale = put(store, holder="s1")
    store.put_entry({**stale, "holder": None, "closed_at": "2026-11-23T11:00:00Z"}, "closed meanwhile")
    got = step(store, stale, facts(ledger=EntryLedger("archived")), world.reach)
    assert got.act.case == "close" and not got.made.made
    assert world.ended == []


class Calls:
    def __init__(self, fail: Exception | None = None, verdict: str = "free") -> None:
        self.fail, self.verdict, self.seen = fail, verdict, []

    def __call__(self, method: str, **kw: Any) -> dict[str, Any]:
        self.seen.append((method, kw))
        if self.fail is not None:
            raise self.fail
        return {"verdict": self.verdict} if method == "name_check" else {"id": "build-td-7"}


def launched(host: str = "") -> stage_start.StageLaunch:
    x = SimpleNamespace(host=host, dir="/r", name="build-td-7")
    got = SimpleNamespace(
        launch=x, pick=None, create_params=lambda controllers: {"name": x.name, "controllers": controllers}
    )
    return got  # type: ignore[return-value]


def reach(monkeypatch: pytest.MonkeyPatch, call: Calls, *, started: bool = True, host: str = "") -> stage_pass.Reach:
    monkeypatch.setattr(stage_start, "launch", lambda *a, **k: launched(host))
    monkeypatch.setattr(stage_start, "team_started", lambda *a: started)
    team = SimpleNamespace(name="t")
    return stage_pass.reach_for(call, object(), team, {}, lambda *a: None, lambda *a: None, host="", here="h")


class Resting:
    """A host agent's `call` that answers `get` with an unattended session resting since `since`, and records each
    method and its arguments."""

    def __init__(self, since: str = "2026-11-30T10:00:00Z") -> None:
        self.since, self.seen = since, []

    def __call__(self, method: str, **kw: Any) -> dict[str, Any]:
        self.seen.append((method, kw))
        return {"state": "idle", "unattended": True, "since": self.since} if method == "get" else {}


def test_the_built_reach_closes_a_finished_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """TD-2627: the reach the home builds carries `finish`, so a finished session that rested is read and closed; a
    `None` would close nothing, silently (§4.9c act 5 *A finished session is closed too*)."""
    call = Resting()
    got = reach(monkeypatch, call)  # type: ignore[arg-type]
    assert got.finish is not None and got.finish("s1", "2026-11-30T10:00:00Z||")
    assert [(m, kw["id"]) for m, kw in call.seen] == [("get", "s1"), ("close", "s1")]
    assert call.seen[1][1]["closer"]["why"] == stage_start.FINISHED


def test_a_start_creates_the_session_and_names_its_holder(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Calls()
    assert reach(monkeypatch, call).start("build", Work("TD-7")) == "build-td-7"
    assert [m for m, _ in call.seen] == ["host", "name_check", "create"]


def test_a_start_on_a_node_names_the_holder_by_its_address(monkeypatch: pytest.MonkeyPatch) -> None:
    assert reach(monkeypatch, Calls(), host="n1").start("build", Work("TD-7")) == "build-td-7@n1"


def test_a_team_not_started_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Calls()
    assert reach(monkeypatch, call, started=False).start("build", Work("TD-7")) is None
    assert [m for m, _ in call.seen] == ["host"]


def test_a_live_name_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Calls(verdict="live")
    assert reach(monkeypatch, call).start("build", Work("TD-7")) is None
    assert [m for m, _ in call.seen] == ["host", "name_check"]


def test_a_claim_is_written_on_the_holder_and_a_refusal_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Calls()
    assert reach(monkeypatch, call).claim("a", "TD-7") is None
    assert call.seen == [("progress", {"id": "a", "ref": "TD-7", "status": "claimed"})]
    assert reach(monkeypatch, Calls(AgentError("over its line"))).claim("a", "TD-7") == "over its line"
    with pytest.raises(AgentUnavailable):  # no answer is no refusal: nothing rests on it (TD-4130)
        reach(monkeypatch, Calls(AgentUnavailable("no answer"))).claim("a", "TD-7")


def test_an_end_closes_the_session_as_the_tick() -> None:
    call = Calls()
    stage_start.end(call, "a@n1", "why")
    assert call.seen == [("close", {"id": "a@n1", "closer": {"by": "tick", "why": "why"}})]


def test_an_end_of_a_session_already_gone_is_no_failure() -> None:
    stage_start.end(Calls(AgentError("no session a")), "a")


@pytest.mark.parametrize(
    "error",
    [
        AgentError("a runs on n1: this call does not cross the link"),
        AgentUnavailable("down"),
        # an unreachable agent is a failure even worded as a local session already gone (TD-2138)
        AgentUnavailable("no session a"),
    ],
)
def test_an_end_that_could_not_reach_the_session_is_a_failure(error: AgentError) -> None:
    with pytest.raises(AgentError):
        stage_start.end(Calls(error), "a")


@pytest.mark.parametrize(
    ("holder", "words"),
    [("a@n1", "no session a@n1"), ("a@n1", "n1: no session a"), ("a@home", "no session a@home")],
)
def test_a_no_session_for_a_node_address_does_not_prove_it_gone(holder: str, words: str) -> None:
    with pytest.raises(AgentError):
        stage_start.end(Calls(AgentError(words)), holder)


def test_the_reach_ends_a_session_through_the_close(monkeypatch: pytest.MonkeyPatch) -> None:
    call = Calls()
    reach(monkeypatch, call).end("a")
    assert [m for m, _ in call.seen] == ["close"]


class SeatCalls(Calls):
    def __call__(self, method: str, **kw: Any) -> dict[str, Any]:
        self.seen.append((method, kw))
        return {"models": {"x": {}}}


def test_the_reach_reads_a_sessions_spend_from_the_seat_ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    call = SeatCalls()
    got = reach(monkeypatch, call).spent
    assert got is not None and got("build-td-7") == {"x": {}}
    assert call.seen == [("seats", {"record": "build-td-7"})]
    assert stage_pass.Reach(None, None, None, None, None).spent is None  # type: ignore[arg-type]


# -- one team's pass -----------------------------------------------------------------------------------------


def row(tid: str = TID, **over: Any) -> dict[str, Any]:
    return {"id": tid, "kind": "build", "pickable": "yes", **over}


def stage_session(name: str = "build-td-7", lane: tuple[str, ...] = (TID,)) -> Session:
    s = Session(id="a", name=name, dir="/r", kind="agent", adapter="claude-code", state="working")
    s.team, s.lane, s.unattended = "t", list(lane), True
    return s


def repo_facts(store: StageStore, *entries: dict[str, Any]) -> RepoFacts:
    return RepoFacts(
        root=store.root,
        ref="origin/main",
        read=LedgerRead("docs/ledger", "", None, lambda _path: None),
        person="paul",
        team="t",
        now=NOW,
        doc=FLOW,
        entries=entries,
        sessions={},
    )


def offerable(tid: str) -> EntryFacts:
    text = TEXT.replace(TID, tid)
    return facts(tid=tid, text=text, entry=row(tid), may_start=True, within_size=True)


def no_sessions() -> SessionsRead:
    return SessionsRead({}, frozenset(), frozenset())


@pytest.fixture
def read_as_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each entry's facts without a ledger on disk: the pass's own order is what these tests read."""
    monkeypatch.setattr(stage_pass, "facts_on", lambda _repo, tid, _record: offerable(tid))


def test_a_pass_turns_to_its_open_records_then_what_its_lane_may_take() -> None:
    records = {
        "TD-1": {"team": "t"},
        "TD-2": {"team": "other"},
        "TD-3": {"team": "t", "closed_at": "2026-11-01"},
        "TD-4": {"team": "other"},
    }
    entries = [row("TD-3"), row("TD-4"), row("TD-5"), row("TD-6", pickable="no"), row("board:x")]
    assert stage_pass.targets(records, entries, "t") == ["TD-1", "TD-3", "TD-5"]


def test_a_pass_turns_to_the_entries_in_the_ranks_order_after_its_open_records() -> None:
    """TD-2867: the rank's `order`, not the ledger's file order; an entry with no order after the ranked, by id."""
    records = {"TD-9": {"team": "t"}}
    entries = [row("TD-2", order=2), row("TD-12"), row("TD-3", order=0), row("TD-5"), row("TD-8", order=1)]
    assert stage_pass.targets(records, entries, "t") == ["TD-9", "TD-3", "TD-8", "TD-2", "TD-5", "TD-12"]


def test_a_reopened_entry_is_turned_to_under_its_records_own_key() -> None:
    assert stage_pass.targets({"TD-007": {"team": "t", "closed_at": "x"}}, [row("TD-7")], "t") == ["TD-007"]


def test_a_pickable_entry_with_no_record_is_offered(store, read_as_given):
    world = World()
    got = stage_pass.team_pass(store, repo_facts(store, row()), no_sessions(), world.reach, local="home")
    assert [s.act.name for s in got.steps] == ["offer"]
    assert store.entry(TID)["holder"] == "s2"


def test_a_stranded_session_is_ended_on_its_second_pass_and_its_entry_waits(store, read_as_given):
    world = World()
    read = SessionsRead({"a": stage_session()}, frozenset(), frozenset())
    first = stage_pass.team_pass(store, repo_facts(store, row()), read, world.reach, local="home")
    assert (first.seen, first.steps, world.ended) == (("a",), (), [])
    second = stage_pass.team_pass(store, repo_facts(store, row()), read, world.reach, local="home", before=first.seen)
    assert world.ended == ["a"] and second.steps == () and store.entry(TID) is None


def finished_session() -> Any:
    s = stage_session()
    s.state, s.confidence, s.since = "idle", "hook", "2026-11-30T10:00:00Z"
    s.progress = [ProgressEntry(ref=TID, status="done")]
    return s


def test_a_finished_session_that_rests_is_closed_on_its_second_pass_and_holds_no_entry_back(store, read_as_given):
    """TD-2489, TD-2574: a session that reported its part over and sits at its prompt is closed by the home, by the
    finished road and never the stranded one."""
    world, closed = World(), []
    reach = replace(world.reach, finish=lambda a, at: closed.append((a, at)))
    read = SessionsRead({"a": finished_session()}, frozenset(), frozenset())
    first = stage_pass.team_pass(store, repo_facts(store, row()), read, reach, local="home")
    assert first.seen == () and list(first.finished) == ["a"] and closed == []
    assert [x.act.name for x in first.steps] == ["offer"]
    ended = list(world.ended)
    stage_pass.team_pass(store, repo_facts(store), read, reach, local="home", rested=first.finished)
    assert closed == [("a", "2026-11-30T10:00:00Z||")] and "a" not in world.ended[len(ended) :]


def test_a_finished_session_that_cannot_be_closed_is_tried_again(store, read_as_given):
    def fails(_address, _stamp):
        raise AgentError("down")

    reach = replace(World().reach, finish=fails)
    read = SessionsRead({"a": finished_session()}, frozenset(), frozenset())
    first = stage_pass.team_pass(store, repo_facts(store), read, reach, local="home")
    got = stage_pass.team_pass(store, repo_facts(store), read, reach, local="home", rested=first.finished)
    assert got.unended == ("a",) and got.finished == first.finished


def test_the_repos_passes_keep_the_stamps_from_one_to_the_next(store, read_as_given):
    state, teams = stage_pass.RepoState(finished={"gone": {"z": "x"}}), Teams(store)
    closed: list[str] = []
    teams.world.reach = replace(teams.world.reach, finish=lambda a, _at: closed.append(a))
    read = SessionsRead({"a": finished_session()}, frozenset(), frozenset())
    for want in ([], ["a"]):
        stage_pass.repo_pass(store, state, {"t": (GOOD, ())}, teams.facts, read, teams.reach, local="h")
        assert state.finished == {"t": {"a": "2026-11-30T10:00:00Z||"}} and closed == want


class Get(Calls):
    """`Calls` whose `get` answers a view."""

    def __init__(self, view: Any) -> None:
        super().__init__()
        self.view = view

    def __call__(self, method: str, **kw: Any) -> Any:
        self.seen.append((method, kw))
        if method == "get":
            if isinstance(self.view, Exception):
                raise self.view
            return self.view
        return None


IDLE = {"state": "idle", "unattended": True, "since": "t", "shells_at": None, "subagent_at": None}


def test_the_close_of_a_finished_session_says_so_and_reads_it_again_first() -> None:
    call = Get(IDLE)
    assert stage_start.finish(call, "a", "t||") is True
    assert call.seen == [
        ("get", {"id": "a"}),
        ("close", {"id": "a", "closer": {"by": "tick", "why": "its part is over"}}),
    ]
    assert ending.TICK_WHY["its part is over"]


@pytest.mark.parametrize(
    "over",
    [
        {"state": "working"},
        {"state": "unreachable"},
        {"shells_live": True},
        {"subagents_live": True},
        {"since": "u"},
        {"unattended": False},
    ],
)
def test_a_finished_session_that_moved_since_the_pass_read_it_is_left_alone(over: dict[str, Any]) -> None:
    call = Get({**IDLE, **over})
    assert stage_start.finish(call, "a", "t||") is False
    assert [m for m, _ in call.seen] == ["get"]


def test_a_finished_session_already_gone_is_no_failure_and_an_unreachable_agent_is() -> None:
    assert stage_start.finish(Get(AgentError("no session a")), "a", "t||") is False
    for e in (AgentUnavailable("no session a"), AgentError("no session a@n1")):
        with pytest.raises(AgentError):
            stage_start.finish(Get(e), "a", "t||")


def test_a_stranded_session_that_cannot_be_ended_is_tried_again(store, read_as_given):
    world = World(end_fails=True)
    read = SessionsRead({"a": stage_session()}, frozenset(), frozenset())
    got = stage_pass.team_pass(store, repo_facts(store), read, world.reach, local="home", before=("a",))
    assert got.unended == ("a",) and got.seen == ("a",)


def test_one_entrys_failed_read_never_stops_the_pass(store, monkeypatch):
    def read(_repo: Any, tid: str, _record: Any) -> EntryFacts:
        if tid == "TD-1":
            raise OSError("the ledger could not be read")
        return offerable(tid)

    monkeypatch.setattr(stage_pass, "facts_on", read)
    world = World()
    repo = repo_facts(store, row("TD-1"), row("TD-2"))
    got = stage_pass.team_pass(store, repo, no_sessions(), world.reach, local="h")
    assert [(s.tid, s.read) for s in got.steps] == [("TD-1", False), ("TD-2", True)]
    assert store.entry("TD-2")["holder"] == "s2"


def test_unreadable_records_take_no_act_and_keep_the_last_passs_sightings(store, monkeypatch):
    def broken() -> dict[str, Any]:
        raise StateError("origin did not answer")

    monkeypatch.setattr(store, "seen", broken)
    world = World()
    got = stage_pass.team_pass(store, repo_facts(store, row()), no_sessions(), world.reach, local="h", before=("a",))
    assert got == stage_pass.TeamPass(seen=("a",), read=False) and world.ended == []


def test_unreadable_records_hand_on_the_last_passs_rests(store, monkeypatch):
    """TD-2627: a pass that cannot read the records hands the rests it was given to the next, so no rest starts over."""

    def broken() -> dict[str, Any]:
        raise StateError("origin did not answer")

    monkeypatch.setattr(store, "seen", broken)
    rested = {"b": "2026-11-30T10:00:00Z||"}
    got = stage_pass.team_pass(store, repo_facts(store, row()), no_sessions(), World().reach, local="h", rested=rested)
    assert got.finished == rested and not got.read


def test_a_moved_flow_copy_hands_on_the_last_passs_rests(store):
    rested = {"b": "2026-11-30T10:00:00Z||"}
    got = stage_pass.team_pass(
        store, repo_facts(store, row()), no_sessions(), World().reach, local="h", rested=rested, kept="name: other\n"
    )
    assert got.finished == rested and not got.read


def test_the_flow_copy_is_stored_once_the_records_are_read(store, read_as_given):
    order: list[str] = []
    seen, put_flow = store.seen, store.put_flow
    store.seen = lambda: (order.append("read"), seen())[1]  # type: ignore[method-assign]
    store.put_flow = lambda team, text, **kw: (order.append("put"), put_flow(team, text, **kw))[1]  # type: ignore[method-assign]
    stage_pass.team_pass(store, repo_facts(store), no_sessions(), World().reach, local="h", put="name: f\n")
    # the new entries' sweep reads the records again for its acts (§4.9 *The order a short room is shared in*)
    assert order == ["read", "put", "read"] and store.flow("t") == "name: f\n"


def test_a_stranded_session_never_holds_back_the_acts_on_an_open_record(store, read_as_given, monkeypatch):
    put(store, holder=None, waits="parts")
    monkeypatch.setattr(stage_pass, "facts_on", lambda _r, tid, _rec: facts(tid=tid, ledger=EntryLedger("archived")))
    world = World(end_fails=True)
    read = SessionsRead({"a": stage_session()}, frozenset(), frozenset())
    got = stage_pass.team_pass(store, repo_facts(store), read, world.reach, local="home", before=("a",))
    assert got.unended == ("a",) and [s.tid for s in got.steps] == [TID]
    assert store.entry(TID)["closed_at"]


@pytest.mark.parametrize("error", [StateError("refused"), ValueError("not a team name")])
def test_a_flow_copy_that_cannot_be_stored_steps_no_entry(store, read_as_given, monkeypatch, error):
    def refuse(_team: str, _text: str, **_kw: Any) -> str:
        raise error

    monkeypatch.setattr(store, "put_flow", refuse)
    got = stage_pass.team_pass(
        store, repo_facts(store, row()), no_sessions(), World().reach, local="h", put="name: f\n"
    )
    assert got.flow_unstored and got.steps == () and store.entry(TID) is None


def test_a_flow_copy_that_cannot_be_stored_still_hands_on_what_the_pass_saw(store, read_as_given, monkeypatch):
    """TD-2570: a pass whose flow copy is refused still passes its stranded and finished sightings to the next, so a
    copy that keeps failing never keeps a session from being ended or closed."""

    def refuse(_team: str, _text: str, **_kw: Any) -> str:
        raise StateError("refused")

    monkeypatch.setattr(store, "put_flow", refuse)
    world, closed = World(), []
    reach = replace(world.reach, finish=lambda a, at: closed.append((a, at)))
    read = SessionsRead({"a": stage_session(), "b": finished_session()}, frozenset(), frozenset())
    first = stage_pass.team_pass(store, repo_facts(store, row()), read, reach, local="home", put="name: f\n")
    assert first.flow_unstored and first.seen == ("a",) and list(first.finished) == ["b"]
    assert (world.ended, closed) == ([], [])
    second = stage_pass.team_pass(
        store,
        repo_facts(store, row()),
        read,
        reach,
        local="home",
        before=first.seen,
        rested=first.finished,
        put="name: f\n",
    )
    assert second.flow_unstored and world.ended == ["a"] and closed == [("b", "2026-11-30T10:00:00Z||")]


def test_a_record_that_is_not_an_object_never_stops_the_pass(store, read_as_given, monkeypatch):
    monkeypatch.setattr(store, "seen", lambda: {"TD-9": ["not", "a", "record"]})
    monkeypatch.setattr(store, "put_entry", lambda *_a: "sha")
    got = stage_pass.team_pass(store, repo_facts(store), no_sessions(), World().reach, local="h")
    assert got == stage_pass.TeamPass()


# -- one repo's pass ---------------------------------------------------------------------------------------------


def test_a_session_here_is_found_by_the_homes_own_address_too() -> None:
    here, there = stage_session(), stage_session("build-td-8", ("TD-8",))
    read = SessionsRead({"a": here, "b@node": there}, frozenset({"node"}), frozenset({"a", "b@node"}))
    got = stage_pass.addressed(read, "home")
    assert got.sessions["a"] is here and got.sessions["a@home"] is here and got.sessions["b@node"] is there
    assert "b@node@home" not in got.sessions and got.read_nodes == {"node", "home"}
    assert got.open_asks == {"a", "a@home", "b@node"}


def flow_of(doc: dict[str, Any] = FLOW) -> stage_fetch.TeamFlow:
    return stage_fetch.TeamFlow(doc)


def made(store: StageStore, **over: Any) -> RepoFacts | None:
    asked: list[int] = over.pop("asked", [])
    args: dict[str, Any] = {
        "person": "paul",
        "team": "t",
        "now": NOW,
        "flow": flow_of(),
        "entries": [row()],
        "prs": {"open": [], "recent": []},
        "read_one": lambda n: (asked.append(n), None)[1],
        "records": {},
        "sessions": no_sessions(),
        "checkouts": {},
        "local": "home",
        "host_teams": {},
        "protected": [],
        **over,
    }
    return stage_pass.repo_facts(
        store.root, "origin/main", LedgerRead("docs/ledger", TEXT, None, lambda _p: None), **args
    )


def test_no_reading_of_the_pull_requests_is_no_reading_of_the_team(store):
    assert made(store, prs={"error": "gh failed"}) is None
    assert made(store, prs=None) is None


def test_the_facts_carry_the_flow_that_runs_and_the_one_its_records_were_written_under(store):
    was = {**FLOW, "name": "old"}
    got = made(store, flow=stage_fetch.TeamFlow(FLOW, was=was, put="x"))
    assert got is not None and got.doc == FLOW and got.was == was and got.entries == (row(),)


def test_an_open_records_pull_request_the_reading_lacks_is_read_by_its_number(store):
    asked: list[int] = []
    records = {"TD-1": {"pr": 5}, "TD-2": {"pr": 6, "closed_at": "2026-11-01"}, "TD-3": {"pr": None}, "TD-4": []}
    made(store, records=records, asked=asked)
    assert asked == [5]


@pytest.mark.parametrize(
    ("started", "host_teams", "may", "holds"),
    [
        (True, {}, True, False),
        (True, {"t": {"balance": {"crossed": True}}}, True, True),
        (True, {"other": {"balance": {"crossed": True}}}, True, False),
        (False, {}, False, False),
    ],
)
def test_a_team_over_its_line_holds_new_entries_and_may_still_start(store, started, host_teams, may, holds):
    """§4.9d *Holds new work* (TD-2065): over a line the team takes no new entry; its entries in stages go on."""
    got = made(store, started=started, host_teams=host_teams, within_size=True)
    assert got is not None and got.may_start is may and got.holds_new is holds and got.within_size


def test_a_holder_written_in_the_homes_address_form_is_read_as_the_session_here(store):
    s = stage_session()
    repo = made(store, sessions=SessionsRead({"a": s}, frozenset(), frozenset({"a"})))
    assert repo is not None
    got = stage_fetch.facts_on(repo, TID, {**new_record(TID, "f", "build", team="t"), "holder": "a@home"})
    assert got is not None and got.session is s and got.open_ask


def test_held_is_unknown_while_a_node_with_a_checkout_of_the_repo_is_unread(store):
    pr = {"number": 4, "state": "open", "branch": "build-td-7"}
    unknown = made(store, prs={"open": [pr], "recent": []}, checkouts={"node": ["/r"]})
    assert unknown is not None and unknown.held is None
    known = made(store, prs={"open": [pr], "recent": []}, checkouts={"home": ["/r"]})
    assert known is not None and known.held == frozenset()


class Teams:
    """A `FactsFor` that records the flows it was given, and a `Reach` per team."""

    def __init__(self, store: StageStore, *, none_for: tuple[str, ...] = ()) -> None:
        self.store, self.none_for = store, none_for
        self.flows: dict[str, stage_fetch.TeamFlow] = {}
        self.reached: dict[str, Any] = {}
        self.world = World()

    def facts(self, team: str, flow: stage_fetch.TeamFlow, _records: Any) -> RepoFacts | None:
        self.flows[team] = flow
        return None if team in self.none_for else replace(repo_facts(self.store), team=team, doc=flow.doc)

    def reach(self, team: str, doc: Any) -> Reach:
        self.reached[team] = doc
        return self.world.reach


GOOD = "format: 3\nname: f\nstages:\n- {name: build, does: build, model: m, takes: any}\n"


def test_a_failing_flow_runs_its_last_good_copy_and_is_told_once(store, read_as_given):
    store.put_flow("t", GOOD)
    state, teams = stage_pass.RepoState(), Teams(store)
    first = stage_pass.repo_pass(
        store, state, {"t": ("bad", ["no stages"])}, teams.facts, no_sessions(), teams.reach, local="h"
    )
    assert first.tell == {"t": ("no stages",)} and teams.flows["t"].doc["name"] == "f" and "t" in first.teams
    assert teams.reached["t"]["name"] == "f", "a session starts from the last good copy, never the failing flow"
    again = stage_pass.repo_pass(
        store, state, {"t": ("bad", ["no stages"])}, teams.facts, no_sessions(), teams.reach, local="h"
    )
    assert again.tell == {}
    other = stage_pass.repo_pass(
        store, state, {"t": ("bad", ["a loop"])}, teams.facts, no_sessions(), teams.reach, local="h"
    )
    assert other.tell == {"t": ("a loop",)}
    stage_pass.repo_pass(store, state, {"t": (GOOD, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert state.told == {}
    back = stage_pass.repo_pass(
        store, state, {"t": ("bad", ["a loop"])}, teams.facts, no_sessions(), teams.reach, local="h"
    )
    assert back.tell == {"t": ("a loop",)}


def test_a_flow_that_fails_with_no_good_copy_is_told_and_its_team_unread(store):
    state, teams = stage_pass.RepoState(), Teams(store)
    got = stage_pass.repo_pass(store, state, {"t": (None, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert got.unread == ("t",) and got.tell == {"t": ("the flow could not be read",)} and teams.flows == {}


def test_a_passing_flow_replaces_the_copy_after_the_pass_reads_the_records(store, read_as_given):
    state, teams = stage_pass.RepoState(), Teams(store)
    stage_pass.repo_pass(store, state, {"t": (GOOD, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert store.flow("t") == GOOD and teams.flows["t"].put == GOOD


@pytest.mark.parametrize("current", [GOOD, GOOD + "# edited\n"], ids=["copy-kept", "copy-to-put"])
def test_a_switch_between_the_flows_choice_and_the_teams_pass_is_never_overwritten(
    store, read_as_given, monkeypatch, current
):
    """§4.9c *Every read that decides a write is in the write's span, the team's copy of its flow among them*
    (TD-2586): a Switch pushes another flow's copy after `_repo_team` read the copy it chose from. The pass neither
    writes its own choice over the Switch's copy nor runs an act on the copy it read: the team has no reading this pass,
    and its flow is chosen again at the next."""
    store.put_flow("t", GOOD)
    put(store, holder=None)
    switched = GOOD.replace("name: f", "name: g")
    chose = stage_pass.team_flow

    def choose_then_switch(*args: Any) -> Any:
        got = chose(*args)
        StageStore(store.root).put_flow("t", switched)  # the Switch's commit point, by the home's own writer
        return got

    monkeypatch.setattr(stage_pass, "team_flow", choose_then_switch)
    state, teams = stage_pass.RepoState(), Teams(store)
    got = stage_pass.repo_pass(store, state, {"t": (current, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert not got.teams["t"].read and got.teams["t"].steps == ()
    assert store.flow("t") == switched, "the Switch's copy stands"
    assert store.entry(TID)["holder"] is None, "no act ran on the copy the Switch replaced"
    assert got.refused == () and state.spells == {}


def test_a_team_with_no_facts_is_unread_and_the_others_go_on(store, read_as_given):
    state, teams = stage_pass.RepoState(), Teams(store, none_for=("a",))
    flows = {"a": (GOOD, []), "b": (GOOD, [])}
    got = stage_pass.repo_pass(store, state, flows, teams.facts, no_sessions(), teams.reach, local="h")
    assert got.unread == ("a",) and list(got.teams) == ["b"]


def test_each_teams_sightings_are_kept_for_its_next_pass_and_a_gone_team_forgotten(store, read_as_given):
    read = SessionsRead({"a": stage_session()}, frozenset(), frozenset())
    state, teams = stage_pass.RepoState(told={"gone": ("x",)}, seen={"gone": ("z",)}), Teams(store)
    stage_pass.repo_pass(store, state, {"t": (GOOD, [])}, teams.facts, read, teams.reach, local="home")
    assert state.seen == {"t": ("a",)} and state.told == {} and teams.world.ended == []
    stage_pass.repo_pass(store, state, {"t": (GOOD, [])}, teams.facts, read, teams.reach, local="home")
    assert teams.world.ended == ["a"]


def test_the_closed_records_are_swept_once_for_the_repo(store, monkeypatch):
    calls: list[Any] = []
    monkeypatch.setattr(stage_pass.stage_make, "sweep_closed", lambda s, now, *_: (calls.append(now), ["TD-1"])[1])
    teams = Teams(store)
    flows = {"a": (None, []), "b": (None, [])}
    got = stage_pass.repo_pass(
        store, stage_pass.RepoState(), flows, teams.facts, no_sessions(), teams.reach, local="h", now=NOW
    )
    assert calls == [NOW] and got.swept == ("TD-1",)


def test_a_sweep_that_fails_never_fails_the_pass(store, monkeypatch):
    def refuse(_s: Any, _now: Any) -> list[str]:
        raise TypeError("a closed date that is not a string")

    monkeypatch.setattr(stage_pass.stage_make, "sweep_closed", refuse)
    teams = Teams(store)
    got = stage_pass.repo_pass(store, stage_pass.RepoState(), {}, teams.facts, no_sessions(), teams.reach, local="h")
    assert got == stage_pass.RepoPass()


@pytest.mark.parametrize("where", ["facts", "reach"])
def test_one_teams_failure_never_stops_the_other_teams_or_the_sweep(store, read_as_given, monkeypatch, where):
    swept: list[Any] = []
    monkeypatch.setattr(stage_pass.stage_make, "sweep_closed", lambda _s, now, *_: (swept.append(now), [])[1])
    teams = Teams(store)

    def facts(team: str, flow: stage_fetch.TeamFlow, records: Any) -> RepoFacts | None:
        if where == "facts" and team == "a":
            raise RuntimeError("the forge did not answer")
        return teams.facts(team, flow, records)

    def reach(team: str, _doc: Any) -> Reach:
        if where == "reach" and team == "a":
            raise KeyError(team)
        return teams.reach(team, _doc)

    state = stage_pass.RepoState()
    flows = {"a": ("bad", ["no stages"]), "b": (GOOD, [])}
    store.put_flow("a", GOOD)
    got = stage_pass.repo_pass(store, state, flows, facts, no_sessions(), reach, local="h")
    assert got.unread == ("a",) and list(got.teams) == ["b"] and swept == [None]
    assert got.tell == {"a": ("no stages",)}


def test_records_that_cannot_be_read_read_no_pull_request_by_number(store, read_as_given, monkeypatch):
    def broken() -> dict[str, Any]:
        raise TypeError("not a mapping")

    given: list[Any] = []
    teams = Teams(store)
    monkeypatch.setattr(store, "seen", broken)
    monkeypatch.setattr(stage_pass.stage_make, "sweep_closed", lambda _s, _n: [])
    stage_pass.repo_pass(
        store,
        stage_pass.RepoState(),
        {"t": (GOOD, [])},
        lambda t, f, r: (given.append(r), None)[1],
        no_sessions(),
        teams.reach,
        local="h",
    )
    assert given == [{}]


def test_a_refusal_stands_after_three_passes_over_ten_minutes_and_is_told_once() -> None:
    """TD-2051 (§4.9c *A refusal that stands*): the same act refused for the same reason on three passes running, the
    first at least ten minutes before the last, is told once; a pass with no reading neither counts nor ends it."""
    from datetime import timedelta

    state = stage_pass.RepoState()
    no = Step("TD-7", act=Act("reconcile", "merged"), made=Made(False, "the ledger refused"))
    at = [NOW + timedelta(minutes=m) for m in (0, 4, 8, 12, 13)]
    got = [stage_pass.note_refusals(state, "t", [no], a) for a in at[:3]]
    assert got == [[], [], []], "three passes, but only eight minutes"
    assert stage_pass.note_refusals(state, "t", [Step("TD-7", read=False)], at[3]) == []
    [told] = stage_pass.note_refusals(state, "t", [no], at[3])
    assert (told.tid, told.team, told.act, told.why, told.since) == (
        "TD-7",
        "t",
        "reconcile (merged)",
        "the ledger refused",
        NOW,
    )
    assert stage_pass.note_refusals(state, "t", [no], at[4]) == [], "told once"


def test_an_offer_a_node_refused_is_told_with_the_nodes_reason(store) -> None:
    """TD-2582 (§4.9c *A refusal that stands*, §4.9d *A team on a node*): a start held back by a node's refusal is
    refused with the node's words, the same on every pass while the hold stands, so the note that tells it names
    them rather than saying only that no session was started."""
    from datetime import timedelta

    words = "t cannot run opus on n: no login in its list offers opus"

    def held(_key: str, _work: Any) -> str | None:
        raise stage_start.NotStarted(words)

    reach = replace(World().reach, start=held)
    state = stage_pass.RepoState()
    told = []
    for minutes in (0, 5, 11):
        got = step(store, put(store, holder=None), facts(may_start=True, within_size=True), reach)
        assert got.act.name == "offer" and got.made == Made(False, f"no session was started: {words}")
        told += stage_pass.note_refusals(state, "t", [got], NOW + timedelta(minutes=minutes))
    assert [(r.tid, r.why) for r in told] == [(TID, f"no session was started: {words}")]
    assert store.entry(TID)["holder"] is None


def test_a_made_act_another_reason_or_an_entry_not_turned_to_ends_the_spell() -> None:
    from datetime import timedelta

    state = stage_pass.RepoState()
    no = Step("TD-7", act=Act("answer"), made=Made(False, "x"))
    later = [NOW + timedelta(minutes=10 * i) for i in range(12)]
    for a in later[:2]:
        stage_pass.note_refusals(state, "t", [no], a)
    stage_pass.note_refusals(state, "t", [Step("TD-7", act=Act("answer"), made=Made(True))], later[2])
    assert ("t", "TD-7") not in state.spells
    for a in later[3:5]:
        stage_pass.note_refusals(state, "t", [no], a)
    stage_pass.note_refusals(state, "t", [Step("TD-7", act=Act("answer"), made=Made(False, "y"))], later[5])
    assert state.spells[("t", "TD-7")].why == "y" and state.spells[("t", "TD-7")].passes == 1, (
        "another reason starts a spell anew"
    )
    stage_pass.note_refusals(state, "t", [], later[6])
    assert state.spells == {}, "an entry the pass did not turn to"
    stage_pass.note_refusals(state, "t", [no], later[7])
    stage_pass.note_refusals(state, "u", [], later[7])
    assert ("t", "TD-7") in state.spells, "another team's pass leaves this team's spells alone"


def test_a_team_pass_with_no_reading_keeps_its_refusal_runs(store, read_as_given, monkeypatch):
    """A team whose records could not be read this pass has no reading of any entry, so its runs stand."""
    from datetime import timedelta

    state, teams = stage_pass.RepoState(), Teams(store)
    no = Step("TD-7", act=Act("answer"), made=Made(False, "x"))
    stage_pass.note_refusals(state, "t", [no], NOW)
    monkeypatch.setattr(stage_pass, "open_sweep", lambda *a, **k: stage_pass.TeamPass(read=False))
    got = stage_pass.repo_pass(store, state, {"t": (GOOD, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert got.refused == () and state.spells[("t", "TD-7")].passes == 1
    for m in (5, 11):
        stage_pass.note_refusals(state, "t", [no], NOW + timedelta(minutes=m))
    assert state.spells[("t", "TD-7")].told
    gone = stage_pass.repo_pass(store, state, {"u": (GOOD, [])}, teams.facts, no_sessions(), teams.reach, local="h")
    assert gone.refused == () and state.spells == {}, "a team gone from the repo's flows takes its runs with it"


# -- the team's numbers (TD-2065, §4.9d *Sessions at once*) ---------------------------------------------------------


def limited(store: StageStore, limits: stage_size.Limits, *entries: dict[str, Any]) -> RepoFacts:
    return replace(repo_facts(store, *entries), limits=limits)


def as_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each entry's facts may start a session and read as outside the team's size, so only the room lets one in."""
    monkeypatch.setattr(stage_pass, "facts_on", lambda _repo, tid, _record: replace(offerable(tid), within_size=False))


def test_a_stage_never_holds_more_sessions_than_its_number(store, monkeypatch):
    as_offered(monkeypatch)
    world = World()
    rows = (row("TD-1"), row("TD-2"), row("TD-3"))
    got = stage_pass.team_pass(
        store, limited(store, stage_size.Limits({"build": 2}), *rows), no_sessions(), world.reach, local="home"
    )
    assert [(s.tid, s.act.name if s.act else None) for s in got.steps] == [
        ("TD-1", "offer"),
        ("TD-2", "offer"),
        ("TD-3", None),
    ]
    again = stage_pass.team_pass(
        store, limited(store, stage_size.Limits({"build": 2}), *rows), no_sessions(), world.reach, local="home"
    )
    assert all(s.act is None or s.act.name != "offer" for s in again.steps)


def test_the_room_goes_to_the_highest_ranked_entry_not_the_lowest_id(store, monkeypatch):
    """TD-2867 (§4.9d *Sessions at once*): three pickable entries, the lowest-ranked with the lowest
    id, and room for one: the highest-ranked is offered."""
    as_offered(monkeypatch)
    world = World()
    rows = (row("TD-1", order=2), row("TD-2", order=1), row("TD-3", order=0))
    got = stage_pass.team_pass(
        store, limited(store, stage_size.Limits({"build": 1}), *rows), no_sessions(), world.reach, local="home"
    )
    assert [(s.tid, s.act.name if s.act else None) for s in got.steps] == [
        ("TD-3", "offer"),
        ("TD-2", None),
        ("TD-1", None),
    ]


def test_a_stage_with_no_number_runs_one_and_a_held_record_counts(store, monkeypatch):
    as_offered(monkeypatch)
    put(store, holder="s1")  # TD-7 held in build
    world = World()
    got = stage_pass.team_pass(
        store, limited(store, stage_size.Limits(), row("TD-1")), no_sessions(), world.reach, local="home"
    )
    assert [s.act for s in got.steps if s.tid == "TD-1"] == [None]
    assert store.entry("TD-1") is None


def test_the_team_limit_counts_its_audits_and_holds_back_a_stage_with_room(store, monkeypatch):
    as_offered(monkeypatch)
    store.put_audit("t", "docs", {"holder": "a1", "base": "b0"})
    doc = {**FLOW, "audits": [{"name": "docs", "model": "m", "every": "6 hours"}]}
    world = World()
    facts_ = replace(limited(store, stage_size.Limits({"build": 3}, 2), row("TD-1"), row("TD-2")), doc=doc)
    got = stage_pass.team_pass(store, facts_, no_sessions(), world.reach, local="home")
    assert [(s.tid, s.act.name if s.act else None) for s in got.steps] == [("TD-1", "offer"), ("TD-2", None)]


def test_an_offer_that_fails_takes_no_room(store, monkeypatch):
    as_offered(monkeypatch)
    world = World(started=None)
    got = stage_pass.team_pass(
        store, limited(store, stage_size.Limits(), row("TD-1"), row("TD-2")), no_sessions(), world.reach, local="home"
    )
    assert [s.act.name for s in got.steps] == ["offer", "offer"] and not any(s.made.made for s in got.steps)


def test_without_numbers_the_reading_s_own_within_size_stands(store, monkeypatch):
    as_offered(monkeypatch)
    got = stage_pass.team_pass(store, repo_facts(store, row("TD-1")), no_sessions(), World().reach, local="home")
    assert [s.act for s in got.steps] == [None]


def test_over_a_line_an_entry_in_a_stage_is_offered_and_a_new_entry_is_not(store, monkeypatch):
    def given(_repo, tid, _record):
        return replace(offerable(tid), holds_new=True)

    monkeypatch.setattr(stage_pass, "facts_on", given)
    put(store, holder=None)  # TD-7 in build, its holder gone
    got = stage_pass.team_pass(store, repo_facts(store, row("TD-1")), no_sessions(), World().reach, local="home")
    assert [(s.tid, s.act.name if s.act else None) for s in got.steps] == [(TID, "offer"), ("TD-1", None)]


# -- the flow's content hash at an offer (§4.9c *The flow's content hash*, TD-2158) ----------------------------------

BRIEFS = [{"stage": "build", "text": "Build it."}, {"stage": "review", "text": "Read it — then say."}]


def versions(store: StageStore) -> list[str]:
    return store._list(store.tip(), "flows/versions")


def _hashing(world: World, briefs: Any) -> Reach:
    return replace(world.reach, briefs=briefs)


def test_an_offer_writes_the_flows_hash_from_the_text_the_turn_chose_and_keeps_its_text(store):
    world = World()
    seen: list[Any] = []
    store.put_flow("t", "a copy a switch committed meanwhile\n")  # the offer never reads the store's copy
    f = facts(may_start=True, within_size=True, flow_text=GOOD)
    got = step(store, put(store, holder=None), f, _hashing(world, lambda doc: seen.append(doc) or BRIEFS))
    assert got.made.made and seen == [FLOW]
    text, want = flow_version(GOOD, BRIEFS)
    assert store.entry(TID)["flow_hash"] == want
    assert versions(store) == [f"flows/versions/{want}.json"]
    kept = store.version(want)
    assert kept == text and hashlib.sha256(kept.encode("utf-8")).hexdigest() == want, "no trailing newline"


@pytest.mark.parametrize(
    "error",
    [stage_start.teams.TeamError("no checkout"), OSError("gone"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "")],
)
def test_a_brief_that_cannot_be_read_leaves_the_offer_made_with_no_hash(store, error):
    def broken(_doc: Any) -> Any:
        raise error

    got = step(
        store,
        put(store, holder=None),
        facts(may_start=True, within_size=True, flow_text=GOOD),
        _hashing(World(), broken),
    )
    assert got.made.made and store.entry(TID)["holder"] == "s2"
    assert store.entry(TID)["flow_hash"] is None and versions(store) == []


def test_a_brief_that_cannot_be_encoded_leaves_the_offer_made_with_no_hash(store):
    lone = [{"stage": "build", "text": "\ud83d"}]  # a lone surrogate, which YAML's escapes can make
    f = facts(may_start=True, within_size=True, flow_text=GOOD)
    got = step(store, put(store, holder=None), f, _hashing(World(), lambda _doc: lone))
    assert got.made.made and store.entry(TID)["flow_hash"] is None and versions(store) == []


@pytest.mark.parametrize(("briefs", "text"), [(None, GOOD), (lambda _doc: BRIEFS, None)])
def test_no_briefs_reader_or_no_flow_text_offers_with_no_hash(store, briefs, text):
    got = step(
        store,
        put(store, holder=None),
        facts(may_start=True, within_size=True, flow_text=text),
        _hashing(World(), briefs),
    )
    assert got.made.made and store.entry(TID)["flow_hash"] is None and versions(store) == []


def test_an_act_other_than_an_offer_reads_no_brief(store):
    put(store, holder="s1")
    got = step(
        store,
        store.entry(TID),
        facts(ledger=EntryLedger("archived"), flow_text=GOOD),
        _hashing(World(), lambda _doc: pytest.fail("read a brief")),
    )
    assert got.act.name != "offer" and got.made.made


def test_the_reach_reads_the_briefs_where_the_start_would(monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[Any] = []
    monkeypatch.setattr(stage_start, "briefs", lambda *a, **k: given.append((a, k)) or BRIEFS)
    team = SimpleNamespace(name="t")
    got = stage_pass.reach_for(
        Calls(),
        "org",
        team,
        {},
        lambda *a: None,
        lambda *a: None,
        host="n",
        here="h",
        place="repo",
        flow_dir=Path("/f"),
    )
    assert got.briefs is not None and got.briefs(FLOW) == BRIEFS
    assert given == [(("org", team, FLOW), {"host": "n", "here": "h", "place": "repo", "flow_dir": Path("/f")})]
    assert stage_pass.Reach(None, None, None, None, None).briefs is None  # type: ignore[arg-type]


def test_the_facts_carry_the_text_of_the_flow_that_runs(store):
    got = made(store, flow=stage_fetch.TeamFlow(FLOW, text=GOOD))
    assert got is not None and got.flow_text == GOOD
    assert stage_fetch.facts_on(got, TID, None).flow_text == GOOD


def test_a_home_write_hands_make_the_holders_record_and_its_spend(store):
    """§4.9c *Each holder leaves a `run`* (TD-2158): the lost row copies the holder's record as the pass read it."""
    s = stage_session(name="s1")
    s.model, s.tool_version, s.created, s.person_asks = "opus", "2.1", "2026-11-25T10:00:00Z", 1
    s.state = "exited"
    asked: list[str] = []
    reach = replace(World().reach, spent=lambda sid: asked.append(sid) or {})
    put(store, holder="s1@node", offers=1, spent_before={"s1": {}})
    got = step(store, store.entry(TID), facts(may_start=True, within_size=True, session=s), reach)
    assert got.made.made and asked == ["s1"]
    run = store.entry(TID)["history"][-1]["run"]
    assert (run["model"], run["tool"], run["tool_version"], run["asks"]) == ("opus", "claude-code", "2.1", 1)
    assert run["started"] == "2026-11-25T10:00:00Z" and run["models"] == {}


def test_the_session_fields_are_what_ao_stage_end_hands_its_row() -> None:
    from sessionorc.agent_stage import _run_fields
    from shiftlead.stagerecord import session_fields

    s = stage_session()
    s.model, s.tool_version, s.person_asks = "opus", "2.1", 3
    assert session_fields(s) == _run_fields(s)


def test_an_offer_compares_the_teams_copy_with_what_its_turn_left(store, read_as_given, monkeypatch):
    """§4.9c act 5 (TD-2587): the text the team's turn stored, else the one it read; the copy moved during a create
    writes nothing."""
    got = stage_pass.team_pass(store, repo_facts(store, row()), no_sessions(), World().reach, local="home", put="a\n")
    assert got.left == "a\n" and store.entry(TID)["holder"] == "s2"
    assert (
        stage_pass.team_pass(store, repo_facts(store), no_sessions(), World().reach, local="h", kept="a\n").left
        == "a\n"
    )
    seen = []
    real = stage_pass.stage_make.offer
    monkeypatch.setattr(stage_pass.stage_make, "offer", lambda *a, **k: seen.append(k["copy"]) or real(*a, **k))
    stage_pass.team_pass(store, repo_facts(store, row("TD-9")), no_sessions(), World().reach, local="h", kept="a\n")
    assert seen and set(seen) == {"a\n"}


# -- a decision already standing is adopted; a refused landing is said once (§4.9c, TD-2873, TD-3029) --


def gated(*log: str, gate: bool = True) -> str:
    blocked = "**Blocked by:** decision (paul)\n" if gate else ""
    return f"{TEXT.split(chr(10) + chr(10) + '**Why')[0]}\n{blocked}\n**Why:** It matters.\n\n**Log:**\n{''.join(log)}"


ENDED = "- 2026-12-01: the design's rounds ended\n"


def lifted(label: str) -> str:
    return f'- 2026-12-09: gate lifted: decision (paul) — by paul; answer "{label}"\n'


def an_intent(store: StageStore, **over: Any) -> dict[str, Any]:
    intent = {
        "person": "paul",
        "nonce": "n1",
        "ask": "Design ended as other, what next?",
        "context": "c",
        "answers": {"Back to design — a session designs it again": "build", "Something else — words": None},
        "at": "2026-12-08T00:00:00Z",
    }
    return put(store, intent=intent, **over)


def loud(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


DESIGN = EntryLedger("open", design=True, open_parts=2, had_parts=True)


@pytest.mark.parametrize("pr", [None, 4])
def test_a_standing_decision_is_adopted_once_and_the_next_pass_is_quiet(store, caplog, monkeypatch, pr):
    from sessionorc import board

    monkeypatch.setattr(board, "ask_on_entry", lambda *_a, **_kw: pytest.fail("never asked over"))
    world = World()
    rows = ({"number": 4, "state": "merged", "head": "b"},) if pr else ()
    f = facts(text=gated(ENDED), ledger=DESIGN, rows=rows)
    with caplog.at_level("INFO"):
        first = step(store, an_intent(store, pr=pr), f, world.reach)
        assert first.act == Act("reconcile", "adopt-gate") and first.made.made
        got = store.entry(TID)
        assert got["intent"] is None and got["waits"] == "person" and got["asked"]["adopted"]["lifts"] == 0
        for done in (f, facts(text=gated(ENDED), ledger=EntryLedger("open", design=True, had_parts=True), rows=rows)):
            again = step(store, got, done, world.reach)
            assert again.act is None  # no wait-for-parts, no archive-design
    assert loud(caplog) == []


def test_a_go_on_the_adopted_decision_releases_the_design_to_its_parts(store):
    world = World()
    step(store, an_intent(store), facts(text=gated(lifted("Hold: a note")), ledger=DESIGN), world.reach)
    record = store.entry(TID)
    assert record["asked"]["adopted"]["lifts"] == 1  # a lift before the adoption is never its answer
    first = gated(lifted("Hold: a note"), lifted("Polish it"), lifted("Go"), gate=False)
    got = step(store, record, facts(text=first, ledger=DESIGN), world.reach)
    assert got.act == Act("answer") and got.made.made
    record = store.entry(TID)
    assert (record["waits"], record["answer"], record["pr"]) == ("parts", "Go", None)
    assert (
        step(store, record, facts(text=first, ledger=DESIGN, may_start=True, within_size=True), world.reach).act is None
    )
    last = facts(text=first, ledger=EntryLedger("open", design=True, had_parts=True))
    assert step(store, record, last, world.reach).act == Act("reconcile", "archive-design")


def refuse_landing(monkeypatch: pytest.MonkeyPatch, words: str = "the ledger refuses the text") -> list[int]:
    from sessionorc import board

    tries: list[int] = []

    def refuse(*_a: Any, **_kw: Any) -> None:
        tries.append(1)
        raise board.QuestionRefused(words)

    monkeypatch.setattr(board, "ask_on_entry", refuse)
    return tries


def test_a_refused_landing_rests_its_hour_and_is_told_once(store, monkeypatch, caplog):
    from datetime import timedelta

    tried = refuse_landing(monkeypatch)
    world, state = World(), stage_pass.RepoState()
    an_intent(store)
    told = []
    with caplog.at_level("INFO"):
        for minutes in range(0, 121, 5):
            at = NOW + timedelta(minutes=minutes)
            got = step(store, store.entry(TID), facts(now=at), world.reach, tries=state.tries)
            assert got.resting == (got.act is None)
            told += stage_pass.note_refusals(state, "t", [got], at)
    assert len(tried) == 3  # at 0, 60 and 120 minutes
    assert [t.why for t in told] == ["the ledger refuses the text"]
    warned = [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
    assert len(warned) == 1 and warned[0].exc_info is None
    assert store.entry(TID)["intent"]["refused"]["why"] == "the ledger refuses the text"


def test_a_restart_tries_a_refused_landing_at_its_first_pass(store, monkeypatch):
    tried = refuse_landing(monkeypatch)
    an_intent(store)
    step(store, store.entry(TID), facts(), World().reach, tries={})
    assert step(store, store.entry(TID), facts(), World().reach, tries={}).act is not None  # a new memory: tried
    assert len(tried) == 2


def test_a_plain_refusal_of_the_landing_is_tried_again_at_the_next_pass(store, monkeypatch, caplog):
    from sessionorc import board

    tried: list[int] = []

    def unreachable(*_a: Any, **_kw: Any) -> None:
        tried.append(1)
        raise board.Refused("origin is out of reach")

    monkeypatch.setattr(board, "ask_on_entry", unreachable)
    an_intent(store)
    tries: dict[str, datetime] = {}
    with caplog.at_level("ERROR"):
        first = step(store, store.entry(TID), facts(), World().reach, tries=tries)
    assert not first.made.made and any(r.exc_info for r in caplog.records)
    assert "refused" not in store.entry(TID)["intent"]
    assert step(store, store.entry(TID), facts(), World().reach, tries=tries).act == Act("reconcile", "land-intent")
    assert len(tried) == 2


def test_the_repo_pass_keeps_its_landing_memory_from_one_pass_to_the_next(store, monkeypatch, caplog):
    """TD-3057: the memory a refused landing rests on is the repo's (`RepoState.tries`), handed by `repo_pass` to each
    team's sweep, so a pass under the hour after a refusal tries nothing and says nothing again."""
    from datetime import timedelta

    tried = refuse_landing(monkeypatch)
    clock = [NOW]
    monkeypatch.setattr(stage_pass, "facts_on", lambda _repo, tid, _record: facts(tid=tid, now=clock[0]))
    store.put_flow("t", GOOD)
    an_intent(store)
    state, teams = stage_pass.RepoState(), Teams(store)
    refused = []
    with caplog.at_level("INFO"):
        for minutes in range(0, 60, 5):
            clock[0] = NOW + timedelta(minutes=minutes)
            got = stage_pass.repo_pass(
                store, state, {"t": (GOOD, [])}, teams.facts, no_sessions(), teams.reach, local="h", now=clock[0]
            )
            refused += got.refused
    assert len(tried) == 1, "a pass under the hour after a refused landing tries it again"
    assert refused == [] and len(loud(caplog)) == 1
    assert TID in state.tries


class Home:
    """The home's event loop, run in a thread of its own as the host agent's is, so the pass's thread calls it through
    the real `_stage_call` (TD-3116)."""

    def __init__(self) -> None:
        self.served: list[str] = []
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        while not self.loop.is_running():
            time.sleep(0.01)
        self.call = agent_stage.StageMixin._stage_call(SimpleNamespace(_dispatch_inner=self.dispatch), self.loop)

    async def dispatch(self, req: dict[str, Any]) -> dict[str, Any]:
        method = req["method"]
        self.served.append(method)
        got = {"verdict": "free"} if method == "name_check" else {"models": {}} if method == "seats" else {"id": "s9"}
        return {"id": req["id"], "result": got}

    def stop(self) -> None:
        """The home stops: its loop ends and is closed, as the host agent's is at a restart."""
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()


def test_a_home_that_stops_partway_through_a_pass_ends_it_with_one_line_and_no_traceback(
    store, read_as_given, monkeypatch, caplog
):
    """TD-3116: the home stops after the first entry's offer; the pass makes no call for the entries left and logs no
    traceback for each of them, only the one line that it stopped."""
    home = Home()

    def call(method: str, **kw: Any) -> Any:
        got = home.call(method, **kw)
        if method == "progress":  # the first offer's claim is answered, then the home stops
            home.stop()
        return got

    r = reach(monkeypatch, call)
    repo = repo_facts(store, row("TD-1"), row("TD-2"), row("TD-3"))
    module = SimpleNamespace(call=lambda **_: stage_pass.team_pass(store, repo, no_sessions(), r, local="home"))
    caplog.set_level(logging.DEBUG)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a coroutine scheduled on no loop would warn that it was never awaited
        got = agent_stage._stage_thread(module, "/c/r", {})
        gc.collect()
    assert got is agent_stage.STOPPED
    assert store.entry("TD-1")["holder"] == "s9"
    assert store.entry("TD-2") is None and store.entry("TD-3") is None
    assert home.served.count("host") == 1, "no call is made for the entries left once the home has stopped"
    assert not [x for x in caplog.records if x.exc_info or x.levelno >= logging.WARNING]
    said = [x.getMessage() for x in caplog.records if "stopped" in x.getMessage() or "stopping" in x.getMessage()]
    assert said == ["the stage pass of /c/r stopped: the home is stopping: host was not asked"]


def test_an_offer_made_after_the_home_has_stopped_leaves_its_record_unchanged(store, monkeypatch):
    """TD-3116: the offer's first call on the home finds its loop closed and nothing is scheduled or written."""
    home = Home()
    home.stop()
    before = put(store, holder=None, offers=1)
    tip = store.tip()
    with pytest.raises(HomeStopping):
        step(store, before, offerable(TID), reach(monkeypatch, home.call))
    assert store.entry(TID) == before
    assert home.served == []
    assert store.tip() == tip


def test_a_refused_claim_starts_no_new_session_for_an_hour_and_the_closed_record_says_it(store):
    """TD-4130 (§4.9c act 5): the stage whose new session was refused its claim is not started on the next pass."""
    why = "TD-7 is claimed by ao-x since 2026-11-23T11:00:00Z (a lease, design §4.8): pick another reference"
    world = World(refused=why)
    said: list[tuple[str, str]] = []
    starts: list[str] = []
    refusals: dict[str, tuple[datetime, str]] = {}
    world.reach = replace(
        world.reach,
        start=lambda key, _work: starts.append(key) or "s2",
        end_refused=lambda holder, words: said.append((holder, words)),
        refusals=refusals,
    )
    record = put(store, holder=None)
    open_ = {"may_start": True, "within_size": True}
    first = step(store, record, facts(**open_), world.reach)
    assert not first.made.made and starts == ["build"]
    assert said == [("s2", stage_start.CLAIM_REFUSED + why)] and world.ended == []
    again = step(store, record, facts(**open_, now=NOW + timedelta(minutes=1)), world.reach)
    assert starts == ["build"] and len(said) == 1, "no session is made on the next pass"
    assert (again.made.made, again.made.why) == (False, first.made.why), "the refusal stands, so the person is told"
    state = stage_pass.RepoState()
    stage_pass.note_refusals(state, "t", [first], NOW)
    stage_pass.note_refusals(state, "t", [again], NOW + timedelta(minutes=1))
    assert state.spells[("t", TID)].passes == 2
    later = facts(**open_, now=NOW + stage_pass.CLAIM_RETRY)
    world.refused = None
    assert step(store, record, later, world.reach).made.made and starts == ["build", "build"]
    assert refusals == {}
    closer = {"by": "tick", "why": stage_start.CLAIM_REFUSED + why}
    assert ending.closer_words({"closer": closer}) == (
        "closed by the tick · its claim was refused: TD-7 is claimed by ao-x since 2026-11-23T11:00:00Z"
    )


@pytest.mark.parametrize("meanwhile", [{"within_size": False}, {"may_start": False}])
def test_a_refused_claim_rests_its_hour_past_a_pass_that_could_start_nothing(store, meanwhile):
    """TD-4130 (§4.9c act 5): another entry holding the stage's one place, or a team that starts nothing for a while,
    says nothing of the refusal: the hour's rest is kept, and no second session is made inside it."""
    world = World(refused="TD-7 is claimed by ao-x")
    starts: list[str] = []
    refusals: dict[str, tuple[datetime, str]] = {}
    world.reach = replace(world.reach, start=lambda key, _work: starts.append(key) or "s2", refusals=refusals)
    record = put(store, holder=None)
    open_ = {"may_start": True, "within_size": True}
    first = step(store, record, facts(**open_), world.reach)
    shut = step(store, record, facts(**{**open_, **meanwhile}, now=NOW + timedelta(minutes=1)), world.reach)
    again = step(store, record, facts(**open_, now=NOW + timedelta(minutes=2)), world.reach)
    assert starts == ["build"], "no session is made inside the hour"
    assert TID in refusals and (again.made.made, again.made.why) == (False, first.made.why)
    if "within_size" in meanwhile:  # room alone hides the offer: the refusal is read as it was, so it comes to be told
        assert (shut.made.made, shut.made.why) == (False, first.made.why)


def test_a_remembered_refusal_is_forgotten_once_its_hour_is_over_with_no_room(store):
    """TD-4130: a stage still full at the hour's end leaves nothing remembered."""
    refusals = {TID: (NOW, "TD-7 is claimed by ao-x")}
    world = World()
    world.reach = replace(world.reach, refusals=refusals)
    later = facts(may_start=True, within_size=False, now=NOW + stage_pass.CLAIM_RETRY)
    assert step(store, put(store, holder=None), later, world.reach).act is None and refusals == {}


# -- an entry that waits is offered no session (§4.9c, TD-3763) ------------------------------------------------------

LATER = {"gates": {"until": ["2999-01-01"], "events": []}}


def test_a_waiting_record_is_not_offered_or_written_and_takes_no_place(store, monkeypatch):
    """Its `until` date is ahead: no session, no write, and the stage's one place goes to another entry. The day come,
    the same record is offered at its stage."""
    waiting = row("TD-7", **LATER)

    def facts_of(_repo: Any, tid: str, _record: Any) -> EntryFacts:
        entry = waiting if tid == TID else row(tid)
        return replace(offerable(tid), entry=entry, within_size=False)

    monkeypatch.setattr(stage_pass, "facts_on", facts_of)
    before = put(store)
    world, one = World(), stage_size.Limits({"build": 1})
    rows = (waiting, row("TD-8"))
    got = stage_pass.team_pass(store, limited(store, one, *rows), no_sessions(), world.reach, local="home")
    assert [(s.tid, s.act.name if s.act else None) for s in got.steps] == [(TID, None), ("TD-8", "offer")]
    assert store.entry(TID) == before

    waiting = row("TD-7")
    got = step(store, store.entry(TID), facts(entry=waiting, may_start=True, within_size=True), world.reach)
    assert got.act.name == "offer" and store.entry(TID)["stage"] == before["stage"]


def test_a_waiting_entrys_lost_holder_is_cleared_and_counted_and_its_fresh_start_waits(store):
    world = World()
    waiting = facts(entry=row(TID, **LATER), may_start=True, within_size=True)
    got = step(store, put(store, holder="s1", offers=1), waiting, world.reach)
    assert (got.act.name, got.act.case) == ("offer-again", "lost") and world.ended == ["s1"]
    assert (store.entry(TID)["holder"], store.entry(TID)["offers"]) == (None, 2)
    assert step(store, store.entry(TID), waiting, world.reach).act is None


@pytest.mark.parametrize(("stage", "act"), [("build", "offer"), ("review", "pass")])
def test_a_record_behind_an_entry_takes_no_act_until_the_entry_is_done(store, monkeypatch, stage, act):
    """§4.9c *An entry that still blocks it holds the offer too* (TD-3768): no act, no write and no place taken, in an
    `only-when` stage with nothing to read as in any; the blocker done, the reading leaves it out and the record is
    taken up at its own stage."""
    blocked = {**row("TD-7"), "blocked_by": ["TD-3507"]}
    doc = {**FLOW, "stages": [FLOW["stages"][0], {**FLOW["stages"][1], "only-when": "protected-files"}]}
    entry = blocked

    def facts_of(_repo: Any, tid: str, _record: Any) -> EntryFacts:
        return replace(
            offerable(tid),
            entry=entry if tid == TID else row(tid),
            doc=doc,
            within_size=tid == TID,
            rows=[{"number": 4, "state": "open", "head": "abc", "branch": "fix"}],
            read_at="abc",
            files=("docs/x.md",),
            protected=("src/**",),
        )

    monkeypatch.setattr(stage_pass, "facts_on", facts_of)
    before = put(store, stage=stage, pr=4, branch="fix")
    world, one = World(), stage_size.Limits({stage: 1})
    got = stage_pass.team_pass(store, limited(store, one, blocked), no_sessions(), world.reach, local="home")
    assert [(s.tid, s.act) for s in got.steps] == [(TID, None)]
    assert store.entry(TID) == before

    entry = row("TD-7")
    got = step(store, store.entry(TID), facts_of(None, TID, None), world.reach)
    assert got.act.name == act


@pytest.mark.parametrize(
    ("changed", "act"), [(("src/x.py",), "offer"), (("docs/x.md", "src/x.py"), "offer"), (("docs/x.md",), "pass")]
)
def test_a_change_to_a_protected_file_is_never_passed_to_the_merge_unread(store, monkeypatch, changed, act):
    """TD-4753: no record holds a reader, so the flow's `only-when: protected-files` review is what reads a protected
    change. A pull request touching one is offered to the review stage and never passed over it."""
    doc = {**FLOW, "stages": [FLOW["stages"][0], {**FLOW["stages"][1], "only-when": "protected-files"}]}

    def facts_of(_repo: Any, tid: str, _record: Any) -> EntryFacts:
        return replace(
            offerable(tid),
            doc=doc,
            rows=[{"number": 4, "state": "open", "head": "abc", "branch": "fix"}],
            read_at="abc",
            files=changed,
            protected=("src/**",),
        )

    monkeypatch.setattr(stage_pass, "facts_on", facts_of)
    record = put(store, stage="review", pr=4, branch="fix")
    got = step(store, record, facts_of(None, TID, None), World().reach)
    assert got.act.name == act
