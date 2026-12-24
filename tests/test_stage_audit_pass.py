"""One repo's pass over its audits, act 6 of the tick (design §4.9c *Audits start on a clock*, TD-2053)."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sessionorc.models import ProgressEntry, Session
from shiftlead import stage_audit, stage_audit_pass, stage_size, stage_tick
from shiftlead.stage_audit_pass import AuditFacts, AuditReach
from shiftlead.stage_fetch import SessionsRead
from shiftlead.stage_start import NotStarted
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
LEASE = "audit:t/docs"


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def root(tmp_path: Path) -> Path:
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    git(root, "push", "-q", "origin", "main")
    return root


@pytest.fixture
def store(root: Path) -> StageStore:
    s = StageStore(root)
    s.ensure_branch()
    return s


class World:
    """A reach whose every session started is named `s-<n>`, on a head and a count the test sets."""

    def __init__(self, *, head: str | None = "c0ffee", merged: int | None = 0, refuse: str | None = None) -> None:
        self.started: list[tuple[str, str, str | None, str | None]] = []
        self.claims: list[tuple[str, str]] = []
        self.ended: list[str] = []
        self.head, self.merged, self.refuse = head, merged, refuse
        self.counted: list[str] = []

    def reach(self) -> AuditReach:
        def start(team, key, base, came, freed=False, **_k):
            self.started.append((team, key, base, came))
            return f"s-{len(self.started)}"

        def claim(holder, ref):
            self.claims.append((holder, ref))
            return self.refuse

        def merged_since(base, touching=None):
            self.counted.append(base)
            return self.merged

        return AuditReach(start, claim, self.ended.append, lambda: self.head, merged_since)


def session(
    sid: str, *, state: str = "working", idle: timedelta = timedelta(minutes=5), claimed: bool = True
) -> Session:
    s = Session(id=sid, name=sid, dir="/r", kind="agent", adapter="claude-code", state=state, unattended=True)
    s.created = s.turn_at = s.since = stamp(NOW - idle)
    if claimed:
        s.progress = [ProgressEntry(ref=LEASE, at=stamp(NOW - timedelta(hours=1)))]
    return s


def flow(every: str = "10 merged-pull-requests") -> dict:
    return {"stages": [{"name": "build", "takes": "other"}], "audits": [{"name": "docs", "model": "m", "every": every}]}


def facts(every: str = "10 merged-pull-requests", **kw) -> AuditFacts:
    base = {"now": NOW, "started": ("t",), "docs": {"t": flow(every)}, "may_start": True}
    return AuditFacts(**{**base, **kw})


def rooms(store: StageStore, f: AuditFacts) -> dict:
    """Each team's one `Room` of the pass, as its open records' sweep reads it at the pass's start (§4.9 *Room on a
    host*, TD-2512): none where the records cannot be read."""
    try:
        records = {k: r for k, r in store.entries().items() if isinstance(r, dict)}
    except Exception:  # noqa: BLE001 — no reading, no room
        return {}
    return {t: stage_size.room(store, lim, records, t, f.docs.get(t)) for t, lim in f.limits.items()}


def one(store: StageStore, f: AuditFacts, w: World) -> stage_audit_pass.AuditStep:
    (got,) = stage_audit_pass.audit_pass(store, f, w.reach(), rooms(store, f))
    return got


# -- a first run -----------------------------------------------------------------------------------------------------


def test_an_audit_with_no_run_starts_at_once_and_its_run_counts_from_the_head(store):
    w = World(head="c0ffee")
    got = one(store, facts(), w)
    assert got.act.name == "start" and got.act.case == "first" and got.made.made
    assert w.started == [("t", "docs", "c0ffee", None)] and w.claims == [("s-1", LEASE)]
    run = store.audit("t", "docs")
    assert (run["holder"], run["base"], run["offers"], run["started_at"]) == ("s-1", "c0ffee", 1, stamp(NOW))
    assert not got.tell


def test_a_team_not_started_or_not_free_to_start_runs_no_audit(store):
    w = World()
    assert stage_audit_pass.audit_pass(store, facts(started=()), w.reach()) == ()
    assert one(store, facts(may_start=False), w).act is None
    assert w.started == [] and store.audit("t", "docs") is None


def test_an_unreadable_head_starts_nothing_and_ends_nothing(store):
    w = World(head=None)
    got = one(store, facts(), w)
    assert got.act.name == "start" and not got.made.made and w.started == [] and w.ended == []


def _push_from_another_clone(root: Path, to: Path) -> None:
    """A writer outside the home moves `shiftlead/state`: a file pushed to it by plain git from a second clone."""
    origin = git(root, "remote", "get-url", "origin").strip()
    subprocess.run(["git", "clone", "-q", "-b", "shiftlead/state", origin, str(to)], check=True)
    git(to, "config", "user.email", "t@example.com")
    git(to, "config", "user.name", "t")
    (to / "theirs.txt").write_text("theirs\n")
    git(to, "add", "theirs.txt")
    git(to, "commit", "-q", "-m", "theirs")
    git(to, "push", "-q", "origin", "HEAD:shiftlead/state")


def test_a_start_whose_write_finds_the_branch_moved_ends_its_session_and_writes_no_run(store, tmp_path):
    """§4.9c (TD-2586): another clone pushes while the claim is made, so the start's leased write is refused. The
    session it started is ended, the made act is moved, and no run is written."""
    w = World()
    reach = w.reach()
    claim = reach.claim

    def racing(holder, ref):
        _push_from_another_clone(store.root, tmp_path / "other")
        return claim(holder, ref)

    (got,) = stage_audit_pass.audit_pass(store, facts(), replace(reach, claim=racing))
    assert got.act.name == "start" and got.made.moved and not got.made.made
    assert w.ended == ["s-1"] and store.audit("t", "docs") is None


def test_a_refused_claim_ends_the_session_it_started_and_writes_no_run(store):
    w = World(refuse="held by another")
    got = one(store, facts(), w)
    assert not got.made.made and "held by another" in got.made.why
    assert w.ended == ["s-1"] and store.audit("t", "docs") is None


# -- a run that holds its lease --------------------------------------------------------------------------------------


def test_a_live_holder_keeps_the_run_and_no_count_is_read(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "c0ffee", NOW - timedelta(hours=1)))
    w = World(merged=50)
    got = one(store, facts(sessions={"s-9": session("s-9")}), w)
    assert got.act is None and w.started == [] and w.counted == []


def test_a_holder_on_a_node_not_read_is_no_reading(store):
    store.put_audit("t", "docs", stage_audit.started("s-9@n2", "c0ffee", NOW - timedelta(hours=1)))
    got = one(store, facts(), World())
    assert not got.read and got.act is None


# -- a lost run, offered again once, then rested ---------------------------------------------------------------------


def test_a_lost_run_is_offered_again_on_its_base_and_its_old_holder_is_ended(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    w = World(head="c0ffee")
    got = one(store, facts(), w)  # s-9 has no record: ended, so lost
    assert (got.act.name, got.act.case) == ("offer-again", "lost") and got.made.made
    assert w.started == [("t", "docs", "beef", "lost")] and w.ended == []  # gone: nothing to end
    run = store.audit("t", "docs")
    assert (run["holder"], run["base"], run["offers"]) == ("s-1", "beef", 2)


@pytest.mark.parametrize(("state", "ends"), [("exited", True), ("closed", False)])
def test_an_ended_holder_is_ended_by_the_runs_offer_again_and_a_closed_one_is_not(store, state, ends):
    """TD-2679 (§4.9c act 5): an audit's lost holder that reads `exited` is closed by its offer again, as a stage's old
    holder is, since nothing names it once the run moves on; one already `closed`, or gone, is not ended again."""
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    w = World()
    got = one(store, facts(sessions={"s-9": session("s-9", state=state)}), w)
    assert (got.act.name, got.act.case) == ("offer-again", "lost") and got.made.made
    assert w.ended == (["s-9"] if ends else []) and w.started == [("t", "docs", "beef", "lost")]


def test_a_lapsed_lease_whose_session_still_runs_is_ended_before_the_run_is_offered_again(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=14)))
    s9 = session("s-9")
    s9.progress = [ProgressEntry(ref=LEASE, at=stamp(NOW - timedelta(hours=13)))]
    w = World()
    order = []
    base = w.reach()
    reach = AuditReach(
        lambda *a, **_k: order.append("start") or base.start(*a),
        base.claim,
        lambda h: order.append(f"end {h}"),
        base.head,
        base.merged_since,
    )
    (got,) = stage_audit_pass.audit_pass(store, facts(sessions={"s-9": s9}), reach)
    assert (got.act.name, got.act.case) == ("offer-again", "lost") and got.made.made
    assert order == ["end s-9", "start"] and store.audit("t", "docs")["holder"] == "s-1"


def test_a_run_whose_holder_moved_since_it_was_read_is_not_written(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    f, w = facts(), World()
    s = stage_audit_pass.reading_on(
        "t", "docs", store.audit("t", "docs"), stage_audit.clock("10 merged-pull-requests"), f, w.reach()
    )
    act = stage_audit.choose(store.audit("t", "docs"), stage_audit.clock("10 merged-pull-requests"), s, NOW)
    store.put_audit("t", "docs", stage_audit.started("s-8", "beef", NOW - timedelta(hours=1)))
    got = stage_audit_pass.make(
        store, "t", "docs", stage_audit.clock("10 merged-pull-requests"), act, s, f, w.reach(), was="s-9"
    )
    assert not got.made and w.started == [] and store.audit("t", "docs")["holder"] == "s-8"


def test_a_rest_whose_head_is_not_read_ends_nothing(store):
    run = {**stage_audit.started("s-9", "beef", NOW - timedelta(hours=5)), "offers": 2}
    store.put_audit("t", "docs", run)
    w = World(head=None)
    got = one(store, facts(sessions={"s-9": session("s-9", idle=timedelta(hours=3))}), w)
    assert got.act.name == "rest" and not got.made.made and w.ended == []


def test_a_silent_holder_is_ended_before_the_run_is_offered_again(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=5)))
    w = World()
    got = one(store, facts(sessions={"s-9": session("s-9", idle=timedelta(hours=3))}), w)
    assert (got.act.name, got.act.case) == ("offer-again", "silent") and got.made.made
    assert w.ended == ["s-9"] and w.started == [("t", "docs", "beef", "silent")]


def test_an_audits_holder_at_rest_is_sent_a_line_and_replaced_at_two_hours_where_none_reaches_it(store):
    """TD-3459, §4.9c act 4 *Nudged before it is replaced*."""
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=5)))
    before, w, sent = store.audit("t", "docs"), World(), []
    s = session("s-9", state="idle", idle=timedelta(minutes=20))
    s.confidence = "hook"
    reach = replace(w.reach(), nudge=lambda *a: sent.append(a) or {"answer": "sent"})
    (got,) = stage_audit_pass.audit_pass(store, facts(sessions={"s-9": s}), reach)
    assert got.act.name == "nudge" and got.made.why == "sent" and store.audit("t", "docs") == before
    assert sent[0][0] == "s-9" and "audit is not ended: `docs`" in sent[0][2]
    s.created = s.turn_at = s.since = stamp(NOW - timedelta(hours=2))  # its node at another build
    reach = replace(w.reach(), nudge=lambda *_a: {"answer": "left", "skipped": "build"})
    (got,) = stage_audit_pass.audit_pass(store, facts(sessions={"s-9": s}), reach)
    assert (got.act.name, got.act.case) == ("offer-again", "silent") and got.made.made and w.ended == ["s-9"]


def test_lost_a_second_time_the_run_rests_from_the_head_and_the_person_is_told(store):
    run = {**stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)), "offers": 2}
    store.put_audit("t", "docs", run)
    w = World(head="c0ffee")
    got = one(store, facts(), w)
    assert (got.act.name, got.act.case) == ("rest", "lost") and got.made.made and got.tell
    assert w.started == [] and w.ended == []
    rested = store.audit("t", "docs")
    assert rested["holder"] is None and rested["base"] == "c0ffee" and rested["ended"]["outcome"] == "lost"
    assert rested["started_at"] == stamp(NOW)


# -- the clock -------------------------------------------------------------------------------------------------------


def finished(started_at: datetime) -> dict:
    run = stage_audit.started("s-9", "beef", started_at)
    return stage_audit.finished(run, "nothing-found", "looked at the docs", started_at + timedelta(minutes=30))


def test_a_merged_pull_requests_clock_starts_once_its_count_is_reached(store):
    store.put_audit("t", "docs", finished(NOW - timedelta(days=3)))
    w = World(merged=9, head="c0ffee")
    assert one(store, facts(), w).act is None and w.counted == ["beef"]
    w.merged = 10
    got = one(store, facts(), w)
    assert got.act.name == "start" and got.made.made and w.started == [("t", "docs", "c0ffee", None)]
    assert store.audit("t", "docs")["base"] == "c0ffee"


def test_an_unread_count_starts_nothing(store):
    store.put_audit("t", "docs", finished(NOW - timedelta(days=3)))
    assert one(store, facts(), World(merged=None)).act is None


def test_a_days_clock_runs_from_the_last_start_and_reads_no_count(store):
    store.put_audit("t", "docs", finished(NOW - timedelta(hours=20)))
    w = World()
    assert one(store, facts("1 days"), w).act is None
    store.put_audit("t", "docs", finished(NOW - timedelta(hours=25)))
    assert one(store, facts("1 days"), w).act.name == "start" and w.counted == []


def test_a_clock_the_check_would_refuse_starts_nothing(store):
    got = one(store, facts("every tuesday"), World())
    assert got.act is None and store.audit("t", "docs") is None


# -- the repo's own refs ---------------------------------------------------------------------------------------------


def test_the_count_is_the_first_parent_commits_after_the_base_and_an_unreached_base_is_none(root):
    base = git(root, "rev-parse", "HEAD").strip()
    for n in range(3):
        git(root, "commit", "-q", "--allow-empty", "-m", f"#{n}")
    count = stage_audit_pass.merged_since(root, "HEAD")
    assert count(base) == 3
    assert count("0" * 40) is None
    assert stage_audit_pass.head_of(root, "HEAD")() == git(root, "rev-parse", "HEAD").strip()
    assert stage_audit_pass.head_of(root, "refs/heads/nothing")() is None


# -- the tick --------------------------------------------------------------------------------------------------------


def test_the_tick_runs_no_audit_while_no_team_is_started(store, root, monkeypatch):
    org = type("Org", (), {"teams": {"t": object()}})()
    monkeypatch.setattr(stage_tick, "_docs", lambda *_: pytest.fail("no team started reads no flow"))
    got = stage_tick._audits(
        store, root, "origin/main", {"t": {"flow": "x"}}, {}, None, "here", lambda **_: {}, lambda: org, NOW
    )
    assert got == ()


def test_the_tick_starts_a_started_teams_audit_on_its_host_through_the_launch(store, root, monkeypatch):
    head = git(root, "rev-parse", "HEAD").strip()
    teamdef = object()
    org = type("Org", (), {"teams": {"t": teamdef}})()
    launched, calls = [], []

    class Got:
        launch = type("L", (), {"host": "n2"})()

    def launch(o, team, doc, key, **kw):
        launched.append((o, team, key, kw["host"], kw["base"], kw["came"]))
        return Got()

    def call(method, **kw):
        calls.append((method, kw))
        return {}

    monkeypatch.setattr(stage_tick.stage_start, "team_started", lambda _o, _t: True)
    monkeypatch.setattr(stage_tick, "_docs", lambda _s, _f: ({"t": flow()}, {"t": None}))
    monkeypatch.setattr(stage_tick.stage_audit_start, "launch", launch)
    monkeypatch.setattr(stage_tick.stage_start, "start", lambda _c, _o, _t, _g, **_k: {"id": "s-1"})
    monkeypatch.setattr(stage_tick, "second_look", lambda *_a, **_k: lambda _tid=None: None)  # nothing moved
    read = SessionsRead({}, frozenset(), frozenset())
    got = stage_tick._audits(
        store,
        root,
        "HEAD",
        {"t": {"flow": "x", "host": "n2"}},
        {"t": ("", ())},
        read,
        "here",
        call,
        lambda: org,
        NOW,
        rooms={"t": stage_size.Room(stage_size.Limits())},  # the team's one room of the pass (TD-2512)
    )
    assert [(s.act.name, s.made.made) for s in got] == [("start", True)]
    assert launched == [(org, teamdef, "docs", "n2", head, None)]
    assert ("progress", {"id": "s-1@n2", "ref": LEASE, "status": "claimed"}) in calls
    assert store.audit("t", "docs")["holder"] == "s-1@n2"


# -- the team limit (TD-2065, §4.9d *Sessions at once*) -------------------------------------------------------------


def held_stage(store: StageStore, tid: str, team: str = "t") -> None:
    store.put_entry({"id": tid, "team": team, "stage": "build", "holder": f"h-{tid}"}, "test")


def two_audits() -> dict:
    doc = flow("6 hours")
    return {**doc, "audits": [*doc["audits"], {"name": "code", "model": "m", "every": "6 hours"}]}


def test_an_audit_waits_while_the_stages_fill_the_team_limit(store):
    held_stage(store, "TD-1")
    w = World()
    got = one(store, facts(limits={"t": stage_audit_pass.Limits({}, 1)}), w)
    assert got.act is None and w.started == []
    assert one(store, facts(limits={"t": stage_audit_pass.Limits({}, 2)}), w).made.made


def test_the_audits_share_what_is_left_under_the_limit_and_another_teams_sessions_do_not_count(store):
    held_stage(store, "TD-1")
    held_stage(store, "TD-2", team="u")
    w = World()
    f = facts(docs={"t": two_audits()}, limits={"t": stage_audit_pass.Limits({}, 2)})
    got = stage_audit_pass.audit_pass(store, f, w.reach(), rooms(store, f))
    assert [(s.audit, s.act.name if s.act else None) for s in got] == [("docs", "start"), ("code", None)]


def test_an_audit_held_back_by_a_node_names_the_nodes_reason(store):
    """TD-2582: an audit's start the node's refusal holds back is refused with the node's words, no run written."""
    w = World()
    base = w.reach()

    def held(_team, _key, _base, _came, freed=False, **_k):
        raise NotStarted("t cannot run sonnet on n: no login in its list offers sonnet")

    (got,) = stage_audit_pass.audit_pass(
        store, facts(), AuditReach(held, base.claim, base.end, base.head, base.merged_since)
    )
    assert got.act.name == "start" and not got.made.made and store.audit("t", "docs") is None
    assert got.made.why == "no session was started: t cannot run sonnet on n: no login in its list offers sonnet"


