"""A test run's processes ask the OOM killer to take them before any session (design §6 *Suites at once*, *Who the
killer takes*, TD-2625)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import OOM_SCORE_ADJ, raise_oom_score

linux = pytest.mark.skipif(not Path("/proc/self/oom_score_adj").exists(), reason="no /proc oom_score_adj here")


def _score(pid: int | str = "self") -> int:
    return int(Path(f"/proc/{pid}/oom_score_adj").read_text())


@linux
def test_this_process_asks_to_go_first() -> None:
    """The process running the tests, a worker under xdist, has raised its score."""
    assert _score() == OOM_SCORE_ADJ == 1000


@linux
def test_the_controller_asks_too() -> None:
    """Under xdist the worker's parent is the controller, which raised its own before it started the workers."""
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("not under xdist: this process is the controller")
    assert _score(os.getppid()) == OOM_SCORE_ADJ


@linux
def test_what_a_test_starts_inherits_it() -> None:
    out = subprocess.run(
        [sys.executable, "-c", "print(open('/proc/self/oom_score_adj').read())"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert int(out.stdout) == OOM_SCORE_ADJ


def test_a_write_that_fails_is_ignored(tmp_path: Path) -> None:
    assert raise_oom_score(str(tmp_path / "no-such-dir" / "oom_score_adj")) is False
    target = tmp_path / "oom_score_adj"
    assert raise_oom_score(str(target)) is True
    assert target.read_text() == "1000\n"
