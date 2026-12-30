"""Several homes on one repo (design §4.4c *The homes' files*, *A team belongs to one home*, TD-3956): two homes, each
with its own id, checkout and `host` record state, on one bare origin."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_stage_job_pass import FLOW, facts
from test_stagerecord import _clone, repo  # noqa: F401 — the fixture

from shiftlead import (
    flow_save,
    homes,
    stage_end,
    stage_job,
    stage_job_make,
    stage_job_pass,
    stage_tick,
    stagerecord,
    teams,
)
from shiftlead.stagerecord import StageStore, StateError, StateMoved, new_record

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


@dataclass
class Home:
    """One home: its checkout, its identity, and what its `host` record keeps."""

    root: Path
    me: homes.Me
    state: dict = field(default_factory=dict)
    marks: dict = field(default_factory=dict)
    set_up: list = field(default_factory=list)
    saved: list = field(default_factory=list)

    @property
    def store(self) -> StageStore:
        return StageStore(self.root)

    def save(self) -> None:
        self.saved.append(copy.deepcopy(self.state))

    def step(self, at: datetime = NOW, first: bool = False) -> homes.StepResult:
        got = homes.step(
            self.store,
            self.me,
            self.state,
            self.save,
            repo="repo",
            marks=self.marks,
            set_up=self.set_up,
            now=at,
            first=first,
        )
        for team in got.stop:  # as the host agent applies a stop
            self.marks[team] = {"stopped": {"at": "x", "by": "taken"}}
        if got.owed:  # and says so, once it has ended the sessions and told the person
            homes.done(self.state, self.save, at=got.owed["at"], ended=got.end, told=[f for f, _ in got.notes])
        return got

    def start(self, team: str, at: datetime = NOW, *, person: bool = True) -> str | None:
        refused = homes.start(
            self.store,
            self.me,
            self.state,
            self.save,
            team=team,
            repo="repo",
            marks=self.marks,
            person=person,
            now=at,
        )
        if refused is None:
            self.marks[team] = {"started": {"since": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "by": "person"}}
            if team not in self.set_up:
                self.set_up.append(team)
        return refused

    def file(self) -> dict | None:
        return homes.read(self.store).files.get(self.me.id)


@pytest.fixture
def two(repo, tmp_path) -> tuple[Home, Home]:  # noqa: F811
    a = Home(repo, homes.Me("aaaaaaaa", "alpha", "paul"))
    b = Home(_clone(repo, tmp_path / "b"), homes.Me("bbbbbbbb", "beta", "paul"))
    a.store.ensure_branch()
    return a, b


def _job(team: str, key: str = "pr-7", **more) -> dict:
    return {"id": key, "team": team, "seat": "unheld-pull-requests", "object": "7", "offers": 1, **more}


def test_the_id_is_worked_out_from_the_machine_and_the_directory_and_never_the_machines(tmp_path):
    one = homes.worked_out_id("m-1", tmp_path)
    assert len(one) == 8 and "m-1" not in one
    assert one == homes.worked_out_id("m-1", tmp_path)
    assert one != homes.worked_out_id("m-2", tmp_path) and one != homes.worked_out_id("m-1", tmp_path / "moved")
    rec = {"id": "12345678"}
    assert homes.home_id(rec, tmp_path) == "12345678"


def test_a_home_with_nothing_to_list_writes_nothing_and_a_start_lists_its_team(two):
    a, b = two
    b.step()
    assert b.file() is None
    assert a.start("ao") is None
    doc = a.file()
    assert doc["teams"] == {"ao": {"started": "2026-12-26T12:00:00Z"}} and doc["login"] == "paul"
    assert doc["format"] == 1 and doc["claims"] == {} and doc["mark"] == a.state["mark"]


def test_an_account_is_left_out_while_unread_and_written_when_it_changes(two):
    a, _ = two
    a.me = homes.Me(a.me.id, a.me.name, None)
    a.start("ao")
    assert "login" not in a.file()
    a.me = homes.Me(a.me.id, a.me.name, "paul")
    a.step()
    assert a.file()["login"] == "paul"


def test_another_account_is_read_only_where_both_are_and_differ(two):
    assert not homes.another_account({"login": "Paul"}, {"login": "paul"})
    assert not homes.another_account({}, {"login": "paul"})
    assert homes.another_account({"login": "paul"}, {"login": "heather"})


def test_the_step_writes_on_a_change_at_its_first_run_and_hourly(two):
    a, _ = two
    a.start("ao")
    mark = a.file()["mark"]
    a.step(NOW + timedelta(minutes=5))
    assert a.file()["mark"] == mark, "nothing changed: no write"
    a.step(NOW + timedelta(minutes=6), first=True)
    assert a.file()["mark"] != mark, "the first run after a start writes"
    mark = a.file()["mark"]
    a.step(NOW + timedelta(hours=2))
    assert a.file()["mark"] != mark, "and hourly"


def test_of_two_starts_of_one_name_one_wins_and_a_second_home_starts_another(two):
    a, b = two
    assert a.start("ao") is None
    assert b.start("ao") == "repo already has a team ao, on alpha: make this one under another name"
    assert b.start("other") is None and b.file()["teams"].keys() == {"other"}
    assert homes.read(a.store).shared["home"] == a.me.id, "the second home's Start leaves the first one named"


def test_a_start_on_another_account_is_refused_and_starts_nothing(two):
    a, b = two
    a.start("ao")
    b.me = homes.Me(b.me.id, b.me.name, "heather")
    assert b.start("other") == (
        "repo is worked from alpha as paul, and this machine is signed in to the code host as heather: sign both in to "
        "one account"
    )
    assert b.file() is None and "other" not in b.marks
    b.me = homes.Me(b.me.id, b.me.name, None)
    assert b.start("other") is None, "an account not read refuses nothing"


def test_a_team_found_started_that_another_lists_is_stopped_and_told_once(two):
    a, b = two
    a.start("ao")
    b.set_up, b.marks = ["ao", "other"], {"ao": {"started": {"since": "y", "by": "person"}}}
    got = b.step()
    assert got.stop == ["ao"] and b.file() is None
    assert [fold for fold, _ in got.notes] == ["homes-listed:repo:alpha"]
    assert "so this home has stopped them" in got.notes[0][1]
    again = b.step()
    assert not again.stop and not again.notes


def test_a_home_that_ran_its_team_before_the_build_lists_it_and_keeps_its_flows_copy(two):
    a, _ = two
    a.store.put_flow("ao", "name: build\n")
    a.set_up, a.marks = ["ao"], {"ao": {"stopped": {"at": "2026-12-01T00:00:00Z", "by": "person"}}}
    a.step()
    assert a.file()["teams"] == {"ao": {"stopped": "2026-12-01T00:00:00Z"}}
    assert a.store.flow("ao") == "name: build\n"


def test_a_start_that_first_lists_a_team_drops_a_copy_no_home_listed(two):
    a, _ = two
    a.store.put_flow("ao", "name: old\n")
    a.start("ao")
    assert a.store.flow("ao") is None


def test_an_unreadable_settings_file_takes_no_team_off_the_list(two):
    a, _ = two
    a.start("ao")
    a.set_up = None
    a.marks = {}
    a.step(NOW + timedelta(hours=2))
    assert "ao" in a.file()["teams"]


def test_work_no_home_lists_refuses_a_start_but_a_copy_or_a_closed_record_does_not(two):
    a, _ = two
    a.store.put_flow("gone", "name: build\n")
    a.store.put_entry(new_record("TD-190", "build", "build", team="gone") | {"closed_at": "2026-01-01T00:00:00Z"}, "t")
    assert a.start("gone") is None
    a.store.put_entry(new_record("TD-191", "build", "build", team="lost"), "t")
    assert "from a home that has not said it is there" in a.start("lost")


def test_whose_a_team_is(two):
    a, b = two
    now = NOW
    branch = homes.read(a.store)
    assert homes.whose("ao", a.me.id, branch, now).kind == homes.MINE, "a home alone reads every team as its own"
    a.start("ao")
    branch = homes.read(b.store)
    assert homes.whose("ao", a.me.id, branch, now).kind == homes.MINE
    assert homes.whose("ao", b.me.id, branch, now) == homes.Whose(homes.OTHER, "alpha")
    assert homes.whose("zzz", b.me.id, branch, now).kind == homes.NOBODY
    elsewhere = homes.not_mine(b.me.id, branch, now)
    assert elsewhere("ao") and elsewhere("zzz") and not elsewhere(None) and not elsewhere("")


def test_a_higher_format_holds_the_passes_and_the_starts(two):
    a, b = two
    a.start("ao")
    a.store.write({f"homes/{a.me.id}.json": json.dumps({**a.file(), "format": 2}) + "\n"}, "newer")
    got = b.step()
    assert got.held == "alpha runs a newer ShiftLead on repo: promote this one"
    assert b.start("other") == got.held


def test_a_foreign_mark_waits_ten_minutes_then_goes_on(two):
    a, _ = two
    a.start("ao")
    a.state = {}  # the home's state was reset: it finds its own file, with a mark it does not know
    got = a.step(NOW + timedelta(minutes=1))
    assert got.held == homes.WAIT_WORDS and not got.stop
    assert a.start("ao", NOW + timedelta(minutes=2)) == homes.WAIT_WORDS
    wrote = a.file()["mark"]
    assert a.step(NOW + timedelta(minutes=5)).held == homes.WAIT_WORDS and a.file()["mark"] == wrote, "once only"
    got = a.step(NOW + timedelta(minutes=12))
    assert got.held is None and not got.notes and "ao" in a.file()["teams"]


def test_a_push_that_landed_though_its_answer_was_lost_is_no_foreign_mark(two):
    a, _ = two
    a.start("ao")
    a.state["writing"], a.state["mark"] = a.file()["mark"], "an older one"
    assert a.step(NOW + timedelta(minutes=1)).held is None


def test_two_homes_of_one_id_one_stands_aside_and_new_id_ends_it(two):
    a, b = two
    a.start("ao")
    copied = Home(b.root, a.me, state=copy.deepcopy(a.state), marks=copy.deepcopy(a.marks), set_up=["ao"])
    a.step(NOW + timedelta(minutes=1), first=True)  # the original writes: the copy reads a mark it does not know
    assert copied.step(NOW + timedelta(minutes=2)).held == homes.WAIT_WORDS
    a.step(NOW + timedelta(minutes=3))  # the original reads the copy's mark and waits, writing its own once
    stood = copied.step(NOW + timedelta(minutes=4))
    assert stood.held == homes.aside_words("repo") and stood.stop == ["ao"] and stood.end == ["ao"]
    assert [fold for fold, _ in stood.notes] == ["homes-aside:repo"]
    before = a.file()["mark"]
    assert copied.step(NOW + timedelta(days=2)).held == homes.aside_words("repo"), "silence ends nothing"
    assert a.file()["mark"] == before, "and it writes nothing more"
    assert a.step(NOW + timedelta(minutes=14)).held is None, "the other goes on"
    rec = {"repos": {"repo": copied.state}}
    hid = homes.new_id(rec, lambda: None)
    assert rec == {"id": hid} and hid != a.me.id


def test_a_home_that_stands_aside_starts_its_ten_minutes_at_a_start(two):
    a, _ = two
    a.start("ao")
    a.state["aside"] = {"since": "2026-12-26T12:00:00Z"}
    a.state["mark"] = "not the file's"
    assert a.step(NOW + timedelta(minutes=1)).held == homes.aside_words("repo")
    assert homes.start_refusal(a.store, a.me, a.state, team="ao", repo="repo", now=NOW) is None, "Start is enabled"
    assert a.start("ao", NOW + timedelta(minutes=2)) == homes.WAIT_WORDS
    assert homes.start_refusal(a.store, a.me, a.state, team="ao", repo="repo", now=NOW) == homes.WAIT_WORDS
    assert a.step(NOW + timedelta(minutes=5)).held == homes.aside_words("repo"), "not cut short"
    assert a.step(NOW + timedelta(minutes=13)).held is None, "ten minutes passed clean"
    assert a.start("ao", NOW + timedelta(minutes=14)) is None


def _apart(monkeypatch) -> None:
    """Give each checkout a held tip of its own, as two machines have: in one process every store of an origin shares
    one."""
    kept: dict[str, stagerecord._Shared] = {}
    monkeypatch.setattr(stagerecord, "_shared", lambda root: kept.setdefault(str(root), stagerecord._Shared()))


def test_a_start_asks_origin_before_it_reads(two, monkeypatch):
    a, b = two
    _apart(monkeypatch)
    a.start("ao")
    assert "already has a team ao" in b.start("ao")  # b now holds a reading, good for two minutes
    homes.delete_team(a.store, a.me, a.state, a.save, team="ao", now=NOW)
    assert b.start("ao") is None, "the other home's Delete is seen"


def test_a_take_over_asks_origin_before_it_reads(two, monkeypatch):
    a, b = two
    _apart(monkeypatch)
    a.start("x")
    b.step()
    a.start("y")
    got = homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=["ao", "x"], now=NOW)
    assert got["teams"] == ["x", "y"], "the other home's new team is seen"


def test_delete_frees_the_name_and_lets_go_of_open_jobs(two):
    a, b = two
    a.start("ao")
    a.store.put_flow("ao", "name: build\n")
    a.store.put_job(_job("ao", waits="merging", holder="x", pr=7), "open")
    a.store.put_job(_job("ao", key="pr-8", waits="person"), "asked")
    homes.delete_team(a.store, a.me, a.state, a.save, team="ao", now=NOW)
    jobs = a.store.jobs()
    assert jobs["pr-7"]["team"] is None and jobs["pr-7"]["waits"] is None and jobs["pr-7"]["pr"] == 7
    assert "holder" not in jobs["pr-7"] and jobs["pr-8"]["waits"] == "person"
    # named for the shared work, the home keeps its file though it lists no team (§4.4c *Work that belongs to no team*)
    assert a.store.flow("ao") is None and a.file()["teams"] == {}
    assert b.start("ao") is None


@pytest.mark.parametrize("team", ["ao", "db"], ids=["remade", "another"])
@pytest.mark.parametrize(
    "stood",
    [
        {"stage": "build"},
        {"stage": "review"},
        {"stage": "review", "waits": "merging", "merging": {"head": "abc", "stage": "review"}},
        {"stage": "review", "waits": "person", "person_reason": "silent", "person_since": "2026-11-24T00:00:00Z"},
    ],
    ids=["build", "review", "merging", "person"],
)
def test_a_job_a_delete_let_go_goes_on_under_a_started_team(two, stood, team):
    a, _b = two
    a.start("ao")
    record = stage_job.new_job("unheld-pull-requests", 7, "ao", "2026-11-24", kind="red")
    a.store.put_job({**record, "branch": "job-7", "pr": 7, "flow": "build", "counts": {"review": 2}, **stood}, "open")
    homes.delete_team(a.store, a.me, a.state, a.save, team="ao", now=NOW)
    assert a.start(team) is None
    started: list[str] = []

    def start(rec, _came, freed=False):
        started.append(rec["team"])
        return "s-1"

    reach = stage_job_make.JobReach(start, lambda _h, _ref: None, lambda _h: None)
    f = facts(live={"pr-7"}, started=(team,), docs={team: FLOW}, rows=({"number": 7, "state": "open"},))
    objects = {"pr-7": stage_job.PrObject("2026-11-24", "red")}

    def run() -> None:
        stage_job_pass.seat_pass(a.store, "unheld-pull-requests", objects, f, reach)

    if stood.get("waits") == "person":
        run()
        assert not started and a.store.job("pr-7")["waits"] == "person", "the person's until they press"
        a.store.put_job(stage_job.cleared(a.store.job("pr-7")), "offered again")
    run()
    run()
    job = a.store.job("pr-7")
    assert started == [team] and job["team"] == team and job["holder"] == "s-1"
    assert job["branch"] == "job-7" and job["pr"] == 7 and job["stage"] is None and not job["merging"]


def test_delete_of_a_name_another_lists_leaves_the_branch_alone(two):
    a, b = two
    a.start("ao")
    a.store.put_flow("ao", "name: build\n")
    homes.delete_team(b.store, b.me, b.state, b.save, team="ao", now=NOW)
    assert a.store.flow("ao") == "name: build\n" and "ao" in a.file()["teams"]


def test_take_over_moves_the_others_teams_to_their_namesakes_and_the_other_stops(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "build", "build", team="ao") | {"holder": "w", "offers": 2, "pr": 4}, "t")
    b.set_up = []
    got = homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=[], now=NOW)
    assert got["refused"] == "start a team on repo here first, or make one named ao, as alpha's is"
    got = homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=["ao"], now=NOW)
    assert got["teams"] == ["ao"] and got["entries"] == 1
    record = b.store.entry("TD-190")
    assert not record.get("holder") and record["offers"] == 0 and record["pr"] == 4
    assert record["history"][-1]["reason"] == "taken over from alpha" and record["history"][-1]["by"] == "home"
    assert "ao" in b.file()["teams"] and a.file()["taken"]["by"] == "bbbbbbbb" and "teams" not in a.file()
    a.set_up = ["ao"]
    stop = a.step(NOW + timedelta(minutes=1))
    assert stop.stop == ["ao"] and stop.end == ["ao"] and "taken over by beta" in stop.notes[0][1]
    assert [fold for fold, _ in stop.notes] == ["homes-taken:repo"], "told once, not again that another lists it"
    assert a.file() is None, "its next write takes `taken` off"
    assert not a.step(NOW + timedelta(minutes=2)).notes, "told once"
    assert a.start("ao").startswith("repo already has a team ao")


def test_take_over_unlisted_ends_a_job_an_older_delete_left(two):
    a, _ = two
    a.store.put_job(_job("gone", holder="x"), "old")
    assert "from a home that has not said it is there" in a.start("gone")
    got = homes.take_over(a.store, a.me, a.state, a.save, name="unlisted", repo="repo", set_up=["gone"], now=NOW)
    assert got["jobs"] == 1 and a.store.job("pr-7")["offers"] == 0
    assert a.start("gone") is None


def test_the_view_names_each_home_and_the_records_nobody_lists(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "build", "build", team="ao"), "t")
    a.store.put_entry(new_record("TD-191", "build", "build", team="ghost"), "t")
    got = homes.view(b.store, b.me, b.state, repo="repo", set_up=[], now=NOW)
    assert [h["name"] for h in got["homes"]] == ["beta", "alpha"]
    assert got["homes"][1]["teams"] == {"ao": "started"} and got["homes"][1]["entries"] == 1
    assert got["unlisted"] == ["ghost"]


def test_the_view_of_a_home_alone_names_the_team_an_old_delete_left_a_job_under(two):
    a, _b = two
    a.store.put_job(_job("ghost"), "t")
    assert "has not said it is there" in a.start("ghost")
    got = homes.view(a.store, a.me, a.state, repo="repo", set_up=[], now=NOW)
    assert got["unlisted"] == ["ghost"], "the name `--take-over unlisted` is for"


def test_the_pull_request_an_open_record_carries_named_or_not_yet():
    def row(n: int, branch: str, **more) -> dict:
        return {
            "number": n,
            "branch": branch,
            "state": "open",
            "head": "h",
            "filing": False,
            "filing_head": "h",
            **more,
        }

    rows = [row(1, "td-190"), row(2, "td-191"), row(3, "td-192"), row(4, "td-193")]
    records = [
        {"id": "TD-190"},
        {"id": "TD-191", "pr": 99},
        {"id": "TD-192", "asked": {"adopted": True}},
        {"id": "TD-193", "set_aside": [{"pr": 4}]},
        {"id": "TD-190", "closed_at": "x"},
    ]
    assert stage_job.carried_prs(records, rows) == {1, 99}


def test_the_jobs_and_the_rule_13_readings_leave_another_homes_records_alone(two):
    from shiftlead import stage_job_pass, stage_job_tick

    a, b = two
    a.start("ao")
    job = _job("ao", key="board-1234abcd", seat="board-answers", holder="w")
    elsewhere = homes.not_mine(b.me.id, homes.read(b.store), NOW)
    f = stage_job_pass.JobFacts(now=NOW, live=(), started=("mine",))
    a.store.put_job(job, "t")
    steps = stage_job_pass.seat_pass(b.store, "board-answers", {}, f, None, elsewhere)
    assert steps == ()
    got = stage_job_tick.board_waits(
        {"board-1234abcd": job},
        [{"id": "board:1234abcd"}],
        f,
        local="h",
        cannot=lambda: None,
        elsewhere=homes.record_elsewhere(b.me.id, homes.read(b.store), NOW),
    )
    assert got == {"1234abcd": {"why": "elsewhere"}}
    a.store.put_job(job, "again")
    unteamed = stage_tick.unteamed_waits(
        b.root, [{"id": "board:1234abcd"}], local="h", now=NOW, branch_of_homes=homes.read(b.store), home=b.me.id
    )
    assert unteamed == {"1234abcd": {"why": "elsewhere"}}


def _open_pr(number: int, branch: str) -> dict:
    return {"number": number, "branch": branch, "state": "open", "head": "h", "filing": False, "filing_head": "h"}


@pytest.mark.parametrize("kind", [None, stage_job.CARRY])
def test_rule_13_reads_another_homes_job_on_a_pull_request_as_elsewhere(two, kind):
    """A job of the seat for pull requests nobody holds is made with `pr` null and names its pull request as its
    object."""
    a, b = two
    a.start("ao")
    a.store.put_job(_job("ao", key="pr-8", object="8", pr=None, holder="w", **({"kind": kind} if kind else {})), "t")
    prs = {"open": [_open_pr(8, "x")], "recent": []}
    got = stage_tick.unteamed_pr_waits(
        b.root, prs, [], local="h", now=NOW, branch_of_homes=homes.read(b.store), home=b.me.id
    )
    assert got == {"8": {"why": "elsewhere"}}


@pytest.mark.parametrize("holder", ["w", None])
def test_rule_13_reads_another_homes_audit_as_elsewhere(two, holder):
    from shiftlead import stage_audit, stage_job_pass, stage_job_tick

    a, b = two
    a.start("ao")
    run = {"started_at": "2026-12-26T11:00:00Z", "holder": holder, "filing": 3, stage_audit.FILING_MERGE: {}}
    run[stage_audit.FILING_MERGE] = {"since": "2026-12-26T11:30:00Z"}
    fix = stage_audit.fix_branch("ao", "docs", run["started_at"])
    f = stage_job_pass.JobFacts(now=NOW, live=(), rows=[_open_pr(3, "filing"), _open_pr(4, fix)])
    got = stage_job_tick.pr_waits(
        {},
        {},
        {("ao", "docs"): run},
        f,
        local="h",
        cannot=lambda: None,
        team_cannot=lambda _team: None,
        elsewhere=homes.record_elsewhere(b.me.id, homes.read(b.store), NOW),
    )
    assert got == {"3": {"why": "elsewhere"}, "4": {"why": "elsewhere"}}


def _fail_write_once(monkeypatch) -> None:
    real, failed = StageStore.write, []

    def write(self, changes, message, **_kw):
        if not failed:
            failed.append(message)
            raise StateMoved()
        return real(self, changes, message)

    monkeypatch.setattr(StageStore, "write", write)


def _origin_away(monkeypatch) -> None:
    def write(self, changes, message, **_kw):
        raise StateError("origin is away")

    monkeypatch.setattr(StageStore, "write", write)


def test_a_home_that_finds_itself_taken_stops_though_its_own_push_fails(two, monkeypatch):
    a, b = two
    a.start("ao")
    b.set_up, b.marks = ["ao"], {"ao": {"stopped": {"at": "x"}}}
    got = homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=b.set_up, now=NOW)
    assert got["teams"] == ["ao"]
    _origin_away(monkeypatch)
    out = a.step(NOW + timedelta(minutes=1), first=True)
    assert out.stop == ["ao"] and out.end == ["ao"] and [n[0] for n in out.notes] == ["homes-taken:repo"]
    assert out.branch is not None, "the new reading is kept"


def test_a_taken_home_with_no_readable_settings_waits_before_it_acts_or_writes(two):
    a, b = two
    a.start("ao")
    b.set_up, b.marks = ["ao"], {"ao": {"stopped": {"at": "x"}}}
    assert homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=b.set_up, now=NOW)
    a.set_up = None
    mark = a.state["mark"]
    for first in (True, False):
        out = a.step(NOW + timedelta(minutes=1), first=first)
        assert out.held == homes.taken_words("repo", "beta") and not out.stop and not out.end and not out.notes
    assert a.file()["taken"] and a.state["mark"] == mark and "told_taken" not in a.state
    a.set_up = ["ao"]
    out = a.step(NOW + timedelta(minutes=2))
    assert out.stop == ["ao"] and out.end == ["ao"] and [n[0] for n in out.notes] == ["homes-taken:repo"]
    assert a.file() is None


def test_a_started_team_another_lists_is_stopped_though_another_write_is_due_and_fails(two, monkeypatch):
    a, b = two
    a.start("ao")
    b.set_up = ["ao", "old"]
    b.marks = {"ao": {"started": {"since": "x"}}, "old": {"stopped": {"at": "x"}}}
    b.store.write(
        {f"homes/{b.me.id}.json": json.dumps({"name": "beta", "teams": {"old": {"stopped": "x"}}}) + "\n"}, "t"
    )
    _origin_away(monkeypatch)
    out = b.step(NOW, first=True)
    assert out.stop == ["ao"] and [n[0] for n in out.notes] == ["homes-listed:repo:alpha"]


def test_a_write_that_failed_in_the_wait_leaves_the_first_mark_no_second_one(two, monkeypatch):
    a, _ = two
    a.start("ao")
    a.state = {}
    _fail_write_once(monkeypatch)
    assert a.step(NOW + timedelta(minutes=1)).held == homes.WAIT_WORDS
    got = a.step(NOW + timedelta(minutes=2))
    assert got.held == homes.WAIT_WORDS and not got.stop and not got.end and not got.notes
    assert a.step(NOW + timedelta(minutes=12)).held is None


def test_a_wait_whose_every_write_failed_ends_and_begins_no_second(two, monkeypatch):
    a, _ = two
    a.start("ao")
    a.state = {}
    real = StageStore.write

    def refuse(self, changes, message, **_kw):
        raise StateMoved()

    monkeypatch.setattr(StageStore, "write", refuse)
    assert a.step(NOW + timedelta(minutes=1)).held == homes.WAIT_WORDS
    monkeypatch.setattr(StageStore, "write", real)
    a.state.pop("waited", None)
    assert a.step(NOW + timedelta(minutes=12)).held is None
    assert a.step(NOW + timedelta(minutes=13)).held is None


def test_a_push_that_landed_unanswered_is_still_this_homes_after_a_later_push_fails(two, monkeypatch):
    a, _ = two
    a.start("ao")
    a.state["writing"], a.state["mark"] = a.file()["mark"], "an older one"
    _fail_write_once(monkeypatch)
    a.step(NOW + timedelta(minutes=1), first=True)  # its write fails, with a new mark kept as about to be written
    got = a.step(NOW + timedelta(minutes=2))
    assert got.held is None and "wait" not in a.state


def test_a_start_before_the_step_saw_the_foreign_mark_does_not_stand_the_home_aside(two):
    a, _ = two
    a.start("ao")
    a.state = {}
    assert a.start("ao", NOW + timedelta(minutes=1)) == homes.WAIT_WORDS
    got = a.step(NOW + timedelta(minutes=2))
    assert got.held == homes.WAIT_WORDS and not got.stop and not got.notes


def test_a_mark_read_after_a_starts_ten_minutes_leaves_start_enabled(two):
    a, _ = two
    a.start("ao")
    a.state["aside"] = {"since": "2026-12-26T12:00:00Z"}
    assert a.start("ao", NOW + timedelta(minutes=1)) == homes.WAIT_WORDS
    doc = {**a.file(), "mark": "the other machine's"}  # written within the wait, read after it
    a.store.write({f"homes/{a.me.id}.json": json.dumps(doc) + "\n"}, "other")
    assert a.step(NOW + timedelta(minutes=12)).held == homes.aside_words("repo")
    assert "wait" not in a.state
    assert homes.start_refusal(a.store, a.me, a.state, team="ao", repo="repo", now=NOW) is None
    assert a.start("ao", NOW + timedelta(days=1)) == homes.WAIT_WORDS
    assert a.step(NOW + timedelta(days=1, minutes=11)).held is None


def test_a_home_held_back_deletes_nothing_on_the_branch(two):
    a, _ = two
    a.start("ao")
    a.store.put_flow("ao", "name: build\n")
    a.state["aside"] = {"since": "2026-12-26T12:00:00Z"}
    with pytest.raises(StateError, match="Another machine runs as this home"):
        homes.delete_team(a.store, a.me, a.state, a.save, team="ao", now=NOW)
    assert a.store.flow("ao") == "name: build\n" and "ao" in a.file()["teams"]


def test_ao_stage_end_is_refused_on_another_homes_record_and_while_held_back(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "build", "build", team="ao", holder="w"), "t")
    args = {"root": str(b.root), "directory": str(b.root), "team": "ao", "tid": "TD-190", "caller": "w",
            "outcome": "not-needed", "reason": "x", "home": b.me.id}  # fmt: skip
    assert stage_end.call(**args) == {"refused": "TD-190 is ao's on alpha now"}
    held = stage_end.call(**{**args, "home": a.me.id, "held": homes.aside_words("repo")})
    assert held == {"refused": homes.aside_words("repo")}


def test_a_red_first_build_of_another_home_is_elsewhere_and_no_job_is_offered(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "build", "build", team="ao"), "t")
    row = {"number": 5, "branch": "td-190", "state": "open", "head": "h", "filing": False, "filing_head": "h"}
    prs = {"open": [row], "recent": []}
    branch = homes.read(b.store)
    got = stage_tick.unteamed_pr_waits(b.root, prs, [], local="h", now=NOW, branch_of_homes=branch, home=b.me.id)
    assert got == {"5": {"why": "elsewhere"}}
    assert stage_job.carried_prs(b.store.entries().values(), [row]) == {5}
    mine = stage_tick.unteamed_pr_waits(a.root, prs, [], local="h", now=NOW, branch_of_homes=branch, home=a.me.id)
    assert mine.get("5") != {"why": "elsewhere"}, "here it is read as today"


@pytest.mark.parametrize(("named", "moves"), [("other", True), ("mine", True), ("gone", False)])
def test_a_pass_moves_an_entry_to_a_team_some_home_has_and_to_no_other(two, named, moves):
    """A `Team:` line is read against this home's teams and every listed one's (§4.4c): *gone* is declared by the
    ledger and listed by no home, so its record stays."""
    a, b = two
    a.start("ao")
    a.store.write({f"homes/{b.me.id}.json": json.dumps({"name": "beta", "teams": {"other": {}}, "seen": "x"})}, "t")
    record = {**new_record("TD-190", "build", "build", team="ao"), "branch": "build-td-190", "waits": "parts"}
    a.store.put_entry(record, "t")
    stage_tick.run(
        root=a.root,
        teams={"ao": {"repo": "repo", "flow": "build"}},
        home_teams=("ao", "mine"),
        entries=[{"id": "TD-190", "team": named}],
        prs={"open": [], "recent": []},
        graph={},
        snapshotted=(),
        checkouts={"here": [str(a.root)]},
        host_teams={},
        local="here",
        call=lambda _method, **_params: {},
        kept=stage_tick.Kept(),
        now=NOW,
        branch_of_homes=homes.read(a.store),
        home=a.me.id,
    )
    got = a.store.entry("TD-190")
    assert bool(got.get("closed_at")) is moves
    if moves:
        assert got["carried"] == {"branch": "build-td-190", "pr": None}


def test_an_audits_end_is_refused_where_its_team_is_another_homes(two):
    a, b = two
    a.start("ao")
    args = {"root": str(b.root), "directory": str(b.root), "team": "ao", "tid": "audit:ao/docs", "caller": "w",
            "outcome": "not-needed", "reason": "x", "home": b.me.id}  # fmt: skip
    assert stage_end.call(**args) == {"refused": "audit:ao/docs is ao's on alpha now"}


def test_a_team_the_other_home_lists_is_no_stale_team(two):
    a, b = two
    a.start("ao")
    listed = homes.listed_teams(homes.read(b.store), NOW)
    assert teams.stale_teams(["ao", "gone"], ["mine", *listed], [])[0]["team"] == "gone"
    assert [s["team"] for s in teams.stale_teams(["ao"], listed, [])] == []


def test_a_flow_save_that_would_rekey_a_held_repos_records_is_refused(two, monkeypatch, tmp_path):
    a, _ = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "made", "build", team="ao"), "t")
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    flow = (
        "format: 3\nname: made\nstages:\n  - name: Build\n    does: build\n    model: opus\n    takes: any\n"
        "    work-pushed: merge\n"
    )
    words = homes.aside_words("repo")
    saved = flow_save.save("made", flow, None, roots=[a.root], home=a.me.id)
    renamed = flow.replace("name: Build", "name: Make")
    with pytest.raises(flow_save.FlowError, match="Another machine runs"):
        flow_save.save(
            "made", renamed, saved["version"], {"build": "make"}, [a.root], home=a.me.id, blocked={"repo": words}
        )
    assert a.store.entry("TD-190")["stage"] == "build"


def test_another_homes_open_record_refuses_no_delete_of_a_flow(two, tmp_path, monkeypatch):
    a, b = two
    a.start("ao")
    a.store.put_entry(new_record("TD-190", "made", "build", team="ao"), "t")
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    flow = (
        "format: 3\nname: made\nstages:\n  - name: Build\n    does: build\n    model: opus\n    takes: any\n"
        "    work-pushed: merge\n"
    )
    saved = flow_save.save("made", flow, None, roots=[a.root], home=a.me.id)

    def delete(home: homes.Me, root) -> dict:
        args = {"name": "made", "text": "", "version": saved["version"], "renames": None, "delete": True}
        return flow_save.call(**args, roots=[root], home=home.id)

    assert "still holds TD-190" in delete(a.me, a.root)["refused"], "its own home keeps the flow"
    assert delete(b.me, b.root) == {"name": "made", "deleted": True}


def test_a_listed_team_with_no_mark_is_stopped_unless_the_settings_cannot_be_read(two):
    a, _ = two
    a.start("ao")
    started = a.file()["teams"]["ao"]
    a.marks, a.set_up = {}, None
    a.step(NOW + timedelta(hours=2))
    assert a.file()["teams"]["ao"] == started, "nothing says it is not: the file's word stands"
    a.set_up = ["ao"]  # a home whose state was reset
    a.step(NOW + timedelta(hours=4))
    stopped = {"stopped": "2026-12-26T16:00:00Z"}
    assert a.file()["teams"]["ao"] == stopped
    a.step(NOW + timedelta(hours=6))
    assert a.file()["teams"]["ao"] == stopped, "from when it was first so written"


def test_a_taken_home_tells_and_ends_once_though_every_push_fails(two, monkeypatch):
    a, b = two
    a.start("ao")
    b.set_up, b.marks = ["ao"], {"ao": {"stopped": {"at": "x"}}}
    assert homes.take_over(b.store, b.me, b.state, b.save, name="alpha", repo="repo", set_up=b.set_up, now=NOW)
    _origin_away(monkeypatch)
    told = []
    for minute in (1, 2, 3):
        a.saved = [copy.deepcopy(a.state)]
        told.append(a.step(NOW + timedelta(minutes=minute), first=minute == 1))
        a.state = a.saved[-1]  # as the host agent keeps it: what `save` wrote, and no more
    assert [len(out.notes) for out in told] == [1, 0, 0] and [out.end for out in told] == [["ao"], [], []]
