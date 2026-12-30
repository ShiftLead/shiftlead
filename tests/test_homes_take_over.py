"""The second home let in (design §4.4c *A home that is gone*, *One account on the code host*, TD-3960): the take-over's
two ways, the shared work moved by a press, the notes of an account that differs and of a quiet home, a gone team's
audit filing, what the pages draw of another home's entries, and two homes through a day."""

# ruff: noqa: F811 — the fixtures are taken by name
from __future__ import annotations

from datetime import timedelta

import pytest
from test_claims_across_homes import live, z
from test_homes import NOW, Home, _job, _open_pr, two  # noqa: F401 — the fixture
from test_stage_make import FLOW, READY
from test_stagerecord import git, repo  # noqa: F401 — the fixture `two` takes

from sessionorc import workorders
from shiftlead import homes, stage_audit, stage_job_pass, stage_job_tick, stage_read
from shiftlead.stage_acts import choose, switch_case
from shiftlead.stage_make import offer
from shiftlead.stagerecord import StageStore, new_record

pytestmark = pytest.mark.unit


def take(h: Home, name: str = "alpha", **kw) -> dict:
    return homes.take_over(h.store, h.me, h.state, h.save, name=name, repo="repo", set_up=h.set_up, now=NOW, **kw)


def preview(h: Home, name: str = "alpha", at=NOW, **kw) -> dict:
    return homes.take_over_preview(h.store, h.me, h.state, name=name, repo="repo", set_up=h.set_up, now=at, **kw)


def shared(h: Home) -> str:
    return str((homes.read(h.store).shared or {}).get("home") or "")


def rec(tid: str, team: str, **more) -> dict:
    return {**new_record(tid, "f", "build", team=team), **more}


def tell(h: Home, at=NOW, **kw) -> list[tuple[str, str]]:
    got = homes.step(h.store, h.me, h.state, h.save, repo="repo", marks=h.marks, set_up=h.set_up, now=at, **kw)
    return [(fold, text) for fold, text in got.notes if fold.startswith(("homes-quiet", "homes-account"))]


# -- the take-over's second way ----------------------------------------------------------------------------


def test_what_no_namesake_takes_goes_to_the_chosen_team_which_is_asked_for(two):
    a, b = two
    a.start("ao")
    a.start("night")
    a.store.put_entry(rec("TD-190", "ao", pr=4, holder="w", offers=2, waits="merging", counts={"x": 1}), "t")
    a.store.put_job(_job("night", holder="j", question={"q": 1}), "t")
    assert b.start("day") is None and b.start("eve") is None
    got = take(b)
    assert got == {"refused": "name which of this home's teams takes what no team of the same name does: day, eve"}
    assert preview(b)["candidates"] == ["day", "eve"]
    assert take(b, to="nobody") == {"refused": "nobody is no team of this home's on repo: it has day, eve"}
    got = take(b, to="day")
    assert got["teams"] == ["ao", "night"] and got["to"] == "day" and got["entries"] == 1 and got["jobs"] == 1
    assert got["shared"] and shared(b) == b.me.id
    record, job = b.store.entry("TD-190"), b.store.job("pr-7")
    assert record["team"] == "day" and job["team"] == "day"
    assert not record.get("holder") and record["offers"] == 0
    assert (record["pr"], record["waits"], record["counts"]) == (4, "merging", {"x": 1}), "merged once, by this home"
    assert record["history"][-1]["reason"] == "taken over from alpha"
    assert job["question"] == {"q": 1} and not job.get("holder")
    assert a.file()["taken"]["by"] == b.me.id and set(b.file()["teams"]) == {"day", "eve"}


def test_one_team_here_takes_the_rest_unasked_and_a_namesake_keeps_its_own(two):
    a, b = two
    a.start("ao")
    a.start("night")
    a.store.put_entry(rec("TD-190", "ao"), "t")
    a.store.put_entry(rec("TD-191", "night"), "t")
    b.set_up = ["ao"]
    got = take(b)
    assert got["to"] == "ao" and b.store.entry("TD-190")["team"] == "ao" and b.store.entry("TD-191")["team"] == "ao"
    assert set(b.file()["teams"]) == {"ao"}