def test_an_audit_whose_start_fails_takes_no_room_from_the_next(store):
    w = World()
    base = w.reach()

    def start(team, key, came_base, came, freed=False, **_k):
        if key == "docs":
            raise RuntimeError("the launch refused")
        return base.start(team, key, came_base, came)

    reach = AuditReach(start, base.claim, base.end, base.head, base.merged_since)
    f = facts(docs={"t": two_audits()}, limits={"t": stage_audit_pass.Limits({}, 1)})
    docs, code = stage_audit_pass.audit_pass(store, f, reach, rooms(store, f))
    assert docs.act.name == "start" and not docs.made.made and "the launch refused" in docs.made.why
    assert code.act.name == "start" and code.made.made and w.started == [("t", "code", "c0ffee", None)]


def test_a_team_with_no_limit_starts_every_audit_whatever_its_stages_hold(store):
    held_stage(store, "TD-1")
    w = World()
    f = facts(docs={"t": two_audits()}, limits={"t": stage_audit_pass.Limits()})
    assert [s.act.name for s in stage_audit_pass.audit_pass(store, f, w.reach(), rooms(store, f))] == ["start"] * 2


def test_stage_records_that_cannot_be_read_start_no_audit_of_a_team_with_numbers(store, monkeypatch):
    def boom():
        raise ValueError("bad json")

    monkeypatch.setattr(store, "entries", boom)
    w = World()
    assert one(store, facts(limits={"t": stage_audit_pass.Limits()}), w).act is None
    assert one(store, facts(), w).made.made


