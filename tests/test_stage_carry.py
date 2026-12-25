"""What an archived entry's closed pull request had filed is carried by a job (design §4.9c, TD-3979): the answer's
act over the real state branch against a fake forge, then the job's offer, words, ends and notice."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from test_stage_job_end import Fake, Store, flow
from test_stage_set_aside import Forge
from test_stagerecord import repo  # noqa: F401 — the scratch repo, its bare origin and the fake `gh`

from sessionorc import board
from shiftlead import (
    stage_job,
    stage_job_end,
    stage_job_make,
    stage_job_pass,
    stage_job_start,
    stage_job_tick,
    stage_make,
    stage_notices,
)
from shiftlead.stage_acts import Act, Reading
from shiftlead.stage_end import PullRequest, Refused
from shiftlead.stage_fetch import SessionsRead
from shiftlead.stage_job import JobReading
from shiftlead.stage_job_pass import JobFacts, reading_on
from shiftlead.stagerecord import StageStore, new_record

TID = "TD-190"
FILED = ("docs/ledger/TD-900.md", "docs/user_attention/2026-12-25-abcd1234.md")
CODE = ("src/x.py", *FILED, "docs/ledger/TD-190.md")
ANSWER = Act("answer")
NOW = datetime(2026, 12, 25, tzinfo=UTC)


@pytest.fixture
def world(repo, monkeypatch):  # noqa: F811
    """A record waiting on the person whose pull request #5 holds code and two filings, a forge, and the archives."""
    store = StageStore(repo)
    store.ensure_branch()
    forge = Forge(repo)
    forge.add(5, files=CODE)
    archived: list[str] = []
    monkeypatch.setattr(stage_make, "ForgeFacts", lambda _root: forge)
    monkeypatch.setattr(StageStore, "archive", lambda _self, tid, _why: archived.append(tid) or {"pr": 9})
    asked = {"nonce": "n1", "answers": {"Archive the entry": {"archive": True}}}
    rec = {**new_record(TID, "t", "build", team="crew"), "waits": "person", "pr": 5, "branch": "build-td-190-5"}
    store.put_entry({**rec, "asked": asked, "answers": asked["answers"]}, "waits")
    return type("W", (), {"store": store, "forge": forge, "archived": archived})()


def put(w: Any, **over: Any) -> None:
    w.store.put_entry({**w.store.entry(TID), **over}, "test")


def answer(w: Any, state: str | None = "open") -> Any:
    s = Reading(lifted="Archive the entry", lifted_for="n1", pr_state=state)
    return stage_make.make(w.store, TID, ANSWER, s, flow(), "paul")


def test_the_answer_closes_the_pull_request_writes_the_job_and_archives(world):
    assert answer(world).made
    assert [n for n, *_ in world.forge.closed] == [5] and world.archived == [TID]
    job = world.store.job("pr-5")
    assert (job["kind"], job["seat"], job["team"], job["entry"]) == ("carry", "unheld-pull-requests", "crew", TID)
    assert job["carries"] == [{"pr": 5, "head": "head5", "files": list(FILED)}]
    assert not job["closed_at"] and not job["pr"]


def test_a_pull_request_closed_by_hand_and_filings_on_set_aside_alone_are_carried(world):
    world.forge.prs[5]["state"] = "CLOSED"
    put(world, set_aside=[{"pr": 3, "head": "head3", "at": "x", "filed": ["docs/ledger/TD-901.md"]}])
    assert answer(world, "closed").made and not world.forge.closed
    assert [x["pr"] for x in world.store.job("pr-5")["carries"]] == [5, 3]
    put(world, pr=None, branch=None)
    assert answer(world, None).made
    assert world.store.job("pr-3")["carries"] == [{"pr": 3, "head": "head3", "files": ["docs/ledger/TD-901.md"]}]


def test_a_merged_pull_request_carried_what_was_set_aside(world):
    world.forge.prs[5]["state"] = "MERGED"
    put(
        world,
        asked={"nonce": "n1", "after_merge": True},
        set_aside=[{"pr": 3, "head": "head3", "at": "x", "filed": ["docs/ledger/TD-901.md"]}],
    )
    assert answer(world, "merged").made and world.archived == [TID]
    assert world.store.jobs() == {}


@pytest.mark.parametrize("files", [("src/x.py",), ("docs/ledger/TD-190.md",), ("docs/ledger/archive/TD-190.md",)])
def test_nothing_filed_starts_no_job(world, files):
    world.forge.prs[5]["files"] = list(files)
    assert answer(world).made and world.archived == [TID] and world.store.jobs() == {}


def test_unread_files_archive_nothing_and_the_next_pass_does_both(world):
    world.forge.files_fail = True
    got = answer(world)
    assert not got.made and "could not be read" in got.why
    assert world.archived == [] and world.store.jobs() == {}
    world.forge.files_fail = False
    assert answer(world, "closed").made and world.archived == [TID] and world.store.job("pr-5")


