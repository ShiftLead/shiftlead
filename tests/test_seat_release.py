"""TD-2131, design §4.6 *A live seat's rebuildable copies*, parts 2 and 3: a hand-run suite is marked and listed, and
an ended one is released from a live seat, by the hourly pass after two quiet hours and under pressure after ten
minutes."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import conftest
import pytest
from conftest import assert_unlisted_in_real_seat

from sessionorc import diskbook, scratch

HERE = Path(__file__).parent


@pytest.fixture
def dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


@pytest.fixture
def seat(short, tmp_path) -> tuple[Path, Path, Path]:
    p = scratch.ensure_parent(short) / "aaaaaaaa"
    p.mkdir(mode=0o700)
    scratch.write_owner(p, "ao-x", tmp_path)
    return short, tmp_path, p


def _age(path: Path, seconds: float) -> None:
    at = time.time() - seconds
    for d, subdirs, files in os.walk(path, topdown=False):
        for name in files + subdirs:
            os.utime(os.path.join(d, name), (at, at), follow_symlinks=False)
    os.utime(path, (at, at), follow_symlinks=False)


def _listed(s: Path, base: Path, pid: int, mark: int | None = None, age: float = 3 * 3600) -> Path:
    """A base temp at `base` marked with `mark` (default `pid`), and its list file naming `pid`."""
    base.mkdir(parents=True, exist_ok=True)
    (base / "data").write_text("x")
    (base / scratch.TEST_RUN_MARK).write_text(str(pid if mark is None else mark))
    _age(base, age)
    d = s / scratch.TEST_RUNS_DIR
    d.mkdir(mode=0o700, exist_ok=True)
    f = d / f"{pid}-{time.time_ns()}"
    f.write_text(str(base))
    return f


def _release(root, home, **kw) -> list[tuple[str, str]]:
    return scratch.release(root, home, kw.pop("troots", []), time.time(), kw.pop("tally", None), **kw)


def _reclaim(root, home):
    return scratch.reclaim(root, home, {}, lambda _p: False, [], lambda: 0.1, time.time(), threading.Lock())


@pytest.mark.unit
def test_a_dead_listed_run_at_any_depth_goes_after_two_quiet_hours(seat, dead_pid):
    root, home, s = seat
    old, young = s / "work" / "deep" / "run", s / "work" / "young"
    _listed(s, old, dead_pid)
    _listed(s, young, dead_pid, age=3600)
    _release(root, home)
    assert not old.exists() and young.exists()


@pytest.mark.unit
def test_under_pressure_a_dead_listed_run_goes_after_ten_minutes(seat, dead_pid):
    root, home, s = seat
    run, recent = s / "a" / "run", s / "a" / "recent"
    _listed(s, run, dead_pid, age=700)
    _listed(s, recent, dead_pid, age=60)
    _reclaim(root, home)
    assert not run.exists() and recent.exists()


@pytest.mark.unit
def test_a_live_run_is_not_touched(seat):
    root, home, s = seat
    run = s / "a" / "live"
    f = _listed(s, run, os.getpid())
    _release(root, home)
    _reclaim(root, home)
    assert run.exists() and f.exists()


@pytest.mark.unit
def test_a_path_through_a_symlink_or_outside_the_seat_is_not_touched(seat, dead_pid, tmp_path):
    root, home, s = seat
    outside = tmp_path / "outside"
    f_out = _listed(s, outside, dead_pid)
    real = s / "real"
    real.mkdir()
    (s / "link").symlink_to(real)
    inner = real / "run"
    f_link = _listed(s, inner, dead_pid)
    f_link.write_text(str(s.resolve() / "link" / "run"))
    _release(root, home)
    _reclaim(root, home)
    assert outside.exists() and inner.exists() and f_out.exists() and f_link.exists()


@pytest.mark.unit
def test_a_list_directory_that_is_a_symlink_is_not_read(seat, dead_pid, tmp_path):
    root, home, s = seat
    run = s / "a" / "run"
    run.mkdir(parents=True)
    (run / scratch.TEST_RUN_MARK).write_text(str(dead_pid))
    _age(run, 3 * 3600)
    elsewhere = tmp_path / "lists"
    elsewhere.mkdir()
    (elsewhere / f"{dead_pid}-1").write_text(str(run))
    (s / scratch.TEST_RUNS_DIR).symlink_to(elsewhere)
    _release(root, home)
    assert run.exists()


@pytest.mark.unit
def test_an_oversized_list_file_is_not_touched(seat, dead_pid):
    root, home, s = seat
    run = s / "a" / "run"
    f = _listed(s, run, dead_pid)
    f.write_text(str(run) + "\n" * scratch.RUN_LIST_MAX)
    _release(root, home)
    assert run.exists() and f.exists()


@pytest.mark.unit
def test_a_file_whose_path_is_gone_or_reused_by_another_pid_is_removed(seat, dead_pid):
    root, home, s = seat
    gone = _listed(s, s / "a" / "gone", dead_pid)
    (s / "a" / "gone" / "data").unlink()
    (s / "a" / "gone" / scratch.TEST_RUN_MARK).unlink()
    (s / "a" / "gone").rmdir()
    reused = s / "a" / "reused"
    stale = _listed(s, reused, dead_pid, mark=os.getpid())
    assert scratch._listed_runs(s, dry=True) == [] and gone.exists() and stale.exists()
    _release(root, home)
    assert not gone.exists() and not stale.exists() and reused.exists()


@pytest.mark.unit
def test_the_hourly_pass_takes_pytest_current_target_and_its_link(seat):
    root, home, s = seat
    parent = s / "pytest-of-me"
    run = parent / "pytest-1"
    run.mkdir(parents=True)
    (run / "data").write_text("x")
    _age(run, 3 * 3600)
    link = parent / "pytest-current"
    link.symlink_to(run)
    _reclaim(root, home)
    assert run.exists()  # the pressure pass leaves the target
    _release(root, home)
    assert not run.exists() and not link.is_symlink()


@pytest.mark.unit
def test_a_link_naming_a_newer_run_stays(seat):
    root, home, s = seat
    parent = s / "pytest-of-me"
    old, new = parent / "pytest-1", parent / "pytest-2"
    for r in (old, new):
        r.mkdir(parents=True)
    (new / ".lock").write_text(str(os.getpid()))
    _age(old, 3 * 3600)
    link = parent / "pytest-current"
    link.symlink_to(new)
    _release(root, home)
    assert not old.exists() and new.exists() and link.is_symlink()


@pytest.mark.unit
def test_a_dry_run_counts_and_removes_nothing(seat, dead_pid):
    root, home, s = seat
    run = s / "a" / "run"
    f = _listed(s, run, dead_pid)
    tally = diskbook.Tally()
    _release(root, home, tally=tally, dry=True)
    assert run.exists() and f.exists() and str(run.resolve()) in tally.gone_paths


@pytest.mark.unit
def test_a_transcript_store_is_skipped(seat, dead_pid):
    root, home, s = seat
    run = s / "a" / "run"
    _listed(s, run, dead_pid)
    _release(root, home, troots=[run / "store"])
    assert run.exists()


@pytest.mark.unit
def test_a_walk_cut_short_keeps_the_run_with_why(seat, dead_pid, monkeypatch):
    root, home, s = seat
    run = s / "a" / "run"
    _listed(s, run, dead_pid)
    monkeypatch.setattr(scratch, "RELEASE_WALK_S", -1.0)
    tally = diskbook.Tally()
    kept = _release(root, home, tally=tally)
    assert run.exists() and kept == [(str(run.resolve()), scratch.WALK_CUT)] and tally.kept == kept


def _dated_ahead(run: Path, name: str = "ahead") -> None:
    """A file in `run` dated an hour ahead, `run` itself left as old as it was."""
    was = run.stat().st_mtime
    (run / name).write_text("x")
    os.utime(run / name, (time.time() + 3600,) * 2)
    os.utime(run, (was, was))


@pytest.mark.unit
def test_a_finished_run_kept_as_written_past_its_keep_is_named_with_the_path(seat, dead_pid, caplog):
    """TD-3379: both passes left such runs without a word."""
    root, home, s = seat
    held, young = s / "a" / "held", s / "a" / "young"
    _listed(s, held, dead_pid)
    _listed(s, young, dead_pid, age=300)
    _dated_ahead(held, "bad\udcff")  # a name no terminal or JSON reader takes as it is
    _dated_ahead(young)
    tally = diskbook.Tally()
    kept = _release(root, home, tally=tally)
    ((path, why),) = kept
    assert path == str(held.resolve()) and why.startswith("written: 'bad\\udcff' dated 20") and tally.kept == kept
    why.encode()
    caplog.clear()
    _reclaim(root, home)
    said = [r.getMessage() for r in caplog.records]
    assert said == [f"reclaim kept {held.resolve()}: {why}"]  # `young` is within its ten minutes
    assert held.exists() and young.exists()


@pytest.mark.unit
def test_a_finished_run_with_a_directory_that_cannot_be_read_is_named(seat, dead_pid, monkeypatch):
    root, home, s = seat
    run = s / "a" / "run"
    (run / "shut").mkdir(parents=True)
    _listed(s, run, dead_pid)
    (run / "shut").chmod(0)
    monkeypatch.setattr(scratch, "_give", lambda *_a: None)  # as for another uid's: not ours to open
    try:
        assert _release(root, home) == [(str(run.resolve()), "unreadable: 'shut'")]
    finally:
        (run / "shut").chmod(0o700)


@pytest.mark.unit
def test_the_pressure_pass_walks_a_run_past_the_size_walks_bound(seat, dead_pid, monkeypatch):
    """TD-3379: a whole suite's tree took longer than `diskbook.WALK_S`, so the pass logged it cut and kept it."""
    root, home, s = seat
    run, left = s / "a" / "run", s / "pdm-build-x"
    _listed(s, run, dead_pid)
    left.mkdir()
    _age(left, 90_000)
    monkeypatch.setattr(diskbook, "WALK_S", -1.0)
    _reclaim(root, home)
    assert not run.exists() and left.exists()


