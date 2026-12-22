"""The write of a built-in seat's job act (design §4.9d *How each one runs*, TD-2053)."""

from __future__ import annotations

import dataclasses
import subprocess
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from shiftlead import stage_job, stage_job_make, stage_start
from shiftlead.stage_acts import Holder
from shiftlead.stage_job import JobAct, JobReading
from shiftlead.stage_start import NoRoom, NotStarted
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.unit


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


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


class World:
    def __init__(self, holder: str | None = "s-1", refused: str | None = None, line: str | None = "line-1"):
        self.holder, self.refused, self.line_id = holder, refused, line
        self.started: list[tuple[dict, str | None]] = []
        self.claims: list[tuple[str, str]] = []
        self.lines: list[tuple[str, str]] = []
        self.closed: list[str] = []
        self.ended: list[str] = []
        self.end_fails = False

    def reach(self) -> stage_job_make.JobReach:
        def start(record, came, freed=False):
            self.started.append((dict(record), came))
            return self.holder

        def claim(holder, ref):
            self.claims.append((holder, ref))
            return self.refused

        def line(record, reason):
            self.lines.append((record["id"], reason))
            return self.line_id

        def end(holder):
            if self.end_fails:
                raise RuntimeError("no answer")
            self.ended.append(holder)

        return stage_job_make.JobReach(start, claim, line, self.closed.append, end)


GO = JobReading(may_start=True)
KEY = "board-1a2b3c4d"


def make(store, act, s, w, key=KEY, seat="board-answers", obj="1a2b3c4d"):
    return stage_job_make.make(store, key, act, s, w.reach(), seat=seat, obj=obj, team="t", opened_at="2026-11-24")


def put(store, **kw):
    record = {**stage_job.new_job("board-answers", "1a2b3c4d", "t", "2026-11-24"), **kw}
    store.put_job(record, "test")
    return record


def test_an_object_with_no_record_is_offered_its_record_written_with_its_holder_and_claim(store):
    w = World()
    got = make(store, JobAct("offer", "new"), GO, w)
    assert got.made and got.end is None
    r = store.job(KEY)
    assert (r["holder"], r["offers"], r["team"], r["entered_at"]) == ("s-1", 1, "t", "2026-11-24")
    assert w.claims == [("s-1", "board:1a2b3c4d")] and w.started[0][1] is None


def test_a_pull_requests_job_claims_its_pr_order(store):
    w = World()
    act = JobAct("offer", "new")
    assert make(store, act, GO, w, key="pr-42", seat="unheld-pull-requests", obj=42).made
    assert w.claims == [("s-1", "pr:42")] and store.job("pr-42")["object"] == "42"


