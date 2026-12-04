"""Design §4.10 *What survives a restart and a dropped link*, its save bullet (TD-2597): a save that lands, moves or
marks mail is synced (the file, the rename's directory) before it is answered, every save of the person inbox is,
and other saves are not — unless the store's mount is not plain ext4, where every save is. A person inbox or a
session record that is there and will not load at start is set aside under `<its name>.unreadable-<UTC time>`,
kept, and named in one `system` note to the person (a node logs it); a missing one is empty and tells nobody."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import kill_private_server, park_ticks, private_socket_name, wait_for

from sessionorc import naming, paths
from sessionorc import store as store_mod
from sessionorc.agent import HostAgent
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, SYSTEM, MailEntry, Session
from sessionorc.store import PersonInboxStore, SessionStore

GARBAGE = b'{"entries": [{"id": "m-1", "fr'  # a short file, as a crash of the machine leaves one


def _aside(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.unreadable-*"))


# --- the store ------------------------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("sync", [True, False])
def test_a_synced_write_syncs_the_file_and_then_its_directory(tmp_path, monkeypatch, sync):
    kinds: list[str] = []
    real = os.fsync

    def fsync(fd):
        kinds.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real(fd)

    monkeypatch.setattr(store_mod.os, "fsync", fsync)
    store_mod._atomic_write(tmp_path / "x.json", "{}", sync=sync)
    assert (tmp_path / "x.json").read_text() == "{}"
    assert kinds == (["file", "dir"] if sync else [])


@pytest.mark.unit
def test_an_unreadable_person_inbox_is_set_aside_kept_and_never_written_over(tmp_path):
    path = tmp_path / "person_inbox.json"
    path.write_bytes(GARBAGE)
    st = PersonInboxStore(path)
    assert st.load() == []
    (aside,) = _aside(path)
    assert st.set_aside == aside and not aside.name.endswith(".json")
    assert aside.read_bytes() == GARBAGE and not path.exists()
    st.save([MailEntry(id="m-2", from_=SYSTEM, to=[PERSON], at="2026-12-04T00:00:00Z", kind="note", text="x")])
    assert aside.read_bytes() == GARBAGE, "a later save writes the inbox's own file, never the aside one"
    again = PersonInboxStore(path)
    assert [e.id for e in again.load()] == ["m-2"] and again.set_aside is None, "the next start reads only its own"


@pytest.mark.unit
def test_a_second_unreadable_inbox_in_the_same_second_takes_a_name_of_its_own(tmp_path, monkeypatch):
    path = tmp_path / "person_inbox.json"
    monkeypatch.setattr(store_mod, "datetime", SimpleNamespace(now=lambda tz: datetime(2026, 12, 4, tzinfo=UTC)))
    for body in (b"one", b"two"):
        path.write_bytes(body)
        assert PersonInboxStore(path).load() == []
    asides = _aside(path)
    assert len(asides) == 2 and {p.read_bytes() for p in asides} == {b"one", b"two"}
    assert not any(p.name.endswith(".json") for p in asides)


@pytest.mark.unit
def test_a_missing_store_is_empty_and_sets_nothing_aside(tmp_path):
    st = PersonInboxStore(tmp_path / "person_inbox.json")
    assert st.load() == [] and st.set_aside is None
    sessions = SessionStore(tmp_path / "sessions")
    assert sessions.load_all() == {} and sessions.set_aside == []


@pytest.mark.unit
def test_an_unreadable_record_is_set_aside_and_the_next_load_neither_reads_nor_names_it(tmp_path):
    root = tmp_path / "sessions"
    good = Session(id="ao-good", name="good", kind="interactive", adapter="shell", dir="/")
    SessionStore(root).save(good)
    (root / "ao-bad.json").write_bytes(GARBAGE)
    (root / "ao-empty.json").write_text("{}")
    st = SessionStore(root)
    assert list(st.load_all()) == ["ao-good"]
    assert sorted(p.name.split(".unreadable-")[0] for p in st.set_aside) == ["ao-bad.json", "ao-empty.json"]
    assert _aside(root / "ao-bad.json")[0].read_bytes() == GARBAGE
    again = SessionStore(root)
    assert list(again.load_all()) == ["ao-good"] and again.set_aside == []


@pytest.mark.unit
@pytest.mark.parametrize(
    "mount, every",
    [
        (("ext4", {"rw", "relatime"}), False),
        (("ext4", {"rw", "noauto_da_alloc"}), True),
        (("ext4", {"rw", "data=writeback"}), True),
        (("xfs", {"rw"}), True),
        (("tmpfs", {"rw"}), True),
        (None, True),  # the mount could not be read
    ],
)
def test_every_save_syncs_where_the_store_is_not_on_plain_ext4(tmp_path, monkeypatch, mount, every):
    store_mod.syncs_every_save.cache_clear()
    monkeypatch.setattr(store_mod, "_mount_of", lambda p: mount)
    try:
        assert store_mod.syncs_every_save(tmp_path) is every
        assert SessionStore(tmp_path / "s").sync_every is every
    finally:
        store_mod.syncs_every_save.cache_clear()


@pytest.mark.unit
def test_the_mount_is_read_from_mountinfo():
    got = store_mod._mount_of(Path("/"))
    assert got is not None and got[0] and isinstance(got[1], set)


@pytest.mark.unit
def test_a_record_save_syncs_when_asked_or_when_the_mount_wants_every_save(tmp_path, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(store_mod, "_atomic_write", lambda path, text, *, mode=None, sync=False: calls.append(sync))
    st = SessionStore(tmp_path / "s")
    s = Session(id="ao-a", name="a", kind="interactive", adapter="shell", dir="/")
    st.sync_every = False
    st.save(s)
    st.save(s, sync=True)
    st.sync_every = True
    st.save(s)
    PersonInboxStore(tmp_path / "p.json").save([])
    assert calls == [False, True, True, True], "the person inbox's every save syncs"


# --- the start ------------------------------------------------------------------------------------------------------


def _home(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    paths.ensure_layout()


def _notes(agent) -> list[MailEntry]:
    return [e for e in agent.person_inbox if e.from_ == SYSTEM and "set aside" in e.text]


@pytest.mark.integration
async def test_the_start_sets_both_aside_and_tells_the_person_once(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    inbox, record = paths.person_inbox_file(), paths.sessions_dir() / "ao-lost.json"
    inbox.write_bytes(GARBAGE)
    record.write_bytes(b"\x00\x00")
    tmux = Tmux_(tmp_path)
    try:
        a = HostAgent(tmux=tmux)
        (note,) = _notes(a)
        (inbox_aside,), (record_aside,) = _aside(inbox), _aside(record)
        assert str(inbox_aside) in note.text and str(record_aside) in note.text, "one note names every file"
        assert inbox_aside.read_bytes() == GARBAGE and record_aside.read_bytes() == b"\x00\x00"
        a._system_note(PERSON, "a later save of the inbox")
        assert inbox_aside.read_bytes() == GARBAGE
        b = HostAgent(tmux=tmux)
        assert len(_notes(b)) == 1, "the next start names nothing again"
        assert _aside(inbox) == [inbox_aside] and _aside(record) == [record_aside]
    finally:
        kill_private_server(tmux)


@pytest.mark.integration
async def test_a_clean_start_tells_nobody(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    tmux = Tmux_(tmp_path)
    try:
        assert _notes(HostAgent(tmux=tmux)) == []
    finally:
        kill_private_server(tmux)


@pytest.mark.integration
async def test_a_node_logs_the_file_and_writes_no_note(tmp_path, monkeypatch, caplog):
    _home(tmp_path, monkeypatch)
    tmux = Tmux_(tmp_path)
    try:
        a = HostAgent(tmux=tmux)
        a.mode = "node"
        aside = paths.sessions_dir() / "ao-x.json.unreadable-20261204T000000Z"
        a.store.set_aside = [aside]
        with caplog.at_level(logging.WARNING, logger="sessionorc.agent"):
            a._tell_set_aside()
        assert str(aside) in caplog.text and _notes(a) == []
    finally:
        kill_private_server(tmux)


def Tmux_(tmp_path):  # noqa: N802 — a private server per test, never the user's
    from sessionorc.tmux import Tmux

    return Tmux(socket_name=private_socket_name())


async def _serve(tmux):
    a = HostAgent(tmux=tmux)

    async def no_push_child(secrets, mode, stdin=""):
        return [], "no push child in tests", False

    a._push_run = no_push_child
    task = asyncio.create_task(a.serve(paths.socket_path()))
    assert await wait_for(lambda: paths.socket_path().exists() and a._ticker is not None, timeout=5.0, step=0.05)
    return a, task


async def _stop(task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


@pytest.mark.integration
async def test_a_live_pane_under_an_unreadable_records_id_is_adopted_beside_it(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    tmux = Tmux_(tmp_path)
    sid = "ao-lost"
    record = paths.sessions_dir() / f"{sid}.json"
    record.write_bytes(GARBAGE)
    subprocess.run(["tmux", "-L", tmux.socket_name, "new-session", "-d", "-s", sid, "sleep 60"], check=True)
    try:
        a, task = await _serve(tmux)
        try:
            (aside,) = _aside(record)
            assert any(str(aside) in e.text for e in _notes(a))
            assert await wait_for(lambda: sid in a.sessions and record.is_file(), timeout=10.0, step=0.05)
            assert aside.read_bytes() == GARBAGE, "the adopted pane's save wrote its own file, never the aside one"
        finally:
            await _stop(task)
    finally:
        kill_private_server(tmux)


@pytest.mark.integration
async def test_a_create_under_an_unreadable_records_id_writes_beside_it(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    d = tmp_path / "w"
    d.mkdir()
    sid = naming.base_id(str(d), None, "w")
    record = paths.sessions_dir() / f"{sid}.json"
    record.write_bytes(GARBAGE)
    tmux = Tmux_(tmp_path)
    try:
        a, task = await _serve(tmux)
        try:
            async with LocalClient() as person:
                got = await person.call("create", name="w", dir=str(d), adapter="agentshell", argv=["bash", "--norc"])
            assert got["id"] == sid and record.is_file()
            (aside,) = _aside(record)
            assert aside.read_bytes() == GARBAGE
            await a.rpc_kill(sid)
        finally:
            await _stop(task)
    finally:
        kill_private_server(tmux)


# --- which saves sync -----------------------------------------------------------------------------------------------


@pytest.fixture
def writes(monkeypatch, agent):
    """Every store write as `(file name, synced)`, on a store whose mount relies on `auto_da_alloc`."""
    seen: list[tuple[str, bool]] = []
    real = store_mod._atomic_write

    def record(path, text, *, mode=None, sync=False):
        seen.append((Path(path).name, sync))
        real(path, text, mode=mode, sync=sync)

    monkeypatch.setattr(store_mod, "_atomic_write", record)
    agent.store.sync_every = False
    return seen


def _synced(writes, *names: str) -> bool:
    return all(any(n == f"{x}.json" and s for n, s in writes) for x in names)


async def _mk(person, tmp_path, n: str, **kw) -> str:
    d = tmp_path / n
    d.mkdir(exist_ok=True)
    kw.setdefault("unattended", True)
    kw.setdefault("supervised", True)
    kw.setdefault("team", "beta")
    got = await person.call("create", name=n, dir=str(d), adapter="agentshell", argv=["bash", "--norc"], **kw)
    return got["id"]


@pytest.mark.integration
async def test_a_send_and_a_read_sync_the_records_and_the_person_inbox(agent, tmp_path, writes):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
    writes.clear()
    async with LocalClient(caller=a) as c:
        await c.call("msg", to=b, text="is this figure right?", kind="ask")
    assert _synced(writes, a, b), writes
    writes.clear()
    async with LocalClient(caller=a) as c:
        await c.call("msg", to=PERSON, text="Should the report keep last week's figures?", kind="ask")
    assert ("person_inbox.json", True) in writes
    writes.clear()
    async with LocalClient(caller=b) as c:
        await c.call("inbox")
    assert _synced(writes, b), "a read's stamp is synced"


@pytest.mark.integration
async def test_the_moves_a_note_and_a_mark_sync_and_a_hook_does_not(agent, tmp_path, writes):
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b, c = [await _mk(person, tmp_path, n) for n in ("a", "b", "c")]
    async with LocalClient(caller=a) as cl:
        sent = (await cl.call("msg", to=b, text="is this figure right?", kind="ask"))["entry"]
    recs = agent.sessions
    # the mover: the scaled seat's move of an unread ask to another record
    writes.clear()
    e = next(x for x in recs[b].inbox if x.id == sent["id"])
    monkeypatch_pick(agent, to=c)
    assert agent._seat_move_one(recs, recs[b], recs[b], e)
    assert _synced(writes, b, c), writes
    # a failed fill's move back
    writes.clear()
    agent._send_fill_failed(recs[c], b)
    assert _synced(writes, b, c), writes
    # a mark, a `system` note
    writes.clear()
    agent._mark(sent["id"], pending="x")
    assert _synced(writes, b), writes
    writes.clear()
    agent._system_note(a, "your ask lapsed")
    assert _synced(writes, a), writes
    writes.clear()
    agent._system_note(a, "a person declined", wake="person")
    assert _synced(writes, a), writes
    # a pass up to the director: the mark of the pass and the director's copy
    writes.clear()
    entry = next(x for x in recs[b].inbox if x.id == sent["id"])
    await agent._pass_to_director(entry, b, c, "I would keep them", [])
    assert _synced(writes, b, c), writes
    # a resume's carry (a succession across names)
    writes.clear()
    agent._succeed(recs[a], recs[c])
    assert _synced(writes, a, c), writes
    # a hook's save is not synced
    writes.clear()
    await agent.rpc_hook(b, state="working")
    assert writes and not any(s for n, s in writes if n == f"{b}.json"), writes


@pytest.mark.integration
async def test_a_reroute_syncs_the_record_it_lands_on(agent, tmp_path, writes):
    await park_ticks(agent)
    async with LocalClient() as person:
        await _mk(person, tmp_path, "tl", team="beta", seat={"trigger": "asks", "tags": True})
        m1 = await _mk(person, tmp_path, "qa", team="beta", seat={"trigger": "asks", "pool": "qa", "rank": 1})
        m2 = await _mk(person, tmp_path, "qa-p2", team="beta", seat={"trigger": "asks", "pool": "qa", "rank": 2})
        w = await _mk(person, tmp_path, "w", team="beta")
    async with LocalClient(caller=w) as c:
        await c.call("msg", to=m1, text="is this figure right?", kind="ask")
    agent.sessions[m1].state, agent.sessions[m1].limited_reset = "limited", None
    writes.clear()
    await agent._reroute_waiting(datetime.now(UTC))
    assert _synced(writes, m2), writes


@pytest.mark.integration
async def test_a_ticks_save_is_synced_only_where_the_mount_wants_every_save(agent, tmp_path, writes):
    await park_ticks(agent)
    async with LocalClient() as person:
        a = await _mk(person, tmp_path, "a")
    for every in (False, True):
        agent.store.sync_every = every
        agent.sessions[a].state = "working"  # the tick reads the pane again and saves what it finds
        writes.clear()
        await agent.tick()
        mine = [s for n, s in writes if n == f"{a}.json"]
        assert mine and all(s is every for s in mine), (every, writes)


def monkeypatch_pick(agent, *, to: str) -> None:
    agent._seat_pick = lambda *a, **k: SimpleNamespace(to=to, fill=None)
