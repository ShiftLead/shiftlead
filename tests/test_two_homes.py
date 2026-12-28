"""Two homes writing one repo's state (design §4.4c *Two writers on one branch*, *An entry goes to the home that takes
it first*, TD-3957): two checkouts of one bare origin whose stores share no memory."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_stage_audit_pass as audit_pass
from test_stage_make import FLOW, READY
from test_stagerecord import _clone, repo  # noqa: F401 — the fixture

from shiftlead import homes, stage_job, stage_job_make, stage_merge, statebranch
from shiftlead.stage_acts import Act, Reading, choose
from shiftlead.stage_job import JobReading
from shiftlead.stage_make import offer
from shiftlead.stage_start import NotStarted
from shiftlead.stagerecord import StageStore, StateMoved, _Shared, new_record

pytestmark = pytest.mark.unit

TID = "TD-190"


class Home:
    """One home: its own checkout and its own store memory, listed on the branch under `teams`."""

    def __init__(self, root: Path, hid: str, *teams: str) -> None:
        self.root, self.hid, self.teams = root, hid, teams
        self.shared = _Shared()

    @property
    def store(self) -> StageStore:
        s = StageStore(self.root)
        s._held = self.shared
        s.home = self.hid
        return s

    def path(self) -> str:
        return f"homes/{self.hid}.json"

    def file(self, **over) -> str:
        teams = {t: {"started": "2026-12-27T00:00:00Z"} for t in self.teams}
        return json.dumps({"format": 1, "name": self.hid, "teams": teams, "seen": "2099-01-01T00:00:00Z", **over})

    def write_file(self, **over) -> None:
        self.store.write({self.path(): self.file(**over)}, "a home writes its file")


@pytest.fixture
def two(repo, tmp_path) -> tuple[Home, Home]:  # noqa: F811
    a = Home(repo, "aaaaaaaa", "ao")
    b = Home(_clone(repo, tmp_path / "b"), "bbbbbbbb", "bo")
    a.store.ensure_branch()
    a.write_file()
    b.write_file()
    seen(a, b)  # as the homes' step does at each pass: each home's held tip lists the other
    return a, b


def seen(*homes_: Home) -> None:
    for h in homes_:
        h.store.ask()


def now(h: Home) -> StageStore:
    """The home's store, origin asked: what it reads next."""
    h.store.ask()
    return h.store


def record(tid: str, team: str, **over) -> dict:
    return {**new_record(tid, "f", "build", team=team), **over}


def commits(h: Home) -> int:
    s = h.store
    return int(s._ok("rev-list", "--count", s.ask()))


def before_push(monkeypatch, store: StageStore, do: Callable[[], None], *, times: int = 1) -> list[int]:
    """`do` run between a commit of `store` and its push, at most `times` times: another home landing first."""
    real, ran = store._commit, []

    def commit(tip, changes, message):
        sha = real(tip, changes, message)
        if len(ran) < times:
            ran.append(len(ran))
            do()
        return sha

    monkeypatch.setattr(store, "_commit", commit)
    return ran


def offered(store: StageStore, tid: str, sessions: list[str], name: str, team: str, **kw):
    def start(*_a):
        sessions.append(name)
        return name

    return offer(store, tid, choose(None, READY), READY, FLOW, start, lambda *_a: None, team=team, **kw)


def test_both_offering_one_entry_make_one_record_and_one_session(two):
    a, b = two
    sessions: list[str] = []
    seen_by_b = b.store
    assert seen_by_b.entry(TID) is None  # b has read the branch before a offers
    assert offered(a.store, TID, sessions, "a-1", "ao").made
    got = offered(b.store, TID, sessions, "b-1", "bo")
    assert not got.made and "moved since it was read" in got.why
    assert sessions == ["a-1"]
    assert now(b).entries().keys() == {TID} and b.store.entry(TID)["holder"] == "a-1"


def test_an_offer_that_loses_the_race_to_the_push_starts_no_session(two, monkeypatch):
    a, b = two
    sessions: list[str] = []
    store = b.store
    before_push(monkeypatch, store, lambda: offered(a.store, TID, sessions, "a-1", "ao"))
    with pytest.raises(StateMoved):
        offered(store, TID, sessions, "b-1", "bo")
    assert sessions == ["a-1"] and now(a).entry(TID)["holder"] == "a-1"


def test_a_first_offer_is_two_writes_and_the_first_has_no_holder(two):
    a, _ = two
    had = commits(a)
    held: list[object] = []

    def start(*_a):
        held.append(a.store.entry(TID)["holder"])
        return "a-1"

    assert offer(a.store, TID, choose(None, READY), READY, FLOW, start, lambda *_a: None, team="ao").made
    assert held == [None] and now(a).entry(TID)["holder"] == "a-1" and a.store.entry(TID)["offers"] == 1
    assert commits(a) == had + 2