def test_the_tick_hands_the_audits_each_started_teams_numbers(store, root, monkeypatch):
    org = type("Org", (), {"teams": {"t": object(), "u": object()}})()
    seen: list[AuditFacts] = []
    monkeypatch.setattr(stage_tick.stage_start, "team_started", lambda _o, t: t == "t")
    monkeypatch.setattr(stage_tick, "_docs", lambda _s, _f: ({"t": flow()}, {"t": None}))
    monkeypatch.setattr(stage_tick.stage_audit_pass, "audit_pass", lambda _s, f, _r, _rooms: seen.append(f) or ())
    teams = {"t": {"flow": "x", "most": 3, "at_once": {"build": 2}}, "u": {"flow": "x", "most": 1}}
    read = SessionsRead({}, frozenset(), frozenset())
    stage_tick._audits(store, root, "HEAD", teams, {"t": ("", ()), "u": ("", ())}, read, "here", None, lambda: org, NOW)
    assert [f.limits for f in seen] == [{"t": stage_audit_pass.Limits({"build": 2}, 3)}]


# -- the repo's lock is not held while an audit's session is created (§4.9c act 5, TD-2587) ---------------------------


class Creating(World):
    """A world whose create runs `during()` from another thread, as another call would, and whose second look says
    `moved`."""

    def __init__(self, during, moved=None, **kw) -> None:
        super().__init__(**kw)
        self.during, self.moved, self.done, self.looked = during, moved, [], []

    def reach(self) -> AuditReach:
        import threading

        base = super().reach()

        def start(*a, **_k):
            t = threading.Thread(target=lambda: self.done.append(self.during()), daemon=True)
            t.start()
            t.join(20)
            assert not t.is_alive(), "the call made during the create waited on the repo's lock"
            return base.start(*a)

        def look(team):
            self.looked.append(team)
            return self.moved

        return replace(base, start=start, look=look)


