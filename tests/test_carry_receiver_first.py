"""Design §4.10 *A move outside a send saves the side the mail lands on first*, its carry (TD-2686): a carry of a
record's mail to its successor moves it in memory, saves the receiver, then the renames, and leaves the record it left
to its caller, which saves it last; the move adds to what the receiver holds, never writes over it; a create that moves
the holder's mail does so before the new record's first save; and the start heals a carry a kill split between its
two saves, so the mail is never in neither place."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from pathlib import Path
from typing import NamedTuple

import pytest
from conftest import kill_private_server, park_ticks, private_socket_name, wait_for

from sessionorc import mail, paths
from sessionorc import store as store_mod
from sessionorc.agent import HostAgent
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, MailEntry, SendEntry, Session, Tally
from sessionorc.store import PersonInboxStore, SessionStore
from sessionorc.tmux import Tmux

T0, T1, T2 = "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z", "2026-12-03T00:00:00Z"


class Killed(BaseException):
    """A kill of the process between two saves: nothing after it runs."""


class Write(NamedTuple):
    name: str
    text: str


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    paths.ensure_layout()
    tmux = Tmux(socket_name=private_socket_name())
    yield tmux
    kill_private_server(tmux)


@pytest.fixture
def writes(monkeypatch):
    """Every store write, its file's name and what it wrote, in order."""
    seen: list[Write] = []
    real = store_mod._atomic_write

    def record(path, text, *, mode=None, sync=False):
        seen.append(Write(f"{Path(path).parent.name}/{Path(path).name}", text))
        real(path, text, mode=mode, sync=sync)

    monkeypatch.setattr(store_mod, "_atomic_write", record)
    return seen


def _rec(rid: str, *, host: str, created: str = T0, **kw) -> Session:
    base = dict(id=rid, name=rid.rsplit("-", 1)[-1], kind="agent", adapter="agentshell", dir=f"/tmp/{rid}")
    s = Session(**{**base, **kw}, host=host)
    s.created = created
    return s


def _note(mid: str, to: str, at: str = T0) -> MailEntry:
    return MailEntry(id=mid, from_=PERSON, to=[to], at=at, kind="note", text=f"note {mid}")


def _ids(s: Session) -> list[str]:
    return [e.id for e in s.inbox]


def _file(agent: HostAgent, address: str) -> str:
    """A record's file as `writes` names it: its directory and its name."""
    s = agent._find(address)
    p = (agent.store if s.host == agent.host else agent._remote_store(s.host)).path(s.id)
    return f"{p.parent.name}/{p.name}"


def _receiver_first(writes: list[Write], agent: HostAgent, receiver: str, old: str, mid: str) -> None:
    """The receiver's file held `mid` before the old record's file was first written, and that write held none."""
    rf, of = _file(agent, receiver), _file(agent, old)
    at = next(i for i, w in enumerate(writes) if w.name == of)
    assert any(w.name == rf and mid in w.text for w in writes[:at]), writes
    assert mid not in writes[at].text, writes[at]


def _refuse_save_of(agent: HostAgent, monkeypatch, sid: str) -> None:
    real = agent._save

    def save(s, *, sync=False):
        if s.id == sid:
            raise OSError("disk full")
        real(s, sync=sync)

    monkeypatch.setattr(agent, "_save", save)


def _kill_at_save_of(agent: HostAgent, sid: str, host: str | None = None) -> None:
    """Every store's save of `sid` is a kill of the process: what was saved before it stands on disk. The agent is
    dropped after it, as a killed process is, so its stores are never restored."""
    for st in (agent.store, *(agent._remote_store(h) for h in agent.remote)):
        real = st.save

        def save(s, *a, real=real, **k):
            if s.id == sid and s.host == (host or agent.host):
                raise Killed
            real(s, *a, **k)

        st.save = save


def _seat_pair(agent: HostAgent) -> tuple[Session, Session]:
    kw = dict(name="techlead-t", kind="interactive", adapter="claude-code", dir="/r", team="t", builtin="techlead")
    kw.update(state="closed", unattended=True, seat={"trigger": "asks"})
    old = Session(id="ao-r-techlead-t", **kw, host=agent.host)
    new = Session(id="ao-r-techlead-t", **kw, host="node")
    old.created, new.created = T0, T1
    old.inbox = [_note("m-1", old.id)]
    agent.sessions[old.id], agent.remote["node"] = old, {new.id: new}
    return old, new


