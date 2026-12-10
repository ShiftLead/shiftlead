"""TD-2577: a precheck the host agent starts runs in a scope and a memory limit of its own, the service alone asking for
one, and where there is no user systemd it starts as before."""

from __future__ import annotations

import os
import subprocess
import sys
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


def test_only_the_service_asks_for_one(monkeypatch):
    monkeypatch.setattr(ownscope, "_used", False)
    assert ownscope.command(["x"], None) == (["x"], None)

    async def serve(_agent, sock=None):
        assert ownscope._used

    monkeypatch.setattr(agent, "serve_until_signal", serve)
    monkeypatch.setattr(agent, "gil", SimpleNamespace(share=lambda: None))
    assert agent.main(["serve"]) == 0