@pytest.mark.unit
def test_past_the_deadline_the_pass_stops_partial(seat, dead_pid):
    root, home, s = seat
    run = s / "a" / "run"
    _listed(s, run, dead_pid)
    tally = diskbook.Tally()
    _release(root, home, tally=tally, deadline=time.monotonic() - 1)
    assert run.exists() and tally.unlisted


def _config(basetemp) -> SimpleNamespace:
    return SimpleNamespace(option=SimpleNamespace(basetemp=basetemp))


@pytest.mark.unit
def test_the_mark_and_list_are_written_only_for_a_given_basetemp_under_the_seat(tmp_path, bare, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    s = (tmp_path / "seat").resolve()
    base = s / "x" / "run"
    base.mkdir(parents=True)
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(s))
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert (base / conftest.TEST_RUN_MARK).read_text() == str(os.getpid())
    assert config._run_list_file.read_text() == str(base)
    for given, where in ((None, s / "y"), ("o", bare / "outside")):
        where.mkdir()
        other = _config(given)
        conftest._mark_run(other, where)
        assert (where / conftest.TEST_RUN_MARK).exists() and not hasattr(other, "_run_list_file")
    assert_unlisted_in_real_seat(base, s / "y", bare / "outside")


def _fake_seat(bare: Path, home: Path, token: str = "aaaaaaaa") -> Path:
    """A seat by its path alone (TD-3018): `<bare>/shiftlead-<uid>/<token>/` holding its `owner.json`."""
    s = scratch.ensure_parent(bare) / token
    s.mkdir(mode=0o700)
    scratch.write_owner(s, "ao-x", home)
    return s


