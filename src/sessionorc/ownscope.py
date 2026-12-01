"""A cgroup and a memory limit of its own for a run the host agent starts and leaves running (TD-2577): a precheck's
whole test suite counts against the unit it is started in, and the kernel killed the host agent for one.

`systemd-run --scope` runs the command in the process that asks, so the pid, its start time and its session id are the
run's own, as a plain start's are, and what finds or kills the run by them is unchanged."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time

log = logging.getLogger("shiftlead.ownscope")

MEMORY = "6G"  # a suite of this repo takes about 3 GB
PROBE_TIMEOUT = 10.0
RETRY = 600.0  # seconds before a no is asked again
_used = False
_answer: bool | None = None
_asked_at = 0.0


def use() -> None:
    """Called once, by the host agent's own `main`: a test, a command and a library call start runs where they are."""
    global _used
    _used = True


def _scope() -> list[str]:
    return [
        shutil.which("systemd-run") or "systemd-run", "--user", "--scope", "--quiet", "--collect",
        "-p", f"MemoryMax={MEMORY}", "-p", "MemorySwapMax=1G",
        # a worker the kernel kills ends as itself, and precheck.py goes on to record the failure
        "-p", "OOMPolicy=continue",
        "--",
    ]  # fmt: skip


def _tried() -> bool:
    if not shutil.which("systemd-run") or not os.environ.get("XDG_RUNTIME_DIR"):
        log.warning("a run starts in the host agent's own cgroup: no systemd-run or no user manager here")
        return False
    try:
        p = subprocess.run([*_scope(), "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("a run starts in the host agent's own cgroup: systemd-run did not answer (%s)", e)
        return False
    if p.returncode != 0:
        words = p.stderr.decode(errors="replace").strip()[-200:]
        log.warning("a run starts in the host agent's own cgroup: no user scope here (%s)", words)
    return p.returncode == 0


def _works() -> bool:
    """Whether this host's user systemd makes a scope: a yes is kept, a no is tried again after `RETRY`, since a busy
    machine's manager may only have been slow. Where there is none, a start that failed would end having run nothing."""
    global _answer, _asked_at
    if _answer is None or (not _answer and time.monotonic() - _asked_at >= RETRY):
        _answer, _asked_at = _tried(), time.monotonic()
    return _answer


def command(argv: list[str], env: dict[str, str] | None) -> tuple[list[str], dict[str, str] | None]:
    """`argv` and its `env` (None: the caller's own) in a scope of its own where one can be made, else as they are. The
    scope is asked of the user manager, so an env of its own keeps where that is."""
    if not (_used and _works()):
        return list(argv), env
    if env is not None:
        env = {**env, "XDG_RUNTIME_DIR": os.environ["XDG_RUNTIME_DIR"]}
    return [*_scope(), *argv], env