def test_crashes_and_a_refused_archive_leave_one_job_and_one_close(world, monkeypatch):
    def refuse(*_a):
        raise board.Refused("no")

    monkeypatch.setattr(StageStore, "archive", refuse)
    assert not answer(world).made
    first = world.store.job("pr-5")
    assert not answer(world, "closed").made and world.store.job("pr-5") == first
    world.store.put_job(stage_job.closed(first), "done")
    closed = world.store.job("pr-5")
    monkeypatch.setattr(StageStore, "archive", lambda _self, tid, _why: world.archived.append(tid) or {})
    assert answer(world, "closed").made
    assert world.store.job("pr-5") == closed and [n for n, *_ in world.forge.closed] == [5]


def test_an_open_job_of_another_kind_waits_and_a_closed_one_is_written_over(world):
    other = stage_job.new_job("unheld-pull-requests", 5, "crew", "x", kind="red")
    world.store.put_job(other, "red")
    got = answer(world)
    assert not got.made and "has not closed" in got.why and world.archived == []
    world.store.put_job(stage_job.closed(other), "closed")
    assert answer(world, "closed").made and world.store.job("pr-5")["kind"] == "carry"


# -- the job ---------------------------------------------------------------------------------------------------------


def carry(**over: Any) -> dict[str, Any]:
    rows = [{"pr": 5, "head": "h" * 40, "files": list(FILED)}]
    return {**stage_job.carry_job(rows, "crew", TID, "2026-12-25T00:00:00Z"), **over}


def facts(rows: tuple[dict[str, Any], ...] = (), **over: Any) -> JobFacts:
    live = stage_job_pass.live_keys([], rows, {"pr-5": over.pop("record", carry())})
    return JobFacts(now=NOW, live=live, rows=rows, started=("crew",), docs={"crew": flow()}, may_start=True, **over)


def test_the_job_is_offered_with_its_object_closed_and_waits_for_a_started_team():
    s = reading_on(carry(), "pr-5", facts(({"number": 5, "state": "closed"},)), seat_busy=False)
    assert s.live and stage_job.choose(carry(), s) == stage_job.JobAct("offer")
    nobody = replace(s, may_start=False, team_started=False, first_started=None)
    assert stage_job.choose(carry(), nobody) is None


def test_its_own_merged_pull_request_closes_it_and_its_own_closed_one_goes_to_the_person():
    own = carry(pr=7, branch="carry-pr-5", stage="review", holder="s1")
    merged = reading_on(own, "pr-5", facts(({"number": 7, "state": "merged"},), record=own), seat_busy=False)
    assert stage_job.choose(own, merged) == stage_job.JobAct("reconcile", "object-gone")
    shut = facts(({"number": 7, "state": "closed"},), record=own)
    held = {**own, "holder": None}
    s = reading_on(held, "pr-5", shut, seat_busy=False)
    assert stage_job.choose(held, s) == stage_job.JobAct("reconcile", "pr-closed")
    assert stage_job.open_pr(held, s) is None
    live = JobReading(own_pr="closed", holder=stage_job.Holder())
    assert stage_job.choose(own, live) is None  # its live session may have closed it: its end is waited for
    ended = replace(live, holder=stage_job.Holder(ended=True))
    assert stage_job.choose(own, ended) == stage_job.JobAct("reconcile", "pr-closed")


def test_the_person_gets_a_notice_and_offer_it_again_lets_go_of_the_closed_pull_request():
    record = stage_job.to_person(carry(pr=7, branch="carry-pr-5"), stage_job_make.CARRY_PR_CLOSED)
    rows = [{"number": 5, "state": "closed"}, {"number": 7, "state": "closed", "url": "u7"}]
    (notice,) = stage_notices.notices({"pr-5": record}, {}, rows=rows, orders=[], docs={})
    assert (notice["pr"], notice["object"]) == (7, "pr:5")
    merged = [{"number": 7, "state": "merged"}]
    assert stage_notices.notices({"pr-5": record}, {}, rows=merged, orders=[], docs={}) == []
    store = Store(record)
    store.job = lambda _key: dict(store.record)
    stage_notices.offer_again(store, "pr-5", lambda n: {"state": "closed"})
    assert store.record["pr"] is None and store.record["branch"] is None and store.record["waits"] is None
    told = stage_job_start.told(store.record, team="crew", adds_review=False)
    assert "open its one pull request" in told


def test_its_session_and_its_reviewer_are_told_the_rows():
    brief = stage_job_start.brief_of("unheld-pull-requests", "carry", carry())
    assert TID in brief and "#5, head `" + "h" * 40 in brief and FILED[0] in brief and "carry-pr-5" in brief
    assert "Work on the pull request you were given" not in brief and "{" not in brief
    told = stage_job_start.told(carry(), team="crew", adds_review=False)
    assert "`closed-unmerged`" in told and "work on its own branch" not in told and "ledger or the board" in told
    back = stage_job_start.told(carry(pr=7, branch="carry-pr-5"), team="crew", adds_review=False, came="fix it")
    assert "branch `carry-pr-5` and pull request #7" in back and "fix it" in back
    review = stage_job_start.review_words(carry())
    assert "#5, head" in review and FILED[1] in review and "is a finding" in review