def _no_seat_env(monkeypatch) -> None:
    for name in ("PYTEST_CURRENT_TEST", "SHIFTLEAD_SCRATCH", "SHIFTLEAD_SESSION"):
        monkeypatch.delenv(name, raising=False)


def _lists(s: Path) -> list[str]:
    d = s / conftest.RUN_LIST
    return [f.read_text() for f in d.iterdir()] if d.is_dir() else []


def _ended(config, base: Path, pid: int) -> None:
    """The run that wrote `base`'s mark and list file has ended: both name `pid`, which no longer runs."""
    (base / conftest.TEST_RUN_MARK).write_text(str(pid))
    f = config._run_list_file
    f.rename(f.with_name(f"{pid}-{f.name.split('-', 1)[1]}"))


@pytest.mark.unit
@pytest.mark.parametrize("by", ["hourly", "pressure"])
def test_a_basetemp_below_a_seat_is_listed_with_no_scratch_in_the_environment_and_each_pass_takes_it(
    bare, tmp_path, monkeypatch, dead_pid, by
):
    _no_seat_env(monkeypatch)
    s = _fake_seat(bare, tmp_path)
    base = s / "bt" / "x"
    base.mkdir(parents=True)
    (base / "data").write_text("x")
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert (base / conftest.TEST_RUN_MARK).read_text() == str(os.getpid())
    assert _lists(s) == [str(base)]
    assert_unlisted_in_real_seat(base)
    _ended(config, base, dead_pid)
    assert scratch._candidates(s, dry=True) == [base]
    now = time.time()
    if by == "hourly":
        scratch.release(bare, tmp_path, [], now + scratch.TEST_KEEP_S - 60)
        assert base.exists()
        scratch.release(bare, tmp_path, [], now + scratch.TEST_KEEP_S + 60)
    else:
        args = (bare, tmp_path, {}, lambda _p: False, [], lambda: 0.1)
        scratch.reclaim(*args, now + scratch.RUN_QUIET_S - 60, threading.Lock())
        assert base.exists()
        scratch.reclaim(*args, now + scratch.RUN_QUIET_S + 60, threading.Lock())
    assert not base.exists() and s.is_dir()


