"""TD-3857, design §4.6 *Scratch lies on disk*: an unset `scratch_root` settles as `/var/tmp`, a run on a disk has a
real `copies/` and no twin, runs made under the former default keep their directory, link and twin until they end,
and a run's twin among a root's own directories is weighed by its run's record."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import diskbook, hosts, paths, scratch
from sessionorc.agent import HostAgent
from sessionorc.models import Session

DAY = 86_400
HOUR = 3600


@pytest.fixture
def world(short, tmp_path, monkeypatch):
    """The shipped defaults moved under the test's own root: `new` is `/var/tmp` (both roots' default), `old` the
    former default, and the home's `hosts.yml` names none of them. `old` is on a disk, as `new` is."""
    new, old = short / "n", short / "o"
    new.mkdir()
    old.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "hosts.yml").write_text("local:\n  name: h\n")
    monkeypatch.setattr(hosts, "SCRATCH_ROOT_WANTED", str(new))
    monkeypatch.setattr(hosts, "DEFAULT_SCRATCH_ROOT", str(new))
    monkeypatch.setattr(hosts, "DEFAULT_COPIES_ROOT", str(new))
    monkeypatch.setattr(hosts, "FORMER_SCRATCH_ROOT", str(old))
    monkeypatch.setattr(diskbook, "fs_type", lambda _path: "ext4")
    monkeypatch.setattr(scratch, "held_paths", lambda proc="/proc": set())
    return new, old, tmp_path


def _run(given=None, rid="ao-x", unattended=True) -> str:
    holder = Session.__new__(Session)
    holder.id = rid
    return HostAgent._run_scratch(HostAgent.__new__(HostAgent), given, holder, unattended)


def _old(path: Path, age: float) -> None:
    t = time.time() - age
    for d, dirs, files in os.walk(path):
        for n in files + dirs:
            os.utime(os.path.join(d, n), (t, t), follow_symlinks=False)
    os.utime(path, (t, t))


def _former(old: Path, new: Path, home: Path, rid: str) -> tuple[Path, Path]:
    """A run as the host agent before TD-3857 left it: its scratch under the former default, its twin on disk."""
    path = Path(scratch.make(old, rid, home))
    assert scratch.link_copies(path, new, rid, home)
    return path, scratch.twin_of(path, new)


def _git_work(at: Path) -> None:
    at.mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "-q", str(at)], check=True, env=env)
    (at / "unsaved").write_text("x")


# -- the default ---------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_an_unset_root_settles_as_the_wanted_one_and_as_tmp_where_that_is_missing_or_read_only(tmp_path, monkeypatch):
    def settled(wanted: Path) -> str:
        monkeypatch.setattr(hosts, "SCRATCH_ROOT_WANTED", str(wanted))
        monkeypatch.setattr(hosts, "DEFAULT_SCRATCH_ROOT", "")
        return hosts.default_scratch_root()

    assert settled(tmp_path) == str(tmp_path)
    assert settled(tmp_path / "missing") == hosts.SCRATCH_ROOT_FALLBACK
    (tmp_path / "file").write_text("x")
    assert settled(tmp_path / "file") == hosts.SCRATCH_ROOT_FALLBACK
    monkeypatch.setattr(os, "access", lambda _p, _mode: False)
    assert settled(tmp_path) == hosts.SCRATCH_ROOT_FALLBACK


@pytest.mark.unit
def test_the_shipped_default_is_var_tmp_and_the_former_one_tmp():
    text = Path(hosts.__file__).read_text(encoding="utf-8")
    for line in ('SCRATCH_ROOT_WANTED = "/var/tmp"', 'SCRATCH_ROOT_FALLBACK = "/tmp"', 'FORMER_SCRATCH_ROOT = "/tmp"'):
        assert line in text


@pytest.mark.unit
def test_only_a_host_naming_no_root_walks_the_former_default(world):
    new, old, home = world
    assert hosts.local_host().former_scratch_root == str(old)
    (home / "hosts.yml").write_text(f"local:\n  scratch_root: {new}\n")
    assert hosts.local_host().former_scratch_root == ""
    assert scratch.former_root(str(old), str(new)) == ""  # no directory there: nothing to walk, and none made
    scratch.ensure_parent(old)
    assert scratch.former_root(str(old), str(new)) == str(old)
    assert scratch.former_root(str(old), str(old)) == ""  # one path, both resolved
    link = new.parent / "l"
    link.symlink_to(old)
    assert scratch.former_root(str(old), str(link)) == ""


