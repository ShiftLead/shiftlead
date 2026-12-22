"""TD-2931, design §6 *Suites at once*, *A session runs one test run at a time* (TD-2871): a session's test runs go one
at a time whatever their size, by an exclusive `flock` on its scratch's `.test-run.lock`; a run outside a session,
inside a test or inside a precheck takes none; a holder killed frees it; a scratch unable to hold it warns, and runs."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import conftest
import pytest
from conftest import RUN_LOCK, _proc_start, _take_run_lock, wait_for_sync
from test_suite_slots import slot_tree  # noqa: F401  (a fixture)

HERE = Path(__file__).parent


class _Rep:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write_line(self, line: str) -> None:
        self.lines.append(line)

    def flush(self) -> None:
        pass


def _config():
    rep = _Rep()

    class Plugins:
        @staticmethod
        def get_plugin(name):
            return rep if name == "terminalreporter" else None

    class Cfg:
        pluginmanager = Plugins

    cfg = Cfg()
    cfg.rep = rep
    return cfg


@pytest.fixture
def session(tmp_path, monkeypatch):
    """A run as a session's: its id and scratch set, outside any test's variable and any holder's."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("SHIFTLEAD_SESSION", "sess-1")
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(scratch))
    monkeypatch.delenv("CADENCE_SUITE_SLOT", raising=False)
    cfgs = []
    yield {"scratch": scratch, "lock": scratch / RUN_LOCK, "cfgs": cfgs}
    for cfg in cfgs:
        fd = getattr(cfg, "_run_lock_fd", None)
        if fd is not None:
            with suppress(OSError):
                os.close(fd)


def _take(session, inside_a_test: bool = False, **kw):
    """`_take_run_lock` as the controller calls it: pytest sets `PYTEST_CURRENT_TEST` for this test's own call, so it
    is set only where the case asks for a run inside a test."""
    cfg = _config()
    session["cfgs"].append(cfg)
    mine = os.environ.pop("PYTEST_CURRENT_TEST", None)
    if inside_a_test:
        os.environ["PYTEST_CURRENT_TEST"] = "t.py::t (call)"
    try:
        _take_run_lock(cfg, **kw)
    finally:
        os.environ.pop("PYTEST_CURRENT_TEST", None)
        if mine is not None:
            os.environ["PYTEST_CURRENT_TEST"] = mine
    return cfg


HOLDER = """
import fcntl, json, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)
fcntl.flock(fd, fcntl.LOCK_EX)
stat = open(f"/proc/{os.getpid()}/stat").read()
rec = {"pid": os.getpid(), "start": int(stat.rsplit(")", 1)[1].split()[19]), "argv": "pytest -x tests/test_held.py"}
os.ftruncate(fd, 0)
os.pwrite(fd, json.dumps(rec).encode(), 0)
print("held", flush=True)
time.sleep(120)
"""


def test_a_sessions_run_takes_the_lock_and_names_itself_in_it(session):
    cfg = _take(session)
    assert isinstance(cfg._run_lock_fd, int)
    rec = json.loads(session["lock"].read_text())
    assert rec["pid"] == os.getpid() and rec["start"] == _proc_start(os.getpid())
    assert rec["argv"] == " ".join(sys.argv)[:200]
    assert cfg.rep.lines == []


def test_a_held_lock_is_waited_for_said_and_freed_by_a_kill(session):
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(session["lock"])], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        sleeps = []

        def sleep(s):
            sleeps.append(s)
            if len(sleeps) == 2:
                holder.send_signal(signal.SIGKILL)
                holder.wait(timeout=10)

        cfg = _take(session, sleep=sleep)
    finally:
        with suppress(OSError):
            holder.kill()
        holder.wait(timeout=10)
    assert sleeps == [5.0, 5.0]
    assert cfg.rep.lines[0] == (
        f"waiting for this session's other test run: pid {holder.pid}, 0m (pytest -x tests/test_held.py), 0m so far"
        " — a session runs one test run at a time"
    )
    assert len(cfg.rep.lines) == 2 and cfg.rep.lines[1].startswith("test run lock: taken after waiting")
    assert json.loads(session["lock"].read_text())["pid"] == os.getpid()