# --- each road saves the receiver first -----------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_seat_move_saves_the_receiver_first_and_names_the_old_record_by_address(home, writes, monkeypatch):
    agent = HostAgent(tmux=home)
    old, new = _seat_pair(agent)
    dropped: list[str] = []
    monkeypatch.setattr(agent, "_drop_launch", dropped.append)
    writes.clear()
    got = await agent.rpc_seat_moved(old=old.id, new=f"{new.id}@node")
    _receiver_first(writes, agent, f"{new.id}@node", old.id, "m-1")
    assert _ids(new) == ["m-1"] and old.inbox == []
    assert new.supersedes == [{"id": f"{old.id}@{agent.host}", "mail": True, "at": T1}], "the entry names its host"
    assert got == {"old": old.id, "new": f"{new.id}@node"} and dropped == [old.id], "reply and launch drop as before"


@pytest.mark.integration
async def test_a_seat_move_whose_receiver_save_raises_leaves_the_mail_on_the_old_record(home, monkeypatch):
    agent = HostAgent(tmux=home)
    old, new = _seat_pair(agent)
    _refuse_save_of(agent, monkeypatch, new.id)
    with pytest.raises(OSError):
        await agent.rpc_seat_moved(old=old.id, new=f"{new.id}@node")
    assert _ids(old) == ["m-1"] and not old.superseded_by


def _succession(agent: HostAgent) -> tuple[Session, Session, Session]:
    old = _rec("ao-x-a", host=agent.host, state="closed")
    new = _rec("ao-x-c", host=agent.host, created=T1, state="idle")
    member = _rec("ao-x-m", host=agent.host, state="idle", controllers=[old.id])
    old.inbox = [_note("m-1", old.id)]
    for r in (old, new, member):
        agent.sessions[r.id] = r
        agent.store.save(r)
    return old, new, member


@pytest.mark.integration
async def test_a_succession_saves_the_receiver_and_its_carry_first(home, writes):
    agent = HostAgent(tmux=home)
    old, new, member = _succession(agent)
    writes.clear()
    agent._succeed(old, new)
    _receiver_first(writes, agent, new.id, old.id, "m-1")
    assert old.superseded_by == new.id and member.controllers == [new.id]
    at = next(i for i, w in enumerate(writes) if w.name == _file(agent, new.id))
    assert any(w.name == _file(agent, member.id) for w in writes[:at]), "the carry's controllers before the mail"


@pytest.mark.integration
async def test_a_succession_whose_receiver_save_raises_leaves_the_mail_on_the_old_record(home, monkeypatch):
    agent = HostAgent(tmux=home)
    old, new, _ = _succession(agent)
    _refuse_save_of(agent, monkeypatch, new.id)
    with pytest.raises(OSError):
        agent._succeed(old, new)
    assert _ids(old) == ["m-1"] and not old.superseded_by


def _resumed(agent: HostAgent, *olds: str) -> Session:
    new = _rec("ao-x-c", host=agent.host, created=T1, state="idle", adapter_id="conv-1")
    for i, rid in enumerate(olds):
        o = _rec(rid, host=agent.host, state="exited", adapter_id="conv-1")
        o.inbox = [_note(f"m-{i}", rid)]
        o.sends = [SendEntry(id=f"s-{i}", from_=PERSON, at=T0, text="hi")]
        agent.sessions[rid] = o
        agent.store.save(o)
    agent.sessions[new.id] = new
    agent.store.save(new)
    return new


@pytest.mark.integration
async def test_a_resumes_loop_carries_each_record_receiver_first_and_keeps_both(home, writes):
    agent = HostAgent(tmux=home)
    new = _resumed(agent, "ao-x-a", "ao-x-b")
    writes.clear()
    await agent._supersede("conv-1", new.id)
    _receiver_first(writes, agent, new.id, "ao-x-a", "m-0")
    _receiver_first(writes, agent, new.id, "ao-x-b", "m-1")
    assert sorted(_ids(new)) == ["m-0", "m-1"] and sorted(x.id for x in new.sends) == ["s-0", "s-1"], "once each"
    assert {agent.sessions[r].superseded_by for r in ("ao-x-a", "ao-x-b")} == {new.id}


