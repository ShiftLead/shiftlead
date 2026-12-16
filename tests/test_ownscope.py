"""TD-2577: a precheck the host agent starts runs in a scope and a memory limit of its own, the service alone asking for
one, and where there is no user systemd it starts as before."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sessionorc import agent, cadence, ownscope, promote

pytestmark = pytest.mark.unit


@pytest.fixture
def host(monkeypatch, tmp_path):
    """A `systemd-run` that runs what follows `--` in its own process, as `--scope` does, and notes its options."""
    note = tmp_path / "note"
    fake = tmp_path / "bin" / "systemd-run"
    fake.parent.mkdir()
    fake.write_text(
        f"#!{sys.executable}\nimport os, sys\ni = sys.argv.index('--')\n"
        f"open({str(note)!r}, 'a').write(' '.join(sys.argv[1:i]) + '\\n')\n"
        "if os.environ.get('SCOPE_FAILS'):\n    sys.exit('Failed to connect to bus')\n"
        "os.execvp(sys.argv[i + 1], sys.argv[i + 1:])\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setattr(ownscope, "_used", True)
    monkeypatch.setattr(ownscope, "_answer", None)
    return note


def test_a_run_asks_for_a_scope_with_its_own_limit(host):
    argv, env = ownscope.command(["true"], None)
    assert env is None and argv[-2:] == ["--", "true"] and "--scope" in argv
    asked = {argv[i + 1] for i, a in enumerate(argv[:-2]) if a == "-p"}
    # the swap is bounded too, and a worker the kernel kills ends alone, so precheck.py records the failure (TD-2635)
    assert {"MemoryMax=6G", "MemorySwapMax=1G", "OOMPolicy=continue"} <= asked


def test_a_run_names_a_limit_of_its_own_and_its_text_is_not_expanded(host):
    argv, _env = ownscope.command(["/bin/sh", "-c", 'echo "$X"'], None, "8G")
    assert "MemoryMax=8G" in argv and "--expand-environment=no" in argv and argv[-1] == 'echo "$X"'


def test_the_run_is_the_process_that_was_started_and_its_session_is_its_own(host, monkeypatch, tmp_path):
    """The run's pid, which its file records, is the run's own through the scope."""
    root = tmp_path / "r"
    root.mkdir()
    say = tmp_path / "pid"
    code = f"import os; open({str(say)!r}, 'w').write(f'{{os.getpid()}} {{os.getsid(0)}}')"
    monkeypatch.setattr(cadence, "precheck_script", lambda _r: (([sys.executable, "-c", code], None), None))
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    f, why = promote._spawn_precheck(root, "r", "precheck", {"sha": "a" * 40}, [], "x.log")
    assert why is None and f["started"]
    promote._procs[f["pid"]].wait(20)
    assert say.read_text() == f"{f['pid']} {f['pid']}"
    assert "MemoryMax=6G" in host.read_text()


def test_an_env_of_the_runs_own_keeps_where_the_user_manager_is(host):
    _argv, env = ownscope.command(["true"], {"A": "1"})
    assert env == {"A": "1", "XDG_RUNTIME_DIR": "/run/user/1000"}


def test_where_no_scope_can_be_made_the_run_starts_as_it_is(host, monkeypatch):
    monkeypatch.setenv("SCOPE_FAILS", "1")
    assert ownscope.command(["x"], None) == (["x"], None)
    monkeypatch.setattr(ownscope, "_answer", None)
    monkeypatch.delenv("SCOPE_FAILS")
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert ownscope.command(["x"], {"A": "1"}) == (["x"], {"A": "1"})
    monkeypatch.setattr(ownscope, "_answer", None)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))
    assert ownscope.command(["x"], None) == (["x"], None)


def test_a_no_is_asked_again_after_a_while_and_a_yes_is_kept(host, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ownscope.time, "monotonic", lambda: clock[0])
    monkeypatch.setenv("SCOPE_FAILS", "1")
    assert ownscope.command(["x"], None)[0] == ["x"]
    monkeypatch.delenv("SCOPE_FAILS")
    assert ownscope.command(["x"], None)[0] == ["x"], "a no stands a while"
    clock[0] += ownscope.RETRY
    assert "--scope" in ownscope.command(["x"], None)[0]
    tries = host.read_text().count("--scope")
    clock[0] += ownscope.RETRY * 3
    assert "--scope" in ownscope.command(["x"], None)[0] and host.read_text().count("--scope") == tries, "a yes is kept"


def test_a_kill_reaches_the_runs_whole_scope_and_never_one_it_shares(monkeypatch, tmp_path):
    at = {"7": "/app.slice/run-p7.scope", "8": "/agent.service", "9": "/login.scope", "self": "/login.scope"}
    monkeypatch.setattr(ownscope, "_cgroup", lambda pid: at[str(pid)])
    monkeypatch.setattr(ownscope, "CGROUPS", tmp_path)
    for path in at.values():
        (tmp_path / path.lstrip("/")).mkdir(parents=True, exist_ok=True)
    assert ownscope.kill(7) and (tmp_path / "app.slice/run-p7.scope/cgroup.kill").read_text() == "1"
    assert not ownscope.kill(8) and not ownscope.kill(9)
    assert [p.parent.name for p in tmp_path.rglob("cgroup.kill")] == ["run-p7.scope"]


def test_a_real_scopes_kill_reaches_a_process_that_left_the_group(monkeypatch, tmp_path):
    """A daemon a run started (a suite's tmux server) has a session of its own, which the group's kill misses."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    monkeypatch.setattr(ownscope, "_used", True)
    monkeypatch.setattr(ownscope, "_answer", None)
    if not shutil.which("systemd-run") or not ownscope._works():
        pytest.skip("no user systemd makes a scope here")
    say = tmp_path / "pid"
    argv, env = ownscope.command(
        ["/bin/sh", "-c", f"setsid sleep 60 & echo $! > {say}.t; mv {say}.t {say}; wait"], None
    )
    p = subprocess.Popen(argv, env=env, start_new_session=True)
    try:
        end = time.monotonic() + 20
        while not say.exists() and time.monotonic() < end:
            time.sleep(0.05)
        child = int(say.read_text())
        assert ownscope.kill(p.pid)
        assert p.wait(20) == -signal.SIGKILL
        while Path(f"/proc/{child}").exists() and time.monotonic() < end:
            time.sleep(0.05)
        assert not Path(f"/proc/{child}").exists()
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(20)


def test_an_earlier_runs_end_waits_for_its_whole_scope(monkeypatch, tmp_path):
    """A process of the scope that left the group is waited for too, and one that stays is said (TD-3202)."""
    p = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        start = ownscope.proc_start(p.pid)
        scope = tmp_path / "run-p7.scope"
        scope.mkdir()
        (scope / "cgroup.events").write_text("populated 1\nfrozen 0\n")
        monkeypatch.setattr(ownscope, "CGROUPS", tmp_path)
        monkeypatch.setattr(ownscope, "_cgroup", lambda pid: "/agent.service" if pid == "self" else "/run-p7.scope")
        assert not ownscope.end(p.pid, start, wait=0.3)
        assert (scope / "cgroup.kill").read_text() == "1" and p.wait(20) == -signal.SIGKILL
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(20)


def test_an_earlier_run_is_ended_with_its_group_and_one_gone_is_no_run():
    p = subprocess.Popen(["/bin/sh", "-c", "sleep 60 & wait"], start_new_session=True)
    start = ownscope.proc_start(p.pid)
    assert ownscope.end(p.pid, start - 1) and p.poll() is None  # the number is another process's
    assert ownscope.end(p.pid, start) and p.wait(20) == -signal.SIGKILL
    assert ownscope.end(p.pid, start)


def test_only_the_service_asks_for_one(monkeypatch):
    monkeypatch.setattr(ownscope, "_used", False)
    assert ownscope.command(["x"], None) == (["x"], None)

    async def serve(_agent, sock=None):
        assert ownscope._used

    monkeypatch.setattr(agent, "serve_until_signal", serve)
    monkeypatch.setattr(agent, "gil", SimpleNamespace(share=lambda: None))
    assert agent.main(["serve"]) == 0


def test_a_cgroup_that_cannot_be_read_is_no_scope_and_a_kill_refused_says_so(monkeypatch, tmp_path, caplog):
    """TD-3230: a pid whose `/proc` entry is gone stands in no scope, and a `cgroup.kill` the kernel refuses answers
    False with a warning rather than raising."""
    assert ownscope._cgroup("no-such-pid") == ""
    assert ownscope._cgroup("self").startswith("/")
    monkeypatch.setattr(ownscope, "CGROUPS", tmp_path)  # run-p7.scope is not made: its write fails
    monkeypatch.setattr(ownscope, "_cgroup", lambda pid: "/agent.service" if pid == "self" else "/run-p7.scope")
    with caplog.at_level("WARNING", logger="shiftlead.ownscope"):
        assert not ownscope.kill(7)
    assert "the scope of run 7 could not be killed" in caplog.text


def test_a_group_is_live_while_one_of_its_processes_runs_and_a_vanished_one_is_passed_over(monkeypatch, tmp_path):
    """TD-3230: a `/proc` entry gone (or torn) under the read is passed over; a zombie is not live; a running one is."""
    proc = tmp_path / "proc"
    for pid, stat in {
        "10": None,  # gone under the read: its stat cannot be read
        "11": "11 (torn",  # read half-written: no fields after the name
        "12": "12 (a) b) Z 1 5 5",  # a zombie of group 5, its name holding a `)`
        "13": "13 (run) S 1 6 6",  # group 6, running
    }.items():
        (proc / pid).mkdir(parents=True)
        if stat is None:
            (proc / pid / "stat").mkdir()
        else:
            (proc / pid / "stat").write_text(stat)
    monkeypatch.setattr(ownscope, "Path", lambda p: proc if p == "/proc" else Path(p))
    assert not ownscope._live_group(5)
    assert ownscope._live_group(6)
    assert not ownscope._live_group(7)
    monkeypatch.setattr(ownscope, "Path", Path)
    assert ownscope._live_group(os.getpgrp()), "this test's own group runs"


def test_a_cgroup_already_gone_holds_no_process(monkeypatch, tmp_path):
    monkeypatch.setattr(ownscope, "CGROUPS", tmp_path)
    assert not ownscope._populated("/gone.scope")
    scope = tmp_path / "run-p7.scope"
    scope.mkdir()
    (scope / "cgroup.events").write_text("populated 0\nfrozen 0\n")
    assert not ownscope._populated("/run-p7.scope")
    (scope / "cgroup.events").write_text("populated 1\nfrozen 0\n")
    assert ownscope._populated("/run-p7.scope")


def test_an_earlier_runs_end_waits_while_its_group_still_runs(monkeypatch):
    """TD-3230: a process of the group that outlives the KILL (here, faked) is waited for, and said after `wait`."""
    p = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        start = ownscope.proc_start(p.pid)
        monkeypatch.setattr(ownscope, "kill", lambda _pid: False)
        monkeypatch.setattr(ownscope.os, "killpg", lambda *_a: None)  # nothing is sent: the group stays live
        t = time.monotonic()
        assert not ownscope.end(p.pid, start, wait=0.3)
        assert time.monotonic() - t >= 0.3 and p.poll() is None
    finally:
        p.kill()
        p.wait(20)
