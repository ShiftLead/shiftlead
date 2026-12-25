"""TD-3855 (TD-3844's build), design §4.6 *A pool on a disk is read in bytes too*, §4.5a *New session*, *Inbox row:
waiting for room*, §4.7 `ao disk`: a pool that is not a `tmpfs` is read by the lower of its free inodes and its free
bytes over `DISK_SPAN`, and what a full or low one says is in gigabytes where bytes are short. A `tmpfs` reads as
before. `statvfs` and the mount table are stubbed."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks
from test_room_on_a_host import SHELL, _plenty, _repo

from sessionorc import diskbook, notify, roomwait, scratch
from sessionorc.client import AgentError, LocalClient
from shiftlead import cli

GB = 1024**3
BLOCK = 4096
NOW = "2026-12-24T22:00:00Z"


@pytest.fixture
def table(tmp_path):
    """A mount table: `/` on ext4, `tmp_path/t` a tmpfs."""
    path = tmp_path / "mountinfo"
    path.write_text(f"1 0 8:1 / / rw - ext4 /dev/sda rw\n2 1 0:1 / {tmp_path}/t rw shared:1 - tmpfs tmpfs rw\n")
    return str(path)


def _stat(monkeypatch, free: float, total: float = 158, inodes: tuple[int, int] = (900, 1000)) -> None:
    """`os.statvfs` answering `free` of `total` GB, and `inodes` (free, total)."""
    got = SimpleNamespace(
        f_frsize=BLOCK,
        f_bavail=int(free * GB / BLOCK),
        f_blocks=int(total * GB / BLOCK),
        f_favail=inodes[0],
        f_files=inodes[1],
    )
    monkeypatch.setattr(diskbook.os, "statvfs", lambda _p: got)


@pytest.mark.unit
@pytest.mark.parametrize(
    "free, reclaim, low, full",
    [(38, False, False, False), (9, True, False, False), (5.9, True, True, False), (1.9, True, True, True)],
)
def test_a_large_disks_lines_in_gigabytes(tmp_path, table, monkeypatch, free, reclaim, low, full):
    _stat(monkeypatch, free)
    got = diskbook.pool_reading(tmp_path, table)
    assert got.disk and (got.share < scratch.PRESSURE_LOW) is reclaim
    state = scratch.step_low({}, [("shared", str(tmp_path), True, got)], {"shared"}, "shared", lambda _p, _b: [], NOW)
    assert bool(state.get("shared", {}).get("low")) is low
    spells = scratch.step_full([], got.share, NOW, got.disk)
    assert spells == ([{"since": NOW, "disk": True}] if full else [])


@pytest.mark.unit
def test_a_full_spell_on_a_disk_ends_at_four_gigabytes(tmp_path, table, monkeypatch):
    spells = [{"since": NOW, "disk": True}]
    _stat(monkeypatch, 3.9)
    assert scratch.step_full(spells, diskbook.share_free(tmp_path, table), NOW) == spells
    _stat(monkeypatch, 4)
    assert scratch.step_full(spells, diskbook.share_free(tmp_path, table), NOW) == [{**spells[0], "until": NOW}]


@pytest.mark.unit
def test_what_is_short_is_said_and_a_small_disk_reads_its_own_size(tmp_path, table, monkeypatch):
    _stat(monkeypatch, 120)
    assert diskbook.pool_reading(tmp_path, table) == (0.9, True, None), "over the span, never over one: files tell"
    _stat(monkeypatch, 120, inodes=(1000, 1000))
    assert diskbook.pool_reading(tmp_path, table) == (1.0, True, None)
    _stat(monkeypatch, 4)
    assert diskbook.pool_reading(tmp_path, table) == (0.1, True, 4 * GB)
    _stat(monkeypatch, 4, total=20)
    assert diskbook.pool_reading(tmp_path, table) == (0.2, True, 4 * GB)
    _stat(monkeypatch, 4, inodes=(10, 1000))
    assert diskbook.pool_reading(tmp_path, table) == (0.01, True, None)
    _stat(monkeypatch, 4, inodes=(0, 0))
    assert diskbook.pool_reading(tmp_path, table) == (0.1, True, 4 * GB), "no inode count reads by bytes"


@pytest.mark.unit
def test_a_tmpfs_reads_as_before(tmp_path, table, monkeypatch):
    (tmp_path / "t").mkdir()
    _stat(monkeypatch, 4, total=16)
    assert diskbook.pool_reading(tmp_path / "t", table) == (0.25, False, None)
    _stat(monkeypatch, 15, total=16, inodes=(1, 10))
    assert diskbook.pool_reading(tmp_path / "t", table) == (0.1, False, None)
    _stat(monkeypatch, 1, total=16, inodes=(0, 0))
    assert diskbook.pool_reading(tmp_path / "t", table) == (0.0625, False, None)
    assert scratch.step_full([], 0.01, NOW) == [{"since": NOW}]


@pytest.mark.unit
def test_holders_are_counted_in_bytes_where_bytes_are_short(tmp_path):
    ours = scratch.parent(tmp_path)
    ours.mkdir(parents=True)
    big, many = ours / "big", ours / "many"
    big.mkdir()
    many.mkdir()
    (big / "f").write_bytes(os.urandom(4 * 1024 * 1024))
    os.link(big / "f", big / "again")  # a second link costs nothing
    for i in range(50):
        (many / str(i)).touch()
    by_size = scratch.holders(tmp_path, True)
    assert [h["name"] for h in by_size] == ["big", "many"] and 4 * 1024**2 <= by_size[0]["bytes"] < 5 * 1024**2
    assert [h["name"] for h in scratch.holders(tmp_path)] == ["many", "big"]
    spell = {"host": "h", "pool": "shared", "share_free": 0.12, "free_bytes": int(4.8 * GB), "holders": by_size[:1]}
    assert notify.disk_low_text(spell) == "h temporary space low (shared): 4.8 GB free. Largest: big (4.0 MB)"


@pytest.fixture
def disk(agent, tmp_path, monkeypatch):
    """The agent's pool on a stubbed 158 GB disk, its free GB set through `level`."""
    root = tmp_path / "p"
    root.mkdir()
    level = {"free": 100.0, "fs": "ext4", "inodes": 900}
    monkeypatch.setattr(type(agent), "_scratch_root", staticmethod(lambda: str(root)))
    monkeypatch.setattr(type(agent), "_seat_root", staticmethod(lambda: ""))
    monkeypatch.setattr(diskbook, "fs_type", lambda *_a: level["fs"])
    monkeypatch.setattr(
        diskbook,
        "free_space",
        lambda p: {
            "path": str(p),
            "bytes_free": int(level["free"] * GB),
            "bytes_total": 158 * GB,
            "inodes_free": level["inodes"],
            "inodes_total": 1000,
        },
    )
    return level