@pytest.mark.integration
async def test_a_resumes_loop_whose_receiver_save_raises_leaves_the_mail_on_the_old_record(home, monkeypatch):
    agent = HostAgent(tmux=home)
    new = _resumed(agent, "ao-x-a")
    _refuse_save_of(agent, monkeypatch, new.id)
    with pytest.raises(OSError):
        await agent._supersede("conv-1", new.id)
    assert _ids(agent.sessions["ao-x-a"]) == ["m-0"] and not agent.sessions["ao-x-a"].superseded_by


@pytest.mark.integration
async def test_a_cancel_at_the_loops_kill_after_the_first_record_leaves_its_mail_on_the_receivers_file(
    home, monkeypatch
):
    agent = HostAgent(tmux=home)
    new = _resumed(agent, "ao-x-a", "ao-x-b")
    calls, entered, release = [], threading.Event(), threading.Event()

    def kill(sid):
        calls.append(sid)
        if len(calls) == 2:
            entered.set()
            release.wait(5)

    monkeypatch.setattr(agent.tmux, "kill_session", kill)
    task = asyncio.create_task(agent._supersede("conv-1", new.id))
    assert await wait_for(entered.is_set, timeout=5.0, step=0.01)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    release.set()
    first = calls[0]
    on_disk = SessionStore().load(new.id)
    assert f"m-{['ao-x-a', 'ao-x-b'].index(first)}" in _ids(on_disk), "the first record's mail is on the receiver"
    assert SessionStore().load(first).superseded_by == new.id


def _node_report(agent: HostAgent) -> dict:
    for rid in ("ao-x-o1", "ao-x-o2"):
        agent._take_records("laptop", [_rec(rid, host="laptop", state="exited").to_dict()], whole=False)
        agent.remote["laptop"][rid].inbox = [_note(f"m-{rid[-1]}", f"{rid}@laptop")]
        agent._remote_store("laptop").save(agent.remote["laptop"][rid])
    told = [{"id": r, "mail": True, "at": T1} for r in ("ao-x-o1", "ao-x-o2")]
    return _rec("ao-x-n", host="laptop", created=T1, state="idle", supersedes=told).to_dict()


@pytest.mark.integration
async def test_the_homes_take_of_a_nodes_supersession_saves_the_receiver_first(home, writes):
    agent = HostAgent(tmux=home)
    report = _node_report(agent)
    writes.clear()
    agent._take_records("laptop", [report], whole=False)
    _receiver_first(writes, agent, "ao-x-n@laptop", "ao-x-o1@laptop", "m-1")
    _receiver_first(writes, agent, "ao-x-n@laptop", "ao-x-o2@laptop", "m-2")
    assert sorted(_ids(agent.remote["laptop"]["ao-x-n"])) == ["m-1", "m-2"]


@pytest.mark.integration
async def test_the_homes_take_whose_receiver_save_raises_leaves_the_mail_on_the_old_record(home, monkeypatch):
    agent = HostAgent(tmux=home)
    report = _node_report(agent)
    _refuse_save_of(agent, monkeypatch, "ao-x-n")
    with pytest.raises(OSError):
        agent._take_records("laptop", [report], whole=False)
    o1 = agent.remote["laptop"]["ao-x-o1"]
    assert _ids(o1) == ["m-1"] and not o1.superseded_by


@pytest.mark.integration
async def test_a_same_id_entry_is_carried_first(home, writes):
    """The node's record replaced in place and another continued: the receiver's first save holds the same id's mail."""
    agent = HostAgent(tmux=home)
    for rid in ("ao-x-o1", "ao-x-n"):
        agent._take_records("laptop", [_rec(rid, host="laptop", state="closed").to_dict()], whole=False)
        agent.remote["laptop"][rid].inbox = [_note(f"m-{rid[-1]}", f"{rid}@laptop")]
    told = [{"id": r, "mail": True, "at": T1} for r in ("ao-x-o1", "ao-x-n")]
    writes.clear()
    agent._take_records(
        "laptop", [_rec("ao-x-n", host="laptop", created=T1, state="idle", supersedes=told).to_dict()], whole=False
    )
    first = next(w for w in writes if w.name == "laptop/ao-x-n.json")
    assert "m-n" in first.text and "m-1" not in first.text
    assert sorted(_ids(agent.remote["laptop"]["ao-x-n"])) == ["m-1", "m-n"]