def test_a_waiter_names_no_holder_whose_process_is_gone(session, monkeypatch):
    session["lock"].write_text(json.dumps({"pid": 999999999, "start": 1, "argv": "pytest"}))
    import fcntl

    other = os.open(session["lock"], os.O_RDWR)  # another open file of this process holds it
    fcntl.flock(other, fcntl.LOCK_EX)

    def sleep(_s):
        os.close(other)

    cfg = _take(session, sleep=sleep)
    assert cfg.rep.lines[0].startswith("waiting for this session's other test run: another run, 0m so far")
    assert hasattr(cfg, "_run_lock_fd")


def test_the_waiting_line_is_said_each_minute(session, monkeypatch):
    import fcntl

    other = os.open(session["lock"], os.O_RDWR | os.O_CREAT)
    fcntl.flock(other, fcntl.LOCK_EX)
    clock = [1000.0]
    monkeypatch.setattr(conftest.time, "monotonic", lambda: clock[0])
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock[0] += s
        if len(sleeps) == 25:  # two minutes and five seconds
            os.close(other)

    cfg = _take(session, sleep=sleep)
    waits = [line for line in cfg.rep.lines if line.startswith("waiting")]
    assert [w.split(", ")[-1].split(" —")[0] for w in waits] == ["0m so far", "1m so far", "2m so far"]


@pytest.mark.parametrize(
    "unset, inside",
    [("SHIFTLEAD_SESSION", False), ("SHIFTLEAD_SCRATCH", False), (None, True)],
    ids=["outside-a-session", "no-scratch", "inside-a-test"],
)
def test_a_run_outside_a_session_or_inside_a_test_takes_no_lock(session, monkeypatch, unset, inside):
    if unset:
        monkeypatch.delenv(unset)
    cfg = _take(session, inside_a_test=inside)
    assert not hasattr(cfg, "_run_lock_fd")
    assert not session["lock"].exists() and cfg.rep.lines == []


def test_a_run_inside_a_live_suite_slot_holder_takes_no_lock(session, slot_tree, monkeypatch):  # noqa: F811
    holder = slot_tree["mod"].take("PR 1", repo="shiftlead", say=lambda _: None)
    try:
        monkeypatch.setenv(*next(iter(holder.env().items())))
        cfg = _take(session)
        assert not hasattr(cfg, "_run_lock_fd") and not session["lock"].exists()
    finally:
        holder.release()
    cfg = _take(session)  # the slot its variable names is no longer held: the run is the session's own
    assert hasattr(cfg, "_run_lock_fd")


def test_without_the_slot_module_a_live_holders_variable_is_read_by_its_process(session, monkeypatch):
    monkeypatch.setattr(conftest, "_suite_slot_module", lambda: None)
    monkeypatch.setenv("CADENCE_SUITE_SLOT", f"0:{os.getpid()}:{_proc_start(os.getpid())}")
    assert not hasattr(_take(session), "_run_lock_fd")
    monkeypatch.setenv("CADENCE_SUITE_SLOT", f"0:{os.getpid()}:1")
    assert hasattr(_take(session), "_run_lock_fd")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only directory")
def test_a_scratch_that_cannot_hold_the_lock_warns_once_and_the_run_goes_on(session):
    session["scratch"].chmod(0o555)
    try:
        cfg = _take(session)
    finally:
        session["scratch"].chmod(0o755)
    assert not hasattr(cfg, "_run_lock_fd")
    assert len(cfg.rep.lines) == 1
    assert cfg.rep.lines[0].startswith(f"test run lock: cannot use {session['lock']} (")
    assert cfg.rep.lines[0].endswith("— this run is uncounted")


# Two real runs of one session (TD-2931's *Done when*): this suite's conftest as a plugin, outside any worker of this
# run, the first holding its test until the test here lets it go.

HOLD = """
import os, pathlib, time

def test_hold():
    d = pathlib.Path(os.environ["RUN_LOCK_TEST_DIR"])
    who = os.environ["RUN_LOCK_TEST_WHO"]
    (d / f"started-{who}").write_text(str(time.time()))
    while who == "a" and not (d / "release").exists():
        time.sleep(0.1)
"""


