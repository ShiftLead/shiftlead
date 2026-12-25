"""TD-3989, design §4.6 *A folder that cannot be listed*: the copies, test-run, pressure and *tool temp* rules open a
folder of this uid with no read permission as the scratch rule does, put its mode back, and name one they cannot."""

from __future__ import annotations

import os
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest

from sessionorc import diskbook, scratch, tempsweep

DAY = 86_400


@pytest.fixture
def seat(short, tmp_path, monkeypatch):
    p = scratch.ensure_parent(short) / "aaaaaaaa"
    p.mkdir(mode=0o700)
    scratch.write_owner(p, "ao-x", tmp_path)
    (p / scratch.COPIES_DIR).mkdir(mode=0o700)
    monkeypatch.setattr(scratch, "held_paths", lambda proc="/proc": set())
    yield short, tmp_path, p
    subprocess.run(["chmod", "-R", "u+rwX", str(p)], check=False)


def shut(d: Path) -> Path:
    """`d` holding `locked/inner/g`, both folders of mode 000."""
    (d / "locked" / "inner").mkdir(parents=True)
    (d / "locked" / "f").write_text("f")
    (d / "locked" / "inner" / "g").write_text("g")
    os.chmod(d / "locked" / "inner", 0)
    os.chmod(d / "locked", 0)
    return d


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def assert_still_shut(d: Path) -> None:
    assert mode(d / "locked") == 0
    os.chmod(d / "locked", 0o700)
    assert mode(d / "locked" / "inner") == 0
    os.chmod(d / "locked", 0)


def reclaim(root, home):
    named = {str(p): ("ao-x", None) for p in scratch._seats(root, home)}
    return scratch.reclaim(root, home, named, lambda _p: True, [], lambda: 0.1, time.time() + DAY, threading.Lock())


@pytest.mark.unit
@pytest.mark.parametrize("how", ["hourly", "pressure"])
def test_a_quiet_copy_holding_a_folder_of_mode_000_is_released(how, seat):
    root, home, s = seat
    c = shut(s / scratch.COPIES_DIR / "review")
    if how == "hourly":
        assert scratch.release_copies(root, home, [], time.time() + DAY + 60) == []
    else:
        reclaim(root, home)
    assert not c.exists() and not list((s / scratch.COPIES_DIR).iterdir())


@pytest.mark.unit
def test_a_kept_copy_is_named_each_pass_and_its_folders_stay_shut(seat):
    root, home, s = seat
    c = s / scratch.COPIES_DIR / "work"
    c.mkdir()
    subprocess.run(["git", "init", "-q", str(c / "r")], check=True)
    (c / "r" / "new").write_text("x")
    shut(c)
    for _ in range(2):
        assert scratch.release_copies(root, home, [], time.time() + DAY + 60) == [(str(c), scratch.GIT_WORK)]
    assert_still_shut(c)


@pytest.mark.unit
def test_a_write_inside_a_shut_folder_still_counts(seat):
    root, home, s = seat
    c = shut(s / scratch.COPIES_DIR / "young")
    at = time.time() + 2 * DAY
    with scratch.opened(c):
        os.utime(c / "locked" / "inner" / "g", (at, at))
    assert scratch.release_copies(root, home, [], at + 60) == []
    assert c.exists()
    assert_still_shut(c)


@pytest.mark.unit
def test_putting_a_mode_back_is_no_write(seat):
    """Giving the bits and putting them back moves the folder's change time, which would hold a tree read each pass."""
    _root, _home, s = seat
    c = shut(s / scratch.COPIES_DIR / "read")
    time.sleep(1.5)
    with scratch.opened(c / "locked"):  # moves the shut folder's change time alone
        pass
    assert scratch._quiet_walk(c, time.time(), 1, dirs_changed=True, give=True) == ("quiet", "")


@pytest.mark.unit
@pytest.mark.parametrize("dry", [False, True])
def test_a_folder_that_stays_shut_keeps_the_copy_with_why_that_names_it(dry, seat, monkeypatch):
    root, home, s = seat
    c = shut(s / scratch.COPIES_DIR / "other")
    if not dry:  # as for another uid's folder: no bit is ours to give
        monkeypatch.setattr(scratch, "_give", lambda *_a: None)
    got = scratch.release_copies(root, home, [], time.time() + DAY + 60, diskbook.Tally(), dry=dry)
    assert got == [(str(c), "unreadable: 'locked'")] and c.exists() and mode(c / "locked") == 0


@pytest.mark.unit
@pytest.mark.parametrize("how", ["hourly", "pressure"])
def test_an_ended_test_run_holding_a_folder_of_mode_000_is_released(how, seat):
    root, home, s = seat
    run = shut(s / "pytest-of-u" / "pytest-0")
    if how == "hourly":
        assert scratch.release(root, home, [], time.time() + DAY) == []
    else:
        reclaim(root, home)
    assert not run.exists()


def sweep(tmp: Path, root: Path, tally: diskbook.Tally, dry: bool = False) -> None:
    tempsweep.sweep(
        tmp,
        [("claude-code", root)],
        [],
        tally,
        now=time.time() + 4 * DAY,
        idle=lambda _p: None,
        externals=lambda: {"items": []},
        tool_ids=set,
        live_cwds=lambda: [],
        namers=[],
        dry=dry,
    )


@pytest.fixture
def temp_roots(tmp_path):
    tmp, root = tmp_path / "t", tmp_path / "tool"
    tmp.mkdir()
    root.mkdir()
    yield tmp, root
    subprocess.run(["chmod", "-R", "u+rwX", str(tmp_path)], check=False)


@pytest.mark.unit
def test_tool_temp_takes_a_quiet_entry_holding_a_folder_of_mode_000(temp_roots):
    tmp, root = temp_roots
    entry = shut(root / "-w-project")
    leftover = shut(tmp / "pdm-build-x")
    sweep(tmp, root, diskbook.Tally())
    assert not entry.exists() and not leftover.exists()


@pytest.mark.unit
@pytest.mark.parametrize("why", ["git work", "unreadable: 'locked'"])
def test_tool_temp_names_what_keeps_an_entry_holding_a_shut_folder(why, temp_roots, monkeypatch):
    tmp, root = temp_roots
    entry = root / "-w-project"
    entry.mkdir()
    if why == "git work":
        subprocess.run(["git", "init", "-q", str(entry / "r")], check=True)
        (entry / "r" / "new").write_text("x")
    else:
        monkeypatch.setattr(scratch, "_give", lambda *_a: None)
    shut(entry)
    tally = diskbook.Tally()
    sweep(tmp, root, tally)
    assert entry.exists() and why in str(tally.kept)
    assert mode(entry / "locked") == 0
