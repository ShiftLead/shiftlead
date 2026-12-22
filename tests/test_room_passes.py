"""Room on a host, the pass's half (design §4.9 *Room on a host*, TD-2512, built by TD-2886): `stage_start.start` asks
its create to wait, raises `NoRoom` from a refusal's data and holds a later start on a host that refused (`room_out`),
unless an end freed a live holder there (`freed`); a step held for room keeps its place in the team's numbers and
counts no refusal; the pass sweeps open records, then new entries, carrying one `Room`; and it says what it held,
settled and did not read."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_stage_pass as sp
from test_stage_pass import NOW, World, facts, no_sessions, put, repo_facts, row

from sessionorc import link
from sessionorc.client import AgentError
from shiftlead import stage_audit_pass, stage_job_pass, stage_pass, stage_size, stage_start, stage_tick
from shiftlead.stage_acts import Act
from shiftlead.stage_job import JobAct
from shiftlead.stage_make import Made
from shiftlead.stage_pass import Step, step
from shiftlead.stage_start import NoRoom
from shiftlead.stagerecord import new_record

store, read_as_given = sp.store, sp.read_as_given  # its fixtures

ROOM = {"host": "kmaster", "why": "full", "live": 30, "cap": 30, "share_free": 0.5}


# -- `stage_start.start` --------------------------------------------------------------------------------------------


class Call:
    """The host agent's `call` as `start` asks it: the home's host, a name's holder, and a create that is refused for
    room where `refuse` says so."""

    def __init__(self, *, refuse: Exception | None = None, verdict: str = "free") -> None:
        self.refuse, self.verdict, self.creates = refuse, verdict, []

    def __call__(self, method: str, **kw: Any) -> Any:
        if method == "host":
            return {"host": "kmaster", "team_marks": {}}
        if method == "name_check":
            return {"verdict": self.verdict}
        if method == "create":
            self.creates.append(kw)
            if self.refuse is not None:
                raise self.refuse
            return {"id": "s-1"}
        raise AssertionError(method)


def launch(host: str | None = None) -> Any:
    return SimpleNamespace(
        launch=SimpleNamespace(host=host, dir=Path("/r"), name="build-td-7"),
        create_params=lambda _c: {"name": "build-td-7", "dir": "/r"},
        pick=None,  # read by main's node hold (TD-2582), which a launch with no list skips
    )


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stage_start, "team_started", lambda _m, _t: True)
    monkeypatch.setattr(stage_start, "on_login", lambda _c, _t, _g: {})


def test_a_create_asks_to_wait_and_a_refusal_for_room_is_told_by_its_data(started):
    team = SimpleNamespace(name="t")
    ok = Call()
    assert stage_start.start(ok, None, team, launch()) == {"id": "s-1"} and ok.creates[0]["wait_for_room"] is True
    refused, out = Call(refuse=AgentError("no-room: kmaster is full", {"room": ROOM})), {}
    with pytest.raises(NoRoom) as e:
        stage_start.start(refused, None, team, launch(), room_out=out)
    assert e.value.room == ROOM and out == {"kmaster": ROOM}
    words = Call(refuse=AgentError("no-room: but no data"))  # never told by its words
    with pytest.raises(AgentError):
        stage_start.start(words, None, team, launch(), room_out={})


def test_a_host_that_refused_holds_the_passs_later_starts_there_before_their_create(started):
    team, out = SimpleNamespace(name="t"), {"kmaster": ROOM}
    call = Call()
    with pytest.raises(NoRoom):
        stage_start.start(call, None, team, launch(), room_out=out)
    assert call.creates == []
    assert stage_start.start(call, None, team, launch(host="cm"), room_out=out) == {"id": "s-1"}  # another host
    assert stage_start.start(call, None, team, launch(), room_out=out, freed=True) == {"id": "s-1"}  # an end freed one
    node = Call(refuse=AgentError("cm: no-room: cm is full", {"room": {**ROOM, "host": "cm"}}))
    with pytest.raises(NoRoom):
        stage_start.start(node, None, team, launch(host="cm"), room_out=out, freed=True)
    assert out["cm"]["host"] == "cm" and out["kmaster"] == ROOM  # a refusal after a freed end replaces its host's


def test_a_start_given_up_for_its_name_is_given_up_and_not_held(started):
    live = Call(verdict="live")
    assert stage_start.start(live, None, SimpleNamespace(name="t"), launch(), room_out={"kmaster": ROOM}) is None
    assert live.creates == []


def test_end_says_whether_its_holder_was_live(started):
    def call_for(state: str | None):
        seen = []

        def call(method: str, **kw: Any) -> Any:
            seen.append(method)
            if method == "get":
                if state is None:
                    raise AgentError("no session s-9")
                return {"state": state}
            if method == "close" and state is None:
                raise AgentError("no session s-9")
            return None

        return call, seen

    for state, live in (("working", True), ("idle", True), ("exited", False), ("closed", False), (None, False)):
        call, seen = call_for(state)
        assert stage_start.end(call, "s-9", ask=True) is live, state
        assert seen[0] == "get"
        assert ("close" in seen) is (state != "closed"), state  # a closed holder is sent none (TD-3546)
    call, seen = call_for("working")
    stage_start.end(call, "s-9")
    assert seen == ["close"]  # without `ask`, no read before the close


# -- a step held for room -------------------------------------------------------------------------------------------


class Held(World):
    """A world whose start is held for room."""

    def start(self, _key: str, _work: Any) -> str | None:
        raise NoRoom(ROOM)


def test_an_offer_held_for_room_writes_nothing_takes_its_place_and_counts_no_refusal(store):
    world = Held()
    room = stage_size.Room(stage_size.Limits({}, 2))
    put(store, holder=None)
    got = step(store, store.entry("TD-7"), facts(may_start=True, within_size=True), world.reach, room)
    assert got.act.name == "offer" and not got.made.made and got.made.room == ROOM
    assert store.entry("TD-7")["holder"] is None and room.held["build"] == 1  # its stage's at_once and the team's most
    state = stage_pass.RepoState()
    for _ in range(4):
        stage_pass.note_refusals(state, "t", [got], NOW)
    assert state.spells == {}


def test_a_job_held_for_room_counts_as_its_seats_one_job_session():
    held = stage_job_pass.JobStep("board-x", act=JobAct("offer", "first"), made=Made(False, "held", room=ROOM))
    assert stage_job_pass._started_one(held)
    refused = stage_job_pass.JobStep("board-x", act=JobAct("offer", "first"), made=Made(False, "the launch failed"))
    assert not stage_job_pass._started_one(refused)


def test_an_audits_start_held_takes_its_place_and_its_offer_again_takes_none(monkeypatch):
    room = stage_size.Room(stage_size.Limits({}, 2))
    reach = stage_audit_pass.AuditReach(
        start=lambda *_a, **_k: None,
        claim=lambda *_a: None,
        end=lambda _h: True,
        head=lambda: "c0",
        merged_since=lambda _b, _t=None: 0,
    )
    audit = {"name": "docs", "every": "6 hours"}
    for name, takes in (("start", 1), ("offer-again", 0)):
        monkeypatch.setattr(stage_audit_pass, "reading_on", lambda *_a: SimpleNamespace(within_size=True))
        monkeypatch.setattr(stage_audit_pass, "replace", lambda s, **_k: s)
        monkeypatch.setattr(
            stage_audit_pass.stage_audit, "choose", lambda *_a, n=name: SimpleNamespace(name=n, case="lost")
        )
        monkeypatch.setattr(stage_audit_pass, "make", lambda *_a, **_k: Made(False, "held", room=ROOM))
        store = SimpleNamespace(audit=lambda _t, _k: None)
        before = room.audits
        got = stage_audit_pass.step(store, "t", audit, stage_audit_pass.AuditFacts(now=NOW), reach, room)
        assert got.made.room == ROOM and room.audits - before == takes, name


def test_an_offer_again_that_ended_a_live_holder_asks_its_create_freed(store):
    """A job's Offer again ends its holder and passes the end's answer as `freed` to its start."""
    from shiftlead import stage_job_make

    seen: list[bool] = []
    record = {"id": "board-x", "seat": "board-answers", "team": "t", "holder": "s-9"}

    def start(_record, _came, freed=False):
        seen.append(freed)
        raise NoRoom(ROOM)

    for live in (True, False):
        reach = stage_job_make.JobReach(
            start=start,
            claim=lambda *_a: None,
            line=lambda *_a: None,
            close_line=lambda _i: None,
            end=lambda _h, v=live: v,
        )
        got = stage_job_make._offer(
            store, {**record, "holder": None}, JobAct("offer-again", "silent"), reach, None, live
        )
        assert got.room == ROOM and not got.made
    assert seen == [True, False]


# -- the order, and the one room ------------------------------------------------------------------------------------


class Recording(World):
    def __init__(self) -> None:
        super().__init__()
        self.offered: list[str] = []

    def start(self, _key: str, work: Any) -> str | None:
        self.offered.append(work.entry)
        return f"s-{work.entry}"


class TwoTeams:
    def __init__(self, store, *entries) -> None:
        self.store, self.entries, self.world = store, entries, Recording()

    def facts(self, team, flow, _records):
        return replace(repo_facts(self.store, *self.entries), team=team, doc=flow.doc)

    def reach(self, _team, _doc):
        return self.world.reach


GOOD = "format: 3\nname: f\nstages:\n- {name: build, does: build, model: m, takes: any}\n"


def test_a_teams_open_record_is_offered_before_another_teams_new_entry(store, monkeypatch):
    store.put_entry({**new_record("TD-1", "f", "build", team="b"), "holder": None}, "test")
    monkeypatch.setattr(
        stage_pass,
        "facts_on",
        lambda _repo, tid, _record: replace(facts(tid=tid, entry=row(tid)), may_start=True, within_size=True),
    )
    monkeypatch.setattr(stage_pass, "pickable_on", lambda e, team: team == "a" and e.get("id") == "TD-2")
    teams = TwoTeams(store, row("TD-2"))
    flows = {"a": (GOOD, []), "b": (GOOD, [])}
    carry = stage_pass.Carry()
    stage_pass.repo_pass(
        store,
        stage_pass.RepoState(),
        flows,
        teams.facts,
        no_sessions(),
        teams.reach,
        local="h",
        which="open",
        carry=carry,
    )
    assert teams.world.offered == ["TD-1"]  # every team's open records before any team's new entries
    got = stage_pass.repo_pass(
        store,
        stage_pass.RepoState(),
        flows,
        teams.facts,
        no_sessions(),
        teams.reach,
        local="h",
        which="new",
        carry=carry,
    )
    assert teams.world.offered == ["TD-1", "TD-2"] and set(got.teams) == {"a", "b"}


def test_the_new_sweep_turns_to_no_entry_the_open_sweep_turned_to(store, read_as_given, monkeypatch):
    """A record the open sweep closes with its entry still open is not offered afresh in the same pass."""
    put(store, holder="s-1")
    real = stage_pass.step

    def closing(store_, record, f, reach, room=None, **kw):
        if record is not None and not record.get("closed_at"):
            store_.put_entry({**record, "closed_at": "2026-12-05T00:00:00Z", "holder": None}, "check-merged")
            return Step(f.tid, act=Act("reconcile", "check-merged"), made=Made(True))
        return real(store_, record, f, reach, room, **kw)

    monkeypatch.setattr(stage_pass, "step", closing)
    world = Recording()
    got = stage_pass.team_pass(store, repo_facts(store, row("TD-7")), no_sessions(), world.reach, local="h")
    assert [s.tid for s in got.steps] == ["TD-7"] and world.offered == []


def test_an_entry_a_stranded_session_names_is_not_turned_to_and_counts_no_refusal(store, read_as_given, monkeypatch):
    monkeypatch.setattr(
        stage_pass,
        "stranded",
        lambda *_a, **_k: SimpleNamespace(
            end=(), over=(), seen=("ao-x",), finished={}, close=(), ended={}, named=frozenset()
        ),
    )
    read = stage_pass.SessionsRead({"ao-x": SimpleNamespace(lane=["TD-7"])}, frozenset(), frozenset())
    world = Recording()
    got = stage_pass.team_pass(store, repo_facts(store, row("TD-7")), read, world.reach, local="h")
    assert got.steps == () and world.offered == []


def test_with_most_one_a_held_review_offer_holds_the_teams_place_through_the_pass(store, read_as_given):
    """One `Room` carried from the open sweep into the new one: the open record held for room keeps the team's one
    place, so the new entry is held by the team's numbers and is not listed as held for room."""
    store.put_entry({**new_record("TD-1", "f", "build", team="t"), "holder": None}, "test")
    world = Held()
    room = stage_size.Room(stage_size.Limits({"build": 2}, 1))
    got = stage_pass.team_pass(store, repo_facts(store, row("TD-2")), no_sessions(), world.reach, local="h", room=room)
    held = [s.tid for s in got.steps if s.made is not None and s.made.room is not None]
    assert held == ["TD-1"] and room.total() == 1
    assert [s.made for s in got.steps if s.tid == "TD-2"] in ([None], [])


