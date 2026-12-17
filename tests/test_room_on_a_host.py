"""Room on a host (design §4.9 *Room on a host*, TD-2512, built by TD-2886): a create asked to wait for room makes the
room test first — the live count under `scale.live` and the `ram` half's room for one more session — and is refused
with `no-room` and its `room` having made nothing; let through at the cap, it promises an evictable seat to its slot
and closes it just before the launch. A create that does not wait goes on, its reply saying the host had no room."""

from __future__ import annotations

import asyncio
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import memory, scratch
from sessionorc.client import AgentError, LocalClient

GB = 1024**3
SHELL = {"adapter": "shell", "argv": ["bash", "--norc"]}


def _plenty(monkeypatch):
    monkeypatch.setattr(memory, "read_bytes", lambda *a, **k: (100 * GB, 128 * GB))


async def _start(person, tmp_path, name, **kw):
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", name=name, dir=str(tmp_path / name), **SHELL, **kw))["id"]


def _extra_seat(agent, sid, line, idle_for):
    rec = agent.sessions[sid]
    rec.seat, rec.scale = {"trigger": "asks"}, {"line": line}
    rec.state, rec.confidence, rec.pending = "idle", "hook", None
    rec.git = {"dirty": 0, "unpushed": 0}
    rec.since = (datetime.now(UTC) - idle_for).isoformat()
    return rec


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "t@t"],
        ["git", "config", "user.name", "t"],
    ):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "README").write_text("x")
    subprocess.run(["git", "add", "README"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def _live(agent):
    return [r for r in agent.sessions.values() if r.state not in ("exited", "closed")]


@pytest.mark.integration
async def test_over_the_cap_a_waiting_create_is_refused_and_closes_nothing(agent, tmp_path, monkeypatch):
    """At cap 2 with 3 live (the person went over) and two idle clean extras, closing one and starting one would leave
    3: the waiting start is refused, nothing closed, no record, no name and no slot held; the person's start goes on."""
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person:
        seats = [
            _extra_seat(agent, await _start(person, tmp_path, f"tl-{i}"), "tl", timedelta(minutes=9)) for i in (2, 3)
        ]
        await _start(person, tmp_path, "mine")
        agent._machine_cap = 2
        before = set(agent.sessions)
        (tmp_path / "w").mkdir()
        with pytest.raises(AgentError) as e:
            await person.call("create", name="w", dir=str(tmp_path / "w"), wait_for_room=True, **SHELL)
        room = e.value.data["room"]
        assert str(e.value).startswith("no-room") and room["why"] == "full" and (room["live"], room["cap"]) == (3, 2)
        assert room["host"] == agent.host and set(agent.sessions) == before
        assert [s.state for s in seats] == ["idle", "idle"] and not any(agent._room_held)
        got = await person.call("create", name="w", dir=str(tmp_path / "w"), **SHELL)  # the person's: never held
        assert got["state"] not in ("exited", "closed") and got["room"]["why"] == "full"


@pytest.mark.integration
async def test_at_the_cap_a_waiting_create_goes_on_and_closes_the_evictable_seat(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person:
        seat = _extra_seat(agent, await _start(person, tmp_path, "tl-2"), "tl", timedelta(minutes=9))
        await _start(person, tmp_path, "mine")
        agent._machine_cap = 2
        sid = await _start(person, tmp_path, "w", wait_for_room=True)
        assert agent.sessions[sid].state not in ("exited", "closed")
        assert seat.state == "closed" and seat.scale["last"]["why"] == "host full, room for w"
        assert len(_live(agent)) == 2 and not agent._room_promised


@pytest.mark.integration
async def test_two_waiting_creates_at_one_place_left_start_one(agent, tmp_path, monkeypatch):
    """At the cap with one evictable seat, and below it with one place, two waiting creates from two connections in
    one moment: one starts, the other is refused for room."""
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person, LocalClient() as other:
        _extra_seat(agent, await _start(person, tmp_path, "tl-2"), "tl", timedelta(minutes=9))
        await _start(person, tmp_path, "mine")
        for cap, names in ((2, ("x", "y")), (3, ("p", "q"))):
            agent._machine_cap = cap
            for n in names:
                (tmp_path / n).mkdir()
            got = await asyncio.gather(
                *(
                    c.call("create", name=n, dir=str(tmp_path / n), wait_for_room=True, **SHELL)
                    for c, n in zip((person, other), names, strict=True)
                ),
                return_exceptions=True,
            )
            refused = [g for g in got if isinstance(g, AgentError)]
            assert len(refused) == 1 and refused[0].data["room"]["why"] == "full", (cap, got)
            assert len(_live(agent)) == cap and not any(agent._room_held)


@pytest.mark.integration
async def test_a_promised_seat_is_one_starts_alone_and_a_busy_one_leaves_another_or_none(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person:
        a = _extra_seat(agent, await _start(person, tmp_path, "tl-2"), "tl", timedelta(minutes=50))
        b = _extra_seat(agent, await _start(person, tmp_path, "tl-3"), "tl", timedelta(minutes=5))
        agent._machine_cap = 2
        slot = await agent._take_room("w", None)
        assert agent._room_promised == {a.id: slot}  # the longest idle, promised and not closed
        with pytest.raises(Exception, match="no-room"):  # the count holds the slot: 3 over a cap of 2
            await agent._take_room("v", None)
        assert not agent._evictable(a, datetime.now(UTC), None)  # no other test or eviction reads it as evictable
        a.state = "working"  # mail reached it before the close: the close takes another unpromised seat
        await agent._close_promised(slot, "w", None, set())
        assert a.state == "working" and b.state == "closed" and not agent._room_promised
        slot.clear()
        b.state = "idle"
        agent.sessions.pop(b.id)
        c = _extra_seat(agent, await _start(person, tmp_path, "tl-4"), "tl", timedelta(minutes=5))
        slot = await agent._take_room("w", None)
        c.state = "working"  # and with none left, the start goes on one over, closing nothing
        await agent._close_promised(slot, "w", None, set())
        assert a.state == c.state == "working"
        slot.clear()


@pytest.mark.integration
async def test_a_refused_create_leaves_no_worktree_and_the_later_one_makes_its_own(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _plenty(monkeypatch)
    repo = _repo(tmp_path)
    async with LocalClient() as person:
        await _start(person, tmp_path, "mine")
        agent._machine_cap = 1
        with pytest.raises(AgentError, match="no-room"):
            await person.call("create", name="td-9", dir=str(repo), worktree="td-9", wait_for_room=True, **SHELL)
        assert not (repo / ".claude" / "worktrees" / "td-9").exists()
        branches = subprocess.run(["git", "branch", "--list", "td-9"], cwd=repo, capture_output=True, text=True)
        listed = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True)
        assert branches.stdout.strip() == "" and "td-9" not in listed.stdout
        agent._machine_cap = 2
        got = await person.call("create", name="td-9", dir=str(repo), worktree="td-9", wait_for_room=True, **SHELL)
        assert got["worktree_made"] is True


@pytest.mark.integration
async def test_a_create_that_fails_after_the_take_frees_its_slot_and_closes_no_seat(agent, tmp_path, monkeypatch):
    """A worktree that cannot be made (here: a directory that is no git repo) after a waiting create was let through at
    the cap on an evictable seat: the seat is not closed, the slot and its promise go."""
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person:
        seat = _extra_seat(agent, await _start(person, tmp_path, "tl-2"), "tl", timedelta(minutes=9))
        agent._machine_cap = 1
        (tmp_path / "plain").mkdir()
        with pytest.raises(AgentError) as e:
            await person.call(
                "create", name="w", dir=str(tmp_path / "plain"), worktree="w", wait_for_room=True, **SHELL
            )
        assert "room" not in e.value.data
        assert seat.state == "idle" and not any(agent._room_held) and not any(agent._room_promised.values())


@pytest.mark.integration
async def test_memory_below_the_line_refuses_a_waiting_create_and_lets_a_persons_through(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(memory, "read_bytes", lambda *a, **k: (14 * GB, 100 * GB))
    async with LocalClient() as person:
        (tmp_path / "w").mkdir()
        with pytest.raises(AgentError) as e:
            await person.call("create", name="w", dir=str(tmp_path / "w"), wait_for_room=True, **SHELL)
        room = e.value.data["room"]
        assert room["why"] == "memory" and room["share_free"] == 0.14 and "short of memory: 14% free" in str(e.value)
        got = await person.call("create", name="w", dir=str(tmp_path / "w"), **SHELL)
        assert got["room"]["why"] == "memory"


@pytest.mark.integration
@pytest.mark.parametrize("unit", [True, False])
async def test_the_room_is_the_sessions_units_and_its_cache_is_room(agent, tmp_path, monkeypatch, unit):
    """TD-3161: kmaster's figures of 2026-12-12, an 8 GB limit 7.1 GB in use and most of that cache, have room, read on
    the sessions' unit or, where the host has none, the agent's own path; the same limit full of `anon` has none."""
    await park_ticks(agent)
    proc, cg = tmp_path / "proc", tmp_path / "cg"
    (proc / "self").mkdir(parents=True)
    (proc / "meminfo").write_text(f"MemTotal: {31 * GB // 1024} kB\nMemAvailable: {26 * GB // 1024} kB\n")
    (proc / "self" / "cgroup").write_text("0::/agent.service\n")
    here = cg / ("system.slice/shiftlead-tmux.service" if unit else "agent.service")
    here.mkdir(parents=True)
    (here / "memory.max").write_text(str(8 * GB))
    (here / "memory.current").write_text(str(int(7.1 * GB)))
    mb = 1024**2
    stat = {"anon": 938, "active_file": 2975, "inactive_file": 502, "slab_reclaimable": 2406}
    (here / "memory.stat").write_text("".join(f"{k} {v * mb}\n" for k, v in stat.items()))
    monkeypatch.setattr(memory, "PROC", str(proc))
    monkeypatch.setattr(memory, "CGROUP", str(cg))
    got = await agent.rpc_room()
    assert got["room"] and got["share_free"] > 0.8
    (here / "memory.stat").write_text(f"anon {int(7.1 * GB)}\n")
    got = await agent.rpc_room()
    assert not got["room"] and got["why"] == "memory" and got["share_free"] < 0.2


def _tree(tmp_path, monkeypatch, *, meminfo=True, stat=True):
    """A `/proc` and a cgroup tree under `tmp_path`, the agent's own path limited to 8 GB with 7.1 GB in use."""
    proc, cg = tmp_path / "proc", tmp_path / "cg"
    (proc / "self").mkdir(parents=True)
    if meminfo:
        (proc / "meminfo").write_text(f"MemTotal: {31 * GB // 1024} kB\nMemAvailable: {26 * GB // 1024} kB\n")
    (proc / "self" / "cgroup").write_text("0::/agent.service\n")
    here = cg / "agent.service"
    here.mkdir(parents=True)
    (here / "memory.max").write_text(str(8 * GB))
    (here / "memory.current").write_text(str(int(7.1 * GB)))
    if stat:
        (here / "memory.stat").write_text(f"inactive_file {7 * GB}\n")
    monkeypatch.setattr(memory, "PROC", str(proc))
    monkeypatch.setattr(memory, "CGROUP", str(cg))


@pytest.mark.integration
async def test_an_unreadable_memory_stat_counts_nothing_as_reclaimable(agent, tmp_path, monkeypatch):
    """TD-3229: with no `memory.stat` under the limit, nothing in use is reclaimable: 0.9 GB of 8 GB free, no room;
    the same limit with its use cache has room."""
    await park_ticks(agent)
    _tree(tmp_path, monkeypatch, stat=False)
    avail, total = memory.read_bytes()
    assert total == 8 * GB and avail == 8 * GB - int(7.1 * GB)
    got = await agent.rpc_room()
    assert not got["room"] and got["why"] == "memory" and got["share_free"] == 0.113
    (tmp_path / "cg" / "agent.service" / "memory.stat").write_text(f"inactive_file {7 * GB}\n")
    assert (await agent.rpc_room())["room"]


@pytest.mark.integration
async def test_an_unreadable_meminfo_is_no_reading_and_never_refuses(agent, tmp_path, monkeypatch):
    """TD-3229: with no `/proc/meminfo` the host's room is unknown: no reading, no halves, and memory refuses no
    create, even under a full limit."""
    await park_ticks(agent)
    _tree(tmp_path, monkeypatch, meminfo=False, stat=False)
    assert memory.read_bytes() is None and memory.read_halves() is None
    got = await agent.rpc_room()
    assert got["room"] and got["why"] is None and got["share_free"] is None


@pytest.mark.integration
async def test_a_session_created_within_the_warm_spell_counts_its_memory(agent, tmp_path, monkeypatch):
    """Room for one more above 20% free, by a quarter of a session: a live record created a moment ago takes it."""
    await park_ticks(agent)
    total = 10 * GB
    monkeypatch.setattr(memory, "read_bytes", lambda *a, **k: (int(0.2 * total + 1.25 * scratch.SESSION_MEMORY), total))
    async with LocalClient() as person:
        assert (await agent.rpc_room())["room"]
        old = agent.sessions[await _start(person, tmp_path, "old")]
        old.created = (datetime.now(UTC) - timedelta(seconds=scratch.SESSION_WARM + 5)).isoformat()
        assert (await agent.rpc_room())["room"]  # past the warm spell: its memory is in the reading
        await _start(person, tmp_path, "new")
        got = await agent.rpc_room()
        assert not got["room"] and got["why"] == "memory"


@pytest.mark.integration
async def test_host_room_reads_the_test_without_a_slot(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _plenty(monkeypatch)
    async with LocalClient() as person:
        await _start(person, tmp_path, "mine")
        agent._machine_cap = 1
        got = await person.call("host_room", host=agent.host)
        assert got == {"host": agent.host, "room": False, "why": "full", "live": 1, "cap": 1, "share_free": 0.781}
        assert not any(agent._room_held)
