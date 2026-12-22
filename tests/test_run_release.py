"""A suite run releases its temporary files when it passes, and its test repos are small (TD-2098, design §4.6)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import assert_unlisted_in_real_seat, make_git_template

from sessionorc import scratch

HERE = Path(__file__).parent
PASSES = "def test_ok(tmp_path):\n    (tmp_path / 'f').write_text('x')\n"
FAILS = "def test_no(tmp_path):\n    (tmp_path / 'f').write_text('x')\n    assert False\n"


def _run(tmp_path: Path, body: str, *args: str) -> subprocess.CompletedProcess:
    """A real pytest run of `body` with this suite's conftest as a plugin, outside any worker of this run."""
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    (work / "test_inner.py").write_text(body)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "GIT_TEMPLATE"))}
    env["PYTHONPATH"] = os.pathsep.join([str(HERE), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "-c", os.devnull, "--rootdir", str(work), *args]
        + [str(work / "test_inner.py")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


@pytest.mark.parametrize("xdist", [(), ("-n", "2")], ids=["alone", "xdist"])
def test_a_passing_run_leaves_no_base_temp_and_a_concurrent_runs_tree_stands(tmp_path, bare, xdist):
    base = bare / "b"  # in no seat: under `tmp_path` a session's seat would list it (TD-3018)
    other = tmp_path / "pytest-other"
    other.mkdir()
    (other / ".lock").write_text(str(os.getpid()))
    r = _run(tmp_path, PASSES, f"--basetemp={base}", *xdist)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not base.exists()
    assert (other / ".lock").exists()
    assert_unlisted_in_real_seat(base)


@pytest.mark.parametrize("xdist", [(), ("-n", "2")], ids=["alone", "xdist"])
def test_a_failed_run_keeps_its_tree(tmp_path, bare, xdist):
    base = bare / "b"
    r = _run(tmp_path, FAILS, f"--basetemp={base}", *xdist)
    assert r.returncode == 1, r.stdout + r.stderr
    assert list(base.rglob("f"))
    assert_unlisted_in_real_seat(base)


DATED = """import os, time

def test_no(tmp_path):
    now = time.time()
    for name, ahead in (("soon", 86_401), ("month", 30 * 86_400), ("far", 40 * 366 * 86_400), ("old", -3600)):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (now + ahead, now + ahead))
    (tmp_path / "d").mkdir()
    os.symlink("nowhere", tmp_path / "d" / "link")
    os.utime(tmp_path / "d" / "link", (now + 500, now + 500), follow_symlinks=False)
    os.utime(tmp_path / "d", (now + 500, now + 500))
    assert False
"""


@pytest.mark.parametrize("xdist", [(), ("-n", "2")], ids=["alone", "xdist"])
def test_a_failed_run_leaves_no_path_dated_within_a_year_ahead_and_the_release_takes_it(tmp_path, bare, xdist):
    """TD-3379: one file dated a day ahead kept a failed run's whole tree from the sweeps until the date had passed."""
    root, home = bare, tmp_path / "h"
    home.mkdir()
    seat = scratch.ensure_parent(root) / "aaaaaaaa"
    seat.mkdir(mode=0o700)
    scratch.write_owner(seat, "ao-x", home)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TMPDIR", str(seat))
        mp.setenv("SHIFTLEAD_SCRATCH", str(seat))
        r = _run(tmp_path, DATED, *xdist)
    now = time.time()
    assert r.returncode == 1, r.stdout + r.stderr
    (base,) = (p for p in seat.glob("pytest-of-*/pytest-*") if not p.is_symlink())
    dated = {p.name: p.lstat().st_mtime for p in base.rglob("*")}
    assert {"soon", "month", "far", "old", "d", "link"} <= dated.keys()
    assert [n for n, t in dated.items() if now < t <= now + 365 * 86_400] == []
    assert dated["far"] > now + 365 * 86_400 and dated["old"] < now - 3000
    assert "set back to now (TD-3379)" in r.stderr and "soon" in r.stderr
    assert scratch.release(root, home, [], now + scratch.TEST_KEEP_S - 60) == [] and base.exists()
    assert scratch.release(root, home, [], now + scratch.TEST_KEEP_S + 60) == [] and not base.exists()


def test_a_numbered_run_is_released_and_its_current_link_with_it(tmp_path, monkeypatch):
    root = tmp_path / "t"
    root.mkdir()
    monkeypatch.setenv("TMPDIR", str(root))
    r = _run(tmp_path, PASSES)
    assert r.returncode == 0, r.stdout + r.stderr
    parents = list(root.glob("pytest-of-*"))
    assert parents
    assert not [p.name for p in parents[0].iterdir() if p.name.startswith("pytest-")]


def test_a_repo_from_the_template_has_no_sample_hooks_and_keeps_what_tests_write_to(tmp_path):
    template = make_git_template(tmp_path / "base")
    repo = tmp_path / "r"
    env = {**os.environ, "GIT_TEMPLATE_DIR": str(template)}
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    assert not list((repo / ".git").rglob("*.sample"))
    assert (repo / ".git" / "hooks").is_dir()
    assert (repo / ".git" / "info" / "exclude").is_file()


def test_this_runs_git_init_uses_the_small_template(tmp_path):
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert not list((repo / ".git").rglob("*.sample"))


SIGNS = """import subprocess

def test_commits(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    seen = subprocess.run(
        ["git", "-C", str(tmp_path), "config", "--show-origin", "--list"], capture_output=True, text=True
    ).stdout
    assert "gpgsign" not in seen and "gpg.program" not in seen, seen
"""


@pytest.mark.parametrize("by", ["global", "system", "environment"])
def test_a_runners_git_settings_never_reach_the_tests_git(tmp_path, by):
    """TD-2787: a runner whose git signs every commit, with a signer that fails, through its global config, its
    system config or settings in the environment: the run's own git config stands in for all of them, so a test's
    commit neither signs nor fails."""
    signing = tmp_path / "signing.gitconfig"
    signing.write_text("[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n")
    env = {
        "global": {"GIT_CONFIG_GLOBAL": str(signing)},
        "system": {"GIT_CONFIG_SYSTEM": str(signing)},
        "environment": {
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "commit.gpgsign",
            "GIT_CONFIG_VALUE_0": "true",
            "GIT_CONFIG_KEY_1": "gpg.program",
            "GIT_CONFIG_VALUE_1": "/bin/false",
        },
    }[by]
    with pytest.MonkeyPatch.context() as mp:
        for n in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
            mp.delenv(n, raising=False)
        for n, v in env.items():
            mp.setenv(n, v)
        r = _run(tmp_path, SIGNS)
    assert r.returncode == 0, r.stdout + r.stderr