def test_an_open_records_refusal_spell_is_kept_over_both_sweeps(store, read_as_given):
    """Refused in the open sweep twice running with the new sweep stepping an entry: the spell stands (the refusals are
    noted once a team over both sweeps' steps)."""
    store.put_entry({**new_record("TD-1", "f", "build", team="t"), "holder": None}, "test")
    world = World(started=None)  # every start gives up: a refusal, *no session was started*
    state = stage_pass.RepoState()
    for _ in range(2):
        got = stage_pass.team_pass(store, repo_facts(store, row("TD-2")), no_sessions(), world.reach, local="h")
        stage_pass.note_refusals(state, "t", got.steps, NOW)
    assert state.spells[("t", "TD-1")].passes == 2


# -- what the pass held, settled and did not read -------------------------------------------------------------------


def test_the_accounts_never_settle_a_step_with_no_reading_and_settle_the_scopes_read():
    held = Made(False, "held", room=ROOM)
    teams = {
        "t": stage_pass.TeamPass(
            steps=(Step("TD-1", read=False), Step("TD-2", act=Act("offer"), made=held), Step("TD-3")), read=True
        ),
        "u": stage_pass.TeamPass(steps=(Step("TD-4"),), read=False),
    }
    got = stage_pass.RepoPass(teams)
    audits = (
        stage_audit_pass.AuditStep("t", "docs", read=False),
        stage_audit_pass.AuditStep("t", "code", act=None, made=held),
    )
    jobs = {
        "board-answers": (stage_job_pass.JobStep("board-x", read=False), stage_job_pass.JobStep("board-y")),
        "unheld-pull-requests": None,
    }
    acc = stage_tick.accounts(got, jobs, audits, ["t"])
    assert acc["unread_refs"] == ("TD-1", "audit:t/docs", "job:board-answers/board-x")
    assert [h["ref"] for h in acc["held"]] == ["TD-2", "audit:t/code"]
    assert [h["scope"] for h in acc["held"]] == ["team:t", "audits:t"]
    assert set(acc["settled"]) == {
        "TD-3",
        "team:t",
        "TD-4",
        "audits:t",
        "job:board-answers/board-y",
        "jobs:board-answers",
    }
    assert "team:u" not in acc["settled"] and "jobs:unheld-pull-requests" not in acc["settled"]
    raised = stage_tick.accounts(got, None, None, [])  # a sweep that raised settles nothing of its scopes
    assert not any(s.startswith(("audits:", "jobs:")) for s in raised["settled"])


