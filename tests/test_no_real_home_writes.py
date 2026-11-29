"""No test writes under the runner's own home (TD-2446).

`tests/conftest.py` gives every test a temp `HOME` and installs an audit hook that refuses a write under the real
one and fails the test it came from. These tests show both halves: `~` is not the runner's home, and a write
under the real home, by any of the calls the hook watches, is refused before it lands and recorded for the
test's teardown to fail on. Each clears what it recorded, so its own teardown passes.
"""

from __future__ import annotations

import os
import pwd
import subprocess
from pathlib import Path

import conftest
import pytest

from shiftlead.adapters.claude_code import ClaudeCodeAdapter

pytestmark = pytest.mark.unit

REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
PROBE = REAL_HOME / ".shiftlead-td2446-probe-never-made"


@pytest.fixture
def recorded():
    yield conftest.HOME_WRITES
    conftest.HOME_WRITES.clear()  # what these tests caused on purpose fails nothing


def test_tilde_is_a_temp_home_with_a_git_identity(tmp_path):
    home = Path(os.path.expanduser("~"))
    assert home != REAL_HOME and not str(home).startswith(str(REAL_HOME) + os.sep)
    ident = subprocess.run(["git", "var", "GIT_AUTHOR_IDENT"], capture_output=True, text=True, cwd=tmp_path)
    assert ident.returncode == 0 and "tests@shiftlead.invalid" in ident.stdout  # TD-2447's identity rides with it


@pytest.mark.parametrize(
    "write",
    [
        lambda: open(PROBE, "w"),  # noqa: SIM115 — refused before a file exists to close
        lambda: open(PROBE, "a"),  # noqa: SIM115
        lambda: os.open(PROBE, os.O_WRONLY | os.O_CREAT),
        lambda: PROBE.write_text("x"),
        lambda: PROBE.mkdir(),
        lambda: os.replace(os.devnull, PROBE),
    ],
    ids=["open-w", "open-a", "os.open", "write_text", "mkdir", "replace"],
)
def test_a_write_under_the_real_home_is_refused_and_recorded(write, recorded):
    with pytest.raises(PermissionError, match="TD-2446"):
        write()
    assert not PROBE.exists()
    assert recorded and str(PROBE) in recorded[-1]


def test_the_machines_agent_cadence_checkout_is_still_looked_for_where_it_is():
    """The temp `HOME` never turns the tests that read that checkout into skips."""
    assert not os.environ["AGENT_CADENCE_SOURCE"].startswith(os.environ["HOME"])


def test_the_guard_needs_no_working_directory(tmp_path, monkeypatch, recorded):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    (tmp_path / "f").write_text("x")
    with pytest.raises(PermissionError, match="TD-2446"):
        PROBE.write_text("x")


def test_a_link_to_the_real_home_is_no_write_there(tmp_path, recorded):
    (tmp_path / "link").symlink_to(REAL_HOME)
    assert recorded == []


def test_a_read_under_the_real_home_is_not_this_guards(recorded):
    os.listdir(REAL_HOME)  # TD-2413's ground, not a write
    assert recorded == []


def test_a_launch_on_the_builtin_profile_pretrusts_under_the_temp_home(tmp_path, monkeypatch, recorded):
    """The two launch tests' class (TD-2446): a profile naming `~/.claude` reaches the temp `HOME`, not the runner's."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "profiles.yml").write_text("default: p\nprofiles:\n  p: {account: p, config_dir: ~/.claude}\n")
    ClaudeCodeAdapter(binary="claude").launch(profile="p", resume=None, prompt=None, unattended=True, cwd=tmp_path)
    assert recorded == []
    assert str(tmp_path) in (Path(os.path.expanduser("~")) / ".claude" / ".claude.json").read_text()