def test_a_record_in_a_stage_the_new_flow_lacks_goes_to_the_person(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao", stage="gone-stage", moves=2), "t")
    assert b.start("day") is None
    take(b)
    record = b.store.entry("TD-190")
    known = stage_read.flow_on(record, FLOW).stage_known
    assert not known and switch_case(record, known) == "to-person"


def test_a_home_with_no_team_takes_what_needs_none_and_the_shared_work(two):
    a, b = two
    a.start("ao")
    got = take(b)
    assert got["entries"] == 0 and got["to"] == "" and got["shared"] and shared(b) == b.me.id
    assert b.file()["teams"] == {} and a.file()["taken"]


def test_an_open_record_and_no_team_here_is_refused_in_the_designs_words(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao"), "t")
    before = a.file()
    assert take(b) == {"refused": "start a team on repo here first, or make one named ao, as alpha's is"}
    assert a.file() == before and b.file() is None, "nothing written"
    b.me = homes.Me(b.me.id, b.me.name, "heather")
    assert take(b) == {"refused": "make one named ao, as alpha's is"}, "a Start here would be refused"
    b.set_up = ["ao"]  # made under its name, never started
    assert take(b)["entries"] == 1


def test_the_second_press_says_what_moves_that_the_home_runs_and_which_prs_wait(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao"), "t")
    b.set_up = ["ao"]
    b.me = homes.Me(b.me.id, b.me.name, "heather")
    rows = [{**_open_pr(n, "x"), "author": who} for n, who in ((12, "Paul"), (9, "paul"), (3, "heather"))]
    got = preview(b, rows=rows, at=NOW + timedelta(minutes=30))
    said = " ".join(got["lines"])
    assert "alpha is running: it was heard from 30 min ago." in said
    assert "1 entry and 0 jobs move to this home. Work alpha's sessions had not pushed is left behind." in said
    assert "2 open pull requests of paul, another account, (#9, #12) wait, with their entries" in said
    assert "running" not in " ".join(preview(b, at=NOW + timedelta(hours=3))["lines"])
    assert a.file()["teams"], "a preview writes nothing"


# -- Do the shared work here -------------------------------------------------------------------------------


def here(h: Home) -> dict:
    return homes.shared_here(h.store, h.me, h.state, h.save, repo="repo", now=NOW)


def test_the_shared_work_moves_by_a_press_only_to_a_home_with_a_started_team_not_held_back(two):
    a, b = two
    a.start("ao")
    assert here(b) == {"refused": "start a team on repo here first"}
    b.start("day")
    b.state["aside"] = {"since": "2026-12-26T12:00:00Z"}
    assert here(b) == {"refused": homes.aside_words("repo")}
    b.state.pop("aside")
    assert here(b)["change"] and shared(a) == b.me.id
    assert here(b) == {"refused": "this home does the shared work of repo already"}


# -- an account that differs, and a quiet home -------------------------------------------------------------


def test_a_difference_found_later_stops_nothing_and_is_told_once(two):
    a, b = two
    a.start("ao")
    b.start("day")
    b.me = homes.Me(b.me.id, b.me.name, "heather")
    assert not tell(b, at=NOW)[1:]
    got = tell(a)
    assert got == [
        (
            f"homes-account:repo:{b.me.id}",
            "beta works repo as heather and this machine as paul, so neither works the other's pull requests: "
            "sign both in to one account",
        )
    ]
    assert not tell(a, at=NOW + timedelta(hours=2), first=True), "not at the next hour, nor after a restart"
    assert a.file()["teams"]["ao"].get("started"), "neither home stops a team"
    a.me = homes.Me(a.me.id, a.me.name, None)
    assert not tell(a), "an account not read tells nothing"
    a.me = homes.Me(a.me.id, a.me.name, "heather")
    assert not tell(a)
    a.me = homes.Me(a.me.id, a.me.name, "paul")
    assert tell(a), "told again once they had agreed and differ anew"


LATER = NOW + timedelta(hours=30)
ROW = {**_open_pr(8, "build-td-190"), "title": "TD-190: x", "author": "kim", "outside": True}
ENTRY = {"id": "TD-190", "team": "ao", "kind": "build", "owner": "grinder"}


def test_a_quiet_home_with_no_record_is_told_of_once_a_pull_request_waits_for_it(two):
    a, b = two
    b.start("day")  # beta does the shared work
    a.start("ao")
    assert not tell(b, LATER), "nothing waits"
    assert not tell(b, LATER, rows=[{**ROW, "draft": True}], entries=[ENTRY])
    got = tell(b, LATER + timedelta(hours=1), rows=[ROW], entries=[ENTRY])
    assert len(got) == 1 and "1 open pull request waits for its teams. Take its work over" in got[0][1]
    assert not tell(b, LATER + timedelta(hours=2), rows=[ROW], entries=[ENTRY]), "no second in that spell"


def test_a_quiet_home_that_holds_a_record_and_the_shared_work_says_both(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao"), "t")
    b.start("day")
    got = tell(b, LATER)
    assert len(got) == 1
    assert "It holds 1 entry. It does the repo's shared work. Take its work over if it is not coming back." in got[0][1]


def test_after_a_take_over_the_quiet_homes_pull_request_is_the_shared_work_homes(two):
    a, b = two
    a.start("ao")
    b.start("day")
    take(b)
    branch = homes.read(b.store)
    assert homes.begins_here(b.me.id, branch, team="ao", takes=True, mine_pr=True, now=NOW)


# -- a gone team's audit filing ----------------------------------------------------------------------------


def test_a_filing_of_a_team_no_home_lists_holds_nothing_back(two):
    a, _ = two
    a.start("ao")
    gone = homes.listed_by_none(homes.read(a.store))
    assert gone("deleted") and not gone("ao") and not gone(None)
    assert not homes.listed_by_none(None)("deleted")
    run = {"started_at": "2026-12-26T11:00:00Z", "filing": 3, stage_audit.FILING_MERGE: {"since": "x"}}
    f = stage_job_pass.JobFacts(now=NOW, live=(), rows=[_open_pr(3, "filing")])

    def read(team: str) -> dict:
        return stage_job_tick.pr_waits(
            {}, {}, {(team, "docs"): run}, f, local="h", cannot=lambda: None, team_cannot=lambda _t: None,
            gone=gone,
        )  # fmt: skip

    assert read("ao")["3"]["why"] == "merging"
    assert read("deleted").get("3", {}).get("why") != "merging", "read as any pull request is"


# -- what the pages draw -----------------------------------------------------------------------------------


def test_another_homes_entry_reads_on_its_name_and_a_claim_claimed_on_it(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao", holder="w"), "t")
    b.start("day")
    b.store.put_entry(rec("TD-191", "day"), "t")
    doc = a.file()
    b.store.ask()
    homes.write_file(
        a.store, a.me.id, {**doc, "claims": {"TD-192": {"by": "w", "at": NOW.isoformat()}}}, a.state, a.save, NOW, "c"
    )
    b.store.ask()
    got = homes.held_on(b.store, b.me.id, homes.read(b.store), NOW)
    assert got["TD-190"]["why"] == "at Build on alpha" and got["TD-192"]["why"] == "claimed on alpha"
    assert "TD-191" not in got and all("session" not in m for m in got.values())


def test_the_band_names_the_homes_and_why_each_press_is_off(two):
    a, b = two
    a.start("ao")
    a.store.put_entry(rec("TD-190", "ao"), "t")
    got = tell_view(b)
    assert got["band"] and got["share_blocked"] == "start a team on repo here first"
    assert got["take_blocked"][a.me.id] == "start a team on repo here first, or make one named ao, as alpha's is"
    assert not tell_view(a)["band"], "a home alone has no band"


def tell_view(h: Home) -> dict:
    h.store.ask()
    return homes.view(h.store, h.me, h.state, repo="repo", set_up=h.set_up, now=NOW)


# -- two homes through a day -------------------------------------------------------------------------------


def offered(h: Home, tid: str, team: str) -> str:
    def start(*_a):
        return f"{h.me.name}-{tid}"

    h.store.ask()
    got = offer(h.store, tid, choose(None, READY), READY, FLOW, start, lambda *_a: None, team=team)
    return "made" if got.made else got.why


def test_two_homes_through_a_day(two):
    a, b = two
    assert a.start("ao") is None  # alpha worked the branch first: its team is listed, no other home
    assert shared(a) == a.me.id
    assert offered(a, "TD-190", "ao") == "made"
    assert b.start("bo") is None and shared(b) == a.me.id, "the second home's Start leaves the first named"
    assert offered(b, "TD-190", "bo") != "made", "the entry is taken"
    assert offered(b, "TD-191", "bo") == "made"
    # a move either home makes shows at the same stage on the other
    a.store.ask()
    a.store.put_entry({**a.store.entry("TD-190"), "stage": "review", "pr": 4}, "moved")
    b.store.ask()
    assert homes.held_on(b.store, b.me.id, homes.read(b.store), NOW)["TD-190"]["why"].endswith("on alpha")
    assert b.store.entry("TD-190")["stage"] == a.store.entry("TD-190")["stage"] == "review"
    # an act chosen on an older reading is refused
    stale = b.store
    with stale.locked():
        record = stale.entry("TD-191")
        a.store.ask()
        a.store.put_entry(rec("TD-192", "ao"), "another")
        b.store.put_entry({**record, "stage": "review"}, "its own, on the new tip")
    # a builder of alpha's leaves a pull request red for two hours, on its entry's branch and on one that is not
    for branch in ("build-td-190", "work"):
        git(a.root, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    working = [live("s", "build-td-190", "TD-190"), live("u", "work")]
    homes.step(a.store, a.me, a.state, a.save, repo="repo", marks=a.marks, set_up=a.set_up, now=NOW, live=working)
    later = NOW + timedelta(hours=2)
    b.store.ask()
    red = {"checks": "failed", "red_since": z(NOW), "state": "open"}
    rows = [{"number": 4, "branch": "build-td-190", **red}, {"number": 5, "branch": "work", **red}]
    held = homes.elsewhere(b.me.id, homes.read(b.store), later)
    orders, _, notes = workorders.red_prs(
        rows, [], later, {}, timedelta(hours=1), elsewhere=lambda p: held.holds_pr(p, "repo")
    )
    assert orders == [] and notes == [], "the other home starts no session on either"
    # each merges its own: a record is another home's to every home but its team's
    mine = {h.me.name: homes.not_mine(h.me.id, homes.read(h.store), later) for h in (a, b)}
    assert not mine["alpha"]("ao") and mine["alpha"]("bo") and not mine["beta"]("bo") and mine["beta"]("ao")
    # alpha stops; beta takes over, and the entries go on from their stages with their pull requests
    b.set_up = ["bo"]
    got = take(b)
    assert got["to"] == "bo" and got["shared"]
    record = b.store.entry("TD-190")
    assert (record["team"], record["stage"], record["pr"]) == ("bo", "review", 4)
    # alpha comes back: it stops its teams, says so once, and writes to no record
    a.set_up = ["ao"]
    before = {k: r for k, r in b.store.entries().items()}
    back = a.step(NOW + timedelta(hours=5))
    assert back.stop == ["ao"] and [f for f, _ in back.notes] == ["homes-taken:repo"]
    assert not a.step(NOW + timedelta(hours=6)).notes
    b.store.ask()
    assert b.store.entries() == before
    assert homes.not_mine(a.me.id, homes.read(StageStore(a.root)), NOW)("bo")