# -- the link -------------------------------------------------------------------------------------------------------


async def test_an_error_frame_carries_its_data_and_one_without_reads_as_before(tmp_path):
    from test_link import pair

    async def serve(method, params):
        if method == "full":
            raise link.LinkError("no-room: cm is full", {"room": ROOM})
        raise link.LinkError("plain")

    async def nothing(method, params):
        return None

    async with pair(tmp_path, nothing, serve) as (a, _b, _):
        with pytest.raises(link.LinkError) as e:
            await a.request("full")
        assert e.value.data == {"room": ROOM}
        with pytest.raises(link.LinkError) as e:
            await a.request("plain")
        assert e.value.data == {}


async def test_a_nodes_create_refusal_crosses_with_its_room_alone(monkeypatch):
    from sessionorc.agent_common import RpcError
    from sessionorc.agent_link import LinkMixin

    class Node(LinkMixin):
        host = "cm"
        sessions: dict = {}

        async def rpc_create(self, *, name: str, why: str) -> dict:
            if why == "room":
                raise RpcError("no-room: cm is full", room={**ROOM, "host": "cm"})
            raise RpcError(f"name {name} is held", holder="ao-x", holder_state="working", hint="close it")

    node = Node()
    with pytest.raises(link.LinkError) as e:
        await node._act({"rpc": "create", "params": {"name": "w", "why": "room"}})
    assert e.value.data == {"room": {**ROOM, "host": "cm"}}
    with pytest.raises(link.LinkError) as e:
        await node._act({"rpc": "create", "params": {"name": "w", "why": "name"}})
    assert e.value.data == {} and "held" in str(e.value)


