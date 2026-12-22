"""The `agent` fixture's home is short whatever `$TMPDIR` is (TD-3066).

Under xdist pytest's path is `$TMPDIR/pytest-of-<user>/pytest-N/popen-gwN/<name>0/`, and with a `$TMPDIR` of 60 bytes
a home under `tmp_path` put `agent.sock` past a Unix socket's 108 bytes, so `serve` failed and every test that used
the fixture errored with *agent socket or tick loop never appeared*."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sessionorc import paths

HERE = Path(__file__).parent

SERVED = """
from sessionorc import paths


async def test_served(agent, tmp_path):
    assert paths.socket_path().is_socket()
    assert (tmp_path / "home" / "agent.sock").is_socket()
"""


async def test_the_home_lies_apart_from_tmp_path_and_tmp_path_s_home_is_it(agent, tmp_path, _homes_root):
    assert paths.home().parent == Path(_homes_root)
    assert (tmp_path / "home").resolve() == paths.home().resolve()
    assert len(os.fsencode(str(paths.socket_path()))) < 108


def test_a_test_using_the_agent_fixture_passes_under_xdist_with_a_60_byte_tmpdir(tmp_path, bare):
    tmpdir = bare / ("t" * (60 - len(os.fsencode(str(bare))) - 1))
    tmpdir.mkdir()
    assert len(os.fsencode(str(tmpdir))) == 60
    work = tmp_path / "w"
    work.mkdir()
    (work / "test_served.py").write_text(SERVED)
    # no session's run (`_take_run_lock`): the outer run holds its session's lock until it ends
    gone = ("PYTEST_", "CADENCE_SUITE_SLOT", "GIT_TEMPLATE", "SHIFTLEAD_SESSION", "SHIFTLEAD_SCRATCH")
    env = {k: v for k, v in os.environ.items() if not k.startswith(gone)}
    env |= {
        "TMPDIR": str(tmpdir),
        "PYTHONPATH": os.pathsep.join([str(HERE), str(HERE.parent / "src"), env.get("PYTHONPATH", "")]),
    }
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "-p", "no:cacheprovider", "-c", os.devnull]
        + ["-o", "asyncio_mode=auto", "-n", "2", "--rootdir", str(work), str(work / "test_served.py")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 passed" in r.stdout, r.stdout