def _symlinked_owner(s: Path) -> None:
    real = s.parent.parent / "owner-elsewhere.json"
    (s / "owner.json").rename(real)
    (s / "owner.json").symlink_to(real)


@pytest.mark.unit
@pytest.mark.parametrize("case", ["no-seat", "owner-symlink", "other-uid", "the-seat-itself"])
def test_a_basetemp_in_no_seat_writes_its_mark_and_no_list_file(bare, tmp_path, monkeypatch, case):
    _no_seat_env(monkeypatch)
    s = None
    if case == "no-seat":
        base = bare / "work" / "bt" / "x"
    elif case == "other-uid":
        s = bare / f"shiftlead-{os.getuid() + 1}" / "aaaaaaaa"
        s.mkdir(parents=True)
        scratch.write_owner(s, "ao-x", tmp_path)
        base = s / "bt" / "x"
    else:
        s = _fake_seat(bare, tmp_path)
        if case == "owner-symlink":
            _symlinked_owner(s)
        base = s if case == "the-seat-itself" else s / "bt" / "x"
    base.mkdir(parents=True, exist_ok=True)
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert (base / conftest.TEST_RUN_MARK).read_text() == str(os.getpid())
    assert not hasattr(config, "_run_list_file")
    assert not (bare / conftest.RUN_LIST).exists() and (s is None or not (s / conftest.RUN_LIST).exists())
    assert_unlisted_in_real_seat(base)


def _owned_by_another_uid(monkeypatch, target: Path) -> None:
    """`os.lstat` reports another uid for `target` alone, its mode left as it is (TD-3034): no test can make a
    directory another user owns, so the ownership checks are read through this."""
    real, target = os.lstat, target.resolve()

    def lstat(p, *a, **kw):
        st = real(p, *a, **kw)
        return SimpleNamespace(st_mode=st.st_mode, st_uid=os.getuid() + 1) if Path(p) == target else st

    monkeypatch.setattr(os, "lstat", lstat)


@pytest.mark.unit
@pytest.mark.parametrize("whose", ["the-seat", "owner-json"])
def test_a_seat_or_its_owner_file_of_another_uid_writes_no_list_file(bare, tmp_path, monkeypatch, whose):
    """TD-3034: the seat's directory and its `owner.json` are each read for this uid by `lstat`; either of another
    uid's makes no seat, so the run lists nothing (design §4.6 *A live seat's rebuildable copies*, part 2)."""
    _no_seat_env(monkeypatch)
    s = _fake_seat(bare, tmp_path)
    base = s / "bt" / "x"
    base.mkdir(parents=True)
    _owned_by_another_uid(monkeypatch, s if whose == "the-seat" else s / "owner.json")
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert (base / conftest.TEST_RUN_MARK).read_text() == str(os.getpid())
    assert not hasattr(config, "_run_list_file") and not (s / conftest.RUN_LIST).exists()
    assert_unlisted_in_real_seat(base)