def _end_another_run(store):
    with store.locked():
        store.put_audit("t", "other", {**stage_audit.started("s-7", "beef", NOW), "holder": None})
    return "ended"


def test_an_end_of_another_run_is_answered_while_an_audits_session_is_created(store):
    w = Creating(lambda: _end_another_run(store))
    got = one(store, facts(), w)
    assert w.done == ["ended"] and got.made.made and w.looked == ["t"]
    assert store.audit("t", "docs")["holder"] == "s-1"


def test_a_run_record_that_moved_during_the_create_ends_the_new_session_and_writes_nothing(store):
    w = Creating(lambda: store.put_audit("t", "docs", stage_audit.started("s-8", "beef", NOW)))
    got = one(store, facts(), w)
    assert not got.made.made and got.made.moved and w.ended == ["s-1"] and "its run record moved" in got.made.why
    assert store.audit("t", "docs")["holder"] == "s-8"


@pytest.mark.parametrize(
    "why",
    ["team t's flow pick moved", "team t's copy of its flow moved", "team t's flow x moved", "team t is not started"],
)
def test_an_audits_flow_or_stop_that_moved_during_the_create_ends_the_new_session(store, why):
    w = Creating(lambda: None, moved=why)
    got = one(store, facts(), w)
    assert not got.made.made and got.made.moved and w.ended == ["s-1"] and why in got.made.why
    assert store.audit("t", "docs") is None