# -- copies ---------------------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_a_new_run_on_a_disk_has_a_real_copies_and_one_on_a_tmpfs_its_twin(world, monkeypatch):
    new, _old_root, _home = world
    path = Path(_run())
    copies = path / scratch.COPIES_DIR
    assert path.parent == scratch.parent(new) and copies.is_dir() and not copies.is_symlink()
    assert sorted(p.name for p in scratch.parent(new).iterdir()) == [path.name]  # no twin
    assert _run(str(path)) == str(path) and not copies.is_symlink()

    seat = new.parent / "s"
    seat.mkdir()
    (_home / "hosts.yml").write_text(f"local:\n  name: h\n  seat_root: {seat}\n")
    monkeypatch.setattr(diskbook, "fs_type", lambda p: "tmpfs" if str(p).startswith(str(seat)) else "ext4")
    on_tmpfs = Path(_run(rid="ao-s"))
    link = on_tmpfs / scratch.COPIES_DIR
    assert on_tmpfs.parent == scratch.parent(seat) and link.is_symlink()
    assert os.readlink(link) == str(scratch.twin_of(on_tmpfs, new) / scratch.COPIES_DIR)


@pytest.mark.unit
@pytest.mark.parametrize("fs", ["ext4", "tmpfs"])
def test_a_restart_of_a_run_under_the_former_default_keeps_its_directory_link_and_twin(world, monkeypatch, fs):
    new, old, home = world
    monkeypatch.setattr(diskbook, "fs_type", lambda _p: fs)
    path, twin = _former(old, new, home, "ao-x")
    (path / scratch.COPIES_DIR / "review").mkdir()
    assert _run(str(path)) == str(path)
    assert os.readlink(path / scratch.COPIES_DIR) == str(twin / scratch.COPIES_DIR)
    assert (twin / scratch.COPIES_DIR / "review").is_dir()
    assert Path(_run(rid="ao-new")).parent == scratch.parent(new)  # a fresh start leaves the former default


@pytest.mark.unit
def test_the_touch_renews_nothing_under_copies_and_still_counts_and_sizes_it(world):
    new, _old_root, home = world
    path = Path(_run())
    (path / scratch.COPIES_DIR / "review").mkdir()
    copy, other = path / scratch.COPIES_DIR / "review" / "a", path / "b"
    for f in (copy, other):
        f.write_bytes(b"x" * 3000)
    _old(path, 3 * DAY)
    was = copy.stat().st_atime_ns
    tally = diskbook.Tally()
    tally.seat = {}
    scratch.keep_alive(new, {"ao-x": str(path)}, home, time.time_ns(), tally)
    assert copy.stat().st_atime_ns == was and other.stat().st_atime_ns > was
    assert tally.seat["ao-x"]["inodes"] == 5  # copies/, review/, a, b and owner.json


# -- the hourly and pressure passes ----------------------------------------------------------------------------------


@pytest.mark.integration
async def test_the_hourly_pass_keeps_a_live_former_run_and_takes_an_ended_one(agent, world, tmp_path, monkeypatch):
    new, old, home = world
    await park_ticks(agent)
    one = await agent.rpc_create(name="a", dir=str(tmp_path), adapter="shell")
    try:
        live, twin = _former(old, new, paths.home(), one["id"])
        agent.sessions[one["id"]].scratch = str(live)
        gone, gone_twin = _former(old, new, paths.home(), "ao-gone-1")
        _git_work(twin / scratch.COPIES_DIR / "work")
        for p in (live, twin, gone, gone_twin):
            _old(p, 2 * DAY)
        monkeypatch.setattr(scratch, "COPY_KEEP_S", -60)  # every copy reads as quiet: change times cannot be set back
        ended = time.time() - 2 * DAY
        named = {str(live): (one["id"], None), str(gone): ("ao-gone-1", ended)}
        got = agent._prune_runs(datetime.now(UTC), set(), set(), {one["id"]: str(live)}, named)["scratch"]
        assert live.is_dir() and twin.is_dir() and (live / scratch.COPIES_DIR / "work").is_dir()
        assert not gone.exists() and not gone_twin.exists()
        assert [k["why"] for k in got["kept"] if k["path"].endswith("/work")] == [scratch.GIT_WORK]  # listed once
        assert got["held"] >= diskbook.size_of(twin) + diskbook.size_of(live)
    finally:
        await agent.rpc_kill(one["id"])


