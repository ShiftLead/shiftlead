"""A full pool stops every command (design §4.6, §4.9 *Room on a host*, TD-3460): the pool's full spells, kept in
memory and `disk.json`, carried to the home by host, and no start that waits for room while the host's own is open."""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from test_room_on_a_host import SHELL, _plenty, _repo, _start

from sessionorc import diskbook, roomwait, scratch
from sessionorc.client import AgentError, LocalClient
from shiftlead import cli

T0 = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)


def _z(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(shares, spells=None):
    spells = spells or []
    for i, share in enumerate(shares):
        spells = scratch.step_full(spells, share, _z(T0 + timedelta(minutes=i)))
    return spells


@pytest.mark.unit
def test_one_spell_from_the_first_reading_under_five_to_the_first_at_ten():
    want = [{"since": _z(T0 + timedelta(minutes=1)), "until": _z(T0 + timedelta(minutes=4))}]
    assert _run([0.06, 0.04, 0.08, 0.09, 0.10]) == want
    held = _run([0.06, 0.04, 0.08])
    assert scratch.step_full(held, None, _z(T0)) == held, "a failed reading changes nothing"


@pytest.mark.unit
@pytest.mark.parametrize("shares", [[0.05, 0.06, 0.2, 0.05], [None, None]])
def test_a_pool_that_never_reads_under_five_has_no_spell(shares):
    assert _run(shares) == []


@pytest.mark.unit
def test_an_ended_spell_is_kept_a_day_and_an_open_one_for_ever():
    done = [{"since": _z(T0), "until": _z(T0 + timedelta(minutes=1))}]
    end = T0 + timedelta(minutes=1, hours=24)
    assert scratch.step_full(done, 0.5, _z(end - timedelta(seconds=1))) == done
    assert scratch.step_full(done, 0.5, _z(end)) == []
    still = [{"since": _z(T0)}]
    assert scratch.step_full(still, 0.0, _z(T0 + timedelta(days=3))) == still


@pytest.mark.unit
def test_an_instant_is_in_a_spell_from_two_minutes_before_it_to_its_end():
    since, until = T0, T0 + timedelta(minutes=10)
    spell = {"since": _z(since), "until": _z(until)}
    at = lambda t: scratch.full_spell_at([spell], t)  # noqa: E731
    assert at(since - timedelta(seconds=120)) == spell
    assert at(since - timedelta(seconds=121)) is None
    assert at(until) == spell
    assert at(until + timedelta(seconds=1)) is None
    opened = {"since": _z(since)}
    assert scratch.full_spell_at([opened], since + timedelta(days=9)) == opened


@pytest.mark.unit
def test_the_homes_record_holds_each_hosts_spells_and_a_silent_node_keeps_its_own():
    a, b = [{"since": _z(T0)}], [{"since": _z(T0), "until": _z(T0)}]
    got = diskbook.full_spells({}, {"home": {"full": a}, "node": {"full": b}}, "now")
    assert got == {"home": a, "node": b}
    for silent in ({"error": "down"}, {"kinds": {}}):  # an error, and an older build
        assert diskbook.full_spells(got, {"home": {"full": []}, "node": silent}, "now") == {"node": b}
    assert diskbook.full_spells(got, {"home": {"full": a}}, "now") == {"home": a}, "a host no longer asked has none"


@pytest.mark.unit
def test_the_words_say_the_disk():
    room = {"host": "kmaster", "why": "disk", "share_free": 0.03, "live": 3, "cap": 30}
    assert roomwait.why_text(room) == "disk full, 3% free"
    assert roomwait.room_words(room) == "kmaster's temporary disk is full: 3% free"
    assert roomwait.room_line(room) == "room: 3 of 30 live, disk full, 3% free"


@pytest.mark.unit
@pytest.mark.parametrize("seat", [False, True])
def test_ao_disk_says_the_open_spell_on_the_pools_line(seat):
    free = {"path": "/tmp/x", "bytes_free": 1, "bytes_total": 2}
    entry = {"at": None, "kinds": {}, "free": free, "full": [{"since": _z(T0)}]}
    if seat:
        entry["seat_free"] = {**free, "path": "/tmp/seats"}
    said = f" — full since {T0.astimezone():%H:%M}: no command starts"
    marked = [line for line in cli.disk_lines({"h": entry}) if line.endswith(said)]
    assert len(marked) == 1 and marked[0].startswith(f"  free under /tmp/{'seats (seats)' if seat else 'x'}:")
    entry["full"] = [{"since": _z(T0), "until": _z(T0)}]
    assert not any("no command starts" in line for line in cli.disk_lines({"h": entry}))


# -- the host agent -------------------------------------------------------------------------------------------------


@pytest.fixture
def level(agent, tmp_path, monkeypatch):
    """A pool the agent reads, its share free stubbed."""
    root = tmp_path / "p"
    root.mkdir()
    level = {"share": 0.5}
    monkeypatch.setattr(type(agent), "_scratch_root", staticmethod(lambda: str(root)))
    monkeypatch.setattr(type(agent), "_seat_root", staticmethod(lambda: ""))
    monkeypatch.setattr(diskbook, "pool_reading", lambda _p, *_a: diskbook.Pool(level["share"]))
    return level


async def _read(agent, level, share) -> None:
    level["share"] = share
    await agent._full_pass()


def _kept() -> list[dict[str, str]]:
    return diskbook.full_state(os.environ["SHIFTLEAD_HOME"])


@pytest.mark.integration
async def test_a_spell_is_written_with_no_reclaim_and_outlives_a_restart_and_the_hourly_pass(agent, level):
    await park_ticks(agent)
    await _read(agent, level, 0.02)
    spells = _kept()
    assert spells and "until" not in spells[0]
    home = os.environ["SHIFTLEAD_HOME"]
    assert type(agent)()._full_spells == spells  # loaded as the agent starts
    diskbook.write(home, agent.host, {}, {}, agent.started_at, datetime.now(UTC))
    assert _kept() == spells
    await agent._disk_low_pass()
    assert agent._host_rec["disk_full"] == {agent.host: spells}


@pytest.mark.integration
async def test_a_failed_write_leaves_the_spell_in_the_answer_and_is_tried_again(agent, level, monkeypatch):
    await park_ticks(agent)
    real = diskbook.set_full

    def full_disk(*_a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(diskbook, "set_full", full_disk)
    await _read(agent, level, 0.02)
    answer = await asyncio.to_thread(agent._disk_here)
    assert answer["full"] and "until" not in answer["full"][0] and not _kept()
    monkeypatch.setattr(diskbook, "set_full", real)
    await _read(agent, level, 0.03)  # no change to the spells, and the write is owed
    assert _kept() == answer["full"]


@pytest.mark.integration
async def test_a_reclaim_under_way_holds_up_no_full_reading(agent, level, monkeypatch):
    await park_ticks(agent)
    release = threading.Event()

    def slow_reclaim(*_a):
        release.wait(30)
        return True

    monkeypatch.setattr(agent, "_reclaim", slow_reclaim)
    level["share"] = 0.2
    now = datetime.now(UTC) + timedelta(seconds=scratch.PRESSURE_EVERY)
    agent._due_pressure(now)  # the reclaim starts over five
    await asyncio.sleep(0.05)
    level["share"] = 0.01
    agent._due_pressure(now + timedelta(seconds=scratch.PRESSURE_EVERY))  # no new pressure pass while it runs
    agent._due_full(now + timedelta(seconds=scratch.PRESSURE_EVERY))
    await agent._full_task
    assert not agent._pressure_task.done() and scratch.open_spell(agent._full_spells)
    level["share"] = 0.6
    agent._due_full(now + timedelta(seconds=2 * scratch.PRESSURE_EVERY))
    await agent._full_task
    release.set()
    await agent._pressure_task
    assert [set(s) for s in _kept()] == [{"since", "until"}]


@pytest.mark.integration
async def test_in_an_open_spell_a_waiting_start_is_refused_and_the_persons_goes_on(agent, level, tmp_path, monkeypatch):
    await park_ticks(agent)
    _plenty(monkeypatch)
    repo = _repo(tmp_path)
    await _read(agent, level, 0.03)
    async with LocalClient() as person:
        before = set(agent.sessions)
        with pytest.raises(AgentError) as e:
            await person.call("create", name="w", dir=str(repo), worktree="w", wait_for_room=True, **SHELL)
        room = e.value.data["room"]
        assert str(e.value).startswith("no-room") and room["why"] == "disk" and room["share_free"] == 0.03
        assert set(agent.sessions) == before and not (repo / ".claude" / "worktrees").exists()
        assert not any(agent._room_held)
        assert (await person.call("host_room", host=agent.host))["why"] == "disk"
        got = await person.call("create", name="mine", dir=str(repo), **SHELL)  # a seat's fill asks no wait either
        assert got["state"] not in ("exited", "closed") and got["room"]["why"] == "disk"
        assert roomwait.room_words(got["room"]) == f"{agent.host}'s temporary disk is full: 3% free"
        await _read(agent, level, 0.5)
        later = await _start(person, tmp_path, "w2", wait_for_room=True)
        assert later in agent.sessions


# -- the lasting record (§4.6 *A lasting record of full spells*, TD-3854) ----------------------------------------------


def _log(shares, log=None, pool="tmp", start=T0):
    for i, share in enumerate(shares):
        log = scratch.step_log(log, [(pool, "/p", share, None)], _z(start + timedelta(minutes=i)))
    return log


@pytest.mark.unit
def test_the_record_holds_a_spell_with_its_lowest_share_for_ninety_days_and_its_since():
    log = _log([0.06, 0.04, 0.01, 0.08, 0.10])
    spell = {"pool": "tmp", "path": "/p", "since": _z(T0 + timedelta(minutes=1)), "lowest": 0.01}
    assert log["spells"] == [{**spell, "until": _z(T0 + timedelta(minutes=4))}] and log["since"] == _z(T0)
    end = T0 + timedelta(minutes=4)
    later = _log([0.5], log, start=end + timedelta(days=40))
    assert later["spells"] == log["spells"] and later["since"] == _z(T0)
    assert _log([0.5], log, start=end + timedelta(days=90, seconds=-1))["spells"]
    assert _log([0.5], log, start=end + timedelta(days=90))["spells"] == []


@pytest.mark.unit
def test_no_reading_changes_nothing_and_a_pool_no_longer_watched_ends_its_open_spell():
    empty = _log([None])
    assert empty["spells"] == [] and empty["watched"] == {}, "a file system with no reading is not *not full*"
    log = _log([0.01])
    assert _log([None], log, start=T0 + timedelta(minutes=1)) == log
    gone = _log([0.5], log, pool="shared", start=T0 + timedelta(minutes=1))
    assert gone["spells"][0]["until"] == _z(T0 + timedelta(minutes=1)) and list(gone["watched"]) == ["shared"]


@pytest.mark.unit
def test_a_spell_full_already_holds_is_logged_from_its_start_though_it_ends_at_once():
    log = scratch.step_log(None, [("shared", "/p", 0.5, _z(T0))], _z(T0 + timedelta(minutes=5)))
    assert log["spells"] == [
        {"pool": "shared", "path": "/p", "since": _z(T0), "until": _z(T0 + timedelta(minutes=5)), "lowest": 0.5}
    ]


@pytest.mark.unit
def test_ao_disk_says_how_often_each_pool_was_full_and_since_when():
    day = datetime(2026, 12, 24, 12, 0).astimezone()
    at = _z(day.astimezone(UTC))
    spell = lambda h, m: {  # noqa: E731
        "pool": "tmp",
        "since": _z(day.replace(hour=h, minute=m).astimezone(UTC)),
        "until": _z(day.replace(hour=h, minute=m + 3).astimezone(UTC)),
    }
    log = {"since": at, "watched": {"tmp": at, "shared": at}, "spells": [spell(10, 0), spell(23, 11)]}
    assert cli._full_log_lines(log, day) == [
        "  shared: not full since 2026-12-24",
        "  tmp: full 2 times since 2026-12-24, last 23:11 to 23:14",
    ]
    assert "  tmp: full 2 times since 2026-12-24, last 2026-12-24 23:11 to 23:14" in cli._full_log_lines(
        log, day + timedelta(days=1)
    )
    log["spells"] = [{"pool": "tmp", "since": at}]
    assert cli._full_log_lines(log, day)[1] == "  tmp: full 1 time since 2026-12-24, last 12:00 and still"
    assert cli._full_log_lines(None, day) == []
    entry = {"at": None, "kinds": {}, "full_log": log}
    assert cli._full_log_lines(log, datetime.now().astimezone())[0] in cli.disk_lines({"h": entry})


def _record() -> dict:
    return diskbook.full_log(os.environ["SHIFTLEAD_HOME"])


@pytest.mark.integration
async def test_the_record_outlives_a_restart_and_the_hourly_rewrite_and_a_failed_write_is_tried_again(
    agent, level, monkeypatch
):
    await park_ticks(agent)
    real = diskbook.set_full

    def full_disk(*_a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(diskbook, "set_full", full_disk)
    await _read(agent, level, 0.02)
    assert _record() is None
    monkeypatch.setattr(diskbook, "set_full", real)
    await _read(agent, level, 0.03)
    record = _record()
    assert record["spells"][0]["lowest"] == 0.02 and "until" not in record["spells"][0]
    assert type(agent)()._full_log == record
    home = os.environ["SHIFTLEAD_HOME"]
    diskbook.write(home, agent.host, {}, {}, agent.started_at, datetime.now(UTC))
    assert _record() == record
    assert (await asyncio.to_thread(agent._disk_here))["full_log"] == record


@pytest.mark.integration
async def test_tmp_on_a_file_system_of_its_own_turns_low_and_logs_a_spell_and_holds_nothing_back(
    agent, level, tmp_path, monkeypatch
):
    await park_ticks(agent)
    tmp = tmp_path / "tmpfs"
    tmp.mkdir()
    monkeypatch.setattr(scratch, "TMP_ROOT", str(tmp))
    monkeypatch.setattr(scratch, "same_fs", lambda a, _b: str(a) != str(tmp))
    monkeypatch.setattr(diskbook, "pool_reading", lambda p, *_a: diskbook.Pool(0.01 if str(p) == str(tmp) else 0.5))
    await agent._full_pass()
    await asyncio.to_thread(agent._low_step, False)
    assert [(s["pool"], s["path"]) for s in _record()["spells"]] == [("tmp", str(tmp))]
    assert sorted(_record()["watched"]) == ["shared", "tmp"]
    assert list(diskbook.low_state(os.environ["SHIFTLEAD_HOME"])) == ["tmp"]
    # what the stage pass, the room test and the Queue read
    assert agent._full_spells == [] and _kept() == []
    answer = await asyncio.to_thread(agent._disk_here)
    assert answer["full"] == [] and list(answer["pressure"]) == ["tmp"]
    await agent._disk_low_pass()
    assert agent._host_rec.get("disk_full") in (None, {})


@pytest.mark.integration
async def test_no_tmp_pool_where_tmp_shares_a_pools_file_system(agent, level, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(scratch, "TMP_ROOT", str(tmp_path))  # the pool lies under it
    await _read(agent, level, 0.02)
    assert [p for p, _path, _r in agent._low_pools()[0]] == ["shared"]
    assert list(_record()["watched"]) == ["shared"]


@pytest.mark.integration
@pytest.mark.parametrize("mounted", [True, False])
async def test_shared_is_recorded_beside_seats_and_without_a_seat_reading(agent, tmp_path, monkeypatch, mounted):
    await park_ticks(agent)
    seat, root = tmp_path / "seat", tmp_path / "root"
    seat.mkdir()
    root.mkdir()
    monkeypatch.setattr(type(agent), "_seat_root", staticmethod(lambda: str(seat)))
    monkeypatch.setattr(type(agent), "_scratch_root", staticmethod(lambda: str(root)))
    monkeypatch.setattr(scratch, "same_fs", lambda _a, _b: False)
    monkeypatch.setattr(scratch, "has_reading", lambda _p: mounted)
    monkeypatch.setattr(diskbook, "share_free", lambda p, *_a: 0.01 if str(p) == str(root) else 0.5)
    await agent._full_pass()
    assert [(s["pool"], s["path"]) for s in _record()["spells"]] == [("shared", str(root))]
    assert sorted(_record()["watched"]) == (["seats", "shared"] if mounted else ["shared"])
    assert agent._full_spells == [], "`full` follows the reclaimed pool alone"


@pytest.mark.unit
@pytest.mark.parametrize("still_watched", [True, False])
def test_a_spell_open_as_the_reclaimed_pools_name_changes_is_not_logged_again(still_watched):
    log = _log([0.01], pool="shared")
    readings = [("seats", "/s", 0.5, _z(T0))]
    if still_watched:
        readings.append(("shared", "/p", 0.01, None))
    log = scratch.step_log(log, readings, _z(T0 + timedelta(minutes=1)))
    assert [(s["pool"], s["since"], "until" in s) for s in log["spells"]] == [("shared", _z(T0), not still_watched)]
