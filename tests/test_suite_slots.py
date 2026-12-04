"""TD-2590, design §6 *Suites at once*: the home's precheck runs are bounded from the suite slot they hold, a run
waiting for one is not killed at the 20-minute bound, one that waits an hour is ended as no failure and its file
dropped so it starts again; and a run by hand of four workers or more is a suite."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import pytest
from conftest import SUITE_WORKERS, _workers

from sessionorc import promote


@pytest.fixture
def slots(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    d = tmp_path / "suites"
    d.mkdir()
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(d))
    procs: list[subprocess.Popen] = []

    def run() -> dict:
        """A going run of this home's, as `_spawn_precheck` writes its file."""
        p = subprocess.Popen(["sleep", "60"], start_new_session=True)
        procs.append(p)
        promote._procs[p.pid] = p
        f = {"sha": "a" * 40, "pid": p.pid, "started": promote.proc_start(p.pid), "sid": f"home:r:x:{p.pid}"}
        return f

    def record(name: str, f: dict, since: float) -> None:
        """A slot or wait file naming `f`'s sid, written by a live process (this one)."""
        me = {"pid": os.getpid(), "start": promote.proc_start(os.getpid())}
        (d / name).write_text(json.dumps({**me, "sid": f["sid"], "repo": "r", "what": "main", "since": since}))

    yield {"dir": d, "run": run, "record": record}
    for p in procs:
        with suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        with suppress(Exception):
            p.wait(timeout=5)
        promote._procs.pop(p.pid, None)


NOW = datetime.now(UTC)