def test_an_end_by_the_old_holder_during_an_offer_agains_create_ends_the_new_session(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    ended = {**stage_audit.started("s-9", "beef", NOW), "holder": None, "ended": {"outcome": "other", "by": "s-9"}}
    w = Creating(lambda: store.put_audit("t", "docs", ended))  # taken under the old holder's name
    got = one(store, facts(), w)
    assert (got.act.name, got.made.made, got.made.moved) == ("offer-again", False, True) and w.ended == ["s-1"]
    assert store.audit("t", "docs")["ended"]["by"] == "s-9"


def test_an_audits_claim_refused_after_the_create_ends_the_new_session(store):
    w = Creating(lambda: None, refuse="claimed by another")
    got = one(store, facts(), w)
    assert not got.made.made and w.ended == ["s-1"] and store.audit("t", "docs") is None


def test_a_run_the_machine_ended_is_offered_again_free_and_its_session_told_why(store):
    """TD-2819 (§4.9c act 4 *A kill counts no offer, once a stage*): the run's holder ended by a signal that is not the
    person's own quit comes back once at no offer's cost, marked `killed`, its fresh session told it was killed."""
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    gone = session("s-9", state="exited")
    gone.ended = {"how": "signal", "at": stamp(NOW), "signal": 9, "oom": stamp(NOW)}
    w = World()
    got = one(store, facts(sessions={"s-9": gone}), w)
    assert (got.act.name, got.act.case, got.act.counted) == ("offer-again", "killed", False) and got.made.made
    assert w.started == [("t", "docs", "beef", "killed by the machine")]
    run = store.audit("t", "docs")
    assert (run["holder"], run["offers"], run["killed"]) == ("s-1", 1, True)


def test_an_audits_holder_a_full_disk_stopped_is_sent_the_disk_line(store):
    """TD-3461, §4.9c act 4: the spell's end sends it at once, through the pass."""
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=5)))
    w, sent = World(), []
    s = session("s-9", state="idle", idle=timedelta(minutes=5))
    s.confidence = "hook"
    reach = replace(w.reach(), nudge=lambda *a: sent.append(a) or {"answer": "sent"})
    full = {"": [{"since": "2000-01-01T00:00:00Z", "until": stamp(NOW)}]}
    (got,) = stage_audit_pass.audit_pass(store, facts(sessions={"s-9": s}, disk_full=full), reach)
    assert got.act.name == "nudge" and "disk was full" in sent[0][2]


