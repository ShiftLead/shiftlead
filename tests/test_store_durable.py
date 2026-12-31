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
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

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


_MOUNTINFO = """\
22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw,errors=remount-ro
21 22 0:6 / /td2943/nest/deep rw,nodev shared:7 - tmpfs tmpfs rw,size=64k
23 22 0:5 / /td2943/fast rw,nosuid shared:2 - tmpfs tmpfs rw,size=1024k
24 22 8:2 / /td2943/my\\040disk rw,noatime shared:3 - xfs /dev/sdb1 rw,attr2
25 22 8:3 / /td2943/over rw,relatime shared:4 - ext4 /dev/sdc1 rw
26 22 8:4 / /td2943/over ro,relatime shared:5 - btrfs /dev/sdd1 rw,space_cache
27 22 8:5 / /td2943/nest rw,relatime shared:6 - xfs /dev/sde1 rw,attr2
"""


@pytest.mark.unit
@pytest.mark.parametrize(
    "path, fstype, opts",
    [
        ("/td2943/home", "ext4", {"rw", "relatime", "errors=remount-ro"}),
        ("/td2943/fast", "tmpfs", {"rw", "nosuid", "size=1024k"}),
        ("/td2943/fast/home/mail", "tmpfs", {"rw", "nosuid", "size=1024k"}),  # the deepest mount, not `/` above it
        ("/td2943/fastlane/home", "ext4", {"rw", "relatime", "errors=remount-ro"}),  # a name's prefix is no mount
        ("/td2943/my disk/home", "xfs", {"rw", "noatime", "attr2"}),  # `\040` is a space
        ("/td2943/over/home", "btrfs", {"ro", "relatime", "rw", "space_cache"}),  # the later mount on a point wins
        ("/td2943/nest/deep/x", "tmpfs", {"rw", "nodev", "size=64k"}),  # deeper, though its parent is listed later
        ("/td2943/nest/x", "xfs", {"rw", "relatime", "attr2"}),
    ],
)
def test_the_mount_holding_a_path_is_the_deepest_and_latest_in_mountinfo(monkeypatch, path, fstype, opts):
    """TD-2943: a store on a mount of its own is judged by that mount, never by one above it."""
    read_text = Path.read_text

    def fake(self, *a, **kw):
        return _MOUNTINFO if str(self) == "/proc/self/mountinfo" else read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", fake)
    assert store_mod._mount_of(Path(path)) == (fstype, opts)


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
        a._system_note(PERSON, "a later save of the inbox", fold=None)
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


class Write(NamedTuple):
    """One store write: its file's name, whether it was synced, and the function that asked for the save (the first
    caller past `save`/`_save`), so a road's own save is told from a later one of the same file (`_mark`'s)."""

    name: str
    sync: bool
    by: str


def _asker() -> str:
    f = sys._getframe(2)  # past `record` and the store's `save`
    while f is not None and f.f_code.co_name in ("save", "_save"):
        f = f.f_back
    return f.f_code.co_name if f is not None else "?"


@pytest.fixture
def writes(monkeypatch, agent):
    """Every store write as a `Write`, on stores whose mount relies on `auto_da_alloc` (a node's records' too)."""
    seen: list[Write] = []
    real = store_mod._atomic_write

    def record(path, text, *, mode=None, sync=False):
        seen.append(Write(Path(path).name, sync, _asker()))
        real(path, text, mode=mode, sync=sync)

    monkeypatch.setattr(store_mod, "_atomic_write", record)
    monkeypatch.setattr(store_mod, "syncs_every_save", lambda root: False)
    agent.store.sync_every = False
    return seen


def _synced(writes, *names: str, by: str | None = None) -> bool:
    """Each named record has a synced write — made by `by`'s own save, where given."""
    return all(any(w.name == f"{x}.json" and w.sync and by in (None, w.by) for w in writes) for x in names)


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
    assert any(w.name == "person_inbox.json" and w.sync for w in writes), writes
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
    assert _synced(writes, b, c, by="_seat_move_one"), writes  # its own saves, not `_mark`'s after them
    # a failed fill's move back
    writes.clear()
    agent._send_fill_failed(recs[c], b)
    assert _synced(writes, b, c, by="_send_fill_failed"), writes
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
    await agent._pass_to_director(entry, b, c, "I would keep them", [], None)
    assert _synced(writes, b, c), writes
    # a succession across names carries the mail too
    writes.clear()
    agent._succeed(recs[a], recs[c])
    assert _synced(writes, a, by="_succeed") and _synced(writes, c, by="_move_mail"), writes  # receiver first (TD-2686)
    # a hook's save is not synced
    writes.clear()
    await agent.rpc_hook(b, state="working")
    assert writes and not any(w.sync for w in writes if w.name == f"{b}.json"), writes


@pytest.mark.first_shape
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
        mine = [w.sync for w in writes if w.name == f"{a}.json"]
        assert mine and all(s is every for s in mine), (every, writes)


def monkeypatch_pick(agent, *, to: str) -> None:
    agent._seat_pick = lambda *a, **k: SimpleNamespace(to=to, fill=None)


# --- the roads that carry mail to a new record (`_move_mail`'s callers) ---------------------------------------------


def _ids(s: Session) -> list[str]:
    return [e.id for e in s.inbox]