@pytest.mark.unit
def test_a_seat_nested_under_another_lists_in_the_inner_one(bare, tmp_path, monkeypatch):
    """TD-3034: the seat is the base temp's nearest ancestor that is one, never a farther one holding it."""
    _no_seat_env(monkeypatch)
    outer = _fake_seat(bare, tmp_path)
    inner = _fake_seat(outer / "deep", tmp_path, "bbbbbbbb")
    base = inner / "bt" / "x"
    base.mkdir(parents=True)
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert _lists(inner) == [str(base)] and _lists(outer) == []
    assert_unlisted_in_real_seat(base)


@pytest.mark.unit
def test_a_scratch_that_does_not_hold_the_basetemp_gives_way_to_the_seat_of_its_path(bare, tmp_path, monkeypatch):
    _no_seat_env(monkeypatch)
    elsewhere = bare / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(elsewhere))
    s = _fake_seat(bare, tmp_path)
    base = s / "bt" / "x"
    base.mkdir(parents=True)
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert _lists(s) == [str(base)] and not (elsewhere / conftest.RUN_LIST).exists()
    assert_unlisted_in_real_seat(base)


@pytest.mark.unit
def test_a_suite_run_inside_a_test_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "x")
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path))
    base = tmp_path / "run"
    base.mkdir()
    conftest._mark_run(_config(str(base)), base)
    assert list(base.iterdir()) == [] and not (tmp_path / conftest.RUN_LIST).exists()
    assert_unlisted_in_real_seat(base)


@pytest.mark.unit
def test_a_failed_write_never_fails_the_run(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    s = tmp_path.resolve()
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(s))
    base = s / "run"
    base.mkdir()
    (s / conftest.RUN_LIST).write_text("a file where the directory goes")
    config = _config(str(base))
    conftest._mark_run(config, base)  # the list cannot be written
    assert not hasattr(config, "_run_list_file")
    conftest._mark_run(_config(str(base)), s / "no-such-directory")  # nor the mark
    assert_unlisted_in_real_seat(base, s / "no-such-directory")


def test_a_list_file_whose_write_fails_is_not_left_behind(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    s = tmp_path.resolve()
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(s))
    base = s / "run"
    base.mkdir()

    def no_space(fd, *_args):
        os.close(fd)
        raise OSError("no space left on device")

    monkeypatch.setattr(conftest.os, "fdopen", no_space)
    config = _config(str(base))
    conftest._mark_run(config, base)
    assert not hasattr(config, "_run_list_file") and not list((s / conftest.RUN_LIST).iterdir())
    assert_unlisted_in_real_seat(base)


def test_a_scratch_path_that_cannot_be_resolved_never_fails_the_run(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("SHIFTLEAD_SCRATCH", str(tmp_path))
    base = tmp_path / "run"
    base.mkdir()

    def loop(_self, *_args, **_kwargs):
        raise RuntimeError("symlink loop")

    monkeypatch.setattr(conftest.Path, "resolve", loop)
    config = _config(str(base))
    conftest._mark_run(config, base)
    monkeypatch.undo()
    assert not hasattr(config, "_run_list_file")
    assert_unlisted_in_real_seat(base)


@pytest.mark.parametrize("found_by", ["scratch", "path"])
@pytest.mark.parametrize("body, stays", [("pass", False), ("assert False", True)])
def test_a_real_suite_leaves_a_list_file_only_when_it_fails(tmp_path, bare, body: str, stays: bool, found_by: str):
    """`found_by` path: `SHIFTLEAD_SCRATCH` dropped too, the seat found from the `--basetemp`'s own path (TD-3018)."""
    if found_by == "scratch":
        s = tmp_path.resolve() / "seat"
        base = s / "deep" / "run"
    else:
        s = _fake_seat(bare, tmp_path)
        base = s / "bt" / "run"
    base.parent.mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    (work / "test_one.py").write_text(f"def test_one():\n    {body}\n")
    drop = ("PYTEST_", "PYTHONPATH") + (() if found_by == "scratch" else ("SHIFTLEAD_SCRATCH",))
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env["PYTHONPATH"] = f"{HERE}{os.pathsep}{HERE.parent / 'src'}"
    if found_by == "scratch":
        env["SHIFTLEAD_SCRATCH"] = str(s)
    got = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-q", f"--basetemp={base}", "."],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert got.returncode == (1 if stays else 0), got.stdout + got.stderr
    assert base.exists() is stays
    assert _lists(s) == ([str(base)] if stays else [])
    assert_unlisted_in_real_seat(base)