# -- a full host, through the passes' own reaches -------------------------------------------------------------------


class FullHost(World):
    """A stage reach whose start goes through `stage_start.start` with the pass's `room_out`, on a host `call`."""

    def __init__(self, call: Call, out: dict[str, Any]) -> None:
        super().__init__()
        self.call, self.out = call, out

    def start(self, _key: str, _work: Any) -> str | None:
        made = stage_start.start(self.call, None, SimpleNamespace(name="t"), launch(), room_out=self.out)
        return "s-new" if made else None


def job_reach(call: Call, out: dict[str, Any], *, live: bool = True, ended: list | None = None) -> Any:
    from shiftlead import stage_job_make

    def start(_record, _came, freed=False):
        made = stage_start.start(call, None, SimpleNamespace(name="t"), launch(), room_out=out, freed=freed)
        return "s-new" if made else None

    def end(holder):
        if ended is not None:
            ended.append(holder)
        return live

    return stage_job_make.JobReach(
        start=start, claim=lambda *_a: None, line=lambda *_a: None, close_line=lambda _i: None, end=end
    )


def job(store, key: str, act: JobAct, reach: Any, s: Any = None) -> Made:
    from shiftlead import stage_job_make
    from shiftlead.stage_job import JobReading

    obj = key.removeprefix("board-")
    return stage_job_make.make(
        store,
        key,
        act,
        s or JobReading(may_start=True),
        reach,
        seat="board-answers",
        obj=obj,
        team="t",
        opened_at="2026-11-24",
    )


