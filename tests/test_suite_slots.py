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