class Pulls(Fake):
    """`ao stage end`'s facts of a carry job: each pull request's state, the job's own #7's files."""

    def __init__(self, states: dict[int, str], files: tuple[str, ...] = FILED, on: str | None = "carry-pr-5") -> None:
        own = PullRequest(7, "b" * 40, "carry-pr-5", states.get(7, "OPEN"), False, True, files)
        super().__init__(own, on=on)
        self.states, self.files = states, files

    def pull_request(self, branch: str | None, number: int | None) -> PullRequest | None:
        if number is None:
            return self.pr if self.states.get(7) == "OPEN" else None
        return replace(self.pr, number=number, state=self.states[number])

    def files_of(self, _number: int) -> list[str]:
        return list(self.files)


def end(record: dict[str, Any], outcome: str, pulls: Pulls, reason: str = "r") -> tuple[Store, dict[str, Any]]:
    store = Store({**record, "holder": "me"})
    paths = ["docs/ledger", "docs/user_attention"]
    got = stage_job_end.end_job(store, "pr:5", "me", outcome, reason, flow(), pulls, filing=paths)
    return store, got


def test_work_pushed_takes_a_pull_request_of_its_own_holding_filings_alone():
    store, got = end(carry(), "work-pushed", Pulls({7: "OPEN"}))
    assert got["went"] == "review" and store.record["pr"] == 7
    with pytest.raises(Refused, match=r"changes `src/x.py`"):
        end(carry(), "work-pushed", Pulls({7: "OPEN"}, files=(*FILED, "src/x.py")))


def test_closed_unmerged_needs_every_pull_request_closed_its_own_included():
    store, _ = end(carry(), "closed-unmerged", Pulls({5: "CLOSED"}))
    assert store.record["closed_at"]
    store, _ = end(carry(pr=7), "closed-unmerged", Pulls({5: "CLOSED", 7: "CLOSED"}))
    assert store.record["closed_at"]
    for record, states in ((carry(pr=7), {5: "CLOSED", 7: "OPEN"}), (carry(), {5: "CLOSED", 7: "OPEN"})):
        with pytest.raises(Refused, match="#7 is still open"):
            end(record, "closed-unmerged", Pulls(states))
    # one opened on the branch it was told to name is found from any worktree branch
    with pytest.raises(Refused, match="#7 is still open"):
        end(carry(), "closed-unmerged", Pulls({5: "CLOSED", 7: "OPEN"}, on=None))


def test_the_trigger_never_takes_the_jobs_own_pull_request():
    order = {"pr": 7, "pr_order": True, "red_since": "x"}
    assert stage_job.pr_objects([order], {}, {"pr-5": carry(pr=7)}) == {}


def test_from_the_answer_to_the_merge_through_the_seats_pass(world):
    assert answer(world).made
    started: list[str] = []
    reach = stage_job_make.JobReach(
        lambda record, _came, freed=False: started.append(record["id"]) or f"s{len(started)}",
        lambda _h, _r: None,
        lambda _h: None,
    )

    def run(rows: list[dict[str, Any]], teams: tuple[str, ...]) -> None:
        stage_job_tick.run(
            world.store, reach, now=NOW, orders=[], pr_orders=[], boards={}, rows=rows, entries=[],
            sessions=SessionsRead({}, frozenset(), frozenset()), checkouts={}, local="h", started=teams,
            docs={t: flow() for t in teams}, may_start=bool(teams),
        )  # fmt: skip

    closed = {"number": 5, "state": "closed"}
    run([closed], ())
    assert started == [] and not world.store.job("pr-5")["closed_at"]
    run([closed], ("crew",))
    assert started == ["pr-5"] and world.store.job("pr-5")["holder"] == "s1"
    paths = ["docs/ledger", "docs/user_attention"]
    pulls = Pulls({7: "OPEN"})
    stage_job_end.end_job(world.store, "pr:5", "s1", "work-pushed", "", flow(), pulls, filing=paths)
    job = world.store.job("pr-5")
    assert (job["pr"], job["stage"]) == (7, "review")
    waits = stage_job_tick.pr_waits(
        {}, {"pr-5": job}, {}, facts(({"number": 7, "state": "open"},), record=job), local="h",
        cannot=lambda: None, team_cannot=lambda _t: None,
    )  # fmt: skip
    assert waits["7"]["by"] == "job" and "5" not in waits
    run([closed, {"number": 7, "state": "merged"}], ("crew",))
    assert world.store.job("pr-5")["closed_at"]