def _at(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def test_a_run_holding_a_slot_is_bounded_from_the_slots_since_not_its_start(slots):
    f = {**slots["run"](), "at": _at(30)}
    slots["record"]("slot-0", f, (NOW - timedelta(minutes=5)).timestamp())
    kind, age = promote.bound_state(f, NOW)
    assert kind == "held" and 290 <= age <= 310
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is f
    assert promote._going(f) and "why" not in f


def test_a_run_waiting_25_minutes_is_not_killed(slots):
    f = {**slots["run"](), "at": _at(25)}
    slots["record"]("wait-1", f, (NOW - timedelta(minutes=25)).timestamp())
    assert promote.bound_state(f, NOW)[0] == "waiting"
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is f and promote._going(f)


def test_a_run_waiting_an_hour_is_ended_as_no_failure_and_its_file_dropped(slots, monkeypatch):
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    f = {**slots["run"](), "at": _at(61)}
    slots["record"]("wait-1", f, (NOW - timedelta(minutes=61)).timestamp())
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote._past_bound("/nonexistent", "r", "precheck", f, NOW) is None
    assert not promote._going(f) and promote.precheck_run("r") is None


def test_a_run_with_no_slot_or_wait_is_bounded_from_its_start_as_before(slots, monkeypatch):
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    f = {**slots["run"](), "at": _at(21)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    assert promote.bound_state(f, NOW)[0] == "plain"
    kept = promote._past_bound("/nonexistent", "r", "precheck", f, NOW)
    assert kept["why"] == "killed at the 20-minute bound" and promote.precheck_run("r")["why"] == kept["why"]


def test_a_dead_holders_slot_file_is_not_read_as_the_runs(slots):
    f = {**slots["run"](), "at": _at(30)}
    (slots["dir"] / "slot-0").write_text(json.dumps({"pid": 999999, "start": 1, "sid": f["sid"], "since": 0}))
    assert promote.bound_state(f, NOW)[0] == "plain"


@pytest.mark.parametrize(("n", "suite"), [(8, True), (4, True), (3, False), (None, False), ("auto", True)])
def test_a_run_of_four_workers_or_more_is_a_suite(n, suite, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 8)

    class Opt:
        numprocesses = n

    class Cfg:
        option = Opt

    assert (_workers(Cfg) >= SUITE_WORKERS) is suite


def test_what_a_run_starts_gets_a_slot_directory_of_its_own():
    real = os.path.join(os.environ["SHIFTLEAD_TEST_REAL_HOME"], ".cache", "agent-cadence", "suites")
    d = os.environ["CADENCE_SUITE_DIR"]
    assert d.endswith("suites") and os.path.normpath(d) != os.path.normpath(real)


def test_a_killed_runs_tree_is_dropped_from_the_precheck_dir(tmp_path, monkeypatch):
    """TD-2626: since agent-cadence's TD-306 the precheck makes its tree in `CADENCE_PRECHECK_DIR`, else
    `/var/tmp/agent-cadence-<uid>`; the home's kill cleanup finds it there, and still under the temp root."""
    repo, pre, tmp = tmp_path / "repo", tmp_path / "pre", tmp_path / "tmp"
    pre.mkdir()
    tmp.mkdir()
    monkeypatch.setenv("CADENCE_PRECHECK_DIR", str(pre))
    monkeypatch.setattr(promote.tempfile, "tempdir", str(tmp))
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    sha = subprocess.run([*g, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    trees = []
    for base in (pre, tmp):
        head = base / f"precheck-{sha[:7]}-abc" / "head"
        subprocess.run([*g, "worktree", "add", "-q", "--detach", str(head), sha], check=True)
        trees.append(head.parent)
    (pre / f"precheck-{sha[:7]}-empty").mkdir()
    keep = pre / "precheck-5-other" / "head"
    keep.mkdir(parents=True)
    assert promote.precheck_roots() == [pre, tmp]
    promote.drop_precheck_tree(repo, sha)
    assert not any(t.exists() for t in trees) and not (pre / f"precheck-{sha[:7]}-empty").exists() and keep.exists()
    listed = subprocess.run([*g, "worktree", "list"], capture_output=True, text=True).stdout
    assert "precheck-" not in listed


def _main_reading(**kw) -> dict:
    return {"main": "a" * 40, "live": "b" * 40, "tree": None, "precheck": "absent", "checks": "unknown", **kw}


def test_a_main_run_waiting_for_a_slot_reads_so_in_place_of_prechecking(slots):
    f = {**slots["run"](), "at": _at(5)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    r = _main_reading(auto=True)
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "prechecking aaaaaaa", False)
    slots["record"]("wait-1", f, NOW.timestamp())
    r = _main_reading(auto=True)
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "main waits for a suite slot", True)
    r["acts"] = promote.acts(r, NOW)
    assert promote.acts_words(r["acts"]) == "main waits for a suite slot — promotes when green"


def test_a_main_run_waiting_for_a_slot_past_two_hours_is_a_standing_wait_told(slots, monkeypatch):
    """The run waits, is ended at the hour and started again, waits again: one wait throughout, and once it
    has stood `PROMOTE_STALE` the readings' pass tells it once, naming the slot."""
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    t0 = NOW - timedelta(minutes=125)
    clock = {"now": t0}

    def started(at: datetime) -> dict:
        f = {**slots["run"](), "at": at.isoformat()}
        promote._write(promote.repo_dir("r") / "precheck.json", f)
        slots["record"](f"wait-{f['pid']}", f, at.timestamp())  # it waits for a slot at once
        return f

    monkeypatch.setattr(promote, "start_precheck", lambda root, repo, sha: (started(clock["now"]), None))
    started(t0)
    told = []
    for minutes in (0, 30, 61, 90, 122, 123):
        clock["now"] = t0 + timedelta(minutes=minutes)
        r = _main_reading(auto=True)
        promote.precheck_on_main("/nonexistent", "r", r, clock["now"])
        assert (r["checks"], r["checks_why"]) == ("pending", "main waits for a suite slot"), minutes
        if text := promote._tell_stale("r", r, clock["now"]):
            told.append((minutes, text))
    why = "checks on main are pending: main waits for a suite slot"
    assert told == [(122, f"auto promote of `r` has waited 2h 2m — {why}")]
    assert promote.stale_words(r["stale"], clock["now"]).endswith(f"— {why}")


def test_a_main_run_waiting_for_a_slot_while_main_moves_is_told_with_its_reason(slots, monkeypatch):
    """Merges land while main's run waits for a slot, so the run's commit is soon not main's head: the reading still
    says the slot (not *no cadence/precheck*), through the hour's restart on the new head, and the wait is told once,
    naming the slot (review of #5327)."""
    monkeypatch.setattr(promote, "PRECHECK_GRACE", 0.2)
    monkeypatch.setattr(promote, "drop_precheck_tree", lambda *a, **k: None)
    t0 = NOW - timedelta(minutes=125)
    clock = {"now": t0}

    def started(at: datetime, sha: str) -> dict:
        f = {**slots["run"](), "sha": sha, "at": at.isoformat()}
        promote._write(promote.repo_dir("r") / "precheck.json", f)
        slots["record"](f"wait-{f['pid']}", f, at.timestamp())  # it waits for a slot at once
        return f

    monkeypatch.setattr(promote, "start_precheck", lambda root, repo, sha: (started(clock["now"], sha), None))
    started(t0, "a" * 40)
    told = []
    for i, minutes in enumerate((0, 30, 61, 62, 90, 122, 123)):
        clock["now"] = t0 + timedelta(minutes=minutes)
        r = _main_reading(auto=True, main="0123456789abcdef"[i + 1] * 40)  # main moves on every pass
        promote.precheck_on_main("/nonexistent", "r", r, clock["now"])
        assert (r["checks"], r["checks_why"], r["suite_wait"]) == ("pending", "main waits for a suite slot", True), (
            minutes
        )
        r["acts"] = promote.acts(r, clock["now"])
        assert promote.acts_words(r["acts"]) == "main waits for a suite slot — promotes when green", minutes
        if text := promote._tell_stale("r", r, clock["now"]):
            told.append((minutes, text))
    why = "checks on main are pending: main waits for a suite slot"
    assert told == [(122, f"auto promote of `r` has waited 2h 2m — {why}")]


def test_a_main_run_on_an_older_commit_that_runs_keeps_the_one_at_a_time_reading(slots):
    f = {**slots["run"](), "at": _at(5)}
    promote._write(promote.repo_dir("r") / "precheck.json", f)
    slots["record"]("slot-0", f, NOW.timestamp())
    r = _main_reading(auto=True, main="c" * 40, checks_why="no cadence/precheck on ccccccc")
    promote.precheck_on_main("/nonexistent", "r", r, NOW)
    assert (r["checks"], r["checks_why"], r["suite_wait"], r["prechecking"]) == (
        "unknown",
        "no cadence/precheck on ccccccc",
        False,
        None,
    )
