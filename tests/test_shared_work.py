"""The work several homes on one repo share (design §4.4c *Work that belongs to no team*, *Stuck work another home has*,
*One home runs an audit that both homes' flows declare*, TD-3958): two homes on one bare origin, as `test_homes`."""

# ruff: noqa: F811 — the imported fixtures are named again as arguments
from __future__ import annotations

import asyncio
import functools
import json
import subprocess
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_agent_homes import host  # noqa: F401 — the fixture
from test_homes import NOW, Home, two  # noqa: F401 — the fixture
from test_stage_job_pass import World, facts
from test_stagerecord import repo  # noqa: F401 — the fixture

from sessionorc import agent_homes, yamltext
from shiftlead import (
    homes,
    stage_audit,
    stage_audit_pass,
    stage_job_pass,
    stage_job_tick,
    stage_make,
    stage_pass,
    stage_tick,
    statebranch,
    team_show,
)
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.unit

AT = "2026-12-26T12:00:00Z"


def _file(*teams: str, stopped: str = "", login: str = "paul", **more) -> dict:
    entry = {"stopped": stopped} if stopped else {"started": AT}
    return {"format": 1, "name": "x", "teams": {t: entry for t in teams}, "seen": AT, "login": login, **more}


def _write(home: Home, hid: str, doc: dict) -> None:
    home.store.write({f"homes/{hid}.json": json.dumps(doc)}, "a home's file, written by the test")


def _shared(store: StageStore) -> str:
    return str((homes.read(store).shared or {}).get("home") or "")


# -- who takes shared.json ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("files", "shared", "mine", "want"),
    [
        ({}, None, {"ao": {"stopped": AT}}, "first"),
        ({}, None, {}, None),
        ({}, {"home": "them"}, {"bo": {"started": AT}}, "pass"),  # the home named has no file
        ({"them": {"teams": {}, "taken": {"by": "x"}}}, {"home": "them"}, {"bo": {"started": AT}}, "pass"),
        ({"them": _file()}, {"home": "them"}, {"bo": {"started": AT}}, "pass"),  # its teams deleted
        ({"them": _file("ao", stopped="2026-12-25T11:00:00Z")}, {"home": "them"}, {"bo": {"started": AT}}, "pass"),
        ({"them": _file("ao", stopped="2026-12-26T01:00:00Z")}, {"home": "them"}, {"bo": {"started": AT}}, None),
        ({"them": _file("ao")}, {"home": "them"}, {"bo": {"started": AT}}, None),  # silent, but started
        ({}, {"home": "them"}, {"bo": {"stopped": AT}}, None),  # only a home with a started team takes it up
        ({}, {"home": "me"}, {"bo": {"started": AT}}, None),
    ],
)
def test_who_takes_the_shared_work(files, shared, mine, want):
    assert statebranch.shared_taker(files, shared, "me", mine, NOW) == want