def test_a_create_that_fails_leaves_a_record_its_home_offers_again(two):
    a, b = two

    def refuse(*_a):
        raise NotStarted("no room on any host")

    got = offer(a.store, TID, choose(None, READY), READY, FLOW, refuse, lambda *_a: None, team="ao")
    assert not got.made and now(b).entry(TID)["holder"] is None
    reading = Reading(may_start=True, within_size=True)
    act = choose(a.store.entry(TID), reading)
    assert act == Act("offer")
    assert offer(a.store, TID, act, reading, FLOW, lambda *_a: "a-2", lambda *_a: None, team="ao").made
    assert now(b).entry(TID)["holder"] == "a-2"


def test_a_write_refused_for_the_others_unrelated_change_lands_on_the_new_tip(two, monkeypatch):
    a, b = two
    store = a.store
    ran = before_push(monkeypatch, store, lambda: b.store.put_entry(record("TD-191", "bo"), "b", again=True))
    store.put_entry(record(TID, "ao"), "a", again=True)
    assert ran == [0]
    assert set(now(b).entries()) == {TID, "TD-191"}


@pytest.mark.parametrize("what", ["a path it writes", "its own record", "its own file"])
def test_a_change_to_what_is_its_own_reads_moved(two, monkeypatch, what):
    a, b = two
    a.store.put_entry(record("TD-191", "ao"), "a")
    seen(b)
    changes = {
        "a path it writes": lambda: b.store.put_entry(record(TID, "bo"), "b takes it"),
        "its own record": lambda: b.store.put_entry(record("TD-191", "ao", holder="x"), "b writes a's"),
        "its own file": lambda: b.store.write({a.path(): a.file(taken={"by": b.hid})}, "take over"),
    }
    store = a.store
    before_push(monkeypatch, store, changes[what])
    with pytest.raises(StateMoved):
        store.put_entry(record(TID, "ao"), "a", again=True)


def test_a_write_its_writer_does_not_mark_is_moved_whatever_changed(two, monkeypatch):
    a, b = two
    store = a.store
    before_push(monkeypatch, store, lambda: b.write_file(claims={TID: {"by": "b"}}))
    with pytest.raises(StateMoved):
        store.put_entry(record(TID, "ao"), "a")
    assert now(b).entry(TID) is None


def test_a_first_offer_reads_moved_at_the_others_claim_and_the_entry_is_offered_to_nobody(two, monkeypatch):
    a, b = two
    sessions: list[str] = []
    store = a.store
    before_push(monkeypatch, store, lambda: b.write_file(claims={TID: {"by": "b"}}))
    with pytest.raises(StateMoved):
        offered(store, TID, sessions, "a-1", "ao")
    assert sessions == [] and now(a).entry(TID) is None


def test_a_jobs_start_reads_moved_at_the_others_change(two, monkeypatch):
    a, b = two
    store = a.store
    reach = stage_job_make.JobReach(lambda *_a, **_k: "a-1", lambda *_a: None, lambda _h: None)
    before_push(monkeypatch, store, lambda: b.write_file(claims={"#7": {"by": "b"}}))
    got = stage_job_make.make(
        store,
        "pr-7",
        stage_job.choose(None, JobReading(may_start=True)),
        JobReading(may_start=True),
        reach,
        seat="unheld-pull-requests",
        obj=7,
        team="ao",
        opened_at="2026-12-27",
    )
    assert got.moved and got.end == "a-1" and now(b).job("pr-7") is None


def test_an_audits_start_reads_moved_at_the_others_change(tmp_path, monkeypatch):
    root = audit_pass.root.__wrapped__(tmp_path)
    a = Home(root, "aaaaaaaa", "t")
    b = Home(_clone(root, tmp_path / "b"), "bbbbbbbb", "bo")
    a.store.ensure_branch()
    a.write_file()
    b.write_file()
    seen(a, b)
    store = a.store
    before_push(monkeypatch, store, lambda: b.write_file(claims={audit_pass.LEASE: {"by": "b"}}))
    world = audit_pass.World()
    got = audit_pass.one(store, audit_pass.facts(), world)
    assert got.made.moved and world.started and now(b).audit("t", "docs") is None


def test_a_move_of_its_own_record_lands_over_a_change_of_the_others_file(two, monkeypatch):
    a, b = two
    a.store.put_entry(record(TID, "ao"), "a")
    seen(b)
    store = a.store
    before_push(monkeypatch, store, lambda: b.write_file(claims={"TD-9": {"by": "b"}}))
    store.move_entry(record("TD-193", "ao"), TID, "renumbered", again=True)
    assert set(now(b).entries()) == {"TD-193"}
    assert now(b)._home_files(b.store.tip())[b.hid]["claims"]


def test_the_sixth_refusal_reads_moved(two, monkeypatch):
    a, b = two
    store = a.store
    ran = before_push(monkeypatch, store, lambda: b.write_file(mark=str(len(ran))), times=100)
    with pytest.raises(StateMoved):
        store.put_entry(record(TID, "ao"), "a", again=True)
    assert len(ran) == 6, "one push and five more"