# --- a create moves the holder's mail before its first save ----------------------------------------------------------


@pytest.mark.integration
async def test_a_create_that_keeps_the_mail_writes_it_in_the_records_first_save(agent, tmp_path, writes):
    await park_ticks(agent)
    (tmp_path / "w").mkdir()
    async with LocalClient() as person:
        kw = dict(name="w", dir=str(tmp_path / "w"), adapter="agentshell", argv=["bash", "--norc"], unattended=True)
        w = (await person.call("create", **kw))["id"]
        sent = (await person.call("msg", to=w, text="the figures are in", kind="note"))["entry"]["id"]
        await person.call("close", id=w)
        writes.clear()
        w2 = (await person.call("create", **kw, keep_mail=True))["id"]
    first = next(x for x in writes if x.name.endswith(f"/{w2}.json"))
    assert sent in first.text, "the first write of the new record's file holds the mail"
    assert sent in _ids(agent.sessions[w2])


@pytest.mark.integration
async def test_a_seats_keep_mail_create_writes_its_seat_filled_in_the_first_save_with_the_mail(agent, tmp_path, writes):
    """The rest of the carry that is not mail is in the receiver's first save: a kill after it never leaves a seat's
    record holding the mail without the `seat_filled` that stops it filling again for causes already filled."""
    await park_ticks(agent)
    (tmp_path / "w").mkdir()
    filled = {"by": "tag", "ids": ["TD-9"], "at": T0}
    async with LocalClient() as person:
        kw = dict(name="w", dir=str(tmp_path / "w"), adapter="agentshell", argv=["bash", "--norc"], unattended=True)
        w = (await person.call("create", **kw))["id"]
        sent = (await person.call("msg", to=w, text="the figures are in", kind="note"))["entry"]["id"]
        await person.call("close", id=w)
        old = agent.sessions[w]
        old.seat, old.seat_filled = {"trigger": "asks"}, [dict(filled)]
        writes.clear()
        w2 = (await person.call("create", **kw, keep_mail=True))["id"]
    first = next(x for x in writes if x.name.endswith(f"/{w2}.json"))
    assert sent in first.text and '"TD-9"' in first.text, "the first write holds the mail and the seat's seat_filled"
    assert agent.sessions[w2].seat_filled == [filled]


@pytest.mark.integration
async def test_a_same_id_resume_writes_the_mail_in_the_records_first_save(agent, hookstub, tmp_path, writes):
    await park_ticks(agent)
    (tmp_path / "w").mkdir()
    async with LocalClient() as person:
        kw = dict(name="w", dir=str(tmp_path / "w"), adapter=hookstub.name, unattended=True)
        w = (await person.call("create", **kw))["id"]
        await person.call("hook", session=w, adapter_id="conv-86", state="idle")
        sent = (await person.call("msg", to=w, text="the figures are in", kind="note"))["entry"]["id"]
        await person.call("kill", id=w)
        assert await wait_for(lambda: agent.sessions[w].state == "exited", timeout=10.0, step=0.05)
        writes.clear()
        again = (await person.call("create", **kw, resume="conv-86"))["id"]
    assert again == w
    first = next(x for x in writes if x.name.endswith(f"/{w}.json"))
    assert sent in first.text, "the first write of the record's file holds the mail"
    assert _ids(agent.sessions[w]).count(sent) == 1


