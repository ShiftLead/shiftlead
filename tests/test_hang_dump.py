"""TD-3890: a test with a longer time limit of its own is not dumped at the suite's (`tests/_hang_dump.py`)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SLOW = """
import time
import pytest

{mark}
def test_slow():
    time.sleep(3)
"""


@pytest.mark.parametrize(("mark", "dumped"), [("", True), ("@pytest.mark.timeout(30)", False)])
def test_the_dump_waits_for_a_tests_own_time_limit(tmp_path, mark, dumped):
    (tmp_path / "conftest.py").write_text("from _hang_dump import pytest_runtest_setup\n")
    (tmp_path / "test_slow.py").write_text(SLOW.format(mark=mark))
    (tmp_path / "pytest.ini").write_text("[pytest]\nfaulthandler_timeout = 1\n")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parent), "PYTEST_ADDOPTS": ""}
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path / "test_slow.py")]
    p = subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert ("Timeout (0:00:01)!" in p.stderr) is dumped, p.stderr
