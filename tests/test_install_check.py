"""A run in a virtualenv whose `shiftlead` lacks an entry point `pyproject.toml` declares stops at once, naming it and
the cure; a run in a current one goes on unchanged (TD-3206). So does a run whose packages are another checkout's or
the live install's, before it imports either (TD-3377)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import _install_check
import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent


def test_a_current_install_matches_its_pyproject():
    """This run got here, so the hook let it through: the install it runs in declares what the file does."""
    dist = _install_check.installed_shiftlead()
    assert dist is not None
    assert _install_check.drift(ROOT / "pyproject.toml", dist, sys.prefix) is None


def _stale_dist(site: Path, pyproject: Path, drop: tuple[str, str], add: tuple[str, str] | None = None) -> Path:
    """A `shiftlead-0.0.1.dist-info` under `site` declaring what `pyproject` does, less `drop` (and plus `add`)."""
    pairs = sorted(_install_check.declared(pyproject) - {drop} | ({add} if add else set()))
    info = site / "shiftlead-0.0.1.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: shiftlead\nVersion: 0.0.1\n")
    groups: dict[str, list[str]] = {}
    for group, name in pairs:
        groups.setdefault(group, []).append(name)
    (info / "entry_points.txt").write_text(
        "".join(f"[{g}]\n" + "".join(f"{n} = x:y\n" for n in names) + "\n" for g, names in groups.items())
    )
    return info


def test_the_line_names_each_group_what_it_lacks_and_holds(tmp_path):
    from importlib.metadata import PathDistribution

    info = _stale_dist(tmp_path, ROOT / "pyproject.toml", ("shiftlead.home_calls", "team"), ("shiftlead.old", "gone"))
    line = _install_check.drift(ROOT / "pyproject.toml", PathDistribution(info), "/some/venv")
    assert line is not None and "\n" not in line
    assert "lacks shiftlead.home_calls: team" in line
    assert "still declares shiftlead.old: gone" in line
    assert "pdm sync -G ui -G dev --reinstall" in line and "/some/venv" in line


def test_no_install_has_nothing_to_compare():
    assert _install_check.drift(ROOT / "pyproject.toml", None, sys.prefix) is None


def _collect(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """This file collected by a pytest of its own, under `env`."""
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:xdist",
            "-p",
            "no:cacheprovider",
            "--co",
            "-q",
            "tests/test_install_check.py",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_run_in_a_stale_install_stops_before_any_test(tmp_path):
    """A `shiftlead` dist-info earlier on the path than the real one stands for a virtualenv installed before
    `team` joined `shiftlead.home_calls`: pytest stops in its configure, before collection, with the line."""
    site = tmp_path / "site"
    _stale_dist(site, ROOT / "pyproject.toml", ("shiftlead.home_calls", "team"))
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(site), *filter(None, [os.environ.get("PYTHONPATH")])])}
    env.pop("PYTEST_XDIST_WORKER", None)
    out = _collect(env)
    assert out.returncode == pytest.ExitCode.USAGE_ERROR, out.stdout + out.stderr
    text = out.stdout + out.stderr
    assert "lacks shiftlead.home_calls: team" in text
    assert "pdm sync -G ui -G dev --reinstall" in text
    assert "test_a_current_install_matches_its_pyproject" not in text  # nothing was collected


def test_this_run_imports_this_checkouts_packages():
    import sessionorc
    import shiftlead

    assert _install_check.foreign(ROOT, sys.prefix) is None
    for package in (sessionorc, shiftlead):
        assert Path(package.__file__).resolve().parent == (ROOT / "src" / package.__name__).resolve()


@pytest.mark.parametrize("names", [("sessionorc", "shiftlead"), ("sessionorc",), ("shiftlead",)])
def test_a_run_that_imports_another_installs_packages_stops_before_any_test(tmp_path, names):
    """Packages earlier on the path than the checkout's stand for the live install, whose `pytest` a worktree with no
    virtualenv runs. Importing one raises, so the line shows the run stopped before it imported either."""
    for name in names:
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("raise ImportError('the wrong install was imported')\n")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT / "src")])}
    env.pop("PYTEST_XDIST_WORKER", None)
    out = _collect(env)
    text = out.stdout + out.stderr
    assert out.returncode == pytest.ExitCode.USAGE_ERROR, text
    assert "would not test this checkout" in text and f"not from {ROOT / 'src'}" in text
    for name in _install_check.PACKAGES:
        assert (f"{name} from {tmp_path / name}" in text) == (name in names)
    assert f"Run `pdm sync -G ui -G dev` in {ROOT}" in text
    assert "the wrong install was imported" not in text
    assert "test_a_current_install_matches_its_pyproject" not in text  # nothing was collected
