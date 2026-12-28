"""Two tick steps that held the loop (TD-3125, found by TD-3121's live check of the loop account, design §4.4 *A loop
that is late says what it spends*): one `gate` reading parses `logins.yml` once and compares each login's folder with
its default home once, however many profiles and adapters it asks (§6 *The profiles on an account*), and the seat
ledger's save makes and compares its text off the loop, its writers waiting on the save (§4.4 *Spend per seat*)."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import logins, paths, reading, seats, yamltext
from sessionorc import settings as settings_mod
from shiftlead import profiles


def _six_logins(tmp_path: Path) -> None:
    data = logins.empty()
    for i in range(6):
        (tmp_path / f"l{i}").mkdir()
        logins.add(data, "claude-code", tmp_path / f"l{i}", f"l{i}", "paul" if i % 2 else None)
    logins.save(data, "test", paths.home())


def _count(monkeypatch) -> tuple[list[str], list[str]]:
    """The parses of `logins.yml` and the folder comparisons with a default home (`profiles._default_home`) made from
    here on."""
    parses: list[str] = []
    homes: list[str] = []
    real_load, real_default = yamltext.load_file, profiles._default_home

    def load_file(p, *a, **kw):
        if Path(p).name == logins.LOGINS_FILE:
            parses.append(str(p))
        return real_load(p, *a, **kw)

    def default_home(tool, folder):
        homes.append(str(folder))
        return real_default(tool, folder)

    monkeypatch.setattr(yamltext, "load_file", load_file)
    monkeypatch.setattr(profiles, "_default_home", default_home)
    return parses, homes


@pytest.mark.integration
async def test_one_gate_reading_parses_logins_once_and_resolves_each_folder_once(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    _six_logins(tmp_path)
    parses, homes = _count(monkeypatch)
    got = await agent.rpc_gate()
    assert len(parses) <= 1, parses
    assert len(homes) <= 6, homes  # one per login, never one per profile per adapter
    assert {k: v["profiles"] for k, v in got["accounts"].items()}["claude-code:paul"] == ["l1", "l3", "l5"]
    # the same reading outside one parses per question (what the reading saves), and answers the same
    parses.clear(), homes.clear()
    whole = settings_mod.load()
    plain = agent._gate_accounts(whole, whole.get("usage_gate") or {}, set(), datetime.now(UTC))
    assert len(parses) > 6 and len(homes) > 6 * len(parses) // 2
    assert {k: {f: x for f, x in v.items() if f != "label"} for k, v in got["accounts"].items()} == plain


@pytest.mark.unit
def test_a_readings_memo_is_its_own_and_a_load_that_raised_raises_again(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    paths.home().mkdir(parents=True)
    _six_logins(tmp_path)
    with reading.one_reading():
        first, _ = profiles.load()
        logins.path().write_text("logins: [not, a, mapping]\n")  # changed inside the reading: not seen there
        again, _ = profiles.load()
        assert set(first) == set(again) and first is not again  # each caller gets its own dict
        with reading.one_reading() as inner:
            assert inner is reading.memo()  # nested, the outer reading's memo
    assert reading.memo() is None
    for _ in range(2):  # outside, the file is read again, and its error is raised each time
        with pytest.raises(logins.LoginError):
            profiles.load()
    with reading.one_reading():
        for _ in range(2):
            with pytest.raises(ValueError):
                profiles.load()


@pytest.mark.unit
def test_the_yielding_text_is_the_files_text():
    ledger = {"days": {"2026-12-10": {"r": {"figure": 1.25, "name": "ü", "refs": {"TD-1": {"turns": 2}}}}}, "b": [1]}
    assert seats.text_of(ledger, yielding=True) == seats.text_of(ledger) == json.dumps(ledger, indent=1, sort_keys=True)


@pytest.mark.integration
async def test_the_seat_ledgers_save_runs_no_json_on_the_loop_and_skips_an_unchanged_ledger(agent, monkeypatch):
    await park_ticks(agent)
    agent._seats = {"days": {f"2026-12-{d:02}": {f"r{i}": {"figure": i} for i in range(50)} for d in range(1, 10)}}
    loop_thread = threading.get_ident()
    on_loop: list[str] = []
    real_dumps, real_loads, real_iter = json.dumps, json.loads, json.JSONEncoder.iterencode

    def dumps(obj, *a, **kw):
        if obj is agent._seats and threading.get_ident() == loop_thread:
            on_loop.append("dumps")
        return real_dumps(obj, *a, **kw)

    def loads(text, *a, **kw):
        if threading.get_ident() == loop_thread and len(text) > 1000:
            on_loop.append("loads")
        return real_loads(text, *a, **kw)

    def iterencode(self, obj, *a, **kw):
        if obj is agent._seats and threading.get_ident() == loop_thread:
            on_loop.append("iterencode")
        return real_iter(self, obj, *a, **kw)

    monkeypatch.setattr(json, "dumps", dumps)
    monkeypatch.setattr(json, "loads", loads)
    monkeypatch.setattr(json.JSONEncoder, "iterencode", iterencode)
    writes: list[str] = []
    real_write = agent.seat_store.write
    monkeypatch.setattr(agent.seat_store, "write", lambda text: (writes.append(text), real_write(text)))
    await agent._save_seats()
    assert on_loop == [] and len(writes) == 1
    assert seats.SeatStore().load() == agent._seats
    on_loop.clear()  # the test's own read of the file
    await agent._save_seats()
    assert len(writes) == 1 and on_loop == []  # unchanged: nothing written
    await agent._seat_spend_done(type("S", (), {"repo": "r"})(), "TD-9", None)
    assert len(writes) == 2 and on_loop == []
    assert seats.SeatStore().load()["refs"]["r TD-9"]["done_at"]


@pytest.mark.integration
async def test_a_writer_waits_while_a_save_reads_the_ledger(agent, monkeypatch):
    """The save's thread reads the ledger while the loop runs on: a writer changes it only under `_seats_lock`."""
    await park_ticks(agent)
    started, release = threading.Event(), threading.Event()
    real = agent.seat_store.save_changed

    def slow(ledger, last):
        started.set()
        release.wait(5)
        return real(ledger, last)

    monkeypatch.setattr(agent.seat_store, "save_changed", slow)
    save = asyncio.create_task(agent._save_seats())
    await asyncio.to_thread(started.wait, 5)
    done = asyncio.create_task(agent._seat_spend_done(type("S", (), {"repo": "r"})(), "TD-7", None))
    await asyncio.sleep(0.05)
    assert "refs" not in agent._seats  # held back while the save's thread reads
    release.set()
    await asyncio.wait_for(asyncio.gather(save, done), 5)
    assert agent._seats["refs"]["r TD-7"]["done_at"]
    assert seats.SeatStore().load()["refs"]["r TD-7"]["done_at"]


@pytest.mark.integration
async def test_a_cancelled_save_holds_the_lock_until_its_thread_is_done(agent, monkeypatch):
    await park_ticks(agent)
    started, release = threading.Event(), threading.Event()
    real = agent.seat_store.save_changed

    def slow(ledger, last):
        started.set()
        release.wait(5)
        return real(ledger, last)

    monkeypatch.setattr(agent.seat_store, "save_changed", slow)
    agent._seats = {"began": "x"}
    save = asyncio.create_task(agent._save_seats())
    await asyncio.to_thread(started.wait, 5)
    save.cancel()
    await asyncio.sleep(0.05)
    assert agent._seats_lock.locked()  # the thread still reads: no writer may change the ledger yet
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(save, 5)
    assert not agent._seats_lock.locked() and seats.SeatStore().load() == {"began": "x"}
