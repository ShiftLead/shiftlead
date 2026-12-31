"""The home lands the gate sweep's lifts (design §4.4 *The sweep's lifts land together*, TD-3509, TD-3632): whose a
lifts PR is to land, its precheck, the merge gate, the merge, the one rewrite, and what each head is judged. The
sweep that writes the PR is tested in `test_gate_sweep.py`; here `gh`, the gate and the precheck are stubbed, so no
test reaches a forge."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks

import shiftlead
from sessionorc import agent_lifts, cadence, gatesweep, promote, reports, seams, sync, witness, workorders

HEAD, BASE = "a" * 40, "b" * 40
ROOT = "/r/shiftlead"
BRANCH = "lifts/2026-11-05T0607Z"


def _ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat()


def _pr(n: int = 7, **over) -> dict:
    pr = {
        "number": n,
        "title": "ledger: gate sweep 2026-11-05 — 3 gates lifted",
        "url": f"https://github.com/o/r/pull/{n}",
        "branch": BRANCH,
        "head": HEAD,
        "author": "me",
        "draft": False,
        "conflicting": False,
        "checks": "green",
        "failing": [],
        "fork": False,
        "created": _ago(minutes=10),
        "prechecked": True,
    }
    return {**pr, **over}


def _entry(**over) -> dict:
    return {"head": HEAD, "at": _ago(minutes=10), "verdict": "", "why": "", "tries": 0, **over}


@pytest.fixture
async def agent(agent):
    await park_ticks(agent)
    return agent


@pytest.fixture
def out(agent, monkeypatch):  # noqa: C901 — TD-3730
    """Every outward call of the pass, recorded and answered from `state`."""
    state = {
        "verdict": (True, None),
        "gate": {"verdict": "pass", "failed": []},
        "land": None,
        "head": (HEAD, "open"),
        "reviewed": False,
        "held": False,
        "jobs": frozenset(),
        "login": "me",
        "command": (None, None),
        "blocked": None,
        "start": ({"pid": 1}, None),
        "fetch": True,
        "close": None,
        "run": None,  # precheck-pr.json
        "calls": [],
    }

    def call(name, *a):
        state["calls"].append((name, *a))

    class Body:
        conflicts = staticmethod(lambda why: "conflict" in (why or ""))

        @staticmethod
        def call(root, host_config=None):
            call("pair", host_config)

            def gate(pr, head):
                call("gate", pr, head)
                got = state["gate"]
                if isinstance(got, Exception):
                    raise got
                return got

            def land(pr, head):
                call("land", pr, head)
                return state["land"]

            return gate, land

    async def jobs(root):
        return state["jobs"]

    async def reread(root, **kw):
        call("reread", root)
        return True

    async def resweep(root):
        call("resweep", root)

    def fetch(root, *a):
        call("fetch", root)
        return workorders.Fetched(state["fetch"], "main")

    def close(root, n, branch):
        call("close", n, branch)
        return state["close"]

    def start(root, repo, n, sha):
        call("start", n, sha)
        return state["start"]

    monkeypatch.setattr(agent_lifts, "home_call", lambda name: Body)
    monkeypatch.setattr(cadence, "sweep_lifts", lambda root: state["verdict"])
    monkeypatch.setattr(cadence, "head", lambda root, n: state["head"])
    monkeypatch.setattr(cadence, "precheck_command", lambda root, rev: state["command"])
    monkeypatch.setattr(sync, "reviewed", lambda root, n: state["reviewed"])
    monkeypatch.setattr(sync, "close", close)
    monkeypatch.setattr(sync, "precheck_blocked", lambda root, repo: state["blocked"])
    monkeypatch.setattr(promote, "start_precheck_pr", start)
    monkeypatch.setattr(promote, "precheck_pr_bound", lambda *a: None)
    monkeypatch.setattr(promote, "precheck_pr_run", lambda repo: state["run"])
    monkeypatch.setattr(promote, "precheck_run", lambda repo: None)
    monkeypatch.setattr(promote, "_going", lambda f: False)
    monkeypatch.setattr(promote, "_write", lambda path, f: state.update(run=f))
    monkeypatch.setattr(promote, "clear", lambda repo, name: state.update(run=None))
    monkeypatch.setattr(agent, "_sync_on", lambda: {})
    monkeypatch.setattr(workorders, "default_branch", lambda root: "main")
    monkeypatch.setattr(workorders, "fetch_origin", fetch)
    monkeypatch.setattr(agent, "_home_login", lambda remote: state["login"])
    monkeypatch.setattr(agent, "_sync_jobs", jobs)
    monkeypatch.setattr(agent, "_sync_held_by", lambda root, pr, jobs=frozenset(): state["held"])
    monkeypatch.setattr(agent, "_reread_board", reread)
    monkeypatch.setattr(agent, "_lift_resweep", resweep)
    return state


def _set(agent, pr: dict | None = None, entry: dict | None = None) -> None:
    prs = [pr] if pr is not None else []
    agent._repos[ROOT] = {
        "remote": "git@github.com:o/r.git",
        "prs": {"open": prs, "at": _ago(seconds=1)},
        "lifts": {BRANCH: entry if entry is not None else _entry()},
    }


def _kept(agent) -> dict:
    return agent._repos[ROOT]["lifts"].get(BRANCH) or {}


def _names(out) -> list[str]:
    return [c[0] for c in out["calls"]]


async def test_a_green_head_passes_the_gate_and_is_merged_with_the_homes_host_file_and_no_session(agent, out):
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    assert _names(out) == ["pair", "gate", "land", "reread"]
    assert out["calls"][0] == ("pair", witness.host_file()), "a host-log gate is read again from the home's own file"
    assert _kept(agent)["verdict"] == "merged"
    out["calls"].clear()
    await agent._lifts_repo(ROOT)
    assert out["calls"] == [], "a head with a verdict is never gated again"


async def test_the_home_that_wrote_a_lift_lands_it_whoever_does_the_shared_work(agent, out, monkeypatch):
    """§4.4c *The home that wrote a lift lands it* (TD-4141): landing is no duty of the shared work."""
    asked: list[str] = []

    async def does(root):
        asked.append(root)
        return False

    monkeypatch.setattr(agent, "_does_shared_work", does)
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    assert _names(out) == ["pair", "gate", "land", "reread"] and asked == []
    assert out["calls"][0] == ("pair", witness.host_file())
    assert _kept(agent)["verdict"] == "merged"

    # the other home: the same pull request open, and an entry for another of its own, none for this one
    out.update(calls=[], command=("true", None))
    for over in ({"prechecked": False, "checks": "none"}, {"conflicting": True}, {}):
        _set(agent, _pr(**over))
        agent._repos[ROOT]["lifts"] = {"lifts/2026-11-05T0700Z": _entry()}
        await agent._lifts_repo(ROOT)
    assert not {"start", "gate", "land", "close", "resweep"} & set(_names(out))


@pytest.mark.parametrize(
    "why",
    [
        {"verdict": (False, None)},  # a pin with no verdict
        {"verdict": (None, "no tree")},  # no answer
        {"reviewed": True},
        {"held": True},
        {"reviewed": None},
        {"jobs": None},
        {"login": None},
    ],
    ids=["no-verdict-word", "unread-pin", "reviewed", "held", "unread-comments", "unread-jobs", "unread-login"],
)
async def test_nothing_is_done_to_one_that_is_not_the_homes_to_land(agent, out, why):
    out.update(why)
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    assert not {"gate", "land", "start", "close"} & set(_names(out))
    assert _kept(agent)["verdict"] == ""


@pytest.mark.parametrize(
    "over",
    [{"author": "mallory"}, {"fork": True}, {"draft": True}, {"head": BASE}, {"branch": "lifts/2026-11-05T0700Z"}],
    ids=["another-login", "fork", "draft", "head-moved", "no-entry"],
)
async def test_nor_one_the_home_did_not_write_or_another_wrote(agent, out, over):
    _set(agent, _pr(**over))
    await agent._lifts_repo(ROOT)
    assert not {"gate", "land", "start", "close"} & set(_names(out))


async def test_an_unserved_repo_is_left_to_the_person(agent, out, monkeypatch):
    monkeypatch.setattr(agent_lifts.seams_mod, "unserved", lambda reading, **kw: ["no cadence"])
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    assert out["calls"] == []


async def test_one_taken_between_the_gate_and_the_merge_is_not_merged(agent, out, monkeypatch):
    held = iter([False, True])
    monkeypatch.setattr(agent, "_sync_held_by", lambda root, pr, jobs=frozenset(): next(held))
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    assert "gate" in _names(out) and "land" not in _names(out)


async def test_a_refused_head_is_not_gated_again(agent, out):
    out["gate"] = {"verdict": "fail", "failed": ["gates"]}
    _set(agent, _pr())
    await agent._lifts_repo(ROOT)
    await agent._lifts_repo(ROOT)
    assert _names(out).count("gate") == 1
    assert _kept(agent) | {"at": ""} == _entry(verdict="refused", why="gates") | {"at": ""}


@pytest.mark.parametrize("gate", [None, RuntimeError("boom"), {"verdict": "unknown"}], ids=["none", "raises", "odd"])
async def test_three_passes_with_no_answer_are_an_error(agent, out, gate):
    out["gate"] = gate
    _set(agent, _pr())
    for _ in range(5):
        await agent._lifts_repo(ROOT)
    assert _names(out).count("gate") == 3
    assert (_kept(agent)["verdict"], _kept(agent)["tries"]) == ("error", 3)


async def test_a_precheck_that_cannot_start_waits_uncounted_and_says_why_and_a_red_one_is_not_gated(agent, out):
    out["command"] = ("pytest", None)
    out["blocked"] = "a precheck of shiftlead is running"
    _set(agent, _pr(checks="none", prechecked=False))
    for _ in range(5):
        await agent._lifts_repo(ROOT)
    assert (_kept(agent)["why"], _kept(agent)["tries"], _kept(agent)["verdict"]) == (out["blocked"], 0, "")
    out["blocked"] = None
    await agent._lifts_repo(ROOT)
    assert ("start", 7, HEAD) in out["calls"] and _kept(agent)["why"] == ""
    out["calls"].clear()
    _set(agent, _pr(checks="red", failing=["cadence/precheck"]))
    await agent._lifts_repo(ROOT)
    assert out["calls"] == [], "a red head is left"
    _set(agent, _pr(checks="green"))  # run again to green, by a session or the person
    await agent._lifts_repo(ROOT)
    assert "land" in _names(out)


def _skipped_head() -> dict:
    """The row of a head whose one check run was skipped (`ci.yml`'s `test` on a branch of this repo), as the
    reading folds it."""
    rollup = [{"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "SKIPPED"}]
    checks, failing = reports.fold_checks(rollup)
    return _pr(checks=checks, failing=failing, prechecked=reports.prechecked(rollup))


async def test_a_head_whose_only_check_was_skipped_is_prechecked_before_the_gate(agent, out):
    out["command"] = ("pytest", None)
    _set(agent, _skipped_head())
    await agent._lifts_repo(ROOT)
    assert ("start", 7, HEAD) in out["calls"] and "gate" not in _names(out)


async def test_a_green_lift_in_a_repo_with_no_precheck_is_gated_and_worded_as_the_gates(agent, out):
    out["gate"] = None
    _set(agent, _skipped_head())
    await agent._lifts_repo(ROOT)
    assert "start" not in _names(out) and "gate" in _names(out)
    [row] = workorders.mark_lifts([_skipped_head()], agent._repos[ROOT]["lifts"])
    assert workorders.lifts_why(row) == "the merge check gave no answer: the merge check gave no reading"


async def test_a_precheck_that_records_nothing_is_counted_in_the_lifts_entry(agent, monkeypatch):
    pr = _pr(checks="none", prechecked=False)
    lifts = {BRANCH: _entry()}
    monkeypatch.setattr(promote, "precheck_pr_bound", lambda *a: None)
    monkeypatch.setattr(promote, "precheck_pr_run", lambda repo: {"pid": 1, "pr": 7, "sha": HEAD})
    monkeypatch.setattr(promote, "_going", lambda f: False)
    monkeypatch.setattr(promote, "_write", lambda *a: None)
    at = datetime.now(UTC).isoformat()
    sync_book: dict = {}
    assert sync.tend_precheck(ROOT, "shiftlead", [pr], sync_book, at, lifts=lifts) == "7"
    assert lifts[BRANCH]["tries"] == 1 and "recorded nothing" in lifts[BRANCH]["why"] and not sync_book
    assert sync.tend_precheck(ROOT, "shiftlead", [pr], sync_book, at) is None, "the sync pass counts none of it"
    assert not sync_book


async def test_a_precheck_that_recorded_nothing_is_not_worded_as_the_gates_once_the_head_is_green(agent, out):
    out["command"] = ("pytest", None)
    out["run"] = _ended(7)
    _set(agent, _pr(checks="none", prechecked=False))
    await agent._lifts_repo(ROOT)  # counted
    [row] = workorders.mark_lifts([_pr(checks="green")], agent._repos[ROOT]["lifts"])
    assert workorders.lifts_why(row) == "review and merge it"
    out["blocked"] = "a precheck of shiftlead is running"
    await agent._lifts_repo(ROOT)  # waits, its one try kept
    out["reviewed"] = True
    _set(agent, _pr(checks="green"), _kept(agent))
    await agent._lifts_repo(ROOT)
    [row] = workorders.mark_lifts([_pr(checks="green")], agent._repos[ROOT]["lifts"])
    assert _kept(agent)["tries"] == 1 and workorders.lifts_why(row) == "review and merge it"


async def test_a_gate_with_no_answer_is_worded_as_one_after_a_precheck_waited(agent, out):
    out["gate"] = None
    _set(agent, _pr(), _entry(why="a precheck of shiftlead is running", precheck_why=True))
    await agent._lifts_repo(ROOT)
    [row] = workorders.mark_lifts([_pr()], agent._repos[ROOT]["lifts"])
    assert workorders.lifts_why(row) == "the merge check gave no answer: the merge check gave no reading"


def _ended(n: int) -> dict:
    return {"pid": 1, "pr": n, "sha": HEAD}


async def test_a_counted_run_leaves_its_lift_waiting_for_the_rest_of_the_pass(agent, out):
    out["command"] = ("pytest", None)
    out["run"] = _ended(7)
    _set(agent, _pr(checks="none", prechecked=False))
    await agent._lifts_repo(ROOT)
    assert _kept(agent)["tries"] == 1 and "start" not in _names(out)
    await agent._lifts_repo(ROOT)
    assert "start" in _names(out), "a later pass starts a new one"


@pytest.mark.parametrize("needs_precheck", [False, True], ids=["lift-judged", "lift-wants-a-precheck"])
async def test_a_sync_prs_ended_run_is_left_to_the_sync_pass_and_counted_there(agent, out, monkeypatch, needs_precheck):
    out["command"] = ("pytest", None)
    out["run"] = _ended(9)
    sync_pr = _pr(9, branch="cadence-sync/x", checks="none", prechecked=False, sync=True)
    lift = _pr(checks="none", prechecked=False)
    _set(agent, lift, _entry() if needs_precheck else _entry(verdict="refused", why="gates"))
    agent._repos[ROOT]["prs"]["open"] = [lift, sync_pr]
    monkeypatch.setattr(agent, "_sync_on", lambda: {"shiftlead": True})
    monkeypatch.setattr(cadence, "gate", lambda root: "gate")
    monkeypatch.setattr(seams, "unserved", lambda reading, **kw: [])
    await agent._lifts_repo(ROOT)
    assert "start" not in _names(out), "its count is not written over by a new run"
    await agent._sync_repo(ROOT, True, [])
    got = agent._repos[ROOT]["sync"]["9"]
    assert got["tries"] == 1 and "recorded nothing" in got["why"]
    out["calls"].clear()
    await agent._lifts_repo(ROOT)
    assert ("start", 7, HEAD) in out["calls"] if needs_precheck else "start" not in _names(out)


async def test_with_sync_off_a_sync_prs_ended_run_holds_no_lift_back(agent, out, monkeypatch):
    out["command"] = ("pytest", None)
    out["run"] = _ended(9)
    lift = _pr(checks="none", prechecked=False)
    _set(agent, lift)
    agent._repos[ROOT]["prs"]["open"] = [lift, _pr(9, branch="cadence-sync/x", checks="none", prechecked=False)]
    monkeypatch.setattr(agent, "_sync_on", lambda: {"shiftlead": False})
    await agent._lifts_repo(ROOT)
    assert ("start", 7, HEAD) in out["calls"]


@pytest.mark.parametrize(
    "cause",
    [{"conflicting": True}, {"review": True}, {"land": "Pull request has merge conflicts"}],
    ids=["conflicting", "review-row-alone", "conflict-at-merge"],
)
async def test_a_conflict_or_the_review_row_alone_is_written_again_once_on_a_fetched_clone(agent, out, cause):
    if cause.get("review"):
        out["gate"] = {"verdict": "fail", "failed": ["review"]}
    out["land"] = cause.get("land")
    _set(agent, _pr(conflicting=bool(cause.get("conflicting"))))
    await agent._lifts_repo(ROOT)
    names = _names(out)
    assert names.index("fetch") < names.index("close") < names.index("resweep")
    assert ("close", 7, BRANCH) in out["calls"]
    assert _kept(agent)["verdict"] == "rewritten" and _kept(agent)["closed"] is True
    out["calls"].clear()
    _set(agent, _pr(conflicting=bool(cause.get("conflicting"))), _entry(again=True))  # the one written in its place
    await agent._lifts_repo(ROOT)
    assert not {"close", "resweep"} & set(_names(out)), "the second is left open"


async def test_past_its_hour_a_conflicting_one_is_never_closed(agent, out):
    _set(agent, _pr(conflicting=True, created=_ago(hours=2)))
    await agent._lifts_repo(ROOT)
    assert not {"fetch", "close", "gate"} & set(_names(out))


async def test_a_fetch_that_fails_closes_nothing_and_is_tried_again(agent, out):
    out["fetch"] = False
    _set(agent, _pr(conflicting=True))
    await agent._lifts_repo(ROOT)
    assert "close" not in _names(out) and _kept(agent)["verdict"] == ""
    out["fetch"] = True
    await agent._lifts_repo(ROOT)
    assert ("close", 7, BRANCH) in out["calls"]


async def test_a_restart_between_the_mark_and_the_sweep_finishes_it(agent, out):
    _set(agent, None, _entry(verdict="rewritten", closed=True))  # closed, its sweep never run
    await agent._lifts_repo(ROOT)
    assert _names(out) == ["fetch", "resweep"], "a later pass fetches again before it sweeps"
    out["calls"].clear()
    out["fetch"] = False
    await agent._lifts_repo(ROOT)
    assert _names(out) == ["fetch"] and _kept(agent)["verdict"] == "rewritten", "a failed fetch sweeps nothing"
    out["fetch"] = True
    out["calls"].clear()
    _set(agent, _pr(), _entry(verdict="rewritten"))  # marked, the close never made
    await agent._lifts_repo(ROOT)
    assert ("close", 7, BRANCH) in out["calls"] and "resweep" in _names(out)


async def test_a_restart_between_the_push_and_the_opening_keeps_the_entry_until_a_later_reading(agent, out):
    _set(agent, None, _entry())
    await agent._lifts_repo(ROOT)
    assert _kept(agent), "a reading taken before the home first looked proves nothing"
    agent._repos[ROOT]["prs"] = {"open": [], "at": (datetime.now(UTC) + timedelta(seconds=5)).isoformat()}
    await agent._lifts_repo(ROOT)
    assert not _kept(agent)


async def test_an_entry_stays_while_its_sweep_runs_and_goes_once_a_later_reading_lacks_it(agent, out):
    _set(agent, None, _entry(ended=_ago(minutes=1)))
    agent._sweeping.add(ROOT)
    await agent._lifts_repo(ROOT)
    assert _kept(agent)
    agent._sweeping.discard(ROOT)
    await agent._lifts_repo(ROOT)
    assert not _kept(agent)


async def test_the_sweeps_thread_saves_the_entry_and_a_pass_that_ends_stamps_it(agent):
    import asyncio

    agent._repos[ROOT] = {"lifts": {BRANCH: _entry(verdict="rewritten", closed=True)}}
    save = agent._lift_saver(ROOT, True)
    await asyncio.to_thread(save, BRANCH, _entry())
    assert _kept(agent) == _entry(at=_kept(agent)["at"], again=True), "a new head's entry is whole"
    await agent._lift_pass_ended(ROOT, set())
    assert _kept(agent)["ended"]


async def test_a_pass_that_ended_drops_the_rewritten_one_it_followed(agent):
    agent._repos[ROOT] = {"lifts": {BRANCH: _entry(verdict="rewritten", closed=True)}}
    await agent._lift_pass_ended(ROOT, set())
    assert _kept(agent), "a sweep that gave no reading is tried again"
    await agent._lift_pass_ended(ROOT, agent._lift_closed(ROOT))
    assert not _kept(agent)


async def test_the_pass_runs_with_sync_off(agent, out, monkeypatch):
    _set(agent, _pr())
    monkeypatch.setattr(agent, "_sync_on", lambda: {"shiftlead": False})
    monkeypatch.setattr(
        agent_lifts.hosts, "local_host", lambda: type("H", (), {"name": "here", "repos": staticmethod(list)})()
    )
    monkeypatch.setattr(cadence, "gate", lambda root: None)
    await agent._sync_pass()
    assert "land" in _names(out)


async def test_one_closed_while_its_own_sweep_runs_waits_for_a_pass_of_its_own(agent, monkeypatch):
    """The sweep's board items follow its lifts, so a conflict can close the PR before the sweep ends."""
    agent._repos[ROOT] = {"lifts": {BRANCH: _entry()}}
    closes = [True]  # during the first sweep alone

    def sweep(*a, **kw):
        if closes and closes.pop():
            entry = agent._repos[ROOT]["lifts"][BRANCH]
            agent._repos[ROOT]["lifts"] = {BRANCH: {**entry, "verdict": "rewritten", "closed": True}}
        return {}, None

    async def nothing(*a):
        return {}

    monkeypatch.setattr(gatesweep, "eligible", lambda root: (True, None))
    monkeypatch.setattr(gatesweep, "sweep", sweep)
    monkeypatch.setattr(gatesweep, "summary", lambda got: "")
    monkeypatch.setattr(agent, "_lift_sweep_args", nothing)
    monkeypatch.setattr(agent, "_host_log_args", nothing)
    today = datetime.now(UTC).date()
    await agent._sweep_root(ROOT, [], today, "host")
    assert _kept(agent)["verdict"] == "rewritten", "the sweep that wrote it did not follow its close"
    await agent._sweep_root(ROOT, [], today, "host", again=True)
    assert not _kept(agent)


async def test_the_daily_pass_leaves_a_root_a_rewrite_is_sweeping(agent, monkeypatch):
    agent._repos = {ROOT: {}}
    ran: list[str] = []

    async def sweep_root(root, *a, **kw):
        ran.append(root)

    monkeypatch.setattr(agent, "_sweep_root", sweep_root)
    agent._sweeping.add(ROOT)
    await agent._sweep_pass(datetime.now(UTC).date())
    assert ran == [] and ROOT in agent._sweeping and ROOT not in agent._swept_on
    agent._sweep_done(ROOT)
    await agent._sweep_pass(datetime.now(UTC).date())
    assert ran == [ROOT]


async def test_a_live_ref_that_moves_during_a_rewrite_makes_the_repo_due_again(agent, monkeypatch):
    async def sweep_root(root, *a, **kw):
        agent._live_ref_moved([root])

    monkeypatch.setattr(agent, "_sweep_root", sweep_root)
    agent._swept_on[ROOT] = datetime.now(UTC).date()
    await agent._lift_resweep(ROOT)
    assert ROOT not in agent._swept_on and ROOT not in agent._resweep


def test_the_lifts_brief_keeps_a_taken_out_lifts_line():
    """`gatesweep.held_by_open` knows a gate a session took out only by its `- lift:` line."""
    brief = Path(shiftlead.__file__).parent / "briefs" / "job" / "pr" / "lifts.md"
    assert "**Leave every `- lift:` line in the body**" in brief.read_text()