def test_two_runs_of_one_session_go_one_after_the_other_the_second_saying_why(tmp_path, bare):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    work = tmp_path / "w"
    work.mkdir()
    (work / "test_hold.py").write_text(HOLD)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "CADENCE_SUITE_SLOT", "GIT_TEMPLATE"))}
    env |= {
        "SHIFTLEAD_SESSION": "sess-two-runs",
        "SHIFTLEAD_SCRATCH": str(scratch),
        "RUN_LOCK_TEST_DIR": str(tmp_path),
        "PYTHONPATH": os.pathsep.join([str(HERE), str(HERE.parent / "src"), env.get("PYTHONPATH", "")]),
    }
    procs: dict[str, subprocess.Popen] = {}

    def start(who: str) -> Path:
        log = tmp_path / f"{who}.log"
        procs[who] = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "-p", "no:cacheprovider", "-c", os.devnull]
            + ["--rootdir", str(work), f"--basetemp={bare / f'bt-{who}'}", str(work / "test_hold.py")],
            cwd=work,
            env={**env, "RUN_LOCK_TEST_WHO": who},
            stdout=log.open("w"),
            stderr=subprocess.STDOUT,
        )
        return log

    try:
        log_a = start("a")
        assert wait_for_sync(lambda: (tmp_path / "started-a").exists() or procs["a"].poll() is not None, 60.0)
        assert (tmp_path / "started-a").exists(), log_a.read_text()
        log_b = start("b")
        line = f"waiting for this session's other test run: pid {procs['a'].pid}, "
        assert wait_for_sync(lambda: line in log_b.read_text() or procs["b"].poll() is not None, 60.0)
        assert line in log_b.read_text(), log_b.read_text()
        assert "a session runs one test run at a time" in log_b.read_text()
        time.sleep(1.0)
        assert not (tmp_path / "started-b").exists() and procs["b"].poll() is None
        released = time.time()
        (tmp_path / "release").write_text("")
        assert procs["a"].wait(timeout=60) == 0, log_a.read_text()
        assert procs["b"].wait(timeout=60) == 0, log_b.read_text()
        assert float((tmp_path / "started-b").read_text()) > released
        assert "waiting for this session's other test run" not in log_a.read_text()
        conftest.assert_unlisted_in_real_seat(bare / "bt-a", bare / "bt-b")
    finally:
        for p in procs.values():
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)


def test_a_run_waiting_for_its_sessions_lock_holds_no_suite_slot(session, slot_tree, tmp_path, monkeypatch):  # noqa: F811
    """TD-3007: `pytest_sessionstart` takes the session's lock before the suite slot, so a suite of four workers that
    waits for its session's other run holds none of the machine's slots while it waits, and takes one once it runs."""
    import fcntl
    from functools import partial

    other = os.open(session["lock"], os.O_RDWR | os.O_CREAT)  # the session's other run holds the lock
    fcntl.flock(other, fcntl.LOCK_EX)
    cfg = _config()
    session["cfgs"].append(cfg)
    cfg.option = type("Opt", (), {"numprocesses": 4})
    cfg._tmp_path_factory = type("F", (), {"getbasetemp": staticmethod(lambda: tmp_path / "bt")})
    seen = []

    def sleep(_s):
        seen.append((getattr(cfg, "_suite_slot", None), slot_tree["mod"].holders(slot_tree["dir"])))
        os.close(other)

    monkeypatch.setattr(conftest, "_take_run_lock", partial(conftest._take_run_lock, sleep=sleep))
    for name in ("_temp_os_home", "sweep_dead_pytest_runs", "_mark_run", "make_git_template"):
        monkeypatch.setattr(conftest, name, lambda *a, **k: None)
    for var in ("PYTEST_XDIST_WORKER", "PYTEST_CURRENT_TEST"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CADENCE_SUITE_DIR", str(slot_tree["dir"]))  # restored after: the hook sets both
    monkeypatch.setenv("GIT_TEMPLATE_DIR", os.environ.get("GIT_TEMPLATE_DIR", ""))
    try:
        conftest.pytest_sessionstart(type("S", (), {"config": cfg}))
        assert seen == [(None, [])], "a run waiting for its session's lock held a suite slot"
        assert isinstance(cfg._run_lock_fd, int) and cfg._suite_slot is not None
        assert [h["slot"] for h in slot_tree["mod"].holders(slot_tree["dir"])] == [cfg._suite_slot.path.name]
    finally:
        slot = getattr(cfg, "_suite_slot", None)
        if slot is not None:
            slot.release()