def test_a_record_that_changed_hands_before_the_merge_is_not_merged(two):
    a, b = two
    merging = {"head": "h" * 40, "stage": "review", "outcome": "ship"}
    a.store.put_entry({**record(TID, "ao"), "pr": 4, "waits": "merging", "merging": merging}, "a")
    landed: list[int] = []

    def gate(_pr, _head):
        now(b).put_entry({**now(b).entry(TID), "team": "bo"}, "taken over")
        return {"verdict": "pass"}

    s = Reading(pr_state="open", head="h" * 40)
    got = stage_merge.run(
        a.store, TID, stage_merge.MERGING, s, FLOW, "paul", gate, lambda pr, _h: landed.append(pr) or None
    )
    assert not got.made and "no longer this home's" in got.why and landed == []


def test_with_no_other_home_listed_an_offer_costs_what_it_did(repo, monkeypatch):  # noqa: F811
    a = Home(repo, "aaaaaaaa", "ao")
    a.store.ensure_branch()
    a.write_file()
    calls: list[str] = []
    real = StageStore._git

    def counted(self, *args, **kw):
        calls.append(args[0])
        return real(self, *args, **kw)

    def cost(tid: str, hid: str) -> tuple[list[str], int]:
        a.shared = _Shared()
        had = commits(a)
        a.shared = _Shared()
        store = a.store
        store.home = hid  # "": the store as it was before this build knew of other homes
        calls.clear()
        with monkeypatch.context() as m:
            m.setattr(StageStore, "_git", counted)
            assert offered(store, tid, [], "a-1", "ao").made
        made = sorted(calls)
        a.shared = _Shared()
        return made, commits(a) - had

    cost("TD-189", "")  # the first write on the branch's history, so both readings start alike
    alone = cost("TD-190", "")
    assert cost("TD-191", a.hid) == alone
    assert alone[1] == 1


def test_an_offer_with_no_other_home_is_one_write(repo):  # noqa: F811
    a = Home(repo, "aaaaaaaa", "ao")
    a.store.ensure_branch()
    a.write_file()
    had = commits(a)
    assert offered(a.store, TID, [], "a-1", "ao").made
    assert commits(a) == had + 1


def test_a_span_asks_origin_only_where_another_home_is_listed(two, repo, monkeypatch):  # noqa: F811
    a, b = two
    store = a.store
    store.tip()  # a held tip, fresh
    now(b).put_entry(record("TD-191", "bo"), "b")
    with store.locked():
        assert store.entry("TD-191") is not None, "asked at the span's start"
    store.home = ""
    now(b).put_entry(record("TD-192", "bo"), "b")
    with store.locked():
        assert store.entry("TD-192") is None, "a home whose id is unknown reads its held tip"


def test_only_the_other_homes_own_files_may_be_committed_over():
    me = "a" * 8
    files = {me: {"teams": {"ao": {}}}, "b" * 8: {"teams": {"bo": {}}}}
    theirs = json.dumps({"team": "bo"})
    mine = json.dumps({"team": "ao"})
    ok = {
        f"homes/{'b' * 8}.json": ("{}", "{}"),
        "entries/TD-1.json": (None, theirs),
        "closed/TD-2@2026-12-27.json": (theirs, None),
        "jobs/pr-3.json": (theirs, theirs),
        "audits/bo/docs.json": (None, "{}"),
        "flows/bo.yml": ("a", "b"),
        "flows/versions/abc.json": (None, "{}"),
    }
    assert statebranch.may_remake(ok, ["entries/TD-9.json"], me, files, files)
    assert not statebranch.may_remake(ok, ["entries/TD-1.json"], me, files, files), "a path this write changes"
    for path, sides in [
        (f"homes/{me}.json", ("{}", "{}")),
        ("shared.json", (None, "{}")),
        ("entries/TD-1.json", (theirs, mine)),
        ("entries/TD-1.json", (None, json.dumps({"team": None}))),
        ("flows/ao.yml", ("a", "b")),
        ("audits/other/docs.json", (None, "{}")),
        ("README.md", ("a", "b")),
    ]:
        assert not statebranch.may_remake({path: sides}, [], me, files, files), path
    gone = {me: files[me], "b" * 8: {"teams": {}}}
    assert not statebranch.may_remake({"flows/bo.yml": ("a", None)}, [], me, files, gone), "listed on both tips"


def test_the_homes_hourly_seen_is_made_again(two, monkeypatch):
    a, b = two
    store = a.store
    before_push(monkeypatch, store, lambda: b.write_file(claims={"TD-9": {"by": "b"}}))
    state: dict = {}
    now = datetime(2026, 12, 27, tzinfo=UTC)
    homes.write_file(store, a.hid, json.loads(a.file()), state, lambda: None, now, "seen", again=True)
    assert state["mark"] == b.store._home_files(b.store.ask())[a.hid]["mark"]