@pytest.mark.integration
async def test_a_resume_syncs_the_saves_that_carry_its_mail(agent, tmp_path, writes):
    """A resume under another id closes the exited record and moves its mail to the new one; a resume under the same
    id moves the mail of the record the name rule replaced in place (`_supersede`). Each save is synced."""
    await park_ticks(agent)
    async with LocalClient() as person:
        a, b, c = [await _mk(person, tmp_path, n) for n in ("a", "b", "c")]
    async with LocalClient(caller=b) as cl:
        sent = (await cl.call("msg", to=a, text="is this figure right?", kind="ask"))["entry"]["id"]
    recs = agent.sessions
    recs[a].state, recs[a].adapter_id, recs[c].adapter_id = "exited", "conv-1", "conv-1"
    writes.clear()
    await agent._supersede("conv-1", c)
    assert sent in _ids(recs[c]) and recs[a].superseded_by == c
    assert _synced(writes, a, c, by="_supersede"), writes
    # the same id: the record the name rule replaced holds the mail, the new record at its id takes it
    replaced = Session.from_dict(recs[c].to_dict())
    recs[c] = Session.from_dict({**recs[c].to_dict(), "inbox": []})
    writes.clear()
    await agent._supersede("conv-1", c, replaced=replaced)
    assert sent in _ids(recs[c])
    assert _synced(writes, c, by="_supersede"), writes


@pytest.mark.integration
async def test_a_start_that_keeps_the_mail_syncs_the_record_it_carries_it_to(agent, tmp_path, writes):
    """`create(keep_mail=true)` under a closed record's name, and a held seat's record written with `keep_mail` (the
    scheduled road, `_schedule`): the new record holds the old one's mail, and its save is synced."""
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w", team="ao-grind")
        await person.call("msg", to=w, text="the figures are in", kind="note")
        await person.call("close", id=w)
        writes.clear()
        w2 = await _mk(person, tmp_path, "w", team="ao-grind", keep_mail=True)
        assert agent.sessions[w2].inbox and _synced(writes, w2, by="_move_mail"), writes  # before its first save
        seat = {"trigger": "asks", "pool": "qa", "rank": 2}
        s1 = await _mk(person, tmp_path, "qa", team="ao-grind", seat=seat, held=True)
        await person.call("msg", to=s1, text="is this figure right?", kind="ask")
        writes.clear()
        s2 = await _mk(person, tmp_path, "qa", team="ao-grind", seat=seat, held=True, keep_mail=True)
        assert agent.sessions[s2].inbox and _synced(writes, s2, by="_schedule"), writes


@pytest.mark.integration
async def test_a_seats_move_of_host_syncs_both_records(agent, writes):
    """`rpc_seat_moved`: the old record marked superseded and its mail moved to the new host's record, both synced
    (the new one in the node's store at the home)."""
    base = dict(id="ao-r-techlead-t", name="techlead-t", kind="interactive", adapter="claude-code", dir="/r", team="t")
    base.update(builtin="techlead", state="closed", unattended=True, seat={"trigger": "asks"})
    old, new = Session(**base, host=agent.host), Session(**base, host="node")
    old.inbox = [MailEntry(id="m-1", from_=PERSON, to=[old.id], at="2026-12-04T10:00:00Z", kind="ask", text="?")]
    agent.sessions[old.id], agent.remote["node"] = old, {new.id: new}
    writes.clear()
    await agent.rpc_seat_moved(old=old.id, new=f"{new.id}@node")
    assert _ids(new) == ["m-1"]
    mine = [w for w in writes if w.by in ("rpc_seat_moved", "_move_mail")]  # the receiver's is the move's (TD-2686)
    assert len(mine) == 2 and all(w.sync for w in mine), writes


@pytest.mark.integration
async def test_the_home_syncs_a_nodes_supersession_it_takes(agent, writes):
    """A node reports a resume under another name: the home moves its own copy's mail to the successor
    (`_take_supersession`) and saves both synced; a report that carries nothing is not."""

    def rec(rid, **kw):
        base = dict(id=rid, name="w", kind="agent", adapter="claude-code", dir="/tmp/x", host="laptop", state="working")
        return Session(**{**base, **kw}).to_dict()

    agent._take_records("laptop", [rec("ao-x-w", state="exited", created="2026-12-01T00:00:00Z")], whole=True)
    held = agent.remote["laptop"]["ao-x-w"]
    held.inbox.append(
        MailEntry(id="m-1", from_=PERSON, to=["ao-x-w@laptop"], at="2026-12-01T01:00:00Z", kind="note", text="hi")
    )
    new = rec("ao-x-w2", name="w2", created="2026-12-02T00:00:00Z",
              supersedes=[{"id": "ao-x-w", "mail": True, "at": "2026-12-02T00:00:00Z"}])  # fmt: skip
    writes.clear()
    agent._take_records("laptop", [new], whole=False)
    assert _ids(agent.remote["laptop"]["ao-x-w2"]) == ["m-1"]
    assert _synced(writes, "ao-x-w", by="_take_supersession") and _synced(writes, "ao-x-w2", by="_take_records")
    writes.clear()
    agent._take_records("laptop", [{**new, "state": "idle"}], whole=False)
    assert not any(w.sync for w in writes if w.name == "ao-x-w2.json"), writes