@pytest.mark.integration
async def test_a_low_disk_is_told_in_gigabytes(agent, disk):
    disk["free"] = 4.8
    (Path(agent._scratch_root()) / "f").write_bytes(b"x")  # something to hold the pool
    await asyncio.to_thread(agent._low_step, True)
    await agent._disk_low_pass()
    entry = await asyncio.to_thread(agent._disk_here)
    assert entry["pressure"]["shared"]["free_bytes"] == int(4.8 * GB)
    spell = agent._host_rec["disk_low"][f"{agent.host}:shared"]
    assert [(h["name"], "bytes" in h) for h in spell["holders"]] == [("f", True)], "walked by size"
    assert f"{agent.host} temporary space low (shared): 4.8 GB free" in notify.disk_low_text(spell)
    assert any("4.8 GB free" in line for line in cli.disk_lines({agent.host: entry}))


@pytest.mark.integration
async def test_tmp_on_a_disk_is_told_in_gigabytes_too(agent, disk, tmp_path, monkeypatch):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(scratch, "TMP_ROOT", str(tmp))
    monkeypatch.setattr(scratch, "same_fs", lambda a, _b: str(a) != str(tmp))
    disk["free"] = 4.8
    await asyncio.to_thread(agent._low_step, False)  # `tmp` is low on the reading alone
    entry = await asyncio.to_thread(agent._disk_here)
    assert entry["pressure"]["tmp"]["free_bytes"] == int(4.8 * GB)
    assert any("4.8 GB free" in line and "tmp" in line for line in cli.disk_lines({agent.host: entry}))


@pytest.mark.integration
async def test_a_disk_short_of_files_names_its_holders_by_files(agent, disk):
    disk["inodes"] = 120
    (Path(agent._scratch_root()) / "f").write_bytes(b"x")
    await asyncio.to_thread(agent._low_step, True)
    await agent._disk_low_pass()
    spell = agent._host_rec["disk_low"][f"{agent.host}:shared"]
    assert [(h["name"], "inodes" in h) for h in spell["holders"]] == [("f", True)] and "free_bytes" not in spell


@pytest.mark.integration
@pytest.mark.parametrize(
    "fs, free, said, starts",
    [
        ("ext4", 1.4, "1.4 GB free", "no new session starts"),
        ("tmpfs", 3.2, "2% free", "no command starts"),
    ],
)
async def test_a_full_spell_speaks_of_its_pool(agent, disk, tmp_path, monkeypatch, fs, free, said, starts):
    await park_ticks(agent)
    _plenty(monkeypatch)
    disk.update(fs=fs, free=free)
    await agent._full_pass()
    repo = _repo(tmp_path)
    async with LocalClient() as person:
        with pytest.raises(AgentError) as refused:  # a start that waits for room
            await person.call("create", name="w", dir=str(repo), worktree="w", wait_for_room=True, **SHELL)
        got = await person.call("create", name="mine", dir=str(repo), **SHELL)
    words = f"{agent.host}'s temporary disk is full: {said}"
    assert str(refused.value).startswith(f"no-room: {words} ")
    assert refused.value.data["room"].get("free_bytes") == (int(free * GB) if fs == "ext4" else None)
    assert f"disk full, {said}" in roomwait.why_text(refused.value.data["room"])
    room = got["room"]
    assert roomwait.room_words(room) == f"{agent.host}'s temporary disk is full: {said}"  # `ao new` and the form
    wait = {"room": room, "repos": {"r": {"refs": {"TD-1": {}}}}}
    assert f"disk full, {said}" in roomwait.row_text(agent.host, wait)
    entry = await asyncio.to_thread(agent._disk_here)
    lines = cli.disk_lines({agent.host: entry})
    since = datetime.fromisoformat(entry["full"][0]["since"]).astimezone(UTC).astimezone()
    assert any(f"full since {since:%H:%M}: {starts}" in line for line in lines), lines