def test_a_full_host_with_five_pickable_entries_and_three_queued_jobs_takes_one_refused_create(
    store, read_as_given, started
):
    full = Call(refuse=AgentError("no-room: kmaster is full", {"room": ROOM}))
    out: dict[str, Any] = {}
    world = FullHost(full, out)
    entries = [row(f"TD-{n}") for n in range(1, 6)]
    got = stage_pass.team_pass(store, repo_facts(store, *entries), no_sessions(), world.reach, local="h")
    assert [s.made.room for s in got.steps] == [ROOM] * 5
    reach = job_reach(full, out)
    made = [job(store, f"board-{n}a2b3c4d", JobAct("offer", "new"), reach) for n in range(1, 4)]
    assert [m.room for m in made] == [ROOM] * 3
    assert len(full.creates) == 1, "one refused create a host, never one per entry or job"
    assert store.jobs() == {} and all(store.entry(f"TD-{n}") is None for n in range(1, 6))


def lost_job(store) -> tuple[str, Any]:
    from shiftlead import stage_job
    from shiftlead.stage_acts import Holder
    from shiftlead.stage_job import JobReading

    record = {**stage_job.new_job("board-answers", "1a2b3c4d", "t", "2026-11-24"), "holder": "s-0", "offers": 1}
    store.put_job(record, "test")
    s = JobReading(may_start=True, holder=Holder(ended=True))
    assert stage_job.choose(store.job(record["id"]), s) == JobAct("offer-again", "lost")
    return record["id"], s


def test_a_jobs_offer_again_on_a_full_host_starts_its_replacement_in_its_holders_place(store, started):
    key, s = lost_job(store)
    out = {"kmaster": ROOM}  # the host refused an earlier start of this pass
    call, ended = Call(), []
    got = job(store, key, JobAct("offer-again", "lost"), job_reach(call, out, ended=ended), s)
    assert got.made and ended == ["s-0"] and len(call.creates) == 1
    assert (store.job(key)["holder"], store.job(key)["offers"]) == ("s-new", 2)


def test_a_jobs_offer_again_refused_for_memory_leaves_its_offers_and_holder_as_they_were(store, started):
    key, s = lost_job(store)
    short = {**ROOM, "why": "memory", "share_free": 0.14}
    out = {"kmaster": ROOM}
    call = Call(refuse=AgentError("no-room: kmaster is short of memory", {"room": short}))
    got = job(store, key, JobAct("offer-again", "lost"), job_reach(call, out), s)
    assert got.room == short and not got.made and len(call.creates) == 1
    assert (store.job(key)["holder"], store.job(key)["offers"]) == ("s-0", 1)
    assert out == {"kmaster": short}, "its refusal replaces the host's in `room_out`"


def test_a_jobs_end_answer_reaches_its_start_as_freed_through_its_reach(store, started):
    """The end's answer, not the act's kind, lifts the `room_out` hold: a holder already gone frees no place."""
    for live, creates in ((True, 1), (False, 0)):
        key, s = lost_job(store)
        call = Call(refuse=AgentError("no-room: kmaster is full", {"room": ROOM}))
        got = job(store, key, JobAct("offer-again", "lost"), job_reach(call, {"kmaster": ROOM}, live=live), s)
        assert got.room == ROOM and len(call.creates) == creates, live