def test_the_first_start_names_the_home_in_its_own_commit(two):
    a, b = two
    a.start("ao")
    assert _shared(a.store) == a.me.id
    log = subprocess.run(
        ["git", "-C", str(a.root), "show", "--name-only", "--format=", "origin/shiftlead/state"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert sorted(log) == ["homes/aaaaaaaa.json", "shared.json"]


def test_a_step_names_a_home_whose_branch_has_no_shared_file_and_a_second_is_not_named(two):
    a, b = two
    _write(a, a.me.id, _file("ao", stopped="2026-12-01T00:00:00Z"))
    a.set_up, a.marks = ["ao"], {"ao": {"stopped": {"at": "2026-12-01T00:00:00Z"}}}
    a.step(NOW, first=True)
    assert _shared(a.store) == a.me.id, "a home that listed its teams before this build is named at its first pass"
    _write(a, b.me.id, _file("bo"))
    b.set_up, b.marks = ["bo"], {"bo": {"started": {"since": AT}}}
    a.marks = {"ao": {"started": {"since": AT}}}
    a.step(NOW, first=True)
    b.step(NOW, first=True)
    assert _shared(a.store) == a.me.id


def test_the_work_passes_to_the_home_with_a_started_team_once_the_others_are_long_stopped(two):
    a, b = two
    a.start("ao")
    _write(a, b.me.id, _file("bo"))
    b.set_up, b.marks = ["bo"], {"bo": {"started": {"since": AT}}}
    b.step(NOW + timedelta(hours=1), first=True)
    assert _shared(b.store) == a.me.id, "a night's stop keeps it"
    a.marks = {"ao": {"stopped": {"at": AT}}}
    a.step(NOW + timedelta(hours=1))
    b.step(NOW + timedelta(hours=23), first=True)
    assert _shared(b.store) == a.me.id
    b.step(NOW + timedelta(hours=26), first=True)
    assert _shared(b.store) == b.me.id


# -- whether a duty is begun ----------------------------------------------------------------------------------


def _work(home: Home) -> str:
    return homes.shared_work(home.store, home.me, home.state, repo="repo")


def test_a_home_the_file_does_not_name_begins_nothing_with_or_without_a_team(two):
    a, b = two
    assert (_work(a), _work(b)) == ("yes", "yes"), "no file: every home does as today"
    a.start("ao")
    assert (_work(a), _work(b)) == ("yes", "no")
    _write(a, b.me.id, _file("bo"))
    assert _work(b) == "no"


@pytest.mark.parametrize("state", [{"wait": {"since": AT}}, {"aside": {"since": AT}}])
def test_a_home_held_back_does_none_though_the_file_names_it(two, state):
    a, _ = two
    a.start("ao")
    a.state.update(state)
    assert _work(a) == "no"


def test_a_higher_format_or_a_foreign_mark_found_at_the_ask_runs_the_step_in_the_dutys_place(two):
    a, b = two
    a.start("ao")
    doc = dict(a.file())
    _write(a, a.me.id, {**doc, "mark": "another machine's"})
    assert _work(a) == "check"
    _write(a, a.me.id, doc)
    _write(a, b.me.id, _file("bo", format=99))
    assert _work(a) == "no"


def test_a_job_and_the_closed_records_are_left_by_the_home_that_does_not_do_the_work(two):
    a, b = two
    a.start("ao")
    w = World()
    objects = {"board-1a2b3c4d": "2026-11-24"}
    f = facts(live=set(objects), started=("ao",))
    stage_job_pass.seat_pass(b.store, "board-answers", objects, f, w.reach(), ours=lambda: False)
    assert w.started == [] and b.store.job("board-1a2b3c4d") is None
    record = {"team": "ao", "closed_at": "2026-10-01T00:00:00Z"}
    a.store.write({"entries/TD-9.json": json.dumps(record)}, "a long closed record")
    assert stage_make.sweep_closed(b.store, NOW, lambda: homes.ours(b.store, b.me.id)) == []
    assert stage_make.sweep_closed(a.store, NOW, lambda: homes.ours(a.store, a.me.id)) == ["TD-9"]


def test_a_live_check_waits_for_the_build_of_this_homes_own_copy(tmp_path):
    def git(*args: str) -> str:
        cp = subprocess.run(["git", "-C", str(tmp_path), *args], capture_output=True, text=True, check=True)
        return cp.stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "README.md").write_text("# Ledger\n")
    (tmp_path / ".shiftlead.yml").write_text("promote:\n  run: r\n  check: c\n  each_home: true\n")
    entry = tmp_path / "docs" / "ledger" / "TD-5.md"
    entry.write_text("## TD-5: look\n")
    git("add", "-A")
    git("commit", "-qm", "before")
    before = git("rev-parse", "HEAD")
    entry.write_text("## TD-5: look\n\n**Event (live):** The build is live.\n")
    git("commit", "-qam", "the build")
    after = git("rev-parse", "HEAD")
    rows = [{"id": "TD-5", "kind": "live-check"}, {"id": "TD-6", "kind": "live-check"}]
    assert stage_tick._not_live_checks(tmp_path, "HEAD", rows, before) == {"TD-5"}
    assert stage_tick._not_live_checks(tmp_path, "HEAD", rows, "") == {"TD-5"}, "an unknown live commit is not live"
    assert stage_tick._not_live_checks(tmp_path, "HEAD", rows, after) == frozenset()
    (tmp_path / ".shiftlead.yml").write_text("promote:\n  run: r\n  check: c\n")
    git("commit", "-qam", "one for all")
    assert stage_tick._not_live_checks(tmp_path, "HEAD", rows, before) == frozenset()
    records: dict = {}
    pickable = {"id": "TD-7", "pickable": "yes", "kind": "live-check"}
    assert stage_pass.new_targets(records, [pickable], "ao", {"TD-7"}) == []


# -- who begins work no record carries ------------------------------------------------------------------------


def _branch(shared: str, **files: dict) -> homes.Branch:
    return homes.Branch(files, {"home": shared} if shared else None)


def test_who_begins_work_no_record_carries():
    two_homes = _branch("a", a=_file("ao"), b=_file("bo"))
    assert homes.begins_here("a", two_homes, now=NOW) and not homes.begins_here("b", two_homes, now=NOW)
    assert homes.begins_here("b", two_homes, team="bo", takes=True, now=NOW)
    assert not homes.begins_here("a", two_homes, team="bo", takes=True, now=NOW)
    assert homes.begins_here("a", two_homes, team="bo", takes=False, now=NOW), "no session can take it: a job would"
    assert homes.begins_here("a", two_homes, team="gone", takes=True, now=NOW), "a team no home lists"
    assert homes.begins_here("b", _branch("", a=_file("ao"), b=_file()), now=NOW), "no shared.json: each home"
    apart = _branch("a", a=_file("ao"), b=_file("bo", login="heather"))
    assert homes.begins_here("b", apart, now=NOW), "its own account's, which the other home will not work"
    assert not homes.begins_here("b", apart, mine_pr=False, now=NOW)


def test_rule_13_reads_an_unlisted_teams_record_on_the_shared_work_home_alone():
    two_homes = _branch("a", a=_file("ao"), b=_file("bo"))
    a, b = (homes.record_elsewhere(h, two_homes, NOW) for h in "ab")
    assert (a("gone"), b("gone"), a(None), b(None)) == (False, True, False, True)
    assert (a("bo"), b("bo")) == (True, False)


def test_a_pull_request_another_home_would_begin_reads_elsewhere_and_a_held_one_does_not():
    two_homes = _branch("a", a=_file("ao"), b=_file("bo"))
    rows = [
        {"number": 4, "state": "open", "branch": "x"},
        {"number": 5, "state": "open", "branch": "y"},
        {"number": 6, "state": "open", "branch": "z", "outside": "eve's, not handed over", "author": "eve"},
    ]
    f = stage_job_pass.JobFacts(now=NOW, live=(), rows=rows)

    def read(home: str) -> dict:
        return stage_job_tick.pr_waits(
            {},
            {},
            {},
            f,
            local="h",
            cannot=lambda: None,
            team_cannot=lambda _team: None,
            begins=lambda **kw: homes.begins_here(home, two_homes, now=NOW, **kw),
            held_prs={5},
            logins=("paul",),
        )

    assert read("a") == {}
    assert read("b") == {"4": {"why": "elsewhere"}, "6": {"why": "elsewhere", "stranger": True, "on": ""}}


def test_a_listed_homes_started_team_services_the_repo():
    mine = _branch("a", a=_file("ao", stopped=AT))
    assert homes.services(mine, "a", NOW) is None, "alone, as today"
    both = _branch("a", a=_file("ao"), b=_file())
    assert homes.services(both, "b", NOW) is True
    apart = _branch("a", a=_file("ao"), b=_file(login="heather"))
    assert homes.services(apart, "b", NOW) is False, "another account works none of its pull requests"


def test_a_press_that_writes_a_record_is_made_where_the_record_is():
    two_homes = _branch("a", a=_file("ao", name="alpha"), b=_file("bo", name="beta"))
    two_homes.files["a"]["name"], two_homes.files["b"]["name"] = "alpha", "beta"
    assert homes.press_on("bo", "a", two_homes, NOW) == "beta"
    assert homes.press_on("", "b", two_homes, NOW) == "alpha"
    assert homes.press_on("", "a", two_homes, NOW) == ""


# -- audits ---------------------------------------------------------------------------------------------------

FLOW_WITH = "audits:\n  - name: docs\n    every: 10 merged-pull-requests\n"


def test_one_home_runs_an_audit_both_declare(two):
    a, b = two
    a.start("ao")
    _write(a, b.me.id, _file("bo"))
    a.store.write({"flows/bo.yml": FLOW_WITH}, "the other team's flow")
    branch = homes.read(a.store)
    assert homes.audits_left(a.store, a.me.id, branch, ["docs", "mine-only"], NOW) == {}
    assert homes.audits_left(b.store, b.me.id, branch, ["docs"], NOW) == {}, "its own copy is what `others` reads"
    a.store.write({"flows/ao.yml": FLOW_WITH}, "this team's flow")
    assert homes.audits_left(b.store, b.me.id, homes.read(b.store), ["docs"], NOW) == {"docs": "alpha"}


def test_the_team_page_says_which_home_runs_an_audit_and_whose_run_it_waits_for(two, tmp_path):
    a, b = two
    a.start("ao")
    _write(a, b.me.id, _file("bo"))
    for team in ("ao", "bo"):
        a.store.write({f"flows/{team}.yml": FLOW_WITH}, "a team's flow")
    flow = yamltext.load(FLOW_WITH)

    def page(home: Home, team: str) -> dict:
        read = (homes.read(home.store), home.me.id)
        return team_show.audit_rounds(team, flow, home.store, tmp_path, NOW, homes_read=read)

    assert page(b, "bo") == {"docs": "run by alpha"}
    a.store.put_audit("bo", "docs", _run("2026-12-26T12:00:00Z", holder="w"))
    assert page(a, "ao") == {"docs": "waits for bo's run"}


def test_a_job_offered_from_a_tip_older_than_the_first_start_is_refused_by_its_lease(two):
    a, b = two
    old = b.store.tip()  # the tip `b` holds from before the Start, in which there is no `shared.json`
    a.start("ao")
    # one process shares one held tip between the stores of an origin, as two machines do not: `b`'s is put back
    held = b.store._shared
    held.held, held.tip, held.given = True, old, time.monotonic()
    w = World()
    objects = {"board-1a2b3c4d": "2026-11-24"}
    f = facts(live=set(objects), started=("ao",))
    asked: list[bool] = []

    def ours() -> bool:
        asked.append(homes.ours(b.store, b.me.id))
        return asked[-1]

    stage_job_pass.seat_pass(b.store, "board-answers", objects, f, w.reach(), ours=ours)
    assert asked and all(asked), "the home's own reading of the old tip said the work was its to begin"
    assert w.ended == ["s-1"], "the session started on it is ended"
    b.store._drop()
    assert b.store.job("board-1a2b3c4d") is None


def _run(started: str, **more) -> dict:
    return {"started_at": started, "base": f"base-{started[11:13]}", "holder": None, **more}


def test_an_audit_goes_on_from_the_last_run_of_a_team_not_on_this_list(two):
    a, _ = two
    old = _run("2026-12-26T01:00:00Z", ended={"outcome": "nothing-found"}, size={"n": 1}, filing="x")
    theirs = _run("2026-12-26T05:00:00Z", ended={"outcome": "nothing-found"}, handed=[{"pr": 3}], size={"n": 9})
    a.store.put_audit("bo", "docs", theirs)
    f = stage_audit_pass.AuditFacts(now=NOW, foreign=lambda t: t == "bo")
    view, waits = stage_audit_pass.last_run(a.store, "ao", "docs", old, f)
    assert waits == ""
    assert (view["base"], view["handed"], view["size"], view["filing"]) == ("base-05", [{"pr": 3}], {"n": 1}, "x")
    assert stage_audit.read_from_of(view) == "base-05"
    assert stage_audit_pass.last_run(a.store, "ao", "docs", None, f)[0]["base"] == "base-05", "a gone team's too"
    # two teams of one home each run theirs
    mine = stage_audit_pass.AuditFacts(now=NOW)
    assert stage_audit_pass.last_run(a.store, "ao", "docs", old, mine) == (old, "")


@pytest.mark.parametrize(("hours", "waits"), [(1, True), (23, True), (25, False)])
def test_a_run_under_way_on_the_other_home_is_waited_for_a_day(two, hours, waits):
    a, _ = two
    a.store.put_audit("bo", "docs", _run("2026-12-26T12:00:00Z", holder="w", read_from="r0"))
    f = stage_audit_pass.AuditFacts(now=NOW + timedelta(hours=hours), foreign=lambda t: t == "bo")
    view, got = stage_audit_pass.last_run(a.store, "ao", "docs", None, f)
    assert got == ("bo" if waits else "")
    assert stage_audit.read_from_of(view) == "r0", "unread, so the next run reads that run's range"


@pytest.mark.parametrize(("hours", "held"), [(1, True), (25, False)])
def test_a_list_run_of_a_team_not_listed_here_holds_the_clock_a_day_whatever_is_read_here(hours, held):
    records = {"bo": _run("2026-12-26T12:00:00Z", holder="w")}
    f = stage_audit_pass.AuditFacts(
        now=NOW + timedelta(hours=hours), started=("bo",), foreign=lambda t: t == "bo", read_nodes=()
    )
    _, run = stage_audit_pass.repo_newest(records, "ao", f)
    assert bool(run["holder"]) is held


def test_a_list_closed_unmerged_on_the_other_homes_record_is_left_out_and_not_written(two):
    a, _ = two
    end = {"entry": "TD-4", "pr": 3, "outcome": "findings-filed"}
    theirs = _run("2026-12-01T00:00:00Z", ended={"outcome": "findings-filed"}, ends=[end])
    a.store.put_audit("bo", "docs", theirs)
    f = stage_audit_pass.AuditFacts(now=NOW, foreign=lambda t: t == "bo")
    reach = stage_audit_pass.AuditReach(
        start=lambda *a, **k: None,
        claim=lambda *a: None,
        end=lambda *a: None,
        head=lambda: None,
        merged_since=lambda *a: None,
        pr_state=lambda _n: "CLOSED",
    )
    s = stage_audit.AuditReading(may_start=True)
    every = stage_audit.clock("1 days")
    got = stage_audit_pass._listed(a.store, "ao", "docs", s, every, f, reach)
    assert got.list_open is False and not got.repo_run.get("ends")
    assert a.store.audit("bo", "docs") == theirs


# -- the host agent's duties ----------------------------------------------------------------------------------


def test_the_host_agent_asks_origin_and_a_home_not_named_begins_no_duty(host):  # noqa: F811
    a, make, root = host
    a.start("ao")
    h = make()
    assert asyncio.run(h._does_shared_work(root)) is False
    h2 = make("i.json")
    h2._homes_rec().update(id=a.me.id, repos={root.rsplit("/", 1)[-1]: dict(a.state)})
    assert asyncio.run(h2._does_shared_work(root)) is True


def test_an_ask_that_fails_begins_nothing_and_is_not_kept(host, monkeypatch):  # noqa: F811
    a, make, root = host
    a.start("ao")
    h = make()

    def away(self) -> str:
        raise homes.StateError("origin is away")

    monkeypatch.setattr(StageStore, "ask", away)
    assert asyncio.run(h._does_shared_work(root)) is None
    assert not h.__dict__.get("_shared_refused"), "no answer is no *no*"


def test_a_failed_ask_is_not_made_again_for_a_minute(host, monkeypatch):  # noqa: F811
    a, make, root = host
    a.start("ao")
    h, asked, now = make(), [], [1000.0]

    def away(self) -> str:
        asked.append(1)
        raise homes.StateError("origin is away")

    monkeypatch.setattr(StageStore, "ask", away)
    monkeypatch.setattr(agent_homes.time, "monotonic", lambda: now[0])
    for wait, asks in ((0, 1), (1, 1), (agent_homes.NOT_OURS_FOR, 2)):
        now[0] += wait
        assert asyncio.run(h._does_shared_work(root)) is None
        assert len(asked) == asks, wait


def test_a_duty_on_the_tick_does_not_wait_for_origin(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(agent_homes.time, "monotonic", lambda: now[0])

    async def run() -> None:
        answered = asyncio.Event()

        class Slow:
            asked = 0
            _shared_asked = agent_homes.HomesMixin._shared_asked

            async def _does_shared_work(self, root: str) -> bool:
                Slow.asked += 1
                await answered.wait()
                return True

        home = Slow()
        for _ in range(3):
            assert home._shared_asked("s", "/r") is None
            await asyncio.sleep(0)
        assert Slow.asked == 1, "one ask, however many ticks it takes"
        answered.set()
        await asyncio.sleep(0)
        assert home._shared_asked("s", "/r") is True
        assert home._shared_asked("s", "/r") is None, "a yes is read once, then asked afresh"
        await asyncio.sleep(0)
        now[0] += agent_homes.SHARED_YES_FOR + 1
        assert home._shared_asked("s", "/r") is None, "an old yes begins nothing"

    asyncio.run(run())


def test_the_tag_is_taken_as_the_lease_of_the_home_just_given_the_work(tmp_path, monkeypatch):
    from sessionorc import promote

    monkeypatch.setattr(promote, "repo_dir", lambda _repo: tmp_path)
    promote._take_given("repo", "t1", "a" * 40)
    assert promote.live_ref("repo") == "a" * 40
    promote._set_live_ref("repo", "b" * 40)
    promote._take_given("repo", "t1", "c" * 40)
    assert promote.live_ref("repo") == "b" * 40, "once"


def test_a_promote_block_takes_each_home_as_true_or_false_only():
    from sessionorc import promote
    from shiftlead import repoconfig

    text = "promote:\n  run: r\n  check: c\n  each_home: true\n"
    assert promote._parse_block(text, "x")["each_home"] is True
    assert repoconfig._promote({"run": "r", "check": "c", "each_home": False}, "p")["each_home"] is False
    with pytest.raises(ValueError, match="each_home"):
        repoconfig._promote({"run": "r", "check": "c", "each_home": "yes"}, "p")
    with pytest.raises(ValueError, match="each_home"):
        promote._parse_block(text.replace("true", "yes-please"), "x")


# -- each duty asks first, and a home that does not do the work begins none ------------------------------------


class _Asks:
    """A host agent's half as far as a duty's gate reads it: `_does_shared_work` answering `answer`."""

    def __init__(self, answer: bool | None, **kept) -> None:
        self.answer, self.asked = answer, []
        self.__dict__.update(kept)

    async def _does_shared_work(self, root: str) -> bool | None:
        self.asked.append(root)
        return self.answer

    _shared_asked = agent_homes.HomesMixin._shared_asked


@pytest.mark.parametrize(("answer", "kept"), [(False, {}), (None, {"/r": 1})])
def test_the_sync_merges_nothing_where_the_work_is_another_homes(answer, kept):
    from sessionorc import agent_sync

    home = _Asks(answer, _repos={"/r": {"prs": {"open": [{"number": 1, "sync": True}]}}}, _sync_ran={"/r": 1})
    assert asyncio.run(agent_sync.SyncMixin._sync_repo(home, "/r", True, [])) is None
    assert home.asked == ["/r"] and home._sync_ran == kept


@pytest.mark.parametrize("answer", [False, None], ids=["held back", "not asked"])
def test_the_gate_sweep_is_left_and_asked_again_where_it_is_held_or_could_not_be_asked(monkeypatch, answer):
    from datetime import date

    from sessionorc import agent_tick

    monkeypatch.setattr(agent_tick.gatesweep_mod, "eligible", lambda _root: (True, ""))

    async def held(_repo: str) -> str:
        return "another machine runs as this home"

    home = _Asks(answer, _homes_held_why=held, _homes_held_now=lambda _repo: None)
    assert asyncio.run(agent_tick.TickMixin._sweep_root(home, "/r", ["/r"], date(2026, 12, 26), "tick")) is False
    assert home.asked == ["/r"]


@pytest.mark.parametrize(
    "fields", [{"builtin": "sweeper", "seat_due": None}, {"builtin": "", "seat_due": {"by": "tag"}}]
)
@pytest.mark.parametrize(("usable", "asks"), [({}, ["/r"]), (None, [])])
def test_the_sweeper_and_the_untagged_hand_are_not_filled_elsewhere(fields, usable, asks):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from sessionorc import agent_tick

    async def login(_s):
        return usable

    home = _Asks(
        False,
        _unfillable_word=lambda _s, _now: None,
        _ctl=lambda _s: [],
        _fills_in_window=lambda *_a: [],
        _builtin_login=login,
        unfillable={},
    )
    seat = SimpleNamespace(repo="/r", id="s", seat=True, superseded_by=None, scale=None, restarts=[], **fields)

    async def ticks() -> None:
        # anything past the gate is not there to call, so reaching it fails: one tick asks, the next reads the answer
        for _ in range(2):
            await agent_tick.TickMixin._fill(home, seat, datetime.now(UTC), [seat])
            await asyncio.sleep(0)

    asyncio.run(ticks())
    assert home.asked == asks, "origin is asked only once there is a login to fill the seat on"


# -- what the functions the home really calls read (the review of #7218) ----------------------------------------

EVE = {"number": 6, "state": "open", "branch": "z", "outside": "eve's, not handed over", "author": "eve"}


def _pr_waits(home: str, branch: homes.Branch, records: dict, jobs: dict, held: set[int] = frozenset()) -> dict:
    return stage_job_tick.pr_waits(
        records,
        jobs,
        {},
        stage_job_pass.JobFacts(now=NOW, live=(), rows=[EVE]),
        local="h",
        cannot=lambda: None,
        team_cannot=lambda _team: None,
        elsewhere=homes.record_elsewhere(home, branch, NOW),
        begins=functools.partial(homes.begins_here, home, branch, now=NOW),
        given=functools.partial(homes.given_to, home, branch, now=NOW),
        held_prs=held,
        logins=("paul",),
    )


def _named() -> homes.Branch:
    branch = _branch("a", a=_file("ao"), b=_file("bo"))
    branch.files["a"]["name"], branch.files["b"]["name"] = "alpha", "beta"
    return branch


@pytest.mark.parametrize(
    ("records", "jobs"),
    [
        ({}, {"pr-6": {"team": "bo", "seat": "unheld-pull-requests", "object": "6"}}),
        ({"TD-1": {"team": "bo", "pr": 6, "stage": "build"}}, {}),
    ],
    ids=["job", "stage record"],
)
def test_a_collaborators_pull_request_a_record_carries_has_its_row_on_that_records_home_alone(records, jobs):
    assert _pr_waits("a", _named(), records, jobs)["6"] == {"why": "elsewhere", "stranger": True, "on": "beta"}
    assert not _pr_waits("b", _named(), records, jobs).get("6", {}).get("stranger")


def test_a_hand_over_is_refused_naming_the_home_the_order_gives_it_to():
    assert _pr_waits("b", _named(), {}, {})["6"] == {"why": "elsewhere", "stranger": True, "on": "alpha"}
    entries = [{"id": "TD-1", "team": "bo", "pickable": "yes"}]
    assert homes.given_to("a", _named(), team="bo", takes=True, now=NOW) == "beta", entries
    assert homes.given_to("a", _named(), team="gone", takes=True, now=NOW) == "alpha"


def test_a_job_naming_no_team_leaves_a_pull_request_held_here_to_be_read_here():
    jobs = {"pr-6": {"team": "", "seat": "unheld-pull-requests", "object": "6"}}
    assert _pr_waits("b", _named(), {}, jobs, held={6})["6"]["why"] == "no_team", "read by its record, as today"
    assert _pr_waits("b", _named(), {}, jobs)["6"]["why"] == "elsewhere"


def _lines(home: str, branch: homes.Branch, jobs: dict) -> dict:
    return stage_job_tick.board_waits(
        jobs,
        [{"id": "board:1a2b3c4d", "ref": "1a2b3c4d"}],
        stage_job_pass.JobFacts(now=NOW, live=()),
        local="h",
        cannot=lambda: None,
        elsewhere=homes.record_elsewhere(home, branch, NOW),
        begins=functools.partial(homes.begins_here, home, branch, now=NOW),
    )


def test_a_decided_line_is_the_shared_work_homes_whatever_account_the_others_are_on():
    apart = _branch("a", a=_file("ao"), b=_file(login="heather"))
    assert _lines("b", apart, {})["1a2b3c4d"] == {"why": "elsewhere", "unheld": True}
    assert _lines("a", apart, {})["1a2b3c4d"]["why"] == "no_team"


def test_the_reading_of_a_repo_with_no_team_here_leaves_what_a_session_here_holds(two, monkeypatch):
    a, b = two
    a.start("ao")
    monkeypatch.setattr(stage_tick, "rows_of", lambda *_a: [{"number": 4, "state": "open", "branch": "x"}])

    def read(held: set[int]) -> dict | None:
        return stage_tick.unteamed_pr_waits(
            b.root, {}, [], local="h", now=NOW, branch_of_homes=homes.read(b.store), home=b.me.id, held_prs=held
        )

    assert read(set()) == {"4": {"why": "elsewhere"}} and read({4}) == {}


def test_the_host_agent_reads_which_pull_requests_its_sessions_hold():
    from types import SimpleNamespace

    from sessionorc.agent_stage import StageMixin

    held = SimpleNamespace(
        repo="/r", state="idle", superseded_by=None, out_of_work=None, progress=[], git={"branch": "x"}
    )
    rows = [{"number": 4, "branch": "x"}, {"number": 5, "branch": "y"}]
    home = SimpleNamespace(_repos={"/r": {"prs": {"open": rows}}}, _graph=lambda: {"s": held})
    assert StageMixin._held_prs(home, "/r") == {4}


def test_an_audit_the_other_homes_flow_turns_off_is_not_left_to_it(two):
    a, b = two
    a.start("ao")
    _write(a, b.me.id, _file("bo"))
    a.store.write({"flows/ao.yml": "audits:\n  - name: docs\n    every: never\n"}, "turned off")
    assert homes.audits_left(b.store, b.me.id, homes.read(b.store), ["docs"], NOW) == {}


def test_a_live_ref_ask_that_is_not_answered_leaves_the_tag_and_never_fails_the_survey(monkeypatch):
    from sessionorc import agent_promote

    monkeypatch.setattr(agent_promote, "LIVE_ASK_WAIT", 0.05)

    async def survey() -> tuple[bool, str | None]:
        release = asyncio.Event()

        class Slow(_Asks):
            async def _does_shared_work(self, root: str) -> bool:
                await release.wait()
                return True

        leave = agent_promote.PromoteMixin._live_ref_leave(Slow(True))
        got = await asyncio.to_thread(leave, "/r")
        release.set()
        return got

    assert asyncio.run(survey()) == (False, None)


@pytest.mark.parametrize("state", [None, {"wait": {"since": "2999-01-01T00:00:00Z"}}], ids=["another's", "held back"])
def test_a_sweep_this_home_was_refused_is_due_again_once_the_work_is_its_own(host, state):  # noqa: F811
    a, make, root = host
    a.start("ao")
    name = root.rsplit("/", 1)[-1]
    h = make()
    h._swept_on, h.rank_store = {}, _Ranks()
    if state:
        h._homes_rec().update(id=a.me.id, repos={name: state})
    assert asyncio.run(h._does_shared_work(root)) is False
    h._swept_on[root] = NOW.date()
    branch = homes.read(a.store)
    h._homes_due_again(name, branch)
    assert h._swept_on == {root: NOW.date()}, "still not its to do"
    h._homes_rec().update(id=a.me.id, repos={})
    h._homes_due_again(name, branch)
    assert h._swept_on == {} and h.rank_store.state["flushed"] == []


class _Ranks:
    def __init__(self) -> None:
        self.lock, self.state = threading.Lock(), {"flushed": [["r#TD-1", "0|1"]]}

    def load(self) -> dict:
        return dict(self.state)

    def save(self, state: dict) -> None:
        self.state = state


async def test_a_record_with_no_repo_asks_nothing_of_the_directory_the_agent_stands_in():
    """`""` as a root read whatever repo the process stood in, and left that repo's answer on the duty (TD-3959)."""
    asked: list[str] = []

    async def homes_call(root: str, op: str, **_kw) -> str:
        asked.append(root)
        return "no"

    stub = SimpleNamespace(_homes=homes_call, _homes_held_now=lambda _repo: None)
    assert await agent_homes.HomesMixin._does_shared_work(stub, "") is True
    assert asked == []