@pytest.mark.integration
async def test_a_cancel_after_a_keep_mail_creates_first_save_leaves_the_mail_on_its_file(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    (tmp_path / "w").mkdir()
    async with LocalClient() as person:
        kw = dict(name="w", dir=str(tmp_path / "w"), adapter="agentshell", argv=["bash", "--norc"], unattended=True)
        w = (await person.call("create", **kw))["id"]
        sent = (await person.call("msg", to=w, text="the figures are in", kind="note"))["entry"]["id"]
        await person.call("close", id=w)
    real = agent._remember_dir

    def cancelled(d):  # the create's later steps stopped short, as a cancel at its later awaits stops them
        real(d)
        raise asyncio.CancelledError

    monkeypatch.setattr(agent, "_remember_dir", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await agent.rpc_create(**kw, keep_mail=True)
    assert sent in _ids(SessionStore().load(w))


# --- the move adds, never writes over --------------------------------------------------------------------------------


@pytest.mark.integration
async def test_a_carry_into_a_receiver_holding_mail_of_its_own_adds_to_it(home):
    agent = HostAgent(tmux=home)
    old = _rec("ao-x-a", host=agent.host, state="closed")
    new = _rec("ao-x-c", host=agent.host, created=T1, state="idle")
    peer = _rec("ao-x-p", host=agent.host, state="idle")
    other = _rec("ao-x-q", host=agent.host, state="idle")
    old.inbox = [_note("m-shared", old.id), _note("m-old", old.id)]
    new.inbox = [_note("m-new", new.id), _note("m-shared", new.id)]
    old.sends = [SendEntry(id=f"s-o{i}", from_=PERSON, at=f"2026-12-01T00:00:{i:02d}Z", text="x") for i in range(15)]
    new.sends = [SendEntry(id=f"s-n{i}", from_=PERSON, at=f"2026-12-01T00:00:{i:02d}Z", text="x") for i in range(15)]
    old.wake_refilled_at, new.wake_refilled_at = T2, T1
    old.mail_decided, new.mail_decided = {"id": "m-old", "at": T0}, {"id": "m-new", "at": T1}
    old.wakes, new.wakes = [{"at": T0, "cause": "mail"}], [{"at": T1, "cause": "member"}]
    old.threads = {"pair:ao-x-p": Tally(count=3), "pair:ao-x-z": Tally(count=1)}
    new.threads = {"pair:ao-x-p": Tally(count=5)}
    peer.threads = {"pair:ao-x-a": Tally(count=3), "pair:ao-x-c": Tally(count=5)}
    other.threads = {"pair:ao-x-a": Tally(count=2)}
    for r in (old, new, peer, other):
        agent.sessions[r.id] = r
    agent._move_mail(old, new)
    assert _ids(new) == ["m-new", "m-shared", "m-old"], "its own first, the moved after, by id once"
    assert len(new.sends) == mail.SENDS_KEEP and [x.at for x in new.sends] == sorted(x.at for x in new.sends)
    assert {x.id for x in new.sends} >= {"s-o14", "s-n14"} and "s-o0" not in {x.id for x in new.sends}
    assert new.wake_refilled_at == T2, "the later of the two"
    assert new.mail_decided == {"id": "m-new", "at": T1} and new.wakes == [{"at": T1, "cause": "member"}]
    assert new.threads["pair:ao-x-p"].count == 5 and new.threads["pair:ao-x-z"].count == 1
    assert peer.threads == {"pair:ao-x-c": Tally(count=5)}, "a pair:<old> beside a pair:<new> is dropped"
    assert other.threads == {"pair:ao-x-c": Tally(count=2)}, "and renamed where none is kept"


# --- the start heals a carry a kill split ----------------------------------------------------------------------------


def _split(store: SessionStore, *, old_mail: bool, at: str | None = T1, entry_id: str = "ao-x-a") -> None:
    """On disk: a receiver holding the mail, whose `supersedes` names the old record, which has no `superseded_by`."""
    old = _rec("ao-x-a", host=_host(), state="exited")
    new = _rec("ao-x-c", host=_host(), created=T1, state="idle")
    new.inbox = [_note("m-1", new.id)]
    if old_mail:
        old.inbox = [_note("m-1", old.id)]
    entry = {"id": entry_id, "mail": True}
    if at:
        entry["at"] = at
    new.supersedes = [entry]
    store.save(old)
    store.save(new)


def _host() -> str:
    from sessionorc import hosts

    return hosts.local_host().name


@pytest.mark.integration
@pytest.mark.parametrize("old_mail", [True, False], ids=["holding-the-mail", "emptied"])
async def test_a_start_heals_a_split_carry(home, old_mail):
    _split(SessionStore(), old_mail=old_mail)
    home.new_session("ao-x-a", "/tmp", ["bash", "--norc"], {})
    assert home.has_session("ao-x-a")
    PersonInboxStore().save([MailEntry(id="m-p", from_="ao-x-a", to=[PERSON], at=T0, kind="ask", text="which?")])
    agent = HostAgent(tmux=home)
    old, new = agent.sessions["ao-x-a"], agent.sessions["ao-x-c"]
    assert _ids(new) == ["m-1"], "one copy"
    assert old.inbox == [] and old.superseded_by == "ao-x-c" and old.state == "closed" and old.closed_at
    assert not home.has_session("ao-x-a"), "its dead pane killed"
    assert [e.from_ for e in agent.person_inbox] == ["ao-x-c"]
    on_disk = SessionStore().load("ao-x-a")
    assert on_disk.superseded_by == "ao-x-c" and on_disk.inbox == []


@pytest.mark.integration
async def test_a_start_heals_a_nodes_report_killed_after_its_first_move(home):
    agent = HostAgent(tmux=home)
    report = _node_report(agent)
    _kill_at_save_of(agent, "ao-x-o1", "laptop")
    with pytest.raises(Killed):
        agent._take_records("laptop", [report], whole=False)
    healed = HostAgent(tmux=home)
    recs = healed.remote["laptop"]
    assert sorted(_ids(recs["ao-x-n"])) == ["m-1", "m-2"]
    assert recs["ao-x-o1"].superseded_by == recs["ao-x-o2"].superseded_by == "ao-x-n@laptop"
    assert recs["ao-x-o1"].inbox == recs["ao-x-o2"].inbox == []


@pytest.mark.integration
async def test_a_start_heals_a_home_to_node_seat_move_killed_between_its_saves(home):
    agent = HostAgent(tmux=home)
    old, new = _seat_pair(agent)
    agent.store.save(old)
    agent._remote_store("node").save(new)
    _kill_at_save_of(agent, old.id)
    with pytest.raises(Killed):
        await agent.rpc_seat_moved(old=old.id, new=f"{new.id}@node")
    healed = HostAgent(tmux=home)
    a, b = healed.sessions[old.id], healed.remote["node"][new.id]
    assert b.supersedes[-1]["id"] == f"{old.id}@{healed.host}"
    assert _ids(b) == ["m-1"] and a.inbox == [] and a.superseded_by == f"{new.id}@node"


@pytest.mark.integration
async def test_a_rename_killed_after_the_receivers_save_is_healed_its_controllers_renamed(home):
    agent = HostAgent(tmux=home)
    old, new, member = _succession(agent)
    _kill_at_save_of(agent, old.id)
    with pytest.raises(Killed):
        agent._succeed(old, new)
    healed = HostAgent(tmux=home)
    assert healed.sessions[member.id].controllers == [new.id]
    assert _ids(healed.sessions[new.id]) == ["m-1"] and healed.sessions[old.id].superseded_by == new.id


@pytest.mark.integration
@pytest.mark.parametrize("case", ["no-at", "not-found", "finished", "same-id", "id-taken-again"])
async def test_a_start_passes_over_what_is_no_split_carry(home, caplog, case):
    store = SessionStore()
    if case == "no-at":
        _split(store, old_mail=True, at=None)
    elif case == "not-found":
        _split(store, old_mail=True, entry_id="ao-x-gone")
    elif case == "finished":
        _split(store, old_mail=False)
        old = store.load("ao-x-a")
        old.superseded_by = "ao-x-c"
        store.save(old)
    elif case == "same-id":
        _split(store, old_mail=True, entry_id="ao-x-c")
    else:  # the old id's record was made again after the supersession: it is not the superseded record
        _split(store, old_mail=True, at=T0)
        old = store.load("ao-x-a")
        old.created = T1
        store.save(old)
    files = {p.name: p.read_bytes() for p in paths.sessions_dir().glob("*.json")}
    agent = HostAgent(tmux=home)
    assert {p.name: p.read_bytes() for p in paths.sessions_dir().glob("*.json")} == files, "nothing changed"
    with caplog.at_level(logging.INFO, logger="shiftlead.agent"):
        agent._heal_carries()  # again, to read its log: the start's ran before the capture
    assert {p.name: p.read_bytes() for p in paths.sessions_dir().glob("*.json")} == files
    if case == "not-found":
        assert "ao-x-gone" in caplog.text