# -- an audit at `every: never` (§4.9c *`every: never` turns an audit off*, TD-3644) -----------------------------------


@pytest.mark.parametrize("record", [False, True])
def test_an_audit_turned_off_starts_nothing_with_and_without_a_run_record(store, record):
    kept = finished(NOW - timedelta(days=400))
    if record:
        store.put_audit("t", "docs", kept)
    w = World(merged=999)
    got = one(store, facts("never"), w)
    assert got.act is None and w.started == [] and w.counted == []
    assert store.audit("t", "docs") == (kept if record else None)


def test_a_run_under_way_when_the_audit_is_turned_off_keeps_its_session(store):
    held = stage_audit.started("s-9", "c0ffee", NOW - timedelta(hours=1))
    store.put_audit("t", "docs", held)
    w = World()
    got = one(store, facts("never", sessions={"s-9": session("s-9")}), w)
    assert got.act is None and w.ended == [] and store.audit("t", "docs") == held


def test_a_lost_run_of_an_audit_turned_off_is_not_offered_again_and_its_record_holds_nobody(store):
    store.put_audit("t", "docs", stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)))
    w = World()
    got = one(store, facts("never"), w)  # s-9 has no record: ended, so lost
    assert (got.act.name, got.act.case) == ("drop", "lost") and got.made.made and w.started == []
    run = store.audit("t", "docs")
    assert run["holder"] is None and run["base"] == "beef" and run["started_at"] == stamp(NOW - timedelta(hours=1))
    assert run["ended"]["outcome"] == "lost" and "turned off" in run["ended"]["reason"]
    assert one(store, facts("never"), w).act is None


@pytest.mark.parametrize("word", ["queued", "running", "done"])
def test_a_measure_of_an_audit_turned_off_starts_no_session(store, word):
    store.put_audit("t", "docs", {**stage_audit.queued("beef", NOW, "then"), "measure": word})
    w = World()
    got = one(store, facts("never"), w)
    assert got.act.name == "drop" and w.started == []
    run = store.audit("t", "docs")
    assert "measure" not in run and run["ended"]["outcome"] == "lost"


def test_an_audit_set_going_again_counts_from_its_last_start(store):
    kept = finished(NOW - timedelta(days=3))
    store.put_audit("t", "docs", kept)
    w = World()
    assert one(store, facts("never"), w).act is None
    assert one(store, facts("5 days"), w).act is None, "three days of five since the start it kept"
    assert one(store, facts("2 days"), w).act.name == "start"