def test_an_audits_end_answer_reaches_its_start_as_freed_through_its_reach(store, started):
    import test_stage_audit_pass as ap

    from sessionorc.models import ProgressEntry

    for live, creates in ((True, 1), (None, 0)):
        store.put_audit("t", "docs", ap.stage_audit.started("s-9", "beef", ap.NOW - ap.timedelta(hours=14)))
        s9 = ap.session("s-9")  # a lapsed lease on a session that still runs: ended before the offer again
        s9.progress = [ProgressEntry(ref=ap.LEASE, at=ap.stamp(ap.NOW - ap.timedelta(hours=13)))]
        call = Call(refuse=AgentError("no-room: kmaster is full", {"room": ROOM}))
        out = {"kmaster": ROOM}
        w = ap.World()
        base = w.reach()

        def start(team, key, base_, came, freed=False, call=call, out=out, **_k):
            made = stage_start.start(call, None, SimpleNamespace(name=team), launch(), room_out=out, freed=freed)
            return "s-new" if made else None

        reach = stage_audit_pass.AuditReach(start, base.claim, lambda _h, v=live: v, base.head, base.merged_since)
        (got,) = stage_audit_pass.audit_pass(store, ap.facts(sessions={"s-9": s9}), reach)
        assert got.act.name == "offer-again" and got.made.room == ROOM, live
        assert len(call.creates) == creates, live
        assert store.audit("t", "docs")["holder"] == "s-9", "no run written for a start held"


def test_with_most_two_an_audits_lost_holder_held_on_offer_again_leaves_the_second_audit_its_place(store):
    import test_stage_audit_pass as ap

    store.put_audit("t", "docs", ap.stage_audit.started("s-9", "beef", ap.NOW - ap.timedelta(hours=1)))  # lost
    f = ap.facts(docs={"t": ap.two_audits()}, limits={"t": stage_size.Limits({}, 2)})
    w = ap.World()
    base = w.reach()

    def start(team, key, base_, came, freed=False, **_k):
        if key == "docs":
            raise NoRoom(ROOM)
        return base.start(team, key, base_, came)

    reach = stage_audit_pass.AuditReach(start, base.claim, base.end, base.head, base.merged_since)
    rooms = {"t": stage_size.room(store, stage_size.Limits({}, 2), {}, "t", f.docs["t"])}
    assert rooms["t"].audits == 1, "the lost run still names its holder"
    docs, code = stage_audit_pass.audit_pass(store, f, reach, rooms)
    assert (docs.act.name, docs.made.room) == ("offer-again", ROOM)
    assert code.act.name == "start" and code.made.made, "the held offer again took no second place"
    assert rooms["t"].audits == 2


def test_an_audit_of_a_team_whose_room_was_not_read_has_no_reading_and_starts_nothing(store):
    import test_stage_audit_pass as ap

    w = ap.World()
    f = ap.facts(limits={"t": stage_size.Limits()})
    (got,) = stage_audit_pass.audit_pass(store, f, w.reach(), {})
    assert got.act is None and not got.read and w.started == []
    (got,) = stage_audit_pass.audit_pass(store, f, w.reach(), {"t": stage_size.Room(stage_size.Limits())})
    assert got.read and got.made.made


def test_a_pass_at_the_cap_holds_an_entry_and_the_pass_after_a_session_ends_offers_it(store, read_as_given, started):
    state = stage_pass.RepoState()
    full = Call(refuse=AgentError("no-room: kmaster is full", {"room": ROOM}))
    got = stage_pass.team_pass(
        store, repo_facts(store, row("TD-7")), no_sessions(), FullHost(full, {}).reach, local="h"
    )
    assert [s.made.room for s in got.steps] == [ROOM] and store.entry("TD-7") is None
    stage_pass.note_refusals(state, "t", got.steps, NOW)
    room_again = Call()  # a session on the host ended: the next pass, its `room_out` empty, finds the place
    got = stage_pass.team_pass(
        store, repo_facts(store, row("TD-7")), no_sessions(), FullHost(room_again, {}).reach, local="h"
    )
    assert got.steps[0].made.made and store.entry("TD-7")["holder"] == "s-new"
    stage_pass.note_refusals(state, "t", got.steps, NOW)
    assert state.spells == {} and len(room_again.creates) == 1