def _push_from_another_clone(root: Path, to: Path) -> None:
    """A writer outside the home moves `shiftlead/state`: a file pushed to it by plain git from a second clone."""
    origin = subprocess.run(
        ["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True, check=True
    ).stdout.strip()
    subprocess.run(["git", "clone", "-q", "-b", "shiftlead/state", origin, str(to)], check=True)
    git(to, "config", "user.email", "t@example.com")
    git(to, "config", "user.name", "t")
    (to / "theirs.txt").write_text("theirs\n")
    git(to, "add", "theirs.txt")
    git(to, "commit", "-q", "-m", "theirs")
    git(to, "push", "-q", "origin", "HEAD:shiftlead/state")


def test_an_offer_whose_write_finds_the_branch_moved_names_its_session_to_end_as_moved(store, tmp_path):
    """§4.9c (TD-2586): another clone pushes while the claim is made, so the offer's leased write is refused. The
    session is named to end, the act is moved (no refusal), and nothing of it is written."""
    w = World()
    reach = w.reach()
    claim = reach.claim

    def racing(holder, ref):
        _push_from_another_clone(store.root, tmp_path / "other")
        return claim(holder, ref)

    got = stage_job_make.make(
        store, KEY, JobAct("offer", "new"), GO, replace(reach, claim=racing),
        seat="board-answers", obj="1a2b3c4d", team="t", opened_at="2026-11-24",
    )  # fmt: skip
    assert got.moved and not got.made and got.end == "s-1"
    assert store.job(KEY) is None


def test_no_session_started_writes_nothing(store):
    got = make(store, JobAct("offer", "new"), GO, World(holder=None))
    assert not got.made and store.job(KEY) is None


def test_a_start_held_back_by_a_node_names_the_nodes_reason(store):
    """TD-2582: a job's start the node's refusal holds back is refused with the node's words, which the note of a
    refusal that stands then names."""
    w = World()
    base = w.reach()

    def held(_record, _came, freed=False):
        raise NotStarted("built-in set c's board-answers cannot run sonnet on n: no login in its list offers sonnet")

    reach = dataclasses.replace(base, start=held)
    got = make(store, JobAct("offer", "new"), GO, type("W", (), {"reach": lambda _self: reach})())
    words = "built-in set c's board-answers cannot run sonnet on n: no login in its list offers sonnet"
    assert not got.made and store.job(KEY) is None and got.why == f"no session was started: {words}"


def test_a_refused_claim_writes_nothing_and_names_the_session_to_end(store):
    got = make(store, JobAct("offer", "new"), GO, World(refused="held by s-9"))
    assert not got.made and got.end == "s-1" and "held by s-9" in got.why and store.job(KEY) is None


def test_an_act_the_record_no_longer_chooses_is_refused(store):
    put(store, holder="s-0")
    w = World()
    assert make(store, JobAct("offer", "new"), GO, w).why == "the record moved since it was read" and not w.started


def test_a_closed_record_is_written_over_by_a_new_job(store):
    put(store, closed_at="2026-11-01T00:00:00Z", offers=2, history=[{"x": 1}])
    assert make(store, JobAct("offer", "new"), GO, World()).made
    r = store.job(KEY)
    assert (r["closed_at"], r["offers"], r["history"], r["holder"]) == (None, 1, [], "s-1")


def test_a_pull_requests_closed_record_written_over_keeps_the_new_kind(store):
    record = {**stage_job.new_job("unheld-pull-requests", 12, "t", "2026-11-01", kind="red"), "closed_at": "x"}
    store.put_job(record, "test")
    got = stage_job_make.make(
        store, "pr-12", JobAct("offer", "new"), GO, World().reach(), seat="unheld-pull-requests", obj=12, team="t",
        opened_at="2026-11-24", kind="sync", reason="conflicting",
    )  # fmt: skip
    assert got.made
    r = store.job("pr-12")
    assert (r["kind"], r["reason"], r["entered_at"], r["closed_at"]) == ("sync", "conflicting", "2026-11-24", None)


def test_a_lost_job_is_offered_again_once_and_the_lost_session_named_to_end(store):
    put(store, holder="s-0", offers=1)
    s = JobReading(may_start=True, holder=Holder(ended=True))
    act = stage_job.choose(store.job(KEY), s)
    assert act == JobAct("offer-again", "lost")
    w = World(holder="s-2")
    got = make(store, act, s, w)
    assert got.made and got.end is None and w.ended == ["s-0"]
    assert (store.job(KEY)["holder"], store.job(KEY)["offers"]) == ("s-2", 2)
    assert w.started[0][0]["holder"] is None


def test_a_stuck_job_is_offered_again_free_once_then_counted(store):
    """TD-2910: a job session whose start never took ends, and a fresh one holds the job with no offer spent; the
    `never-took` row the offer writes makes the next such start count."""
    put(store, holder="s-0", offers=2)
    stuck = Holder(never_took=True, at_composer=True, age=timedelta(minutes=10))
    s = JobReading(may_start=True, holder=stuck)
    act = stage_job.choose(store.job(KEY), s)
    assert act == JobAct("offer-again", "never-took", counted=False)
    w = World(holder="s-3")
    got = make(store, act, s, w)
    assert got.made and w.ended == ["s-0"]
    r = store.job(KEY)
    assert (r["holder"], r["offers"], r["history"][-1]["reason"]) == ("s-3", 2, "never-took")
    assert stage_job.choose(r, s) == JobAct("offer-again", "to-person")


def test_a_second_loss_goes_to_the_person_by_the_homes_line(store):
    put(store, holder="s-2", offers=2)
    s = JobReading(may_start=True, holder=Holder(ended=True))
    act = stage_job.choose(store.job(KEY), s)
    assert act == JobAct("offer-again", "to-person")
    w = World()
    got = make(store, act, s, w)
    assert got.made and got.end == "s-2" and not w.started
    r = store.job(KEY)
    assert (r["waits"], r["person_line"], r["holder"]) == ("person", "line-1", None)
    assert w.lines == [(KEY, stage_job_make.LOST_TWICE)]


def test_no_line_written_leaves_the_record_for_the_next_pass(store):
    put(store, holder="s-2", offers=2)
    s = JobReading(may_start=True, holder=Holder(ended=True))
    got = make(store, JobAct("offer-again", "to-person"), s, World(line=None))
    assert not got.made and store.job(KEY)["holder"] == "s-2"


def test_an_object_gone_closes_the_record_and_the_homes_line(store):
    put(store, waits="person", person_line="line-7")
    w = World()
    got = make(store, JobAct("reconcile", "object-gone"), JobReading(live=False), w)
    assert got.made and w.closed == ["line-7"] and store.job(KEY)["closed_at"]


def test_an_object_gone_under_a_holder_ends_it(store):
    put(store, holder="s-3")
    got = make(store, JobAct("reconcile", "object-gone"), JobReading(live=False), World())
    assert got.end == "s-3" and store.job(KEY)["holder"] is None


def test_a_board_answers_pull_request_closed_unmerged_goes_to_the_person(store):
    put(store, holder="s-3", pr=9)
    w = World()
    got = make(store, JobAct("reconcile", "pr-closed"), JobReading(own_pr="closed"), w)
    assert got.made and got.end == "s-3" and store.job(KEY)["waits"] == "person"
    assert w.lines == [(KEY, stage_job_make.PR_CLOSED)]


def test_the_persons_line_closed_clears_the_wait_and_the_counts(store):
    put(store, waits="person", person_line="line-1", offers=2, counts={"a": 1}, moves=3)
    got = make(store, JobAct("reconcile", "person-cleared"), JobReading(person_line="closed"), World())
    r = store.job(KEY)
    assert got.made and (r["waits"], r["person_line"], r["offers"], r["counts"], r["moves"]) == (None, None, 0, {}, 0)


def test_a_record_given_to_the_first_started_team_keeps_its_branch(store):
    put(store, team="old", branch="b", pr=9, offers=1)
    s = JobReading(team_started=False, first_started="new")
    assert make(store, JobAct("reconcile", "team-moved"), s, World()).made
    r = store.job(KEY)
    assert (r["team"], r["branch"], r["pr"], r["offers"]) == ("new", "b", 9, 0)


def test_a_stage_gone_starts_again_on_its_own_team_never_the_person(store):
    put(store, stage="build", flow="f", holder="s-4", offers=1)
    w = World()
    got = make(store, JobAct("reconcile", "stage-gone"), JobReading(stage_known=False), w)
    r = store.job(KEY)
    assert got.made and got.end == "s-4" and (r["team"], r["stage"], r["waits"]) == ("t", None, None)
    assert r["holder"] is None, "its holder ended first: the record offered afresh names none"
    assert not w.lines


def test_a_job_sent_back_by_a_move_is_told_that_moves_reason(store):
    back = {"from": "review", "to": "build", "outcome": "changes-wanted", "reason": "the test asserts nothing"}
    put(store, stage="build", flow="f", holder="s-0", offers=1, history=[back])
    s = JobReading(may_start=True, holder=Holder(ended=True))
    act = stage_job.choose(store.job(KEY), s)
    assert act == JobAct("offer-again", "lost")
    w = World(holder="s-2")
    assert make(store, act, s, w).made
    assert w.started[0][1] == "the test asserts nothing (`changes-wanted` at `review`)"


def test_a_silent_holder_is_ended_before_another_session_starts(store):
    put(store, holder="s-0", offers=1)
    s = JobReading(may_start=True, holder=Holder(lease_lapsed=True))
    act = stage_job.choose(store.job(KEY), s)
    assert act is not None and act.name == "offer-again"
    w = World()
    w.end_fails = True
    got = make(store, act, s, w)
    assert not got.made and not w.started and store.job(KEY)["holder"] == "s-0"


def test_offer_again_with_no_session_started_keeps_the_count_for_the_next_pass(store):
    put(store, holder="s-0", offers=1)
    s = JobReading(may_start=True, holder=Holder(ended=True))
    got = make(store, JobAct("offer-again", "lost"), s, World(holder=None))
    assert not got.made and got.end is None and store.job(KEY)["offers"] == 1


def test_a_start_that_raises_is_that_jobs_failure(store):
    w = World()

    def boom(_r, _c, freed=False):
        raise RuntimeError("tmux")

    reach = w.reach()
    reach = stage_job_make.JobReach(boom, reach.claim, reach.line, reach.close_line, reach.end)
    got = stage_job_make.make(
        store, KEY, JobAct("offer", "new"), GO, reach, seat="board-answers", obj="1a2b3c4d", team="t", opened_at="x"
    )
    assert not got.made and "tmux" in got.why and store.job(KEY) is None


@pytest.mark.parametrize("fails", ["claim", "record"])
def test_an_offer_that_fails_after_its_session_started_names_that_session_to_end(store, monkeypatch, fails):
    """TD-2166: a started session whose claim or record could not be written is named in `end`, never left running."""
    w = World()
    reach = w.reach()

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    if fails == "claim":
        reach = stage_job_make.JobReach(reach.start, boom, reach.line, reach.close_line, reach.end)
    else:
        monkeypatch.setattr(store, "put_job", boom)
    got = stage_job_make.make(
        store, KEY, JobAct("offer", "new"), GO, reach, seat="board-answers", obj="1a2b3c4d", team="t", opened_at="x"
    )
    assert len(w.started) == 1 and not got.made
    assert got.end == "s-1" and "the offer did not finish: disk full" in got.why


def test_an_object_gone_not_waiting_on_the_person_closes_no_line(store):
    put(store)
    w = World()
    assert make(store, JobAct("reconcile", "object-gone"), JobReading(live=False), w).made and w.closed == []


def test_a_review_offer_on_a_record_moved_back_to_the_jobs_stage_is_refused(store):
    put(store, stage="build")  # read at the review stage, moved back to the job's own stage under the lock
    w = World()
    got = make(store, JobAct("offer", "review"), JobReading(may_start=True, at_job_stage=False, job_stage="build"), w)
    assert not got.made and "moved" in got.why and w.started == []


def test_a_review_offer_on_a_record_still_at_its_review_stage_starts_that_session(store):
    put(store, stage="review")
    w = World()
    got = make(store, JobAct("offer", "review"), JobReading(may_start=True, at_job_stage=False, job_stage="build"), w)
    assert got.made and store.job(KEY)["holder"] == "s-1" and store.job(KEY)["stage"] == "review"


# -- the repo's lock is not held while a job's session is created (§4.9c act 5, TD-2587) -----------------------------


class Creating(World):
    """A world whose create runs `during()` from another thread, as another call would, and whose second look says
    `moved`."""

    def __init__(self, during, moved=None, **kw):
        super().__init__(**kw)
        self.during, self.moved, self.done, self.looked = during, moved, [], []

    def reach(self) -> stage_job_make.JobReach:
        import threading

        base = super().reach()

        def start(record, came, freed=False):
            t = threading.Thread(target=lambda: self.done.append(self.during()), daemon=True)
            t.start()
            t.join(20)
            assert not t.is_alive(), "the call made during the create waited on the repo's lock"
            return base.start(record, came)

        def look(record):
            self.looked.append(record["id"])
            return self.moved

        return replace(base, start=start, look=look)


def _end_another_job(store):
    with store.locked():
        store.put_job({**stage_job.new_job("board-answers", "9e9e9e9e", "t", "2026-11-24"), "holder": None}, "ended")
    return "ended"


def test_a_job_end_of_another_is_answered_while_a_jobs_session_is_created(store):
    w = Creating(lambda: _end_another_job(store))
    got = make(store, JobAct("offer", "new"), GO, w)
    assert w.done == ["ended"] and got.made and w.looked == [KEY]
    assert store.job(KEY)["holder"] == "s-1"


def test_a_job_record_that_moved_during_the_create_ends_the_new_session_and_writes_nothing(store):
    w = Creating(lambda: put(store, holder="other", offers=1))
    got = make(store, JobAct("offer", "new"), GO, w)
    assert not got.made and got.moved and got.end == "s-1" and "its record moved" in got.why
    assert store.job(KEY)["holder"] == "other"


@pytest.mark.parametrize(
    "why",
    ["team t's flow pick moved", "team t's copy of its flow moved", "team t's flow x moved", "team t is not started"],
)
def test_a_jobs_flow_or_stop_that_moved_during_the_create_ends_the_new_session(store, why):
    w = Creating(lambda: None, moved=why)
    got = make(store, JobAct("offer", "new"), GO, w)
    assert not got.made and got.moved and got.end == "s-1" and why in got.why
    assert store.job(KEY) is None


def test_a_jobs_offer_again_ends_the_old_holder_before_the_lock_is_let_go(store):
    put(store, holder="s-0", offers=1)
    s = JobReading(may_start=True, holder=Holder(lease_lapsed=True))
    act = stage_job.choose(store.job(KEY), s)
    held_at_end: list[bool] = []
    w = Creating(lambda: None, holder="s-2")
    reach = w.reach()

    def end(holder):
        import threading

        t = threading.Thread(target=lambda: held_at_end.append(not store._shared.lock.acquire(timeout=0.2)))
        t.start()
        t.join(5)
        w.ended.append(holder)

    got = stage_job_make.make(
        store, KEY, act, s, replace(reach, end=end), seat="board-answers", obj="1a2b3c4d", team="t", opened_at="x"
    )
    assert got.made and w.ended == ["s-0"] and held_at_end == [True]
    assert store.job(KEY)["holder"] == "s-2"


def test_a_job_end_by_the_old_holder_during_an_offer_agains_create_ends_the_new_session(store):
    put(store, holder="s-0", offers=1)
    s = JobReading(may_start=True, holder=Holder(lease_lapsed=True))
    act = stage_job.choose(store.job(KEY), s)
    w = Creating(lambda: put(store, holder=None, offers=1, waits="person"), holder="s-2")
    got = make(store, act, s, w)
    assert not got.made and got.moved and got.end == "s-2"
    assert store.job(KEY)["waits"] == "person"


def test_a_jobs_claim_refused_after_the_create_ends_the_new_session(store):
    got = make(store, JobAct("offer", "new"), GO, Creating(lambda: None, refused="claimed by another"))
    assert not got.made and got.end == "s-1" and store.job(KEY) is None


def _refusals() -> dict[str, object]:
    """Every way an offer's start can give nothing: what `start` or `claim` does in place of starting."""
    return {
        "room": NoRoom({"host": "kmaster", "why": "full"}),
        "not-started": NotStarted("every login is at its reserve"),
        "raises": RuntimeError("tmux"),
        "no-session": None,
        "claim": "over its line",
    }


@pytest.mark.parametrize("why", _refusals())
@pytest.mark.parametrize("state", ["closed", "exited", "idle"])
def test_a_holder_is_closed_once_while_every_start_is_refused(store, why, state):
    """TD-3546: the record names the old holder until a start is taken, so later passes find it `closed` and send it
    no close; the loss is counted once, by the offer that starts."""
    put(store, holder="s-0", offers=1)
    states, closes = {"s-0": state, "s-2": "idle"}, []

    def call(method, **kw):
        if method == "get":
            return {"state": states[kw["id"]]}
        closes.append(kw["id"])
        states[kw["id"]] = "closed"

    refused = _refusals()[why]
    taken = False

    def start(record, came, freed=False):
        if taken or why == "claim":
            return "s-2" if taken else "s-1"
        if isinstance(refused, Exception):
            raise refused
        return refused

    def claim(holder, ref):
        return None if taken else refused

    def end(holder):
        return stage_start.end(call, holder, "why", ask=True)

    reach = replace(World().reach(), start=start, claim=claim, end=end)
    s = JobReading(may_start=True, holder=Holder(ended=True))

    def run():
        act = stage_job.choose(store.job(KEY), s)
        return stage_job_make.make(
            store, KEY, act, s, reach, seat="board-answers", obj="1a2b3c4d", team="t", opened_at="x"
        )

    for _ in range(3):
        assert not run().made
    assert closes == ([] if state == "closed" else ["s-0"])
    assert (store.job(KEY)["holder"], store.job(KEY)["offers"]) == ("s-0", 1)
    taken = True
    assert run().made
    assert (store.job(KEY)["holder"], store.job(KEY)["offers"]) == ("s-2", 2)
    assert closes == ([] if state == "closed" else ["s-0"])