@pytest.mark.integration
async def test_a_live_seats_twin_stays_over_the_hourly_pass_and_an_ended_one_goes(agent, world, tmp_path, monkeypatch):
    new, _old_root, _home = world
    seat = new.parent / "s"
    seat.mkdir()
    (paths.home() / "hosts.yml").write_text(f"local:\n  seat_root: {seat}\n")
    monkeypatch.setattr(diskbook, "fs_type", lambda p: "tmpfs" if str(p).startswith(str(seat)) else "ext4")
    await park_ticks(agent)
    one = await agent.rpc_create(name="a", dir=str(tmp_path), adapter="shell", unattended=True)
    try:
        path = Path(agent.sessions[one["id"]].scratch)
        assert path.parent == scratch.parent(seat)
        twin = scratch.twin_of(path, new)
        ended = Path(scratch.make(seat, "ao-gone-2", paths.home()))
        assert scratch.link_copies(ended, new, "ao-gone-2", paths.home())
        ended_twin = scratch.twin_of(ended, new)
        late = Path(scratch.make(seat, "ao-late-3", paths.home()))
        assert scratch.link_copies(late, new, "ao-late-3", paths.home())
        late_twin = scratch.twin_of(late, new)
        for p in (twin, ended_twin, ended, late_twin):
            _old(p, DAY)
        named = {str(path): (one["id"], None), str(ended): ("ao-gone-2", time.time() - 25 * HOUR)}
        named[str(late)] = ("ao-late-3", time.time() - 2 * HOUR)
        got = agent._prune_runs(datetime.now(UTC), set(), set(), {one["id"]: str(path)}, named)["scratch"]
        assert late_twin.is_dir()  # within `scratch_keep_hours` of its run's end, however long quiet
        assert not [k for k in got["kept"] if k["path"] == str(twin)]  # named by its record, so never weighed
        assert twin.is_dir() and (path / scratch.COPIES_DIR).is_dir()
        assert not ended.exists() and not ended_twin.exists()
    finally:
        await agent.rpc_kill(one["id"])


@pytest.mark.unit
def test_a_reclaim_of_the_new_root_keeps_a_live_former_runs_twin_and_takes_an_ended_ones(world):
    new, old, home = world
    live, twin = _former(old, new, home, "ao-l")
    gone, gone_twin = _former(old, new, home, "ao-g")
    late, late_twin = _former(old, new, home, "ao-r")
    for name, make in (("quiet", Path.mkdir), ("held", _git_work)):
        make(twin / scratch.COPIES_DIR / name)
    (twin / "loose").write_text("x")  # not a copy: rule 4 leaves it
    _old(twin, DAY)
    _old(gone_twin, DAY)
    _old(late_twin, DAY)
    now = time.time() + 3 * DAY
    named = {str(live): ("ao-l", None), str(gone): ("ao-g", now - 2 * HOUR), str(late): ("ao-r", now - 60)}
    agent = HostAgent.__new__(HostAgent)
    agent.sessions = {}
    scratch.reclaim(new, home, named, lambda _p: False, [], lambda: 0.1, now, threading.Lock())
    assert not gone_twin.exists() and late_twin.is_dir()  # ended a minute ago: quiet for a day, not yet due
    assert twin.is_dir() and (twin / "loose").is_file()
    assert sorted(p.name for p in (twin / scratch.COPIES_DIR).iterdir()) == ["held"]


@pytest.mark.unit
def test_the_records_read_before_a_removal_cover_a_runs_twin(world):
    new, old, _home = world
    path, twin = _former(old, new, paths.home(), "ao-l")
    record = Session.__new__(Session)
    record.id, record.scratch, record.state, record.ended = "ao-l", str(path), "idle", None
    agent = HostAgent.__new__(HostAgent)
    agent.sessions = {"ao-l": record}
    assert agent._live_scratch(str(path)) and agent._live_scratch(str(twin))
    record.state = "exited"
    assert not agent._live_scratch(str(twin))


@pytest.mark.unit
def test_two_records_naming_one_directory_keep_it_live_or_take_the_later_end(world):
    new, old, _home = world
    a, b = str(scratch.parent(old) / "0123abcd"), str(scratch.parent(new) / "0123abcd")
    key = str(scratch.parent(new) / "0123abcd")
    for named in ({a: ("x", None), b: ("y", 5.0)}, {a: ("y", 5.0), b: ("x", None)}):
        assert scratch.twin_named(named, new)[key] == ("x", None)
    assert scratch.twin_named({a: ("x", 9.0), b: ("y", 5.0)}, new)[key] == ("x", 9.0)


@pytest.mark.unit
def test_a_copies_root_that_is_a_scratch_root_is_walked_once(world):
    new, old, home = world
    agent = HostAgent.__new__(HostAgent)
    scratch.ensure_parent(old)
    assert agent._scratch_pools() == [str(new), str(old)]
    assert agent._twin_root(agent._scratch_pools()) == ""
    (home / "hosts.yml").write_text(f"local:\n  copies_root: {new.parent / 'c'}\n")
    assert agent._twin_root(agent._scratch_pools()) == str(new.parent / "c")


@pytest.mark.integration
async def test_a_scratch_home_naming_no_root_removes_nothing_with_git_work(agent, world):
    new, old, _home = world
    await park_ticks(agent)
    gone_home = new.parent / "gone"
    dirs = [Path(scratch.make(root, "ao-o", gone_home)) for root in (new, old)]
    for d in dirs:
        _git_work(d / "repo")
        _old(d, 2 * DAY)
    agent._prune_runs(datetime.now(UTC), set(), set(), {}, {})
    assert all((d / "repo" / "unsaved").is_file() for d in dirs)
